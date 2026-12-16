"""Offline test of the RoboLab standard service's simulator-divergence handling (issue #624; no Isaac Sim, no torch).

sim/server.py runs as the sidecar image lays it out (/srv: server.py, the shared layer's files, rcb_robolab.py), with
rcb_robolab.Session stubbed: the real Session.step and divergence guard on a fake scene whose wrist joint blows up at a
chosen control step. The module is executed up to its serve() call and its handlers are called directly:
- an ee_pose submit that diverges ends the episode (reason "simulation_error", done: all the agent is told), its submit event carries the submitted
  rows, a "divergence" event names the call, the row and the command, episode.json / final.json carry infra_error 1,
  sim_diverged and the evidence, success false although the task's term held;
- a clean episode ends "finished" with sim_diverged false and no infra_error;
- a wrist joint 0.6 rad past its limit is an excursion only: a "sim_excursion" event, episode.json sim_excursion, the
  episode ends "finished" and its success stands.

  python3 embodied_first_exam/benchmarks/robolab/test_divergence_service.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
STANDARD = HERE.parents[1] / "standard"

STUB = textwrap.dedent('''
    import importlib.util, os, sys
    import numpy as np
    _spec = importlib.util.spec_from_file_location("_rcb_real", os.environ["REAL_RCB_ROBOLAB"])
    _R = importlib.util.module_from_spec(_spec); sys.modules["_rcb_real"] = _R; _spec.loader.exec_module(_R)
    from _rcb_real import *  # noqa: F401,F403
    MAX_STEPS, SETTLE_STEPS = _R.MAX_STEPS, _R.SETTLE_STEPS
    HOME = np.array([0.0, -0.6, 0.0, -2.2, 0.0, 1.6, 0.8])

    class _A:
        def __init__(self, a): self.a = np.asarray(a)
        def __getitem__(self, k): return _A(self.a[k])
        def detach(self): return self
        def cpu(self): return self
        def numpy(self): return self.a
        def unsqueeze(self, _): return self

    class _Robot:
        class data:
            soft_joint_pos_limits = _A(np.array([[[-2.9, 2.9]] * 9]))

    class _Env:
        all_terminated = False
        def __init__(self, s): self.s = s
        def step(self, a):
            s = self.s; s.k += 1
            s.q = HOME.copy() + (np.array([0, 0, 0, 0, 0, -float(os.environ.get("BLOW_DQ", "40")), 0]) if s.k >= s.blow_at else 0)
            return None, None, None, None, None

    class Session(_R.Session):
        def __init__(self, task, instance=None, strict=False, depth=True):
            self.task, self.spec, self.seed = task, {"text": "Put the bottle in the bin."}, 0
            self.max_steps, self.blow_at, self.k = _R.MAX_STEPS, int(os.environ.get("BLOW_AT", "1000000000")), 0
            self.th = type("th", (), {"as_tensor": staticmethod(lambda a, device=None: _A(a))})
            self.device, self.arm_ids, self.robot = "cpu", list(range(7)), _Robot()
            self.env, self._recording, self._video, self.episode_done, self.n_steps = _Env(self), None, None, False, 0
            self._joint_trace, self._targets, self.q = None, np.concatenate([HOME, [0.0]]), HOME.copy()
            self.term_now, self._obs = True, None
            self.instance_sha = self.state_sha(); self.instance_exact = self.instance_matches = True
            self.kinematics_check = {"ok": True}
            self._guard_start()
        def _guard_state(self):
            q = np.concatenate([self.q, [0.0, 0.0]])
            return q, {"table": np.array([0.55, 0.0, -0.35]), "bin": np.array([0.5, 0.2, 0.05])}, np.zeros(3), {"joint_pos": q}
        def state_sha(self): return "%016x" % (abs(hash((self.n_steps if hasattr(self, "n_steps") else 0, float(self.q.sum()) if hasattr(self, "q") else 0.0))) % (1 << 63))
        def ee_pose(self): return np.array([0.5, 0.0, 0.3]) + 0.0 * self.k, np.array([0.0, 1.0, 0.0, 0.0])
        def ik_step(self, pos, quat): return self.q.copy()
        def proprio(self):
            return {"joint_pos": [float(x) for x in self.q] + [0.0], "joint_vel": [0.0] * 8, "tcp_pose": [0.5, 0, 0.3, 0, 1, 0, 0],
                    "gripper_opening": 0.08, "joint_effort": [0.0] * 7, "gripper_cmd": float(self._targets[7])}
        def camera_info(self, cams=None):
            return {c: {"intrinsic_cv": [[100, 0, 32], [0, 100, 24], [0, 0, 1]], "extrinsic_cv": np.eye(4)[:3].tolist(),
                        "cam2world_gl": np.eye(4).tolist(), "image_size": [64, 48], "mount": "static", "depth_range_m": [0.01, 10.0]}
                    for c in (cams or ["egocentric_mirrored_camera"])}
        def render_depth(self, cam): return np.zeros((48, 64), np.float32)
        def _video_frame(self): return np.zeros((48, 64, 3), np.uint8)
        def robot_spec(self): return {"arm": "franka"}
        def kinematics_spec(self): return {"ops": ["fk"]}
        def kinematics(self, req): return {}
        def save_trajectory(self, acts, path, meta=None): np.savez(path, actions=acts)
''')

ROBOLAB_STUB = textwrap.dedent('''
    import numpy as np
    def unpack_viewport_cams(obs, env_id=0): return {"egocentric_mirrored_camera": np.zeros((48, 64, 3), np.uint8)}
    def unpack_image_obs(obs, env_id=0): return {}
''')

DRIVER = textwrap.dedent('''
    import json, os, sys
    import numpy as np
    sys.path.insert(0, "/SRV")
    import rcb_limited
    rcb_limited.check_spec = lambda spec: None              # the stub's robot / kinematics spec sheets are not complete ones
    src = open("/SRV/server.py").read()
    cut = src.rindex("serve(AE.Service(")
    g = {"__name__": "server", "__file__": "/SRV/server.py"}
    exec(compile(src[:cut], "/SRV/server.py", "exec"), g)
    A = np.array([[0.558, -0.05, 0.30, 0, -0.811064, 0.584958, 0, 1], [0.558, 0.28, 0.30, 0, -0.811064, 0.584958, 0, 1]], np.float32)
    out, _ = g["do_submit"]({"type": "ee_pose", "video": "none"}, A)
    if not out["done"]:
        g["finish"]("finished")
    print("RESULT " + json.dumps({"done": out["done"], "reason": out["reason"], "E_reason": g["E"]["reason"]}))
''')


def run(blow_at, blow_dq=40.0):
    tmp = Path(tempfile.mkdtemp(prefix="rl_div_srv_"))
    try:
        srv, data = tmp / "srv", tmp / "data"
        srv.mkdir(); data.mkdir()
        shutil.copy(HERE / "sim" / "server.py", srv / "server.py")
        for f in ("rcb_limited.py", "rcb1.py", "live_video.py", "agent_end/rcb_agent_end.py", "blind.py", "blind_names.json"):
            shutil.copy(STANDARD / f, srv / Path(f).name)
        (srv / "rcb_robolab.py").write_text(STUB)
        obs = srv / "robolab" / "core" / "observations"; obs.mkdir(parents=True)
        for d in (srv / "robolab", srv / "robolab" / "core", obs):
            (d / "__init__.py").write_text("")
        (obs / "observation_utils.py").write_text(ROBOLAB_STUB)
        (srv / "instance.json").write_text(json.dumps({"task": "bbq_sauce_in_bin", "seed": 0}))
        env = {**os.environ, "RCB_DATA": str(data), "RCB_TASK": "bbq_sauce_in_bin", "RCB_INSTANCE": str(srv / "instance.json"),
               "RCB_AGENT_END": "1", "RCB_SESSION_LOG": "", "REAL_RCB_ROBOLAB": str(HERE / "rcb_robolab.py"), "BLOW_AT": str(blow_at), "BLOW_DQ": str(blow_dq),
               "PYTHONPATH": str(srv)}
        p = subprocess.run([sys.executable, "-c", DRIVER.replace("/SRV", str(srv))], env=env, capture_output=True, text=True,
                           timeout=300, cwd=str(srv))
        res = [l for l in p.stdout.splitlines() if l.startswith("RESULT ")]
        if not res:
            raise AssertionError(f"driver failed (rc {p.returncode}):\n{p.stdout[-3000:]}\n{p.stderr[-5000:]}")
        events = [json.loads(l) for l in (data / "episode.jsonl").read_text().splitlines() if l.strip()]
        return json.loads(res[0][7:]), json.loads((data / "episode.json").read_text()), \
            json.loads((data / "final.json").read_text()), events
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    fails = []

    def check(cond, what):
        if not cond:
            fails.append(what)

    r, ep, fin, ev = run(blow_at=5)
    check(r["done"] and r["reason"] == "simulation_error", f"diverged submit: {r}")
    check(ep.get("sim_diverged") is True and ep.get("infra_error") == 1 and ep.get("success") is False, f"episode.json: {ep}")
    div = ep.get("divergence") or {}
    check(div.get("kind") == "joint_limit" and div.get("control_step") == 5 and div.get("type") == "ee_pose"
          and div.get("row") == 0 and len(div.get("command") or []) == 8 and div.get("call") == 1, f"evidence: {div}")
    check(fin.get("sim_diverged") is True and fin.get("infra_error") == 1, f"final.json: {fin}")
    dv = [e for e in ev if e.get("ev") == "divergence"]
    check(len(dv) == 1 and dv[0].get("joint") == 6 and dv[0].get("row_values", [None])[0] == 0.558, f"divergence event: {dv}")
    sub = [e for e in ev if e.get("ev") == "submit"]
    check(len(sub) == 1 and len(sub[0].get("submitted") or []) == 2, f"submit event: {sub}")

    r, ep, fin, ev = run(blow_at=10**9)
    check(r["E_reason"] == "finished" and ep.get("sim_diverged") is False and not ep.get("infra_error")
          and "divergence" not in ep and ep.get("success") is True, f"clean episode: {r} {ep}")
    check(not [e for e in ev if e.get("ev") == "divergence"], "clean episode logged a divergence")
    r, ep, fin, ev = run(blow_at=5, blow_dq=1.6 + 3.76 + 0.6)   # q6 = -(3.76 + 0.6): 0.6 rad past its limit
    check(r["E_reason"] == "finished" and ep.get("sim_diverged") is False and ep.get("sim_excursion") is True
          and not ep.get("infra_error") and ep.get("success") is True, f"excursion episode: {r} {ep}")
    exc = [e for e in ev if e.get("ev") == "sim_excursion"]
    check(len(exc) == 1 and exc[0].get("joint") == 6 and exc[0].get("call") == 1, f"excursion event: {exc}")
    for f in fails:
        print("FAIL", f)
    print("OK" if not fails else f"{len(fails)} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
