#!/usr/bin/env python3
"""embodied_first_exam/og_assets/og_assets.py: the `og_assets` service answers only the plaintext of a
`*.encrypted.usd` under behavior-1k-assets/ and never the key, whatever path the agent sends (`..`, absolute paths,
symlinks out of the directory or onto the key); the patched decrypt_file() writes what OmniGibson's own would.
Standard library + the openssl binary (a throwaway key made here; no BEHAVIOR data)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "embodied_first_exam/og_assets"))
import og_assets  # noqa: E402


def fernet_encrypt(plain: bytes, key: bytes) -> bytes:
    k = base64.urlsafe_b64decode(key)
    iv = os.urandom(16)
    ct = subprocess.run(["openssl", "enc", "-aes-128-cbc", "-K", k[16:].hex(), "-iv", iv.hex()],
                        input=plain, capture_output=True, check=True).stdout
    body = b"\x80" + int(time.time()).to_bytes(8, "big") + iv + ct
    return base64.urlsafe_b64encode(body + hmac.new(k[:16], body, hashlib.sha256).digest())


def main() -> int:
    fails = []

    def check(cond: bool, what: str):
        if not cond:
            fails.append(what)

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "data"
        assets = root / "behavior-1k-assets"
        (assets / "objects/apple/abc/usd").mkdir(parents=True)
        key = base64.urlsafe_b64encode(os.urandom(32))
        (root / "omnigibson.key").write_bytes(key)
        plain = b"#usda 1.0\n" + os.urandom(5000)
        good = assets / "objects/apple/abc/usd/abc.encrypted.usd"
        good.write_bytes(fernet_encrypt(plain, key))
        outside = root / "secret.encrypted.usd"                       # a valid token, but outside behavior-1k-assets
        outside.write_bytes(fernet_encrypt(b"outside", key))
        (assets / "key.encrypted.usd").symlink_to(root / "omnigibson.key")            # a symlink onto the key
        (assets / "out.encrypted.usd").symlink_to(outside)                             # a symlink out of the directory
        (assets / "objects/up").symlink_to(root)                                       # a directory symlink out of it
        (assets / "dir.encrypted.usd").mkdir()
        (assets / "plain.usd").write_bytes(b"x")

        # the request filter alone
        check(og_assets.resolve(str(assets), "objects/apple/abc/usd/abc.encrypted.usd") == str(good.resolve()), "a good path resolves")
        for rel, why in [("../omnigibson.key", "`..` onto the key"), ("../secret.encrypted.usd", "`..` out of the directory"),
                         ("objects/../../secret.encrypted.usd", "`..` in the middle"), (str(good), "an absolute path"),
                         ("/etc/passwd", "an absolute path out"), ("key.encrypted.usd", "a symlink onto the key"),
                         ("out.encrypted.usd", "a symlink out of the directory"),
                         ("objects/up/secret.encrypted.usd", "a directory symlink out of the directory"),
                         ("objects/up/omnigibson.key", "a directory symlink onto the key"),
                         ("dir.encrypted.usd", "a directory"), ("plain.usd", "another file type"), ("", "an empty path"),
                         ("objects/./apple/abc/usd/abc.encrypted.usd", "a `.` component"),
                         ("objects//apple/abc/usd/abc.encrypted.usd", "an empty component"),
                         ("objects/apple/abc/usd/abc.encrypted.usd\x00", "a NUL"),
                         ("objects\\..\\..\\omnigibson.key", "backslashes"), ("missing.encrypted.usd", "a missing file")]:
            try:
                og_assets.resolve(str(assets), rel)
                check(False, f"resolve accepted {why}: {rel!r}")
            except og_assets.Refused:
                pass

        # the service over HTTP
        srv = ThreadingHTTPServer(("127.0.0.1", 0), og_assets.make_handler(str(assets), key))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}"

        def get(path: str) -> tuple[int, bytes]:
            try:
                with urllib.request.urlopen(url + path, timeout=30) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()

        check(get("/ready")[0] == 200, "/ready answers 200")
        st, body = get("/decrypt?rel=" + urllib.parse.quote("objects/apple/abc/usd/abc.encrypted.usd"))
        check(st == 200 and body == plain, "a good request returns the plaintext")
        bad = ["/decrypt?rel=" + urllib.parse.quote(r) for r in
               ("../omnigibson.key", "key.encrypted.usd", "out.encrypted.usd", "objects/up/omnigibson.key", "/data/omnigibson.key",
                "%2e%2e/omnigibson.key", "dir.encrypted.usd")]
        bad += ["/decrypt?rel=../omnigibson.key", "/decrypt", "/omnigibson.key", "/../omnigibson.key", "/decrypt/../../omnigibson.key",
                "/decrypt?rel=a.encrypted.usd&rel=../omnigibson.key", "/key", "/"]
        for p in bad:
            st, body = get(p)
            check(st != 200, f"{p} is refused (got {st})")
            check(key not in body and key.decode() not in body.decode(errors="replace"), f"{p}: the answer holds the key")
        srv.shutdown()

        # the patched decrypt_file(), on a stand-in for OmniGibson's asset_utils.py, against the service
        stub = Path(td) / "asset_utils.py"
        stub.write_text("import os\nfrom cryptography.fernet import Fernet\nfrom omnigibson.macros import gm\n\n\n"
                        "def get_key_path():\n    return os.path.join(gm.DATA_PATH, 'omnigibson.key')\n\n\n"
                        "def decrypt_file(encrypted_filename, decrypted_filename):\n"
                        "    with open(get_key_path(), 'rb') as filekey:\n        key = filekey.read()\n"
                        "    fernet = Fernet(key)\n\n    with open(encrypted_filename, 'rb') as enc_f:\n"
                        "        encrypted = enc_f.read()\n\n    decrypted = fernet.decrypt(encrypted)\n\n"
                        "    with open(decrypted_filename, 'wb') as decrypted_file:\n        decrypted_file.write(decrypted)\n\n\n"
                        "def encrypt_file(original_filename, encrypted_filename=None, encrypted_file=None):\n    pass\n")
        og_assets.install(str(stub))
        src = stub.read_text()
        check(src.count(og_assets.MARK) == 1 and "def encrypt_file" in src and "fernet.decrypt" not in src, "install replaces decrypt_file() only")
        try:
            og_assets.install(str(stub))
            check(False, "install twice is refused")
        except SystemExit:
            pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), og_assets.make_handler(str(assets), key))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        # the agent's view: a data directory without the key, the assets reached through a symlink (iSpatialGym's /data)
        agent = Path(td) / "agent_data"
        agent.mkdir()
        (agent / "behavior-1k-assets").symlink_to(assets)

        class GM:
            DATA_PATH = str(agent)

        ns = {"__name__": "asset_utils_patched", "gm": GM}
        code = "\n".join(l for l in src.splitlines() if not l.startswith(("from cryptography", "from omnigibson")))
        exec(compile(code, str(stub), "exec"), ns)
        os.environ["RCB_OG_ASSETS_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"
        out = Path(td) / "out.usd"
        ns["decrypt_file"](str(agent / "behavior-1k-assets/objects/apple/abc/usd/abc.encrypted.usd"), str(out))
        check(out.read_bytes() == plain, "the patched decrypt_file() writes the plaintext")
        try:
            ns["decrypt_file"](str(agent / "behavior-1k-assets/key.encrypted.usd"), str(out))
            check(False, "the patched decrypt_file() of a symlink onto the key is refused")
        except RuntimeError as e:
            check("403" in str(e), f"refusal is a 403 ({e})")
        srv.shutdown()
    if fails:
        print("FAIL test_og_assets.py:\n  " + "\n  ".join(fails))
        return 1
    print("test_og_assets.py: the service answers *.encrypted.usd under behavior-1k-assets/ only; traversal, symlinks and the key are refused")
    return 0


if __name__ == "__main__":
    sys.exit(main())
