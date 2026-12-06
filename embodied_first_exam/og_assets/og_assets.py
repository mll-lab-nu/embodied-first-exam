#!/usr/bin/env python3
"""og_assets: the BEHAVIOR Data Bundle key never enters the privileged agent's container (docs/protocol/invariants.md H.1).

OmniGibson loads a BEHAVIOR-1K object by decrypting its `<model>.encrypted.usd` with the bundle's key, `omnigibson.key` at
the root of the data directory ($RCB_BEHAVIOR_DATA, $RCB_MANIGUARD_DATA), into a temporary file it then loads. In
privileged mode the simulator runs in the agent's own container, where the agent is root: a key in a file, an environment
variable or the simulator's memory there can be read and sent to the model's provider (the bundle's licence forbids
redistributing it). So:

  serve    the task's `og_assets` service (environment/docker-compose.yaml) mounts the whole data directory, key included,
           and answers one request on 127.0.0.1 of the trial's network namespace (Harbor's egress control puts every
           service of the trial in one namespace; nothing outside the trial reaches it): the plaintext of one
           `*.encrypted.usd` under <root>/behavior-1k-assets/, named by its path relative to that directory. Anything
           else (another file, a path out of the directory, through `..` or a symlink, the key itself) is refused.
  install  the agent's image (the task's environment/Dockerfile): OmniGibson's decrypt_file() asks that service instead
           of reading the key. The agent's container mounts only the data directory's key-free subdirectories.

The verifier and the standard-mode `sim` sidecar keep the stock OmniGibson and the whole data directory: the agent's
code never runs there. What the agent can obtain is what OmniGibson gives it today when its code loads an object (the
decrypted USD in OmniGibson's temporary directory), never the key.

A dead or failing service must not be charged to the agent, and the agent must not be able to make it look dead. The
service bounds what any client can make it hold: at most CONNECTIONS connections (one more is answered `503 busy` at
once and closed), at most CONCURRENT assets read, decrypted and sent at once (the slot is held until the last byte is
sent), and DEADLINE_S for a whole request (reading it, waiting for a slot, decrypting, sending), besides TIMEOUT_S for
each socket operation, and one malloc arena (one_arena). So its memory stays under its 2 GiB cap whatever main sends it
(measured with the real data: 40 clients reading the largest asset, 60 MB, a KB every 2 s, plus 40 clients asking for
the four largest assets as fast as they can: at most 0.63 GiB, 34 threads, no error), and its threads under its pids
cap. A client the service turned away (busy) or that went away or ran out of time (dropped) is counted apart: neither
is the service's fault. Nor is a file that cannot be read or does not decrypt with the key (it vanished, or it is not
a token of this key): stock OmniGibson fails on such a file the same way, and an agent could ask for one on purpose, so
it is refused (422 / 403 / 404), never the service's error.

The service keeps its own record, /var/og-assets/status.json (how many times it started; requests served, refused,
busy, dropped; requests it failed with a 5xx: only the service's own resources failing, e.g. memory, which the bounds
above keep out of a client's reach), in its own container: the agent cannot reach it. Every count is written when the
service stops (SIGTERM, as Docker stops it). The task collects it as an artifact (task.toml), and the verifier's
test.sh runs `verdict` after the grader. A trial whose service started more than once (Docker restarted it: with the
bounds above, only a fault of its own or of the host, never the agent's load), failed a request with a 5xx, or left no
record (the service writes it as
it starts; ci_checks/check-verifier-isolation.sh lets only a task with the service run `verdict`), and whose episode
did not end in a success, is not a result (infra_error=1, as rcb_limits.py does for a benchmark service the kernel
OOM-killed). A success stands.

    python og_assets.py serve [--root /data] [--port 8767]   the task's og_assets service (needs `cryptography`)
    python og_assets.py ready [--port 8767]                  its healthcheck: exit 0 when it answers /ready
    python og_assets.py install [--file F]                   patch the installed OmniGibson (run once in the image build)
    python og_assets.py verdict [--status F] [--logs D]      the verifier, after the grader (Python 3.8+, standard library)
"""
from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import os
import re
import signal
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8767
ASSETS = "behavior-1k-assets"
SUFFIX = ".encrypted.usd"
MARK = "# efe og_assets: the key is not in this container"
STATUS = "/var/og-assets/status.json"   # the service's record (its own container; task.toml collects /var/og-assets/)
CONCURRENT = 2                          # assets read, decrypted and sent at once (OmniGibson loads one at a time); ~0.3 GiB each at 60 MB
CONNECTIONS = 16                        # connections at once; one more is answered 503 (busy) and closed
TIMEOUT_S = 30                          # one socket operation (a client that sends or reads nothing for this long is dropped)
DEADLINE_S = 300                        # one whole request: read, wait for a slot, decrypt, send
CHUNK = 1 << 20                         # bytes a send
BUSY = (b"HTTP/1.0 503 Service Unavailable\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: 5\r\n"
        b"Retry-After: 1\r\nConnection: close\r\n\r\nbusy\n")
