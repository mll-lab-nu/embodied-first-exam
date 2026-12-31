#!/usr/bin/env python3
"""EFE's side of the shared simulators (scripts/shared_sim.py, `efe run --shared-sim`), without a simulator or a container:

- the `sim` service of every standard and realtime task can be read (but four), a suite's tasks share their environment, and every start command is known;
- every suite shares but those that are off, and a run names those without a comparison; a level is used only where it was compared, and never by attach-dir;
- a seed's files come from task_seed.py, an image's files from the repository;
- attaching is all or nothing when the broker goes away, and a refused lease leaves only that copy per-trial; a podman copy (CDI devices)
  attaches by the task it was made from;
- without the folder simshare/ every task keeps its own container, and nothing else in the repository needs it."""
import contextlib, hashlib, io, json, os, shutil, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "simshare" / "inside")]
import efe, open_sims, shared_sim  # noqa: E402
import task_conventions as tc  # noqa: E402
from simshare import store, task  # noqa: E402

TASKS = ["myosuite-arm-reach-i00-standard", "myosuite-baoding-i00-standard"]
ENV = {"RCB_BEHAVIOR_DATA": "/data/b", "RCB_MANIGUARD_DATA": "/data/m", "RCB_ROBOWITS_BLENDERKIT": "/data/k"}


def files(d: Path) -> dict:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


class EveryTask(unittest.TestCase):
    def test_read_and_start_command(self):
        run_sh = ROOT / "embodied_first_exam/standard/run.sh"
        self.assertIn(hashlib.sha256(run_sh.read_bytes()).hexdigest(), open_sims.RUN_SH)
        envs: dict[str, set[str]] = {}; refused = {}
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(d + "/srv"); shutil.copy(run_sh, d + "/srv/run.sh")
            for t in tc.iter_tasks():
                if not t.name.endswith(("-standard", "-realtime")):
                    continue
                try:
                    s = task.read_task(t, ENV)
                except task.Unsupported as exc:
                    refused[t.name] = str(exc); continue
                envs.setdefault(t.parent.name, set()).add(s.environment.key)
                r = open_sims.server_of(s.command, s.env, d)
                self.assertIsNotNone(r, (t.name, s.command))
                self.assertEqual(bool(r["first"]), "stage_instance" in " ".join(s.command))
        self.assertGreater(len(envs), 30)
        self.assertTrue(len(refused) == 4 and all("tabletennisg1" in n and "shares a volume" in why for n, why in refused.items()), refused)
        self.assertEqual({k: len(v) for k, v in envs.items() if len(v) > 3}, {}, "tasks of a suite share their environment")


