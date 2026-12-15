#!/usr/bin/env python3
"""scripts/files_image.py: concurrent HF fetch across processes/threads never races on temp files or redownloads."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import files_image  # noqa: E402


WORKER = """
import pathlib, sys, urllib.request
sys.path.insert(0, sys.argv[1])
import files_image
files_image.ROOT = pathlib.Path(sys.argv[2])
base_url = sys.argv[3]
orig_urlopen = urllib.request.urlopen
def fake_urlopen(req, timeout=300):
    url = req.full_url if hasattr(req, "full_url") else req
    path = url.split("/resolve/rev123/", 1)[1]
    return orig_urlopen(base_url + "/" + path, timeout=timeout)
urllib.request.urlopen = fake_urlopen
n = files_image.fetch("test-files")
print("fetched", n)
"""


def main() -> int:
    files = {
        "a/target.png": b"PNG-A-" + os.urandom(256),
        "b/target.png": b"PNG-B-" + os.urandom(256),
    }
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    requests_seen: list[str] = []
    req_lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            rel = self.path.lstrip("/")
            if rel.startswith("pics/"):
                rel = rel[len("pics/") :]
            with req_lock:
                requests_seen.append(rel)
            time.sleep(0.05)
            data = files.get(rel)
            if data is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{srv.server_address[1]}"

    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            img_dir = root / "images" / "test-files"
            img_dir.mkdir(parents=True)
            spec = {
                "image": "ghcr.io/mll-lab-nu/efe:test-files-0.1.0@sha256:" + "0" * 64,
                "source": "images/test-files/context",
                "hf": {"repo": "MLL-Lab/test", "revision": "rev123", "path": "pics"},
                "files": hashes,
            }
            (img_dir / "FILES.json").write_text(json.dumps(spec))

            # 1. Six concurrent processes calling fetch() must all succeed and only download once per file.
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", WORKER, str(ROOT / "scripts"), str(root), base_url],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for _ in range(6)
            ]
            results = [(p.wait(), p.stdout.read(), p.stderr.read()) for p in procs]
            bad = [(rc, out, err) for rc, out, err in results if rc != 0]
            assert not bad, f"concurrent fetch failed: {bad}"
            for rel, raw in files.items():
                out = root / "images/test-files/context" / rel
                assert out.is_file() and out.read_bytes() == raw, f"mismatch for {rel}"
                assert (out.stat().st_mode & 0o777) == 0o644, f"mode {(out.stat().st_mode & 0o777):#o} != 0o644"
            assert len(requests_seen) == len(files), f"expected {len(files)} HTTP requests, got {requests_seen}"

            # 2. Fast-path when files are already present writes no lockfile and hits no network.
            root2 = Path(td) / "repo2"
            shutil.copytree(root, root2)
            lock2 = root2 / "images/test-files/context/.fetch.lock"
            lock2.unlink(missing_ok=True)
            old_root = files_image.ROOT
            try:
                files_image.ROOT = root2
                assert files_image.fetch("test-files") == 0
                assert not lock2.exists(), "fast-path should not create .fetch.lock"
                assert len(requests_seen) == len(files), f"unexpected HTTP request on cached fetch: {requests_seen}"
            finally:
                files_image.ROOT = old_root

        print("ok test_files_image: concurrent fetch serialized without race")
        return 0
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
