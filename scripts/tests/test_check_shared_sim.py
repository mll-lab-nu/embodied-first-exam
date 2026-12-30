#!/usr/bin/env python3
"""scripts/check_shared_sim.py on a host shared with others: the look from inside opens no connection unless --active-look asks for it, only
this run's containers are removed, nvidia-smi is asked about the given GPU only."""
import contextlib, io, json, os, socket, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import check_shared_sim as C  # noqa: E402


class Look(unittest.TestCase):
    def look(self, active: str) -> int:
        calls = []

        class Fake(socket.socket):
            def connect(self, a):
                calls.append(a); raise OSError("stand-in")

            def connect_ex(self, a):
                calls.append(a); return 1
        out = io.StringIO()
        with mock.patch.object(socket, "socket", Fake), mock.patch.dict(os.environ, {"WORDS": '["no-such-word-here"]', "ACTIVE": active}), \
                mock.patch.object(os, "walk", lambda _: []), contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            exec(compile(C.INSIDE, "INSIDE", "exec"), {"__name__": "__main__"})
        self.assertLessEqual({"bad", "ports", "codes"}, set(json.loads(out.getvalue().splitlines()[-1])))
        return len(calls)

    def test_passive_connects_to_nothing(self):
        self.assertEqual(self.look("0"), 0)
        self.assertGreater(self.look("1"), 65000)                   # so that the test can fail


class Own(unittest.TestCase):
    def test_the_programs_environment(self):
        """numpy may come from PYTHONPATH: the client's directory goes in front of it, and --plan says what can't be imported."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); (d / "tools").mkdir(); (d / "host").mkdir(); (d / "task/solution").mkdir(parents=True)
            (d / "tools/rcb_client.py").write_text("import only_on_this_host\n"); (d / "task/solution/run.py").write_text("import json\nimport no_such_thing\n")
            tools = {"dir": str(d / "tools"), "env": {}}
            self.assertIn("rcb_client", C.drive_problem(tools, d / "task", d))
            (d / "host/only_on_this_host.py").write_text("")
            with mock.patch.dict(os.environ, {"PYTHONPATH": str(d / "host")}):
                self.assertEqual(C.drive_env(tools)["PYTHONPATH"], f"{d}/tools:{d}/host")
                r = C.drive_problem(tools, d / "task", d); self.assertIn("no_such_thing", r); self.assertNotIn("rcb_client", r)

    def test_only_what_this_run_made_is_removed(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / f"run-{C.RUN}"; work.mkdir(); (Path(d) / "run-other").mkdir()
            calls = []

            def sh(*a, **k):
                calls.append(a)
                return subprocess.CompletedProcess(a, 0, f"efechk-other-x\nsimshare-env-1\n{C.TAG}-a\n".encode(), b"")
            with mock.patch.object(C, "sh", sh):
                m = C.Made(types.SimpleNamespace(engine="podman", work=work))
                m.add(f"{C.TAG}-a"); m.add("somebody-elses")
                self.assertEqual(m.others(), ["efechk-other-x", "simshare-env-1", str(Path(d) / "run-other")])
                calls.clear(); m.remove()
            self.assertEqual([a[-1] for a in calls if a[1] == "rm"], [f"{C.TAG}-a"])

    def test_one_gpu(self):
        seen = []
        with mock.patch.object(C, "sh", lambda *a, **k: seen.append(a) or subprocess.CompletedProcess(a, 0, b"1, 5\n", b"")), mock.patch.object(C.shutil, "which", lambda _: "x"):
            C.smi(types.SimpleNamespace(gpu="1"), "gpu=memory.free"); C.smi(types.SimpleNamespace(gpu=None), "gpu=memory.free")
        self.assertEqual([a[:3] for a in seen], [("nvidia-smi", "-i", "1")])


if __name__ == "__main__":
    unittest.main()
