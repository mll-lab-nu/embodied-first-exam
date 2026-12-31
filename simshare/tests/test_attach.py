#!/usr/bin/env python3
"""Reading a task and attaching a copy of it, without an engine: what is the container's and what the session's, what can't share, what is
written, and that a refused copy stays as it was."""
import json, os, shutil, sys, tempfile, tomllib, unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import example  # noqa: E402

at, store, task = example.module("attach"), example.module("store"), example.module("task")
STAGES = "FROM a:1 AS files\nFROM b:1\nRUN make\nENV Z=1\nCOPY . /srv/\nCOPY --from=c:1 /x.py /srv/x.py\nWORKDIR /tmp\n"


def files(d: Path) -> dict:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


class Read(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = Path(d.name)

    def test_the_two_parts(self):
        a, b = (task.read_task(example.make(self.d, n, x, STAGES)) for n, x in (("a", 0), ("b", 1)))
        self.assertEqual(a.environment.key, b.environment.key)                       # one container for both
        self.assertIn("RUN make", a.environment.recipe); self.assertNotIn("COPY . /srv/", a.environment.recipe)
        self.assertEqual([(c.dest, c.image) for c in a.copies], [("/srv/", None), ("/srv/x.py", "c:1"), ("/srv/start.json", None)])
        self.assertEqual((a.env, a.cwd, a.command, a.restarts, a.records), ({"Z": "1", "TASK": "a"}, "/tmp", ["python", "/srv/server.py"], 3, ("/data",)))
        self.assertEqual(task.read_task(example.make(self.d, "c", restart="no")).restarts, 0)

    def test_what_cannot_share(self):
        for text, why in (("FROM a\nCOPY x /x\nUSER bob\n", "USER"), ("FROM a\nONBUILD RUN true\n", "ONBUILD")):
            (self.d / "Dockerfile").write_text(text)
            with self.assertRaisesRegex(task.Unsupported, why):
                task.read_dockerfile(self.d)
        t = example.make(self.d); c = t / "environment/docker-compose.yaml"; whole = c.read_text()
        for line, why in (("    network_mode: host", "network_mode"), ("    ipc: host", "ipc"), ("    volumes: [/x:/y]", "writable host")):
            c.write_text(whole.split("    volumes:")[0] + line + "\n")
            with self.assertRaisesRegex(task.Unsupported, why):
                task.read_task(t)
        own = "".join(f"  {o}: {{volumes: ['gate:/g:ro', 'seen:/s:ro']}}\n" for o in ("practice",)) + "  rcb_monitor: {volumes: ['seen:/s']}\n"
        with_volumes = lambda v: whole.rstrip("\n") + f"\n      - {v}\n" + own + "volumes: {gate: , seen: }\n"  # noqa: E731
        c.write_text(with_volumes("gate:/g"))
        with self.assertRaisesRegex(task.Unsupported, r"shares a volume with another service: gate \(practice\)"):
            task.read_task(t)
        c.write_text(with_volumes("seen:/s:ro")); self.assertEqual(task.read_task(t).scratch, ("/s",))      # the monitor's: it only watches
        c.write_text("services: {main: {}}\n")
        with self.assertRaisesRegex(task.Unsupported, "no simulator service"):
            task.read_task(t)


class Attach(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = Path(d.name)
        self.state = self.d / "state"; self.state.mkdir()
        self.enterContext(mock.patch.object(store.Store, "image", lambda s, e: "localhost/x"))
        self.t = example.make(self.d / "tasks", "count-a", 2.0)
        self.c = Path(shutil.copytree(self.t, self.d / "copy" / self.t.name))

    def test_what_is_written(self):
        before = files(self.t)
        for reuse, pool in (("", False), ("start", True)):
            c = Path(shutil.copytree(self.t, self.d / f"copy{pool}" / self.t.name))
            out = at.attach(c, self.state, f"t{pool}", lease=False, reuse=reuse, pool=pool)
            s = json.loads((self.state / "trials" / f"t{pool}" / "session.json").read_text()); self.assertEqual(s, out["session"])
            spec = json.loads((self.state / "specs" / f"{s['spec']}.json").read_text())
            self.assertEqual((spec["runtime"]["private"], spec["reuse"]["level"], s.get("reuse"), s["pool"]), (True, "none", reuse or None, pool))
            self.assertEqual("keep_starts" in spec["capacity"], bool(reuse))
            self.assertEqual(json.loads((Path(out["trial_dir"]) / "cfg/layer/srv/start.json").read_text()), {"x": 2.0})
            self.assertEqual((s["collect"], s["command"]), ("python3 /srv/end.py", ["python", "/srv/server.py"]))
            toml = tomllib.loads((c / "task.toml").read_text())
            self.assertEqual(toml["verifier"]["collect"][0]["command"], "sh /srv/finalize.sh")
            self.assertIn({"source": s["records"] + "/env_session.json", "service": "sim"}, toml["artifacts"])
            sim = yaml.safe_load((c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
            self.assertNotIn("build", sim); self.assertIn("proxy.py", " ".join(sim["command"])); self.assertEqual(sim.get("environment"), {"SIMSHARE_POOL": "1"} if pool else None)
        self.assertEqual(files(self.t), before)

    def test_another_seed_is_another_start(self):
        keys = []
        for x in (1, 1, 2):
            shutil.rmtree(self.c); shutil.copytree(self.t, self.c); (self.c / "environment/sim/start.json").write_text(f'{{"x": {x}}}')
            s = at.attach(self.c, self.state, "t", lease=False, reuse="start")["session"]; keys.append((s["spec"], s["start_key"]))
        self.assertEqual(keys[0], keys[1]); self.assertEqual(keys[0][0], keys[2][0]); self.assertNotEqual(keys[0][1], keys[2][1])

    def test_a_record_outside_data(self):
        for d in (self.t, self.c):
            (d / "task.toml").write_text((d / "task.toml").read_text().replace("/data/", "/out/"))
        out = at.attach(self.c, self.state, "t", lease=False)
        sim = yaml.safe_load((self.c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
        self.assertIn(f"{out['trial_dir']}/data:/out", sim["volumes"]); self.assertEqual(sim["environment"], {"SIMSHARE_RECORDS": "/out"})

    def test_a_refused_copy_is_as_before(self):
        before = files(self.c)
        with mock.patch.object(at.reader, "read_task", side_effect=task.Unsupported("no")), self.assertRaisesRegex(at.CannotShare, "no"):
            at.attach(self.c, self.state, "t", lease=False)
        with mock.patch.object(at.uds, "call", return_value=(409, {"error": "full"})), self.assertRaisesRegex(at.CannotShare, "full"):
            at.attach(self.c, self.state, "t")
        with self.assertRaises(ValueError):
            at.attach(self.c, self.state, "t", lease=False, reuse="yes")
        self.assertEqual(files(self.c), before)

    def test_a_plugin(self):
        p = self.d / "keeps.py"; p.write_text("x = 1\n")
        s = at.attach(self.c, self.state, "t", lease=False, plugin={"path": str(p), "level": "seed", "cache_dirs": ["/c"], "processes": 2, "keep_s": 99, "wait_s": 5}, early=True)["session"]
        spec = json.loads((self.state / "specs" / f"{s['spec']}.json").read_text())
        self.assertEqual((spec["reuse"]["plugin"], spec["reuse"]["level"], spec["runtime"]["plugin"], spec["runtime"]["cache_dirs"]),
                         ("/simshare/plugin/keeps.py", "seed", str(p), ["/c"]))
        self.assertEqual(spec["runtime"]["shm_mb"], 64)
        cap = spec["capacity"]; self.assertEqual((cap["max_workers"], cap["idle_ttl_s"], cap["inst_idle_s"], cap["full_wait_s"]), (2, 99, 99, 5))
        self.assertIn("SIMSHARE_EARLY", (self.c / "environment/docker-compose.yaml").read_text())
        shutil.rmtree(self.c); shutil.copytree(self.t, self.c)
        self.assertNotEqual(at.attach(self.c, self.state, "u", lease=False)["session"]["spec"], s["spec"])      # never one container with and without
        shutil.rmtree(self.c); shutil.copytree(self.t, self.c); f = self.c / "environment/sim/Dockerfile"; f.write_text(f.read_text().replace("COPY . /srv/", "COPY . /opt/x/"))
        with self.assertRaisesRegex(at.CannotShare, "/srv"):
            at.attach(self.c, self.state, "v", lease=False, plugin={"path": str(p)}, task=self.c)


if __name__ == "__main__":
    unittest.main()
