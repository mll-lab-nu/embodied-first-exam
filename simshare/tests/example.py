"""A small Harbor task, made for the tests: a `sim` service on port 8000 that counts, a collect hook, records in /data."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE / "inside"))
sys.dont_write_bytecode = True


def module(name: str):
    """simshare.<name>, whatever the folder is called where it was copied to."""
    return importlib.import_module(f"{HERE.name}.{name}")


IMAGE = "docker.io/library/python:3.12-slim"
SERVER = '''
import json, os, random, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
OUT = "/data"
os.makedirs(OUT, exist_ok=True)
if os.environ.get("ONLY_OWN") and not os.path.exists("/simshare/own"):
    sys.exit(int(os.environ["ONLY_OWN"]))                 # a simulator that does not come up in the shared container
START = json.load(open("/srv/start.json"))["x"]
rng = random.Random(START)
S = {"x": START, "steps": 0, "loaded": os.getpid(), "task": os.environ["TASK"]}
seen = os.path.exists(OUT + "/mine") or os.path.exists("/tmp/mine")
open("/tmp/mine", "w").close()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self): self.out({"x": S["x"], "steps": S["steps"], "task": S["task"], "seen": seen, "cache": os.path.exists("/root/link/f"), "entry": os.environ.get("ENTRY"), "shared": os.environ.get("SIMSHARE_POOL")})
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/move":
            S["x"] = round(S["x"] + b["d"] + rng.random(), 6); S["steps"] += 1
            open(OUT + "/mine", "w").close()
        if self.path == "/end":
            json.dump({"success": S["x"] > 3, "x": S["x"], "steps": S["steps"], "finalized": True}, open(OUT + "/final.json", "w"))
        self.out({"x": S["x"]})
    def out(self, o):
        d = json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)


HTTPServer(("0.0.0.0", 8000), H).serve_forever()
'''
END = 'import urllib.request as u\nu.urlopen(u.Request("http://127.0.0.1:8000/end", data=b"{}"), timeout=20).read()\n'
TOML = '''artifacts = [{ source = "/data/", service = "sim" }]

[metadata]
instance_seed = 0

[verifier]
timeout_sec = 60.0

[[verifier.collect]]
service = "sim"
command = "python3 /srv/end.py"
timeout_sec = 120
'''
COMPOSE = '''services:
  main:
    depends_on: [sim]
  sim:
    build: {context: sim}
    command: python /srv/server.py
    restart: "%(restart)s"
    cpus: 1
    mem_limit: 256m
    pids_limit: 64
    environment: {TASK: "%(name)s"%(env)s}
    volumes:
      - ./sim/start.json:/srv/start.json:ro
%(volumes)s'''


def make(root: Path, name: str = "count-a", x: float = 0.0, dockerfile: str = f"FROM {IMAGE}\nCOPY . /srv/\nWORKDIR /tmp\n", restart: str = "on-failure:3",
         env: str = "", volumes: str = "", top: str = "") -> Path:
    d = root / name
    sim = d / "environment" / "sim"
    sim.mkdir(parents=True)
    (sim / "Dockerfile").write_text(dockerfile)
    (sim / "server.py").write_text(SERVER)
    (sim / "end.py").write_text(END)
    (sim / "start.json").write_text(f'{{"x": {x}}}')
    (d / "environment" / "docker-compose.yaml").write_text(COMPOSE % {"name": name, "restart": restart, "env": env, "volumes": volumes} + top)
    (d / "task.toml").write_text(TOML)
    return d