class Which(unittest.TestCase):
    def test_suites(self):
        real = next(t.name for t in tc.iter_tasks() if t.parent.name == "myosuite" and t.name.endswith("-realtime"))
        lab = next(t.name for t in tc.iter_tasks() if t.parent.name == "robolab" and t.name.endswith("-standard"))
        may = shared_sim.may_share
        self.assertEqual([may(n) for n in (TASKS[0], real, TASKS[0].replace("-standard", "-privileged"), lab, "no-such-standard")],
                         [True, True, False, True, False])
        note = shared_sim.not_compared([TASKS[0], lab, real]); self.assertTrue(note.endswith(": myosuite-realtime, robolab-standard"), note)
        self.assertEqual(shared_sim.not_compared(TASKS), "")
        for v, want in (("all", (True, True)), ("robolab", (False, True)), ("myosuite,libero", (True, False))):
            with mock.patch.dict(os.environ, {"EFE_SHARED_SIM_SUITES": v}):
                self.assertEqual((may(TASKS[0]), may(lab)), want)
                self.assertFalse(may(TASKS[0].replace("-standard", "-privileged")))

    def test_the_table(self):
        """It says what is known and, with `off`, what must not share: every suite in it exists."""
        t = shared_sim.table(); suites = {p.name for p in (ROOT / "tasks").iterdir()}
        self.assertEqual({*t["suite"], *t["off"]} - suites, set())
        for row in t["suite"].values():
            self.assertTrue(row["modes"] and row["card"] and row["result"] and row["record"])
        with mock.patch.object(shared_sim, "table", return_value={**t, "off": {"myosuite": "it hangs"}}):
            self.assertIn("it hangs", shared_sim.why_not(TASKS[0]))

    def test_levels(self):
        t, r = tc.task_dir(TASKS[0]), Path("/x/robolab-something-standard")
        self.assertEqual([shared_sim.reuse_of(t, x) for x in ("", "0", "1", "imports")], ["", "", "start", "imports"])
        self.assertEqual((shared_sim.reuse_of(r, "1"), shared_sim.reuse_of(r, "start")), ("", "start"))
        with self.assertRaises(SystemExit):
            shared_sim.reuse_of(t, "yes")

    def test_seed_and_files(self):
        with tempfile.TemporaryDirectory() as d:
            c = shared_sim.seeds(tc.task_dir(TASKS[0]), 0, Path(d) / "s")
            self.assertEqual((c.name, (c / "environment/sim/instance.npz").read_bytes()), (TASKS[0], (tc.task_dir(TASKS[0]) / "environment/sim/instance.npz").read_bytes()))
            image = next(i for i in (json.loads(f.read_text()) for f in (ROOT / "images").glob("*/FILES.json")) if i["image"].split(":")[1].startswith("standard-files"))["image"]
            self.assertTrue(shared_sim.files(image, Path(d) / "f"))
            self.assertEqual((Path(d) / "f/run.sh").read_bytes(), (ROOT / "embodied_first_exam/standard/run.sh").read_bytes())
            self.assertFalse(shared_sim.files("another", Path(d) / "g"))