COUNTS = ("starts", "served", "refused", "busy", "dropped", "errors")


class Refused(Exception):
    """A request the service does not answer: (HTTP status, reason)."""


def resolve(base: str, rel: str) -> str:
    """The file a request names: <base>/<rel> after every symlink, which must still lie under <base> (itself resolved)
    and be a regular `*.encrypted.usd` file. Raises Refused otherwise."""
    if not rel or "\x00" in rel or rel.startswith("/") or "\\" in rel:
        raise Refused(403, "not a relative path")
    if any(part in ("", ".", "..") for part in rel.split("/")):
        raise Refused(403, "not a plain relative path")
    real_base = os.path.realpath(base)
    target = os.path.realpath(os.path.join(real_base, rel))
    if os.path.commonpath([real_base, target]) != real_base or target == real_base:
        raise Refused(403, "outside the assets directory")
    if not target.endswith(SUFFIX):
        raise Refused(403, f"not a {SUFFIX} file")
    if not os.path.isfile(target):
        raise Refused(404, "no such file")
    return target


def fernet_decrypt(token: bytes, key: bytes) -> bytes:
    """A Fernet token, with `cryptography` (in every simulator image). The key never leaves this process: no fallback
    that would hand it to another program on a command line."""
    from cryptography.fernet import Fernet
    return Fernet(key).decrypt(token)


class Status:
    """The service's record, /var/og-assets/status.json: written whole (a temporary file, then a rename), so a reader
    never sees half of it. `starts` and `errors`, what the verifier's verdict reads, are written at once; the other
    counts (served, refused, busy, dropped: what any client can make happen as often as it likes) at most once a
    second, by a writer thread. `starts` counts the service's starts in this container (Docker's `restart:` keeps the
    container, so the record survives a restart)."""
    AT_ONCE = ("starts", "errors")
    EVERY_S = 1.0

    def __init__(self, path: str | None):
        self.path, self.lock, self.dirty = path, threading.Lock(), threading.Event()
        self.d = {"format": "og-assets-status/1", **{k: 0 for k in COUNTS}, "last_error": None}
        if path:
            try:
                with open(path) as f:
                    old = json.load(f)
                self.d.update({k: old[k] for k in (*COUNTS, "last_error") if k in old})
            except (OSError, ValueError):
                pass
            threading.Thread(target=self._writer, daemon=True).start()

    def bump(self, field: str, note: str | None = None) -> None:
        with self.lock:
            self.d[field] += 1
            if note:
                self.d["last_error"] = {"t": round(time.time(), 3), "what": note[:200]}
            self.d["updated"] = round(time.time(), 3)
            if field in self.AT_ONCE:
                self._write()
            else:
                self.dirty.set()

    def _write(self) -> None:   # under self.lock
        if self.path:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.d, f)
            os.replace(tmp, self.path)

    def flush(self) -> None:
        with self.lock:
            self.dirty.clear()
            self._write()

    def _writer(self) -> None:
        while True:
            self.dirty.wait()
            time.sleep(self.EVERY_S)
            with self.lock:
                self.dirty.clear()
                try:
                    self._write()
                except OSError:
                    pass


