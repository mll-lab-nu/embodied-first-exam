#!/usr/bin/env python3
"""Shared simulator services for tasks without a spec file (`any`; embodied_first_exam/shared_sim/task.py, store.py), without an engine:

- every standard and realtime task's `sim` service can be read, and tasks of one environment get one key;
- a seed's own files belong to the session, not to the shared container;
- attaching writes the runtime spec, the session's files, command and collect hook, and leaves the task itself unchanged;
- a task that can't share keeps its own container, whole."""
import json, os, shutil, sys, tempfile, tomllib, types, unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "embodied_first_exam" / "shared_sim")]
import efe_ns, shared_sim, simd, store, task  # noqa: E402

ENV = {"RCB_BEHAVIOR_DATA": "/data/b", "RCB_MANIGUARD_DATA": "/data/m", "RCB_ROBOWITS_BLENDERKIT": "/data/k"}


def one(suite: str, mode: str) -> Path:
    return next(iter(sorted((ROOT / "tasks" / suite).glob(f"*-{mode}"))))


class Read(unittest.TestCase):
    def test_every_task(self):
        envs: dict[str, set[str]] = {}
        for t in shared_sim._std_tasks(None):
            s = task.read_task(t, ENV)
            envs.setdefault(t.parent.name, set()).add(s.environment.key)
            self.assertEqual(s.mode, t.name.rsplit("-", 1)[-1])
        self.assertGreater(len(envs), 30)
        self.assertEqual({k: len(v) for k, v in envs.items() if len(v) > 3}, {}, "tasks of a suite share their environment")

    def test_a_seeds_files_are_the_sessions(self):
        s = task.read_task(one("myosuite", "standard"), ENV)
        self.assertIn("/srv/instance.npz", [c.dest for c in s.copies])
        self.assertEqual(s.environment.mounts, ())

    def test_what_cannot_share(self):
        for text, why in (("FROM a\nCOPY x /x\nUSER bob\n", "USER"), ("FROM a\nONBUILD RUN true\n", "ONBUILD")):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "Dockerfile").write_text(text)
                with self.assertRaisesRegex(task.Unsupported, why):
                    task.read_dockerfile(Path(d))