class Attach(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True)
        self.state = self.d / "state"; self.state.mkdir()
        self.copies = self.d / "copies"
        for t in TASKS:
            shutil.copytree(tc.task_dir(t), self.copies / t)
        (self.d / "layer/srv").mkdir(parents=True)
        for name, value in (("image", "localhost/x"), ("layer", self.d / "layer")):
            self.enterContext(mock.patch.object(store.Store, name, lambda s, e, *more, value=value: value))
        self.enterContext(mock.patch.dict(os.environ, {**ENV, "EFE_SIMD_STATE": str(self.state), "SIMSHARE_ENGINE": "none", "EFE_SHARED_SIM_REUSE": "start"}))
        self.leases = 0

    def broker(self, second):
        """A broker that takes the first lease; second: its answer to the next one, or an exception (it went away)."""
        def call(sock, method, url, body=None, timeout=30):
            if url != "/v1/leases":
                return 200, {}
            self.leases += 1
            if self.leases > 1 and isinstance(second, BaseException):
                raise second
            return (201, {}) if self.leases == 1 else second
        return mock.patch.object(shared_sim.engine.uds, "call", call)

    def test_attached(self):
        with self.broker((201, {})):
            r = shared_sim.attach_dir(self.copies, self.state, "j")
        self.assertEqual((sorted(r["attached"]), r["per_trial"], r["note"]), (TASKS, {}, ""))
        for t in r["attached"].values():                 # a new process per trial, whatever the variable says
            s = json.loads((self.state / "trials" / t["trial_id"] / "session.json").read_text())
            self.assertNotIn("reuse", s); self.assertTrue(s["pool"])

    def test_what_a_run_says_afterwards(self):
        d = self.state / "trials" / f"j--{TASKS[0]}" / "own"; d.mkdir(parents=True); (d / "c1.json").write_text('{"reason": "open_failed: x"}')
        self.assertEqual(shared_sim.fell_back(self.state, "j"), [f"a trial of {TASKS[0]} ran in its own container: open_failed: x"]); self.assertEqual(shared_sim.fell_back(self.state, "k"), [])

    def test_broker_gone(self):
        before = files(self.copies)
        for exc in (ConnectionRefusedError(), TimeoutError()):
            self.leases = 0
            with self.broker(exc), contextlib.redirect_stdout(io.StringIO()):
                rc = shared_sim.cmd_attach_dir(types.SimpleNamespace(dir=str(self.copies), state=str(self.state), job="j"))
            self.assertEqual((rc, self.leases, files(self.copies) == before), (3, 2, True))

    def test_refused_lease(self):
        before = files(self.copies)
        with self.broker((409, {"error": "no"})):
            r = shared_sim.attach_dir(self.copies, self.state, "j")
        self.assertEqual((list(r["attached"]), list(r["per_trial"])), (TASKS[:1], TASKS[1:]))
        self.assertEqual({k: v for k, v in files(self.copies).items() if k.startswith(TASKS[1])}, {k: v for k, v in before.items() if k.startswith(TASKS[1])})

    def test_podman_copy(self):
        """efe.py -e podman --shared-sim: the CDI copy has another `sim` than the task, and attaches all the same."""
        t = "robodojo-align-blocks-i00-standard"
        with contextlib.redirect_stderr(io.StringIO()) as err, mock.patch.dict(os.environ, {"EFE_PODMAN_BUILD_FROM_SOURCE": "1", "EFE_SHARED_SIM_SUITES": "robodojo"}):
            where = efe.podman_copies([t], str(self.d / "out"))
            self.assertIn("driver: cdi", (Path(where[t]) / "environment/docker-compose.yaml").read_text())
            with self.broker((201, {})):
                done = efe.shared_copies([t], str(self.d / "out2"), dict(where))
        self.assertEqual(done, where, err.getvalue())
        c = (Path(where[t]) / "environment/docker-compose.yaml").read_text(); self.assertIn("proxy/run.sh", c); self.assertIn("driver: cdi", c)      # its own container is what it was

    def test_efe_refused_then_broker_gone(self):
        """The refused task's staged copy is removed; the broker going away later still leaves everything per-trial."""
        answers = [(409, {"error": "no"}), TimeoutError()]

        def call(sock, method, url, body=None, timeout=30):
            a = answers.pop(0) if url == "/v1/leases" else (200, {})
            if isinstance(a, BaseException):
                raise a
            return a
        with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(shared_sim.engine.uds, "call", call):
            self.assertEqual(efe.shared_copies(TASKS, str(self.d / "out"), {}), {})
        self.assertEqual(answers, [])


class WithoutTheFolder(unittest.TestCase):
    def test_every_task_keeps_its_container(self):
        code = ("import sys; sys.modules['simshare'] = None; sys.path.insert(0, sys.argv[1]); import efe, shared_sim, contextlib, io\n"
                "e = io.StringIO()\nwith contextlib.redirect_stderr(e): r = efe.shared_copies([sys.argv[2]], '/nowhere', {})\n"
                "assert r == {} and 'per-trial' in e.getvalue() and not shared_sim.may_share(sys.argv[2])\nassert shared_sim.main(['up']) == 3")
        p = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts"), TASKS[0]], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_who_uses_it(self):
        p = subprocess.run(["git", "-C", str(ROOT), "grep", "-lE", r"(from|import) simshare|simshare[/.]"], capture_output=True, text=True)
        if p.returncode not in (0, 1):
            self.skipTest("no git here")
        known = ("simshare/", "scripts/shared_sim.py", "scripts/check_shared_sim.py", "scripts/reuse_sims.py", "scripts/tests/", "services/", "embodied_first_exam/shared_sim/",
                 "embodied_first_exam/reuse_sims/", "docs/", "ci_checks/check-unit-tests.sh")
        self.assertEqual([f for f in p.stdout.split() if not f.startswith(known)], [])


if __name__ == "__main__":
    unittest.main()