def make_handler(base: str, key: bytes, decrypt=fernet_decrypt, status: Status | None = None, concurrent: int = CONCURRENT,
                 deadline_s: float = DEADLINE_S):
    status = status or Status(None)
    slots = threading.BoundedSemaphore(concurrent)

    class Handler(BaseHTTPRequestHandler):
        server_version = "og_assets"
        sys_version = ""
        timeout = TIMEOUT_S

        def setup(self):
            super().setup()
            self.t_end = time.monotonic() + deadline_s
            self.expired = False
            # the whole request's deadline: a client that trickles its request or reads the answer a byte at a time
            # is cut off here, whatever each socket operation's timeout lets through
            self.timer = threading.Timer(deadline_s, self._expire)
            self.timer.daemon = True
            self.timer.start()

        def _expire(self):
            self.expired = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def finish(self):
            self.timer.cancel()
            try:
                super().finish()
            except OSError:
                pass

        def _send(self, status_: int, body: bytes, ctype: str = "text/plain; charset=utf-8"):
            self.send_response(status_)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            view = memoryview(body)
            for i in range(0, len(view), CHUNK):
                self.wfile.write(view[i:i + CHUNK])

        def _answer(self, status_: int, body: bytes, ctype: str = "text/plain; charset=utf-8") -> bool:
            """Send; False when the client went away or the deadline cut it off (counted as dropped, not the service's)."""
            try:
                self._send(status_, body, ctype)
                self.wfile.flush()
                return True
            except (OSError, ValueError):
                status.bump("dropped")
                self.close_connection = True
                return False

        def do_GET(self):  # noqa: N802 (http.server's name)
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/ready":
                return self._answer(200, b"ok\n")
            if u.path != "/decrypt":
                status.bump("refused")
                return self._answer(404, b"unknown endpoint\n")
            q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
            rel = q.get("rel", [""])
            try:
                if len(rel) != 1:
                    raise Refused(400, "one rel")
                path = resolve(base, rel[0])
            except Refused as e:
                status.bump("refused")
                return self._answer(e.args[0], f"refused: {e.args[1]}\n".encode())
            # at most `concurrent` assets in memory at once (the service's 2 GiB cap), each held until it is sent
            if not slots.acquire(timeout=max(0.0, self.t_end - time.monotonic())):
                status.bump("busy")
                return self._answer(503, b"busy\n")
            try:
                return self._decrypt_and_send(path, rel[0])
            finally:
                slots.release()

        def _decrypt_and_send(self, path: str, rel: str):
            """Within a slot: read, decrypt, send. A file that cannot be read or does not decrypt is refused (stock
            OmniGibson fails on it alike, and an agent could ask for it on purpose); only the service's own memory
            failing is its error."""
            try:
                with open(path, "rb") as f:
                    token = f.read()
            except OSError as e:   # gone or unreadable since resolve()
                status.bump("refused")
                return self._answer(404 if isinstance(e, FileNotFoundError) else 403, b"refused: the file cannot be read\n")
            except MemoryError:
                status.bump("errors", f"500 MemoryError: {rel[:120]}")
                return self._answer(500, b"refused: the service failed\n")
            try:
                plain = decrypt(token, key)
            except MemoryError:    # the service's own resources (the bounds keep this out of a client's reach)
                del token
                status.bump("errors", f"500 MemoryError: {rel[:120]}")
                return self._answer(500, b"refused: the service failed\n")
            except Exception:  # noqa: BLE001 - not a token of this key (InvalidToken). Never say more.
                del token
                status.bump("refused")
                return self._answer(422, b"refused: the file does not decrypt\n")
            del token
            if self._answer(200, plain, "application/octet-stream"):
                status.bump("served")

        def log_message(self, fmt, *args):  # the path and status only, to stderr (the service's log)
            sys.stderr.write("og_assets: %s\n" % (fmt % args))

    return Handler


class Server(ThreadingHTTPServer):
    """At most `connections` connections at once, each in its own thread; one more is answered 503 (busy) at once and
    closed, in the accepting thread, so a client cannot make the service hold more."""
    daemon_threads = True

    def __init__(self, addr, handler, status: Status | None = None, connections: int = CONNECTIONS):
        self.conns = threading.BoundedSemaphore(connections)
        self.status = status or Status(None)
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        if not self.conns.acquire(blocking=False):
            self.status.bump("busy")
            try:
                request.settimeout(1.0)
                request.sendall(BUSY)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.conns.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.conns.release()

    def handle_error(self, request, client_address):
        # a connection that failed outside a request's own handling (a client cut off mid-request): one line, no
        # traceback; never the service's fault, so not in the record
        print(f"og_assets: a connection failed: {sys.exc_info()[0].__name__}", file=sys.stderr)


