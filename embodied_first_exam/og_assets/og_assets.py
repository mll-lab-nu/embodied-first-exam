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

A dead or failing service must not be charged to the agent. The service keeps its own record, /var/og-assets/status.json
(how many times it started, how many requests it failed with a 5xx), in its own container: the agent cannot reach it.
The task collects it as an artifact (task.toml), and the verifier's test.sh runs `verdict` after the grader: a trial
whose service restarted or failed a request, or left no record, and whose episode did not end in a success, is not a
result (infra_error=1, as rcb_limits.py does for a benchmark service the kernel OOM-killed). A success stands.

    python og_assets.py serve [--root /data] [--port 8767]   the task's og_assets service (needs `cryptography`)
    python og_assets.py ready [--port 8767]                  its healthcheck: exit 0 when it answers /ready
    python og_assets.py install [--file F]                   patch the installed OmniGibson (run once in the image build)
    python og_assets.py verdict [--status F] [--logs D]      the verifier, after the grader (Python 3.8+, standard library)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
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
CONCURRENT = 4                          # decrypts at once: a 60 MB asset takes ~4x its size while it is decrypted
TIMEOUT_S = 120                         # a connection that sends or reads nothing for this long is dropped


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
    """The service's record, /var/og-assets/status.json: written whole (a temporary file, then a rename) on every
    change, so a reader never sees half of it. `starts` counts the service's starts in this container (Docker's
    `restart:` keeps the container, so the record survives a restart)."""

    def __init__(self, path: str | None):
        self.path, self.lock = path, threading.Lock()
        self.d = {"format": "og-assets-status/1", "starts": 0, "served": 0, "refused": 0, "errors": 0, "last_error": None}
        if path:
            try:
                with open(path) as f:
                    old = json.load(f)
                self.d.update({k: old[k] for k in ("starts", "served", "refused", "errors", "last_error") if k in old})
            except (OSError, ValueError):
                pass

    def bump(self, field: str, note: str | None = None) -> None:
        with self.lock:
            self.d[field] += 1
            if note:
                self.d["last_error"] = {"t": round(time.time(), 3), "what": note[:200]}
            self.d["updated"] = round(time.time(), 3)
            if self.path:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(self.d, f)
                os.replace(tmp, self.path)


def make_handler(base: str, key: bytes, decrypt=fernet_decrypt, status: Status | None = None, concurrent: int = CONCURRENT):
    status = status or Status(None)
    slots = threading.BoundedSemaphore(concurrent)

    class Handler(BaseHTTPRequestHandler):
        server_version = "og_assets"
        sys_version = ""
        timeout = TIMEOUT_S

        def _send(self, status_: int, body: bytes, ctype: str = "text/plain; charset=utf-8"):
            self.send_response(status_)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 (http.server's name)
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/ready":
                return self._send(200, b"ok\n")
            if u.path != "/decrypt":
                status.bump("refused")
                return self._send(404, b"unknown endpoint\n")
            q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
            rel = q.get("rel", [""])
            try:
                if len(rel) != 1:
                    raise Refused(400, "one rel")
                path = resolve(base, rel[0])
                with slots:   # at most `concurrent` assets in memory at once (the service's 2 GiB cap)
                    with open(path, "rb") as f:
                        token = f.read()
                    try:
                        plain = decrypt(token, key)
                    except Exception:  # noqa: BLE001 - never say more than that it failed
                        raise Refused(500, "decryption failed") from None
            except Refused as e:
                code, reason = e.args
                status.bump("errors" if code >= 500 else "refused", f"{code} {reason}: {rel[0][:120]}" if code >= 500 else None)
                return self._send(code, f"refused: {reason}\n".encode())
            except Exception as e:  # noqa: BLE001 - the service's own failure (an unreadable file, memory): a 500
                status.bump("errors", f"500 {type(e).__name__}: {rel[0][:120]}")
                return self._send(500, b"refused: the service failed\n")
            status.bump("served")
            return self._send(200, plain, "application/octet-stream")

        def log_message(self, fmt, *args):  # the path and status only, to stderr (the service's log)
            sys.stderr.write("og_assets: %s\n" % (fmt % args))

    return Handler


def serve(root: str, port: int, host: str = "127.0.0.1", status_path: str = STATUS) -> None:
    try:
        import cryptography.fernet  # noqa: F401
    except ImportError:
        raise SystemExit("og_assets: the `cryptography` package is missing: the service does not start without it") from None
    base = os.path.join(root, ASSETS)
    if not os.path.isdir(base):
        raise SystemExit(f"og_assets: {base} is not a directory (the data directory mounted at {root})")
    with open(os.path.join(root, "omnigibson.key"), "rb") as f:
        key = f.read().strip()
    status = Status(status_path)
    status.bump("starts")
    httpd = ThreadingHTTPServer((host, port), make_handler(base, key, status=status))
    httpd.daemon_threads = True
    print(f"og_assets: serving {base} on {host}:{port} (start {status.d['starts']})", file=sys.stderr, flush=True)
    httpd.serve_forever()


def ready(port: int) -> int:
    """The compose healthcheck: 0 when the service answers /ready on 127.0.0.1:<port>."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ready", timeout=5) as r:
            return 0 if r.status == 200 else 1
    except OSError:
        return 1


def verdict(status_path: str = STATUS, logs: str = "/logs/verifier") -> int:
    """The verifier's step after the grader (tests/test.sh): the og_assets service's record decides whether the grade
    is a result. Adds og_assets_starts / og_assets_errors / og_assets_record_missing to reward.json and, when the service
    restarted, failed a request (5xx) or left no record and the episode did not end in a success, infra_error=1 and
    og_assets_unhealthy=1 (not the agent's 0: the simulator in its container could not load its assets). A success
    stands. Never raises: a failure of this step is itself reported (og_assets_step_error=1, infra_error=1 unless a
    success)."""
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
            add.update({"og_assets_starts": starts, "og_assets_errors": errors, "og_assets_served": int(rec.get("served", 0))})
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
            raise RuntimeError(f"og_assets refused {{rel}}: {{e.code}} {{e.read().decode(errors='replace').strip()}}") from None
        except OSError:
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
