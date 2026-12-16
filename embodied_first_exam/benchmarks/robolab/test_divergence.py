"""Offline tests of the RoboLab simulator divergence guard (issue #624; no Isaac Sim, no torch: the physics is stubbed).

- rcb_robolab.DivergenceGuard: non-finite state, an arm joint past ARM_ABS_LIMITS + JOINT_EXCESS_TOL (1 rad; 0.05-1 rad
  is an excursion only), the robot base or
  the table moving, an object teleporting or leaving the workspace box; objects parked outside the box are not tracked;
  only the first divergence is reported.
- rcb_robolab.Session.step on a stubbed scene: a divergence ends the episode (Session.divergence; status() says only
  sim_error), the joint trace keeps the arm joints per step, reset() starts a new guard; the table is held in place only
  when the scene makes it kinematic (a dynamic table pushed 15 cm ends nothing); every frozen instance with a table
  names it as the guard's fixture and starts it inside the workspace box (so it is tracked).
- the agent-visible tooling text: no word on how a simulation error is graded.
- the standard grader (tests/grade.py of a robolab standard task): final.json sim_diverged, or a checkpoint proprio row of
  episode.jsonl that is NaN or more than 1 rad past a limit, makes the trial infra_error 1 / sim_error 1 / sim_diverged 1,
  success 0 even when the live term held, with divergence_count; an excursion (0.05-1 rad) keeps the verdict and is
  reported (sim_excursion, excursion_count); the service's flag and the checkpoints are one event, never added.
- the privileged grader (tests/grade.py of a robolab privileged task, its replay CLI stubbed): a diverged replay is never
  a success, a later clean success still counts, no clean success with a divergence is an infrastructure error.

  python3 embodied_first_exam/benchmarks/robolab/test_divergence.py
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

os.environ["RCB_SESSION_LOG"] = ""
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import rcb_robolab as R  # noqa: E402

TMP = tempfile.mkdtemp(prefix="rl_div_")
tempfile.tempdir = TMP                                         # every directory below goes here; removed at the end

TASKS = ROOT / "tasks" / "robolab"
STD_GRADE = TASKS / "robolab-bbq-sauce-in-bin-i00-standard" / "tests" / "grade.py"
PRIV_GRADE = TASKS / "robolab-bbq-sauce-in-bin-i00-privileged" / "tests" / "grade.py"
HOME_Q = [0.0, -0.6, 0.0, -2.2, 0.0, 1.6, 0.8]
OBJS = {"table": [0.55, 0.0, -0.35], "mug": [0.5, 0.1, 0.05], "parked": [0.5, 0.1, -123.1]}


def guard():
    return R.DivergenceGuard({k: np.array(v) for k, v in OBJS.items()}, [0.0, 0.0, 0.0])


class GuardTest(unittest.TestCase):
    def test_clean_steps(self):
        g = guard()
        for i in range(1, 50):
            objs = {"table": OBJS["table"], "mug": [0.5, 0.1 + 0.01 * i, 0.05], "parked": [0.5, 0.1, -123.1 - 3.0 * i]}
            self.assertIsNone(g.update(i, HOME_Q, objs, [0, 0, 0], {"joint_vel": np.zeros(9)}))
        self.assertIsNone(g.event)
        self.assertEqual(g.tracked, ["mug", "table"])          # the parked distractor is never tracked

    def test_joint_within_tolerance(self):
        q = list(HOME_Q); q[5] = 3.76 + 0.049
        g = guard()
        self.assertIsNone(g.update(1, q, OBJS, [0, 0, 0]))
        self.assertAlmostEqual(g.max_joint_excess, 0.049, places=6)
        self.assertIsNone(g.excursion)

    def test_excursion_is_a_warning(self):
        g = guard()
        for i, ex in enumerate((0.3, 0.99, 0.5), 1):
            q = list(HOME_Q); q[5] = -(3.76 + ex)
            self.assertIsNone(g.update(i, q, OBJS, [0, 0, 0]))
        self.assertIsNone(g.event)
        self.assertEqual((g.excursion["joint"], g.excursion["control_step"]), (6, 1))
        self.assertTrue(g.summary()["sim_excursion"])
        q = list(HOME_Q); q[5] = -(3.76 + 1.01)
        self.assertEqual(g.update(4, q, OBJS, [0, 0, 0])["kind"], "joint_limit")

    def test_joint_past_limit(self):
        q = list(HOME_Q); q[4] = -71.645
        ev = guard().update(30, q, OBJS, [0, 0, 0])
        self.assertEqual((ev["kind"], ev["joint"], ev["control_step"]), ("joint_limit", 5, 30))
        self.assertGreater(ev["excess_rad"], 68)
        json.dumps(ev, allow_nan=False)

    def test_non_finite(self):
        q = list(HOME_Q); q[0] = float("nan")
        ev = guard().update(87, q, OBJS, [0, 0, 0])
        self.assertEqual(ev["kind"], "non_finite")
        self.assertIn("arm_joint_pos", ev["non_finite"])
        json.dumps(ev, allow_nan=False)                       # NaN reported as null
        ev = guard().update(3, HOME_Q, OBJS, [0, 0, 0], {"joint_vel": [0, math.inf]})
        self.assertEqual(ev["non_finite"], ["joint_vel"])
        ev = guard().update(3, HOME_Q, {**OBJS, "mug": [math.nan, 0, 0]}, [0, 0, 0])
        self.assertEqual(ev["non_finite"], ["object:mug"])
        self.assertIsNone(guard().update(3, HOME_Q, {**OBJS, "parked": [math.nan, 0, 0]}, [0, 0, 0]))   # untracked

    def test_dynamic_table_is_no_fixture(self):
        g = R.DivergenceGuard({k: np.array(v) for k, v in OBJS.items()}, [0.0, 0.0, 0.0], fixtures=())
        for i in range(1, 31):                                # pushed 1 cm per control step, 30 cm in all
            self.assertIsNone(g.update(i, HOME_Q, {**OBJS, "table": [0.55 + 0.01 * i, 0.0, -0.35]}, [0, 0, 0]))
        self.assertEqual(g.fixtures, [])
        self.assertEqual(g.update(31, HOME_Q, {**OBJS, "table": [1.5, 0.0, -0.35]}, [0, 0, 0])["kind"], "object_teleport")

    def test_base_and_fixture(self):
        self.assertEqual(guard().update(1, HOME_Q, OBJS, [0.02, 0, 0])["kind"], "robot_base_moved")
        g = guard()
        self.assertIsNone(g.update(1, HOME_Q, {**OBJS, "table": [0.6, 0.0, -0.35]}, [0, 0, 0]))    # 5 cm
        ev = g.update(2, HOME_Q, {**OBJS, "table": [0.7, 0.0, -0.35]}, [0, 0, 0])                    # 15 cm from start
        self.assertEqual((ev["kind"], ev["object"]), ("fixture_moved", "table"))

    def test_teleport_and_escape(self):
        ev = guard().update(5, HOME_Q, {**OBJS, "mug": [0.5, 0.8, 0.05]}, [0, 0, 0])
        self.assertEqual((ev["kind"], ev["object"]), ("object_teleport", "mug"))
        g = guard(); z = 0.05
        for i in range(1, 100):                               # falls through the floor at 0.3 m per step
            z -= 0.3
            ev = g.update(i, HOME_Q, {**OBJS, "mug": [0.5, 0.1, z]}, [0, 0, 0])
            if ev:
                break
        self.assertEqual(ev["kind"], "object_escape")
        self.assertLess(ev["to"][2], -2.0)

    def test_first_event_only(self):
        q = list(HOME_Q); q[6] = -10.0
        g = guard()
        self.assertIsNotNone(g.update(1, q, OBJS, [0, 0, 0]))
        self.assertIsNone(g.update(2, [math.nan] * 7, OBJS, [0, 0, 0]))
        self.assertEqual(g.summary()["divergence"]["kind"], "joint_limit")


class _T:
    """Stands in for a tensor: .unsqueeze / .detach().cpu().numpy() chains."""

    def __init__(self, a):
        self.a = np.asarray(a)

    def unsqueeze(self, _):
        return self


class _Env:
    def __init__(self, sess):
        self.s, self.all_terminated, self.k = sess, False, 0

    def step(self, a):
        self.k += 1
        self.s.fake_q = np.array(HOME_Q) if self.k < self.s.blow_at else np.array(HOME_Q) + [0, 0, 0, 0, -40.0, 0, 0]
        return None, None, None, None, None


class StubSession(R.Session):
    def __init__(self, blow_at=10**9, kinematic=True, table_push=0.0):   # noqa: D107 -- no simulator
        self.task, self.max_steps, self.blow_at = "bbq_sauce_in_bin", R.MAX_STEPS, blow_at
        self.kinematic, self.table_push, self._resets = kinematic, table_push, 0
        self.th = type("th", (), {"as_tensor": staticmethod(lambda a, device=None: _T(a))})
        self.device, self.arm_ids = "cpu", list(range(7))
        self.env, self._recording, self._video, self.episode_done, self.n_steps = _Env(self), None, None, False, 0
        self._joint_trace, self._targets = None, np.zeros(8)
        self.fake_q = np.array(HOME_Q)
        self._guard_start()

    def _guard_state(self):
        q = np.concatenate([self.fake_q, [0.0, 0.0]])
        objs = {k: np.array(v) for k, v in OBJS.items()}
        objs["table"] = objs["table"] + [self.table_push * self.n_steps, 0.0, 0.0]   # the arm pushes the table along x
        return q, objs, np.zeros(3), {"joint_pos": q}

    def _fixture_kinematic(self, name):
        if self.kinematic is None:
            raise RuntimeError("no stage")
        return self.kinematic and name == "table"

    def state_sha(self):
        return "0" * 16


class SessionTest(unittest.TestCase):
    def test_step_ends_on_divergence(self):
        s = StubSession(blow_at=4); s.trace_joints(True)
        done = [s.step(np.zeros(8)) for _ in range(4)]
        self.assertEqual(done, [False, False, False, True])
        self.assertEqual((s.divergence["kind"], s.divergence["control_step"]), ("joint_limit", 4))
        self.assertTrue(s.guard_summary()["diverged"])
        self.assertEqual(s.joint_trace().shape, (4, 7))
        with self.assertRaises(R.PrimitiveError):
            s.step(np.zeros(8))

    def test_clean_session(self):
        s = StubSession()
        for _ in range(20):
            self.assertFalse(s.step(np.zeros(8)))
        self.assertIsNone(s.divergence)
        self.assertEqual(s.guard_summary()["diverged"], False)
        self.assertEqual(s.guard_summary()["fixtures"], ["table"])

    def test_status_says_only_sim_error(self):
        s = StubSession(blow_at=3)
        s.env.get_env_results = lambda: [{"success": True}]
        self.assertFalse(s.status()["sim_error"])
        while not s.step(np.zeros(8)):
            pass
        st = s.status()
        self.assertTrue(st["sim_error"])
        self.assertEqual(set(st), {"success", "progress", "sim_steps", "resets", "state_sha", "terminated", "sim_error"})

    def test_pushed_table(self):
        s = StubSession(kinematic=False, table_push=0.01)  # a dynamic table: 1 cm per control step, 50 cm in all
        for _ in range(50):
            self.assertFalse(s.step(np.zeros(8)))
        self.assertIsNone(s.divergence)
        self.assertEqual(s.guard_summary()["fixtures"], [])
        s = StubSession(kinematic=None, table_push=0.01)   # its kind cannot be read: not held in place either
        for _ in range(50):
            self.assertFalse(s.step(np.zeros(8)))
        s = StubSession(kinematic=True, table_push=0.01)   # a kinematic table that moves: a broken state
        done = [s.step(np.zeros(8)) for _ in range(11)]
        self.assertEqual((done[-1], s.divergence["kind"], s.divergence["object"], s.divergence["control_step"]),
                         (True, "fixture_moved", "table", 11))


class InstanceTableTest(unittest.TestCase):
    """The fixture rule reads the table under the name FIXTURES gives it: every frozen instance (its objects come from
    env.scene.rigid_objects) that has a table names it so, and starts it inside the workspace box (so it is tracked)."""

    def test_table_tracked(self):
        n = 0
        for f in sorted(TASKS.glob("*/environment/**/instance.json")):
            objs = json.loads(f.read_text()).get("objects") or {}
            tables = [k for k in objs if "table" in k.lower()]
            if not tables:
                continue
            n += 1
            self.assertEqual(tables, list(R.FIXTURES), f)
            g = R.DivergenceGuard({k: np.array(v["position"]) for k, v in objs.items()}, [0.0, 0.0, 0.0])
            self.assertEqual(g.fixtures, ["table"], f)
        self.assertGreater(n, 90)


class AgentTextTest(unittest.TestCase):
    """The privileged agent reads rcb_robolab.py (/opt/tools): it says nothing about how a simulation error is graded."""

    def test_no_grading_words(self):
        txt = (HERE / "rcb_robolab.py").read_text().lower()
        for w in ("infrastructure", "infra_error", "never the agent", "not judged", "not scored", "rerun",
                  "voided", "status()[\"diverged\"]", "status()[\"sim_excursion\"]"):
            self.assertNotIn(w, txt)


def run_grade(script, data=None, args=(), env=None):
    log = tempfile.mkdtemp(prefix="rl_div_log_")
    e = {**os.environ, "RCB_VERIFIER_LOG_DIR": log, **({"RCB_DATA": data} if data else {}), **(env or {})}
    p = subprocess.run([sys.executable, str(script), *args], env=e, capture_output=True, text=True, timeout=120)
    try:
        return json.loads(Path(log, "reward.json").read_text()), Path(log, "reward.txt").read_text().strip(), log
    except OSError:
        raise AssertionError(f"no reward written: {p.stdout[-2000:]} {p.stderr[-2000:]}")


def ckpt(step, q):
    return json.dumps({"ev": "checkpoint", "step": step, "proprio": list(q) + [0.0] * 25})


class StandardGradeTest(unittest.TestCase):
    def grade(self, final, lines=()):
        d = tempfile.mkdtemp(prefix="rl_div_data_")
        Path(f"{d}/final.json").write_text(json.dumps({"finalized": True, "success": True, "reason": "finished", **final}))
        Path(f"{d}/episode.jsonl").write_text("".join(l + "\n" for l in lines))
        r, txt, _ = run_grade(STD_GRADE, data=d)
        json.dumps(r, allow_nan=False)                        # numbers only, all finite
        return r, txt

    def test_clean_success(self):
        r, txt = self.grade({}, [ckpt(1, HOME_Q), ckpt(2, HOME_Q[:5] + [3.76 + 0.04, 0.8])])
        self.assertEqual((txt, r["success"], r["infra_error"], r["sim_diverged"], r["sim_error"], r["sim_excursion"]), ("1", 1, 0, 0, 0, 0))

    def test_excursion_keeps_success(self):
        q = list(HOME_Q); q[5] = 4.30                         # 0.54 rad past: an excursion
        r, txt = self.grade({}, [ckpt(1, HOME_Q), ckpt(2, q), ckpt(3, q)])
        self.assertEqual((txt, r["success"], r["infra_error"], r["sim_diverged"], r["sim_excursion"], r["excursion_count"],
                          r["divergence_count"]), ("1", 1, 0, 0, 1, 2, 0))

    def test_service_flag(self):
        r, txt = self.grade({"success": False, "reason": "simulation_error", "sim_diverged": True, "infra_error": 1,
                             "divergence": {"kind": "non_finite", "control_step": 941}})
        self.assertEqual((txt, r["infra_error"], r["sim_error"], r["sim_diverged"], r["divergence_step"]), ("0", 1, 1, 1, 941))
        self.assertEqual(r["divergence_count"], 1)

    def test_service_flag_and_checkpoints_one_event(self):
        q = list(HOME_Q); q[5] = -44.912
        r, _ = self.grade({"success": False, "reason": "simulation_error", "sim_diverged": True, "infra_error": 1},
                          [ckpt(1, HOME_Q), ckpt(9, q)])
        self.assertEqual((r["divergence_count"], r["sim_diverged"]), (1, 1))
        e = list(HOME_Q); e[5] = 4.30                         # 0.54 rad past: an excursion
        r, txt = self.grade({"sim_excursion": True}, [ckpt(1, HOME_Q), ckpt(2, e), ckpt(3, e)])
        self.assertEqual((txt, r["excursion_count"], r["sim_excursion"]), ("1", 2, 1))
        r, txt = self.grade({"sim_excursion": True}, [ckpt(1, HOME_Q)])   # between checkpoints: the service's flag only
        self.assertEqual((txt, r["excursion_count"], r["sim_excursion"]), ("1", 1, 1))

    def test_checkpoint_over_limit_success(self):
        q = list(HOME_Q); q[5] = -44.912
        r, txt = self.grade({}, [ckpt(1, HOME_Q), ckpt(11, q), "not json", ckpt(12, q)])
        self.assertEqual((txt, r["success"], r["live_success"], r["infra_error"], r["ckpt_diverged"], r["ckpt_first_step"]),
                         ("0", 0, 1, 1, 1, 11))
        self.assertEqual(r["divergence_count"], 2)
        self.assertGreater(r["max_joint_excess_rad"], 41)

    def test_checkpoint_nan(self):
        line = json.dumps({"ev": "checkpoint", "step": 87, "proprio": [float("nan")] * 15 + [1.0] + [0.0] * 17})
        r, txt = self.grade({"success": False}, [ckpt(86, HOME_Q), line])
        self.assertEqual((r["sim_diverged"], r["infra_error"], r["ckpt_first_step"]), (1, 1, 87))

    def test_no_episode_log(self):
        d = tempfile.mkdtemp(prefix="rl_div_data_")
        Path(f"{d}/final.json").write_text(json.dumps({"finalized": True, "success": True, "reason": "finished", "max_joint_excess_rad": "nan"}))
        r, txt, _ = run_grade(STD_GRADE, data=d)
        self.assertEqual((txt, r["sim_diverged"], r["max_joint_excess_rad"]), ("1", 0, 0))


STUB_TOOL = '''import json, os, sys
MAX_STEPS, ACTION_DIM = 100000, 8
if __name__ == "__main__":
    n = len(open(os.environ["STUB_COUNT"]).read()) if os.path.exists(os.environ["STUB_COUNT"]) else 0
    open(os.environ["STUB_COUNT"], "a").write("x")
    if "--joint-log" not in sys.argv:
        sys.exit(3)
    o = json.loads(os.environ["STUB_OUTS"])[n]
    print(json.dumps({"instance_matches": True, "instance_exact": True, "replays": [o]}))
'''


class PrivilegedGradeTest(unittest.TestCase):
    def grade(self, outs):
        d = tempfile.mkdtemp(prefix="rl_div_priv_")
        shutil.copy(PRIV_GRADE, f"{d}/grade.py"); Path(f"{d}/rcb_robolab.py").write_text(STUB_TOOL)
        np.savez(f"{d}/traj.npz", actions=np.zeros((5, 8), np.float32), task=np.array("bbq_sauce_in_bin"))
        r, txt, _ = run_grade(f"{d}/grade.py", args=["--family", "bbq_sauce_in_bin", "--instance", "x", "--traj", f"{d}/traj.npz",
                                                     "--repeat", "3", "--no-video"],
                              env={"STUB_OUTS": json.dumps(outs), "STUB_COUNT": f"{d}/count"})
        return r, txt

    DIV = {"success": True, "sim_error": True, "state_sha": "a",
           "sim_record": {"diverged": True, "max_joint_excess_rad": 57.1, "divergence": {"kind": "joint_limit", "control_step": 138}}}
    CLEAN_FAIL = {"success": False, "sim_error": False, "state_sha": "c", "sim_record": {"diverged": False}}

    def test_diverged_success_not_credited(self):
        r, txt = self.grade([self.DIV, {"success": True, "sim_error": False, "state_sha": "b", "sim_record": {"diverged": False}}])
        self.assertEqual((txt, r["success"], r["success_replay"], r["infra_error"], r["sim_diverged"], r["replays_diverged"]),
                         ("1", 1, 2, 0, 0, 1))

    def test_all_fail_with_divergence_is_infra(self):
        clean_fail = self.CLEAN_FAIL
        r, txt = self.grade([self.DIV, clean_fail, clean_fail])
        self.assertEqual((txt, r["success"], r["infra_error"], r["sim_error"], r["sim_diverged"], r["divergence_step"]),
                         ("0", 0, 1, 1, 1, 138))
        self.assertEqual(r["divergence_count"], 1)
        self.assertEqual(r["max_joint_excess_rad"], 57.1)

    def test_excursion_counted(self):
        exc = {**self.CLEAN_FAIL, "success": True, "sim_record": {"diverged": False, "sim_excursion": True, "max_joint_excess_rad": 0.4}}
        r, txt = self.grade([exc])
        self.assertEqual((txt, r["success"], r["infra_error"], r["sim_excursion"], r["excursion_count"], r["max_joint_excess_rad"]),
                         ("1", 1, 0, 1, 1, 0.4))

    def test_clean_fail(self):
        clean_fail = self.CLEAN_FAIL
        r, txt = self.grade([clean_fail] * 3)
        self.assertEqual((txt, r["infra_error"], r["sim_diverged"], r["replays"]), ("0", 0, 0, 3))


class StabilizeCfgTest(unittest.TestCase):
    """physics "stabilize": the cfg changes, applied before the env is built; off by default."""

    def test_default_off(self):
        self.assertEqual(R.DEFAULT_PHYSICS["stabilize"], os.environ.get("RCB_ROBOLAB_STABILIZE", "0") == "1")

    def test_cfg(self):
        from types import SimpleNamespace as N

        class Spawn(N):
            def replace(self, **k):
                return Spawn(**{**vars(self), **k})
        acts = {n: N(velocity_limit_sim=None) for n in ("panda_shoulder", "panda_forearm", "gripper")}
        orig = lambda *a, **k: "prim"  # noqa: E731
        cfg = N(scene=N(robot=N(spawn=N(articulation_props=N(solver_velocity_iteration_count=0)), actuators=acts),
                        scene=N(spawn=Spawn(func=orig))),
                sim=N(physx=N(max_velocity_iteration_count=1)))
        R._stabilize_cfg(cfg)
        self.assertEqual(cfg.scene.robot.spawn.articulation_props.solver_velocity_iteration_count, 4)
        self.assertEqual(cfg.sim.physx.max_velocity_iteration_count, 4)
        self.assertEqual([acts[n].velocity_limit_sim for n in ("panda_shoulder", "panda_forearm", "gripper")],
                         [2.175, 2.61, 5.0])
        self.assertIsNot(cfg.scene.scene.spawn.func, orig)

if __name__ == "__main__":
    try:
        ok = unittest.main(verbosity=1, exit=False).result.wasSuccessful()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(0 if ok else 1)