def one_arena() -> None:
    """glibc gives each thread its own malloc arena and keeps what a thread freed there: with a decrypt's ~200 MB of
    temporaries in a different thread each time, the service grew to ~1.5 GiB under load (measured; 2 GiB cap). One
    arena (as MALLOC_ARENA_MAX=1, which the pinned service cannot set in its environment) kept it under 0.7 GiB. Set
    before the first thread; a libc without mallopt (musl) is left as it is."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").mallopt(-8, 1)   # M_ARENA_MAX
    except (OSError, AttributeError):
        pass


def serve(root: str, port: int, host: str = "127.0.0.1", status_path: str = STATUS) -> None:
    try:
        import cryptography.fernet  # noqa: F401
    except ImportError:
        raise SystemExit("og_assets: the `cryptography` package is missing: the service does not start without it") from None
    one_arena()
    base = os.path.join(root, ASSETS)
    if not os.path.isdir(base):
        raise SystemExit(f"og_assets: {base} is not a directory (the data directory mounted at {root})")
    with open(os.path.join(root, "omnigibson.key"), "rb") as f:
        key = f.read().strip()
    status = Status(status_path)
    status.bump("starts")
    httpd = Server((host, port), make_handler(base, key, status=status), status=status)
    print(f"og_assets: serving {base} on {host}:{port} (start {status.d['starts']})", file=sys.stderr, flush=True)
    def stop(signum, frame):   # Docker's stop: write every count, then end
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        status.flush()


def ready(port: int) -> int:
    """The compose healthcheck: 0 when the service answers /ready on 127.0.0.1:<port>."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ready", timeout=5) as r:
            return 0 if r.status == 200 else 1
    except OSError:
        return 1


def verdict(status_path: str = STATUS, logs: str = "/logs/verifier") -> int:
    """The verifier's step after the grader (tests/test.sh; only in a task with the og_assets service): the service's
    record decides whether the grade is a result. Adds og_assets_record_missing / _starts / _errors / _served / _busy /
    _dropped to reward.json and, when the service started more than once, failed a valid request (5xx) or left no
    record, and the episode did not end in a success, infra_error=1 and og_assets_unhealthy=1 (not the agent's 0: the
    simulator in its container could not load its assets). What the agent can cause, requests refused, turned away
    (busy) or dropped, counts for nothing here. A success stands. Never raises."""
    rj, rt = os.path.join(logs, "reward.json"), os.path.join(logs, "reward.txt")
    try:
        reward = None
        try:
            with open(rj) as f:
                reward = json.load(f)
        except (OSError, ValueError):
            pass
        rec = None
        try:
            with open(status_path) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            pass
        add = {"og_assets_record_missing": int(not isinstance(rec, dict))}
        why = []
        if isinstance(rec, dict):
            starts, errors = int(rec.get("starts", 0)), int(rec.get("errors", 0))
            add.update({"og_assets_starts": starts, "og_assets_errors": errors,
                        **{f"og_assets_{k}": int(rec.get(k, 0)) for k in ("served", "busy", "dropped")}})
            if starts != 1:
                why.append(f"the og_assets service started {starts} times")
            if errors:
                why.append(f"the og_assets service failed {errors} request(s) ({(rec.get('last_error') or {}).get('what')})")
        else:
            why.append(f"no og_assets record ({status_path})")
        success = isinstance(reward, dict) and bool(reward.get("success"))
        if why and not success:
            add["og_assets_unhealthy"] = 1
            add["infra_error"] = 1
        if isinstance(reward, dict) or add.get("infra_error"):
            out = dict(reward) if isinstance(reward, dict) else {"success": 0}
            out.update(add)
            os.makedirs(logs, exist_ok=True)
            with open(rj + ".tmp", "w") as f:
                json.dump(out, f, indent=1)
            os.replace(rj + ".tmp", rj)
            if add.get("infra_error") and not os.path.exists(rt):
                with open(rt, "w") as f:
                    f.write("0\n")
        print("og_assets: " + ("; ".join(why) + (" -> not a result (infra_error=1)" if add.get("infra_error") else " (the success stands)")
                               if why else "the service ran once and failed no request"), file=sys.stderr)
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"og_assets verdict: step failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 0


