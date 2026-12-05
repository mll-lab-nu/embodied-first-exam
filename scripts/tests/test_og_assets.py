#!/usr/bin/env python3
"""embodied_first_exam/og_assets/og_assets.py: the `og_assets` service answers only the plaintext of a
`*.encrypted.usd` under behavior-1k-assets/ and never the key, whatever path the agent sends (`..`, absolute paths,
symlinks out of the directory or onto the key); the patched decrypt_file() writes what OmniGibson's own would; at most
CONCURRENT decrypts run at once and a silent connection is dropped; the service refuses to start without `cryptography`;
its record (starts, 5xx) reaches the verifier's `verdict`, which makes a failed episode of an unhealthy service
infra_error=1 and lets a success stand. Standard library + the openssl binary for this test's own Fernet (a throwaway
key made here; the service itself takes `cryptography` only; no BEHAVIOR data)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import socket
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


def fernet_decrypt(token: bytes, key: bytes) -> bytes:
    """This test's stand-in for cryptography's Fernet (CI has no `cryptography`): HMAC-SHA256 + openssl AES-128-CBC."""
    k = base64.urlsafe_b64decode(key.strip())
    data = base64.urlsafe_b64decode(token.strip())
    body, mac = data[:-32], data[-32:]
    if data[:1] != b"\x80" or not hmac.compare_digest(hmac.new(k[:16], body, hashlib.sha256).digest(), mac):
        raise ValueError("wrong key or a corrupted file")
    return subprocess.run(["openssl", "enc", "-d", "-aes-128-cbc", "-K", k[16:].hex(), "-iv", body[9:25].hex()],
                          input=body[25:], capture_output=True, check=True).stdout


def server(assets, key, **kw):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), og_assets.make_handler(str(assets), key, decrypt=kw.pop("decrypt", fernet_decrypt), **kw))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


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
        status = og_assets.Status(str(Path(td) / "rec/status.json"))
        srv, url = server(assets, key, status=status)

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
        rec = json.loads((Path(td) / "rec/status.json").read_text())
        check(rec["served"] == 1 and rec["errors"] == 0 and rec["refused"] >= len(bad) - 1, f"the record counts requests ({rec})")
        check(og_assets.ready(srv.server_address[1]) == 0, "ready() answers 0 when the service is up")
        srv.shutdown()
        srv.server_close()
        check(og_assets.ready(srv.server_address[1]) == 1, "ready() answers 1 when nothing listens")

        # a decryption that fails is a 5xx, recorded as the service's error (not a refusal)
        status = og_assets.Status(str(Path(td) / "rec5/status.json"))
        srv, url = server(assets, key, status=status, decrypt=lambda t, k: (_ for _ in ()).throw(ValueError("x")))
        st, body = get("/decrypt?rel=" + urllib.parse.quote("objects/apple/abc/usd/abc.encrypted.usd"))
        rec = json.loads((Path(td) / "rec5/status.json").read_text())
        check(st == 500 and rec["errors"] == 1 and key not in body, f"a failed decryption is a 500 in the record ({st}, {rec})")
        srv.shutdown()

        # at most CONCURRENT decrypts at once (the 2 GiB cap and 60 MB assets)
        live, peak, lock = [0], [0], threading.Lock()

        def slow(t, k):
            with lock:
                live[0] += 1; peak[0] = max(peak[0], live[0])
            time.sleep(0.3)
            with lock:
                live[0] -= 1
            return fernet_decrypt(t, k)
        srv, url = server(assets, key, decrypt=slow, concurrent=og_assets.CONCURRENT)
        ts = [threading.Thread(target=get, args=("/decrypt?rel=" + urllib.parse.quote("objects/apple/abc/usd/abc.encrypted.usd"),))
              for _ in range(3 * og_assets.CONCURRENT)]
        [t.start() for t in ts]; [t.join() for t in ts]
        check(1 < peak[0] <= og_assets.CONCURRENT, f"at most {og_assets.CONCURRENT} decrypts at once (saw {peak[0]})")
        srv.shutdown()

        # a connection that sends nothing is dropped after the handler's timeout
        old_t, og_assets.TIMEOUT_S = og_assets.TIMEOUT_S, 1
        srv, url = server(assets, key)
        og_assets.TIMEOUT_S = old_t
        c = socket.create_connection(srv.server_address, timeout=10)
        t0 = time.time()
        try:
            closed = c.recv(1) == b""
        except OSError:
            closed = True
        check(closed and time.time() - t0 < 8, "a silent connection is dropped (handler timeout)")
        c.close()
        srv.shutdown()

        # the service does not start without `cryptography` (no fallback that puts the key on a command line)
        saved = {m: sys.modules.pop(m) for m in list(sys.modules) if m == "cryptography" or m.startswith("cryptography.")}
        sys.modules["cryptography"] = None
        try:
            og_assets.serve(str(root), 0, status_path=str(Path(td) / "never.json"))
            check(False, "serve() without cryptography is refused")
        except SystemExit as e:
            check("cryptography" in str(e), f"serve() without cryptography says why ({e})")
        finally:
            del sys.modules["cryptography"]
            sys.modules.update(saved)
        check(not (Path(td) / "never.json").exists(), "a refused start leaves no record")

        # the verifier's step: an unhealthy service makes a failed episode not a result; a success stands
        def verdict(rec, reward):
            d = Path(tempfile.mkdtemp(dir=td))
            st_p = d / "status.json"
            if rec is not None:
                st_p.write_text(json.dumps(rec))
            if reward is not None:
                (d / "reward.json").write_text(json.dumps(reward))
                (d / "reward.txt").write_text(f"{reward.get('success', 0)}\n")
            og_assets.verdict(str(st_p), str(d))
            out = json.loads((d / "reward.json").read_text()) if (d / "reward.json").exists() else None
            return out, ((d / "reward.txt").read_text().strip() if (d / "reward.txt").exists() else None)
        healthy = {"starts": 1, "served": 9, "errors": 0}
        out, txt = verdict(healthy, {"success": 0})
        check(not out.get("infra_error") and out["og_assets_starts"] == 1, f"a healthy service leaves a 0 alone ({out})")
        for rec, what in [({"starts": 2, "served": 9, "errors": 0}, "a restart"), ({"starts": 1, "served": 9, "errors": 1}, "a 5xx"),
                          (None, "no record")]:
            out, txt = verdict(rec, {"success": 0, "reward": 0})
            check(out.get("infra_error") == 1 and out.get("og_assets_unhealthy") == 1 and txt == "0", f"{what} + a 0: infra_error ({out})")
            out, txt = verdict(rec, {"success": 1, "reward": 1})
            check(not out.get("infra_error") and out["success"] == 1 and txt == "1", f"{what} + a success: the success stands ({out})")
        out, txt = verdict({"starts": 2}, None)
        check(out == {**out, "success": 0, "infra_error": 1} and txt == "0", f"a restart and no grade at all: infra_error ({out})")
        out, txt = verdict(healthy, None)
        check(out is None, "a healthy service and no grade: nothing written (the grader's own failure stands)")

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
        srv, url = server(assets, key)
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
    print("test_og_assets.py: the service answers *.encrypted.usd under behavior-1k-assets/ only; traversal, symlinks and the key are "
          "refused; decrypts capped, silent connections dropped, no start without cryptography; restarts and 5xx make a 0 infra_error")
    return 0


if __name__ == "__main__":
    sys.exit(main())
