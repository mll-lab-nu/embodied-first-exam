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

    python og_assets.py serve [--root /data] [--port 8767]
    python og_assets.py install [--file F]           patch the installed OmniGibson (run once in the image build)
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import importlib.util
import os
import re
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8767
ASSETS = "behavior-1k-assets"
SUFFIX = ".encrypted.usd"
MARK = "# efe og_assets: the key is not in this container"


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
    """A Fernet token (github.com/fernet/spec): `cryptography` when installed (the simulator images), else the standard
    library's HMAC-SHA256 and openssl's AES-128-CBC."""
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        Fernet = None
    if Fernet is not None:
        return Fernet(key).decrypt(token)
    k = base64.urlsafe_b64decode(key.strip())
    data = base64.urlsafe_b64decode(token.strip())
    body, mac = data[:-32], data[-32:]
    if data[:1] != b"\x80" or not hmac.compare_digest(hmac.new(k[:16], body, hashlib.sha256).digest(), mac):
        raise ValueError("wrong key or a corrupted file")
    return subprocess.run(["openssl", "enc", "-d", "-aes-128-cbc", "-K", k[16:].hex(), "-iv", body[9:25].hex()],
                          input=body[25:], capture_output=True, check=True).stdout


def make_handler(base: str, key: bytes):
    class Handler(BaseHTTPRequestHandler):
        server_version = "og_assets"
        sys_version = ""

        def _send(self, status: int, body: bytes, ctype: str = "text/plain; charset=utf-8"):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 (http.server's name)
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/ready":
                return self._send(200, b"ok\n")
            if u.path != "/decrypt":
                return self._send(404, b"unknown endpoint\n")
            q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
            rel = q.get("rel", [""])
            try:
                if len(rel) != 1:
                    raise Refused(400, "one rel")
                path = resolve(base, rel[0])
                with open(path, "rb") as f:
                    token = f.read()
                try:
                    plain = fernet_decrypt(token, key)
                except Exception:  # noqa: BLE001 - never say more than that it failed
                    raise Refused(500, "decryption failed") from None
            except Refused as e:
                status, reason = e.args
                return self._send(status, f"refused: {reason}\n".encode())
            return self._send(200, plain, "application/octet-stream")

        def log_message(self, fmt, *args):  # the path and status only, to stderr (the service's log)
            sys.stderr.write("og_assets: %s\n" % (fmt % args))

    return Handler


def serve(root: str, port: int, host: str = "127.0.0.1") -> None:
    base = os.path.join(root, ASSETS)
    if not os.path.isdir(base):
        raise SystemExit(f"og_assets: {base} is not a directory (the data directory mounted at {root})")
    with open(os.path.join(root, "omnigibson.key"), "rb") as f:
        key = f.read().strip()
    httpd = ThreadingHTTPServer((host, port), make_handler(base, key))
    httpd.daemon_threads = True
    print(f"og_assets: serving {base} on {host}:{port}", file=sys.stderr, flush=True)
    httpd.serve_forever()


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
    i = sub.add_parser("install")
    i.add_argument("--file", help="the asset_utils.py to patch (default: the installed OmniGibson's)")
    a = ap.parse_args()
    if a.cmd == "serve":
        serve(a.root, a.port)
    else:
        install(a.file)


if __name__ == "__main__":
    main()