# --------------------------------------------------------------------------- the agent's side
CLIENT = '''def decrypt_file(encrypted_filename, decrypted_filename):
    {mark} (EFE, embodied_first_exam/og_assets/og_assets.py). The task's
    # og_assets service decrypts the file; the agent's container holds the data directory's key-free parts only.
    import http.client as _hc
    import os as _os
    import time as _time
    import urllib.parse as _up
    import urllib.request as _ur

    url = _os.environ.get("RCB_OG_ASSETS_URL", "").rstrip("/")
    if not url:
        raise RuntimeError("RCB_OG_ASSETS_URL is not set: the BEHAVIOR assets are decrypted by the task's og_assets service")
    base = _os.path.realpath(_os.path.join(gm.DATA_PATH, "{assets}"))
    rel = _os.path.relpath(_os.path.realpath(encrypted_filename), base)
    req = url + "/decrypt?rel=" + _up.quote(rel)
    t0 = _time.time()
    while True:
        try:
            with _ur.urlopen(req, timeout=300) as r:
                data = r.read()
            break
        except _ur.HTTPError as e:
            if e.code != 503:   # 503: the service is busy (its connections or decrypt slots are taken): retry
                raise RuntimeError(f"og_assets refused {{rel}}: {{e.code}} {{e.read().decode(errors='replace').strip()}}") from None
            if _time.time() - t0 > 900:
                raise RuntimeError(f"the task's og_assets service stays busy at {{url}} for 900 s") from None
            _time.sleep(1.0)
        except (OSError, _hc.HTTPException):   # not up yet, the connection lost, a short answer (IncompleteRead)
            if _time.time() - t0 > 900:
                raise RuntimeError(f"the task's og_assets service does not answer at {{url}} after 900 s") from None
            _time.sleep(2.0)
    with open(decrypted_filename, "wb") as decrypted_file:
        decrypted_file.write(data)


'''


def install(file: str | None = None) -> None:
    if file:
        path = Path(file)
    else:
        spec = importlib.util.find_spec("omnigibson")
        if spec is None or not spec.origin:
            raise SystemExit("og_assets install: omnigibson is not importable")
        path = Path(spec.origin).parent / "utils" / "asset_utils.py"
    src = path.read_text()
    if MARK in src:
        raise SystemExit(f"og_assets install: {path} is already patched")
    head = "def decrypt_file(encrypted_filename, decrypted_filename):\n"
    if src.count(head) != 1:
        raise SystemExit(f"og_assets install: {path}: decrypt_file() not found exactly once")
    start = src.index(head)
    m = re.compile(r"\n(?=\S)").search(src, start + len(head))     # the next top-level line ends the function
    end = m.start() if m else len(src)
    old = src[start:end + 1]
    if "get_key_path()" not in old or "Fernet" not in old:
        raise SystemExit(f"og_assets install: {path}: decrypt_file() is not the one this patch replaces")
    if not re.search(r"^from omnigibson\.macros import .*\bgm\b", src, re.M):
        raise SystemExit(f"og_assets install: {path}: no `gm` (macros) in the module")
    new = CLIENT.format(mark=MARK, assets=ASSETS)
    path.write_text(src[:start] + new + src[end + 1:].lstrip("\n"))
    out = path.read_text()
    if out.count(MARK) != 1 or out.count(head) != 1:
        raise SystemExit(f"og_assets install: {path}: the patch did not apply exactly once")
    compile(out, str(path), "exec")
    print(f"og_assets install: {path}: decrypt_file() asks the og_assets service")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--root", default="/data")
    s.add_argument("--port", type=int, default=PORT)
    r = sub.add_parser("ready")
    r.add_argument("--port", type=int, default=PORT)
    i = sub.add_parser("install")
    i.add_argument("--file", help="the asset_utils.py to patch (default: the installed OmniGibson's)")
    v = sub.add_parser("verdict")
    v.add_argument("--status", default=STATUS)
    v.add_argument("--logs", default=os.environ.get("RCB_VERIFIER_LOGS", "/logs/verifier"))
    a = ap.parse_args()
    if a.cmd == "serve":
        serve(a.root, a.port)
    elif a.cmd == "ready":
        sys.exit(ready(a.port))
    elif a.cmd == "install":
        install(a.file)
    else:
        sys.exit(verdict(a.status, a.logs))


if __name__ == "__main__":
    main()