class Attach(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True)
        self.state = self.d / "state"; self.state.mkdir()
        self.enterContext(mock.patch.object(store.Store, "image", lambda s, e: "localhost/x"))
        self.enterContext(mock.patch.object(store.Store, "layer", self.layer))
        self.enterContext(mock.patch.dict(os.environ, {**ENV, "EFE_CONTAINER_ENGINE": "none"}))

    def layer(self, spec):
        p = self.d / "layer" / "srv"; p.mkdir(parents=True, exist_ok=True); (p / "server.py").write_text("x"); return self.d / "layer"

    def copy(self, t: Path) -> Path:
        return Path(shutil.copytree(t, self.d / "copy" / t.name, symlinks=True))

    def test_standard_and_realtime(self):
        for mode in ("standard", "realtime"):
            t = one("myosuite", mode); c = self.copy(t)
            out = shared_sim.attach(c, self.state, "t-" + mode, "any", lease=False)
            s = out["session"]; spec = json.loads((self.state / "specs" / f"{s['spec']}.json").read_text())
            self.assertTrue(spec["runtime"]["private"]); self.assertEqual(spec["reuse"]["level"], "none")
            self.assertEqual((Path(out["trial_dir"]) / "cfg/layer/srv/server.py").read_text(), "x")
            own = [h["command"] for h in tomllib.loads((t / "task.toml").read_text())["verifier"]["collect"] if h.get("service") == "sim"]
            now = [h["command"] for h in tomllib.loads((c / "task.toml").read_text())["verifier"]["collect"] if h.get("service") == "sim"]
            self.assertEqual((s["collect"], now), (own[0], ["sh /srv/finalize.sh"]))
            sim = yaml.safe_load((c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
            self.assertIn("proxy.py", " ".join(sim["command"])); self.assertNotIn("build", sim)

    def test_a_record_outside_data(self):
        """BEHAVIOR's data set is mounted at /data and its record is /out: both stay where the task has them."""
        for suite in ("behavior-1k", "ispatialgym", "maniguard"):
            c = self.copy(one(suite, "standard"))
            out = shared_sim.attach(c, self.state, suite, "any", lease=False)
            spec = json.loads((self.state / "specs" / f"{out['session']['spec']}.json").read_text())
            self.assertEqual(spec["runtime"]["data_dir"], "/out")
            sim = yaml.safe_load((c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
            self.assertIn(f"{out['trial_dir']}/data:/out", sim["volumes"])
            self.assertEqual(sim["environment"], {"EFE_PROXY_DATA": "/out"})
            self.assertIn({"source": "/out/env_session.json", "service": "sim"}, tomllib.loads((c / "task.toml").read_text())["artifacts"])

    def test_only_when_asked(self):
        t = one("myosuite", "realtime")
        self.assertIsNone(shared_sim.enabled_spec(t))
        with mock.patch.dict(os.environ, {"EFE_SHARED_SIM_SPECS": "any"}):
            self.assertEqual(shared_sim.enabled_spec(t)["name"], "any")
            self.assertIsNone(shared_sim.enabled_spec(one("myosuite", "privileged")))

    def test_a_task_that_cannot_share_stays_whole(self):
        c = self.copy(one("myosuite", "standard")); before = shared_sim.snapshot(c)
        with mock.patch.object(task, "read_task", side_effect=task.Unsupported("no")), self.assertRaises(SystemExit):
            shared_sim.attach(c, self.state, "t", "any", lease=False)
        self.assertEqual(shared_sim.snapshot(c), before)


class Root(unittest.TestCase):
    def test_the_drivers_files_and_not_ours(self):
        """An overlay of / shows an empty file where the engine mounted a driver library: a session's root gets those mounts again."""
        at = ["/", "/proc", "/dev/shm", "/usr/lib/libcuda.so.1", "/etc/hosts", "/efe-trials", "/efe-inst", "/efe-shared/m/1", "/opt/efe-shared-sim", "/opt/tool"]
        text = "".join(f"1 2 0:1 / {p} rw - ext4 x rw\n" for p in at)
        with mock.patch("builtins.open", mock.mock_open(read_data=text)):
            self.assertEqual(efe_ns.engine_mounts(), ["/etc/hosts", "/opt/tool", "/usr/lib/libcuda.so.1"])


class Broker(unittest.TestCase):
    def test_a_gpu_service_needs_a_gpu(self):
        with tempfile.TemporaryDirectory() as d:
            b = simd.Broker(types.SimpleNamespace(state=d, engine="podman", gpu=None))
            os.makedirs(os.path.join(d, "trials", "t")); os.makedirs(os.path.join(d, "specs"))
            Path(d, "trials", "t", "session.json").write_text(json.dumps({"spec": "s"}))
            Path(d, "specs", "s.json").write_text(json.dumps({"runtime": {"gpu": True}}))
            self.assertEqual(b.lease({"trial_id": "t"})[0], 409)

    def test_what_a_session_brings(self):
        with tempfile.TemporaryDirectory() as d:
            b = simd.Broker(types.SimpleNamespace(state=d, engine="podman", gpu=None))
            t = {"dir": f"{d}/trials/t", "cfg_dir": f"{d}/trials/t/cfg"}
            own = b._own(t, {"layers": ["layer"], "scratch": ["/cache"], "binds": {"/assets": "/efe-m/1"}, "command": ["x"]})
            self.assertEqual(own["layers"], ["/efe-trials/t/cfg/layer"]); self.assertEqual(own["read_only"], ["/assets"])
            self.assertEqual(own["dirs"], {"/cache": "/efe-trials/t/v/cache", "/assets": "/efe-m/1"})
            self.assertTrue(os.path.isdir(f"{d}/trials/t/v/cache")); self.assertEqual(b._own(t, {}), {})


if __name__ == "__main__":
    unittest.main()
