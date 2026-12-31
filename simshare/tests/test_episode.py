#!/usr/bin/env python3
"""One small task, three ways: its own container, a copy attached for Harbor, and a program with client.py, each with a new process and with one
that stays open. The same moves must give the same record. Needs podman or docker and the image of example.py; skipped without them."""
import hashlib, json, os, shutil, subprocess, sys, tempfile, threading, time, tomllib, unittest, uuid
from pathlib import Path
from unittest import mock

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
        d = tempfile.TemporaryDirectory()
        self.addCleanup(self.cleanup, d)
        self.d = Path(d.name)
        self.at, self.client = example.module("attach"), example.module("client")
        self.security = ["--security-opt", "label=disable"] if self.at.broker.selinux_enforcing() else []
        self.t = {n: example.make(self.d / "tasks", n, x) for n, x in (("count-a", 0.0), ("count-b", 5.0))}

    def cleanup(self, tmp):
        try:
            tmp.cleanup()
        except PermissionError:
            # A failed run may not have reached session close. Mount only this disposable tree.
            sh(ENGINE, "run", "--rm", "--network", "none", *self.security, "-v", f"{self.d}:/cleanup", example.IMAGE,
               "python3", "-c", "import os, shutil; os.chdir('/cleanup')\n"
               "for n in os.listdir():\n"
               "    if os.path.isdir(n) and not os.path.islink(n): shutil.rmtree(n)\n"
               "    else: os.unlink(n)")
            tmp.cleanup()

    def in_box(self, image: str, data: Path, volumes: list, env: dict, command: list, collect: str, look=None) -> tuple:
        """The moves and the collect hook in the network of one container, as Harbor would have them."""
        n = f"simshare-test-{uuid.uuid4().hex[:8]}"
        sh(ENGINE, "run", "-d", "--name", n, "--network", "none", *self.security, *(x for v in volumes for x in ("-v", v)), *(x for k, v in env.items() for x in ("-e", f"{k}={v}")), image, *command)
        try:
            for _ in range(200):
                if subprocess.run([ENGINE, "exec", n, "python3", "-c", "import socket; socket.create_connection(('127.0.0.1', 8000), 1)"], capture_output=True).returncode == 0:
                    break
                time.sleep(.1)
            seen = look(n) if look else json.loads(sh(ENGINE, "exec", n, "python3", "-c", MOVES)); sh(ENGINE, "exec", n, "sh", "-c", collect)
            said = subprocess.run([ENGINE, "exec", n, "cat", RECORDS + "/env_session.json"], capture_output=True, text=True).stdout
            self.said = json.loads(said) if said else {}; self.process = self.said.get("process")
            return seen, json.loads(sh(ENGINE, "exec", n, "cat", RECORDS + "/final.json"))
        finally:
            sh(ENGINE, "rm", "-f", "-v", n)

    def harbor(self, t: Path, image: str = example.IMAGE, look=None) -> tuple:
        """A task's `sim` as Harbor starts it from the compose file: a task as it is, or an attached copy."""
        sim = yaml.safe_load((t / "environment/docker-compose.yaml").read_text())["services"]["sim"]
        hook = tomllib.loads((t / "task.toml").read_text())["verifier"]["collect"][0]["command"]
        volumes = [v.split(":", 1)[1] if v.startswith("cache:") else v for v in sim["volumes"] if not v.startswith("./")]       # a named volume of this trial alone
        return self.in_box(image, self.d, [f"{t}/environment/sim:/srv:ro", *volumes], sim["environment"], sim["command"] if isinstance(sim["command"], list) else sim["command"].split(), hook, look)

    def attached(self, state: Path, t: Path, reuse: str, runs: int = 2, image: str = example.IMAGE) -> list:
        """(a): what Harbor runs is the copy's `sim`; here twice, as two attempts of one copy."""
        c = Path(shutil.copytree(t, self.d / f"copy-{uuid.uuid4().hex[:6]}" / t.name))
        self.at.attach(c, state, f"{t.name}-{reuse or 'new'}", pool=True, reuse=reuse)
        return [self.harbor(c, image) for _ in range(runs)]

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
            a = self.harbor(c); self.assertEqual(self.process, "new"); shutil.rmtree(gone.parent); self.assertEqual((self.harbor(c), self.process), (a, "new"))
        finally:
            self.stop(pid, state)

    def stop(self, pid: int, state: Path, sig: int = 15) -> None:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass
        for _ in range(300):
            if not self.at.broker_up(state):
                break
            time.sleep(.1)

    def test_no_session_no_harm(self):
        """The simulator does not come up in the shared container, no broker answers, a server that crashes: the task's own server runs, in its own container."""
        t2 = example.make(self.d / "plain", "count-c", 1.0)
        want = self.harbor(t2); state = self.d / "s"; pid = self.at.up(state, ENGINE, cpus="2")
        try:
            for code in "10":                             # one that says at once that it can't, with success as its exit code, is as good as gone too
                t = example.make(self.d / f"tasks{code}", "count-c", 1.0, env=f", ONLY_OWN: '{code}'")
                c = Path(shutil.copytree(t, self.d / f"c{code}" / t.name)); self.at.attach(c, state, "t" + code, pool=True)
                for n in (1, 2):
                    self.assertEqual((self.harbor(c), self.process, self.said["task"]), (want, "own container", "count-c"))
                    self.assertIn(f"the server ended before it served ({code})", self.said["why_own"])          # said only without a second try
                    self.assertEqual(self.at.fell_back(state, "t" + code), [self.said["why_own"]] * n)
            self.assertIn("t1~a1: no session: open_failed", (state / "broker.log").read_text())
        finally:
            self.stop(pid, state)
        c = Path(shutil.copytree(self.t["count-a"], self.d / "c" / "count-a")); own = self.harbor(self.t["count-a"]); self.at.attach(c, state, "u", pool=True, lease=False)
        self.assertEqual((self.harbor(c), self.process), (own, "own container")); self.assertIn("broker_unreachable", self.said["why_own"])

    def test_the_shared_container_is_killed(self):
        """The running trial hears it within a minute and is ours to run again; the next one gets a new shared container. With the broker: the same."""
        self.heard = []; t = self.t["count-a"]; own = self.harbor(t); state = self.d / "s"; pid = self.at.up(state, ENGINE, cpus="2")
        c = Path(shutil.copytree(t, self.d / "c" / t.name)); self.at.attach(c, state, "t", pool=True)
        kill = lambda *how: sh(ENGINE, *(how or ["kill"]), *sh(ENGINE, "ps", "-q", "--filter", "name=-" + hashlib.sha256(str(state).encode()).hexdigest()[:6] + "$").split())  # noqa: E731
        play = "for _ in range(400):\n try: urllib.request.urlopen('http://127.0.0.1:8000/spec', timeout=5).read(); time.sleep(.2)\n except urllib.error.HTTPError as e: print(e.code, e.read().decode()); break\n except OSError: time.sleep(.2)"

        def broken(what):
            timer = threading.Timer(1, what)

            def look(n):
                timer.start(); t0 = time.time(); said = sh(ENGINE, "exec", n, "python3", "-c", "import time, urllib.error, urllib.request\n" + play)
                self.assertTrue(said.startswith("409") and "ended during this episode" in said, said); self.heard.append(round(time.time() - t0, 1)); self.assertLess(self.heard[-1], 60); return {}
            seen, final = self.harbor(c, look=look); timer.join()
            self.assertEqual((final["success"], final["infra_error"], final["finalized"]), (False, 1, True), final)
        try:
            broken(kill)
            self.assertEqual((self.harbor(c), self.process), (own, "new"))
            broken(lambda: self.stop(pid, state, 9) or kill("rm", "-f", "-v"))          # nobody else would remove it
        finally:
            self.stop(pid, state)

    def test_a_volume_and_an_entrypoint_as_isaacs_images_have_them(self):
        """Links into a volume that the image fills, and an entrypoint that sets the environment: the same in a shared container."""
        recipe = f"FROM {example.IMAGE}\nRUN mkdir -p /cache/a && echo 1 > /cache/a/f && ln -s /cache/a /root/link && printf '#!/bin/sh\\nexport ENTRY=1\\nexec \"$@\"\\n' > /entry.sh && chmod +x /entry.sh\n"
        base = f"localhost/simshare-test:{uuid.uuid4().hex[:8]}"
        sh(ENGINE, "build", "-q", "-t", base, "-", input=recipe + 'ENTRYPOINT ["/entry.sh"]\n')
        t = example.make(self.d / "tasks", "count-c", 1.0, f"FROM {base}\nCOPY . /srv/\n", volumes="      - cache:/cache\n", top="volumes: {cache: }\n")
        state = self.d / "s"; pid = self.at.up(state, ENGINE, cpus="2")
        try:
            own = self.harbor(t, base); self.assertEqual((own[0]["cache"], own[0]["entry"]), (True, "1"))
            for reuse in ("", "start"):
                self.assertEqual(self.attached(state, t, reuse, image=base), [own, own]); self.assertEqual(self.process, reuse or "new")
        finally:
            self.stop(pid, state); subprocess.run([ENGINE, "rmi", base], capture_output=True)

    def test_the_same_record(self):
        a, b = self.harbor(self.t["count-a"]), self.harbor(self.t["count-b"])
        self.assertEqual((a[1]["steps"], a[0]["seen"], a[1]["x"] != b[1]["x"]), (3, False, True))
        state = self.d / "s"; pid = self.at.up(state, ENGINE, cpus="2")
        self.assertGreater(pid, 0)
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
            _, status = os.waitpid(pid, 0)
            self.assertEqual(status, 0)
        shutil.rmtree(state)


class HostCleanup(unittest.TestCase):
    def test_passing_episode_removes_state_before_fallback(self):
        case = Episode("test_the_same_record")
        a, b = ({"seen": False}, {"steps": 3, "x": 0}), ({}, {"x": 1})
        case.t = {"count-a": "a", "count-b": "b"}
        case.harbor = mock.Mock(side_effect=[a, b])
        case.at = mock.Mock()
        case.at.up.return_value = 1

        def attached(state, task, reuse):
            case.process = reuse or "new"
            return [a, a]

        case.attached = attached
        case.program = lambda state, reuse: [a, a, b, {"from": reuse}]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(os, "kill"), mock.patch.object(os, "waitpid", return_value=(1, 0)):
            case.d = Path(d)
            state = case.d / "s"
            state.mkdir()
            case.test_the_same_record()
            self.assertFalse(state.exists())


if __name__ == "__main__":
    unittest.main()
