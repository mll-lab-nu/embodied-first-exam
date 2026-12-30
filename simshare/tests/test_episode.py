#!/usr/bin/env python3
"""One small task, three ways: its own container, a copy attached for Harbor, and a program with client.py, each with a new process and with one
that stays open. The same moves must give the same record. Needs podman or docker and the image of example.py; skipped without them."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest, uuid
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import example  # noqa: E402

RECORDS = "/data"
ENGINE = next((e for e in ("podman", "docker") if shutil.which(e)), "")
MOVES = "import json,sys,urllib.request as u\nfor d in (1, .5, 2):\n u.urlopen(u.Request('http://127.0.0.1:8000/move', data=json.dumps({'d': d}).encode()), timeout=60).read()\nprint(u.urlopen('http://127.0.0.1:8000/', timeout=60).read().decode())\n"


def sh(*a, **k):
    p = subprocess.run(a, capture_output=True, text=True, **k)
    if p.returncode:
        raise RuntimeError(f"{a[:4]}: {p.stderr[-400:]}")
    return p.stdout


def can() -> bool:
    return bool(ENGINE) and subprocess.run([ENGINE, "image", "inspect", example.IMAGE], capture_output=True).returncode == 0


@unittest.skipUnless(can(), f"needs podman or docker with {example.IMAGE}")
class Episode(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(d.cleanup); self.d = Path(d.name)
        self.at, self.client = example.module("attach"), example.module("client")
        self.t = {n: example.make(self.d / "tasks", n, x) for n, x in (("count-a", 0.0), ("count-b", 5.0))}

    def in_box(self, image: str, data: Path, volumes: list, env: dict, command: list, collect: str) -> tuple:
        """The moves and the collect hook in the network of one container, as Harbor would have them."""
        n = f"simshare-test-{uuid.uuid4().hex[:8]}"
        sh(ENGINE, "run", "-d", "--name", n, "--network", "none", *(x for v in volumes for x in ("-v", v)), *(x for k, v in env.items() for x in ("-e", f"{k}={v}")), image, *command)
        try:
            for _ in range(200):
                if subprocess.run([ENGINE, "exec", n, "python3", "-c", "import socket; socket.create_connection(('127.0.0.1', 8000), 1)"], capture_output=True).returncode == 0:
                    break
                time.sleep(.1)
            seen = json.loads(sh(ENGINE, "exec", n, "python3", "-c", MOVES)); sh(ENGINE, "exec", n, "sh", "-c", collect)
            said = subprocess.run([ENGINE, "exec", n, "cat", RECORDS + "/env_session.json"], capture_output=True, text=True).stdout
            self.process = json.loads(said)["process"] if said else None
            return seen, json.loads(sh(ENGINE, "exec", n, "cat", RECORDS + "/final.json"))
        finally:
            subprocess.run([ENGINE, "rm", "-f", "-t", "1", n], capture_output=True)

    def own(self, t: Path) -> tuple:
        data = self.d / f"own-{t.name}"; data.mkdir()
        return self.in_box(example.IMAGE, data, [f"{t}/environment/sim:/srv:ro", f"{data}:/data"], {"TASK": t.name}, ["python", "/srv/server.py"], "python3 /srv/end.py")

    def attached(self, state: Path, t: Path, reuse: str, runs: int = 2) -> list:
        """(a): what Harbor runs is the copy's `sim`; here twice, as two attempts of one copy."""
        c = Path(shutil.copytree(t, self.d / f"copy-{uuid.uuid4().hex[:6]}" / t.name))
        self.at.attach(c, state, f"{t.name}-{reuse or 'new'}", pool=True, reuse=reuse)
        sim = yaml.safe_load((c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
        return [self.in_box(sim["image"], self.d, sim["volumes"], sim.get("environment", {}), sim["command"], "sh /srv/finalize.sh") for _ in range(runs)]

    def program(self, state: Path, reuse: str) -> list:
        """(b): a program opens, resets and switches."""
        def play(s):
            seen = json.loads(sh(sys.executable, "-c", MOVES.replace("http://127.0.0.1:8000", s.serve_tcp()))); return seen, s.result()
        with self.client.Sims(state, reuse=reuse) as sims:
            s = sims.open(self.t["count-a"]); out = [play(s)]
            out.append(play(s.reset())); forked = s.forked; out.append(play(s.switch(self.t["count-b"])))
            return [*out, forked]

    def test_the_checkout_may_go_away(self):
        """Attached, one trial run, then the code is deleted: the open container serves the next trial in a new worker."""
        gone = self.d / "checkout" / "simshare"; shutil.copytree(example.HERE, gone, ignore=shutil.ignore_patterns("__pycache__"))
        c, state = Path(shutil.copytree(self.t["count-a"], self.d / "c" / "count-a")), self.d / "s2"
        cli = lambda *x: sh(sys.executable, str(gone), *x, "--state", str(state))  # noqa: E731
        pid = int(cli("up", "--engine", ENGINE, "--cpus", "2").split()[-1])
        try:
            cli("attach", str(c), "--trial-id", "t", "--pool")
            sim = yaml.safe_load((c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
            run = lambda: self.in_box(sim["image"], self.d, sim["volumes"], sim.get("environment", {}), sim["command"], "sh /srv/finalize.sh")  # noqa: E731
            a = run(); shutil.rmtree(gone.parent); self.assertEqual(run(), a)
        finally:
            os.kill(pid, 15)
            for _ in range(300):
                if not self.at.broker_up(state):
                    break
                time.sleep(.1)

    def test_the_same_record(self):
        a, b = self.own(self.t["count-a"]), self.own(self.t["count-b"])
        self.assertEqual((a[1]["steps"], a[0]["seen"], a[1]["x"] != b[1]["x"]), (3, False, True))
        state = self.d / "s"; pid = self.at.up(state, ENGINE, cpus="2")
        try:
            for reuse in ("", "imports", "start"):
                self.assertEqual(self.attached(state, self.t["count-a"], reuse), [a, a], reuse)
                self.assertEqual(self.process, reuse or "new")
                got = self.program(state, reuse)
                self.assertEqual(got[:3], [a, a, b], reuse)
                if reuse:
                    self.assertEqual(got[3]["from"], reuse, got[3])          # the reset; count-b sets another variable: another environment
        finally:
            os.kill(pid, 15)
            for _ in range(300):
                if not self.at.broker_up(state):
                    break
                time.sleep(.1)


if __name__ == "__main__":
    unittest.main()
