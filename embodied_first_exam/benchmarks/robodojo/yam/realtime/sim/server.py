"""Sim service adapter of RoboDojo's realtime tasks (the I2RT YAM twins: tasks/robodojo/robodojo-yam-*-realtime and
-realtime-sim; files image robodojo-yam-files) (eai-standard/3.0, docs/protocol/eai-standard.md#realtime): the
simulator-specific half of the sidecar layer (rcb_service.Sim, the contract documented in rcb_service.py), for one frozen
instance, on the YAM twins' tooling rcb_robodojo.Session (yam/rcb_robodojo.py over the shared rcb_robodojo_base.py) (RoboDojo's evaluator on Isaac Lab / Isaac Sim 5.1, the
task's own checks). A `-realtime` task runs it as /srv/server.py on the shared realtime layer (`python
/srv/rcb_realtime.py`: the clock, the plan, the resets, crash recovery and the finalize are rcb_realtime.py's and
rcb_service.py's); a `-realtime-sim` task also runs it, perturbed (perturb), as the practice copy on the sidecar layer
(standard/practice/rcb_practice.py). RoboDojo's standard tasks keep their own service (sim/server.py on rcb_limited,
with /kinematics and ee_pose actions), which this file does not change.

What the agent gets: the three cameras (cam_head static, a camera on each wrist; RGB, z-depth on request) with their
calibration, the robot's proprioception (the standard service's columns), the `joint_position` action (RoboDojo's own:
per arm 6 absolute joint targets + the normalised gripper command, clipped to the limits) and POST /reset within the
task's budget (RCB_RESET_BUDGET). Nothing about objects leaves this process.

The verdict is the live episode's: RoboDojo's checks after every control step, as rcb_robodojo.END_JUDGEMENT judges an
agent-ended episode (RCB_AGENT_END=1: a success never ends the episode; a check that fails for good ends it, reason
"failed"; RoboDojo's step_lim is the step cap), judged by rcb_service on the state the episode ends in (end_judgement
"state": for a task whose earlier stages count as they happen, Session.success() already holds them).

The start: the first build is checked against the frozen instance's state hash (instance.json `state_sha`; a mismatch
raises InstanceMismatch: an infrastructure failure, nothing served). No `start_sha` is declared for resets: RoboDojo's
reset settles the scene again from where the last episode left it, so a reset's start is the frozen layout to the last
digits of a few poses, not bit for bit (rcb_robodojo.Session.reset); every episode still starts from the same layout.

Settings (environment/docker-compose.yaml): RCB_TASK, RCB_INSTANCE, RCB_DATA, RCB_RESET_BUDGET, RCB_WALL_CLOCK_S,
RCB_STEP_LIMIT (= RoboDojo's step_lim), RCB_AGENT_END=1, and in realtime mode RCB_SLOWDOWN.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["RCB_SESSION_LOG"] = ""
os.environ.setdefault("RCB_AGENT_END", "1")


def _practice_hard_exit() -> None:
    """The practice copy (RCB_PRACTICE=1, rcb_practice.py --serve) leaves at once when it closes. rcb_service raises
    SystemExit(0) from Service.poll after its practice_exit log; a normal interpreter exit then waits in Isaac Kit's
    shutdown, and the process stayed for the whole live episode with its scene (8 GB of GPU memory, about 18 GB of RAM,
    over a CPU core), slowing the live simulator beside it. os._exit ends the process without that shutdown; nothing of
    the practice copy is graded, and its record is already written. The live service (no RCB_PRACTICE) is unchanged."""
    if os.environ.get("RCB_PRACTICE") != "1":
        return
    import rcb_service
    poll = rcb_service.Service.poll

    def hard_poll(self) -> None:
        try:
            poll(self)
        except SystemExit as e:
            for stream in (sys.stdout, sys.stderr):
                try:
                    stream.flush()
                except Exception:  # noqa: BLE001
                    pass
            os._exit(e.code if isinstance(e.code, int) else 0)
    rcb_service.Service.poll = hard_poll


_practice_hard_exit()
import rcb_robodojo as M  # noqa: E402

M._B.SESSION_LOG = ""         # the sidecar's Session is not the agent's interaction log
from rcb_service import InstanceMismatch  # noqa: E402

CTRL_HZ = M.CONTROL_HZ
JOINTS = [f"joint{i}" for i in range(1, 7)]
MOUNT = {"cam_head": "static, above and behind the arm bases, looking forward and down at the table",
         "cam_left_wrist": "on the left arm's wrist (link6)", "cam_right_wrist": "on the right arm's wrist (link6)"}


PERTURB_POS_M = 0.003          # the practice copy's perturbation (perturb): at most 3 mm in x and y ...
PERTURB_ROT_DEG = 2.0          # ... at most 2 degrees about the vertical ...
PERTURB_SCALE = 0.10           # ... and mass and friction within +-10 %


def _yaw(q, deg: float) -> list:
    """The quaternion (w, x, y, z) turned by `deg` about the world's vertical axis."""
    h = np.radians(deg) / 2.0
    c, s = float(np.cos(h)), float(np.sin(h))
    w, x, y, z = (float(v) for v in q)
    return [c * w - s * z, c * x - s * y, c * y + s * x, c * z + s * w]


class RoboDojo:
    """One frozen RoboDojo instance behind the rcb_service.Sim contract (see the module docstring)."""

    def __init__(self, instance: str, task: str | None = None):
        self.I = json.load(open(instance))
        self.task = task or self.I["task"]
        self.s = M.Session(self.task, instance=self.I, strict=False, depth=True)
        if self.I.get("determinism") != "verdict" and not self.s.instance_exact:
            raise InstanceMismatch(f"the rebuilt layout's state {self.s.instance_sha} is not the frozen instance's "
                                   f"{self.I.get('state_sha')}")
        self.arms = list(M.ARMS)
        self.raw_dim = M.ACTION_DIM
        self.control_dt = 1.0 / CTRL_HZ
        self.max_control_steps = int(self.s.step_lim)          # RoboDojo's step_lim (RCB_STEP_LIMIT) for this task
        self.cameras = tuple(M.CAMERAS)
        self.depth_cameras = self.cameras
        self.rs = self.s.robot_spec()
        self.layout = [f"{a}_{j}" for a in self.arms for j in JOINTS + ["gripper"]]
        lim = []
        for a in self.arms:
            lim += [self.rs["arms"][a]["joints"][f"{a}_{j}"] for j in JOINTS] + [[0.0, 1.0]]
        self.lim = np.asarray(lim, dtype=np.float64)
        jpos = [f"{a}_{j}" for a in self.arms for j in JOINTS + ["gripper_joint"]]
        self.proprio_layout = (jpos + [f"{a}_tcp_{k}" for a in self.arms for k in ("x", "y", "z", "qw", "qx", "qy", "qz")]
                               + [f"{a}_gripper_cmd" for a in self.arms] + [f"{j}_vel" for j in jpos]
                               + [f"{a}_gripper_opening" for a in self.arms]
                               + [f"{a}_{j}_effort" for a in self.arms for j in JOINTS])
        self.cam_info = self.s.camera_info(list(self.cameras))
        self.hw = {c: list(self.s.render_frame(c).shape[:2]) for c in self.cameras}   # warms up the renderer
        self.cmd = np.asarray(self.s.hold_action(), dtype=np.float64)
        self.end_judgement = "state"
        self._orig = None                                          # perturb(): the instance's object values
        self.practice_perturbs = None    # what perturb() changed (the practice copy only; spec()'s practice.perturbs)

    # ------------------------------------------------------------------ the rcb_service.Sim contract
    def spec(self) -> dict:
        n = 14
        return {
            "simulator": "robodojo (RoboDojo's evaluator on Isaac Lab / Isaac Sim 5.1, PhysX at 250 Hz)",
            "robot": M.ROBOT_ID,
            "task_text": self.s.instruction(),
            "episode": (f"an episode ends at your POST /finish, after {self.max_control_steps} control steps (RoboDojo's step "
                        "limit for this task), when a check fails for good (e.g. a block it says must not be moved was "
                        "moved), when your time is up, or on a simulator error; a success does not end it"),
            "action_types": {"joint_position": {
                "dim": n, "layout": self.layout,
                "lower": self.lim[:, 0].round(4).tolist(), "upper": self.lim[:, 1].round(4).tolist(),
                "units": "rad for <arm>_joint1..6 (absolute targets); <arm>_gripper: RoboDojo's normalised gripper command, "
                         "1 = fully open .. 0 = closed",
                "semantics": "RoboDojo's own action, one row per 25 Hz control step: RoboDojo's controller moves each arm "
                             "from its measured joints to the row's targets over the step's 10 physics steps; rows dt apart "
                             "(a multiple of control_dt), `linear` (default: a straight line from the targets in force) or "
                             "`hold`; out-of-limit values are clipped and reported (meta clipped)"}},
            "cameras": {c: {"hw": self.hw[c], "mounted": MOUNT[c], "intrinsic_cv": self.cam_info[c]["intrinsic_cv"],
                            "extrinsic_cv": self.cam_info[c]["extrinsic_cv"], "cam2world_gl": self.cam_info[c]["cam2world_gl"],
                            "mount": self.cam_info[c]["mount"]} for c in self.cameras},
            "proprio_groups": {
                "joint_pos": [0, 14, "measured joint positions: left joint1..6 (rad), left gripper joint (m), right "
                                     "joint1..6, right gripper joint"],
                "tcp_pose": [14, 14, "measured link6 (flange) poses: left then right, each x y z (m) + quaternion wxyz, "
                                     "world frame"],
                "gripper_cmd": [28, 2, "the gripper commands in force (0..1): left, right"],
                "joint_vel": [30, 14, "measured joint velocities, the joints of joint_pos"],
                "gripper_opening": [44, 2, "the measured gripper opening, 0..1 (1 = fully open, 0 = closed on nothing); "
                                           "a gripper closed on something stops above 0"],
                "joint_effort": [46, 12, "applied torques of left joint1..6 then right joint1..6 (N m)"]},
            "static": {},
            "world": {"frame": "RoboDojo's scene frame: x to the right as seen from behind the arms, y forward from the arm "
                               "bases towards the far side of the table, z up; the arm bases are in robot_spec.arms",
                      "up": "+z", "units": {"length": "m", "angle": "rad", "time": "s"}, "quaternion_order": "wxyz",
                      "camera_axes": "intrinsic_cv / extrinsic_cv: OpenCV camera axes (x right, y down, z forward); "
                                     "cam2world_gl: OpenGL axes"},
            "robot_spec": self.rs,
            "depth": {"cameras": list(self.depth_cameras), "units": "z-depth in metres along the optical axis, pixel for "
                      "pixel with the camera's image; 0 = no reading"},
            **({"practice": {"perturbs": list(self.practice_perturbs)}} if self.practice_perturbs else {}),
        }

    def interpolable(self, typ: str) -> bool:
        return True

    def images(self, cameras: list[str], depth: bool) -> tuple[dict, dict]:
        rgb = {c: self.s.render_frame(c) for c in cameras}        # one render of every camera per control step (cached)
        dep = {c: self.s.render_depth(c) for c in cameras} if depth else {}
        return rgb, dep

    def proprio(self) -> np.ndarray:
        P = self.s.proprio()
        return np.array(P["joint_pos"] + P["tcp_pose"] + P["gripper_cmd"] + P["joint_vel"] + P["gripper_opening"]
                        + P["joint_effort"], dtype=np.float32)

    def clip(self, typ: str, rows: np.ndarray) -> tuple[np.ndarray, list]:
        rows = np.asarray(rows, dtype=np.float64)
        out = np.clip(rows, self.lim[:, 0], self.lim[:, 1])
        report = [{"row": int(i), "index": int(j), "reason": f"{self.layout[j]} limit [{self.lim[j, 0]:.4f},{self.lim[j, 1]:.4f}]"}
                  for i, j in np.argwhere(out != rows)]
        return out, report

    def to_sim(self, typ: str, row: np.ndarray) -> np.ndarray:
        return np.asarray(row, dtype=np.float64)                  # clipped already: Session.step executes it (as float32)

    def command(self, typ: str) -> np.ndarray:
        return self.cmd

    def hold(self) -> tuple[str, np.ndarray]:
        return "joint_position", self.cmd

    def step(self, row: np.ndarray) -> tuple[bool, bool, dict]:
        over = self.s.step(row)
        self.cmd = np.asarray(row, dtype=np.float64).astype(np.float32).astype(np.float64)
        if over:
            if self.s.end_reason() == "step_guard":               # RoboDojo's step limit: judged as it stands
                return True, bool(self.s.success()), {"step_cap": True, "why": "step_limit"}
            return True, False, {"why": "a check failed for good"}
        return False, bool(self.s.success()), {}

    def reset(self) -> None:
        self.s.reset()
        self.cmd = np.asarray(self.s.hold_action(), dtype=np.float64)

    def state_sha(self) -> str:
        return self.s.state_sha()

    # ------------------------------------------------------------------ the practice copy (a -realtime-sim task)
    def perturb(self, seed: int) -> dict:
        """The practice copy's scene, off the frozen instance by a small, physically valid amount (standard/practice/
        rcb_practice.py; never called on a graded scene): every movable (rigid) object's start position moves by at most
        PERTURB_POS_M in x and y and its start heading by at most PERTURB_ROT_DEG about the vertical, and its mass and its
        static and dynamic friction are scaled within +-PERTURB_SCALE, from the instance's values, the same for a seed at
        every call; then the scene is reset onto them (RoboDojo's reset puts each object at its start pose and settles)."""
        rng = np.random.default_rng(np.random.SeedSequence([int(seed), 0x9A7C]))
        objs = self._rigid_objects()
        if self._orig is None:                                     # the instance's own values, kept from the first call
            self._orig = {lbl: {"pos": [float(v) for v in o.default_pos], "ori": [float(v) for v in o.default_ori],
                                "mass": float(o.get_mass()),
                                "static_friction": float(o.physics_material.get_static_friction()),
                                "dynamic_friction": float(o.physics_material.get_dynamic_friction())}
                          for lbl, o in objs.items()}
        out = {}
        for lbl in sorted(objs):
            o, b = objs[lbl], self._orig[lbl]
            dx, dy = (float(v) for v in rng.uniform(-PERTURB_POS_M, PERTURB_POS_M, 2))
            dyaw = float(rng.uniform(-PERTURB_ROT_DEG, PERTURB_ROT_DEG))
            f = {k: float(rng.uniform(1.0 - PERTURB_SCALE, 1.0 + PERTURB_SCALE)) for k in ("mass", "static_friction", "dynamic_friction")}
            pos = [b["pos"][0] + dx, b["pos"][1] + dy, b["pos"][2]]
            ori = _yaw(b["ori"], dyaw)
            o.default_pos, o.default_ori = tuple(pos), tuple(ori)
            o.set_mass(b["mass"] * f["mass"])
            o.physics_material.set_static_friction(b["static_friction"] * f["static_friction"])
            o.physics_material.set_dynamic_friction(b["dynamic_friction"] * f["dynamic_friction"])
            out[lbl] = {"dx_m": round(dx, 6), "dy_m": round(dy, 6), "dyaw_deg": round(dyaw, 4),
                        **{k: round(b[k] * f[k], 6) for k in f}}
        self.s._pristine = False                                   # a real reset, onto the perturbed start
        self.reset()
        self.practice_perturbs = ["friction", "heading", "mass", "position"] if out else None
        if not out:
            return None
        return {"objects": out, "pos_m": PERTURB_POS_M, "rot_deg": PERTURB_ROT_DEG, "scale": PERTURB_SCALE,
                "categories": list(self.practice_perturbs)}

    def _rigid_objects(self) -> dict:
        """The scene's movable objects by label: RoboDojo's rigid objects (the layout's "Rigid" entries)."""
        sm, lm = self.s.env.scene_manager, self.s.env.scene_manager.layout_manager
        rigid = sm._rigid_and_dynamic_objects[0]
        out = {}
        for cat, items in sorted((self.s.layout_data.get("Rigid") or {}).items()):
            for it in items if isinstance(items, list) else []:
                lbl = isinstance(it, dict) and it.get("label")
                if lbl:
                    o = rigid.get(lm.get_instance_name(0, lbl))
                    if o is not None and hasattr(o, "physics_material"):
                        out[str(lbl)] = o
        return out

    def save_trajectory(self, rows: np.ndarray, path: str, meta: dict) -> None:
        self.s.save_trajectory(np.asarray(rows, dtype=np.float32), path, meta)

    def render_video(self, rows: np.ndarray, path: str) -> None:
        from PIL import Image
        self.s.render_video(np.asarray(rows, dtype=np.float64), path, every=2, fps=12)
        Image.fromarray(self.s.render_frame("cam_head")).save(os.path.splitext(path)[0] + ".last.png")


def build() -> RoboDojo:
    env = os.environ.get
    return RoboDojo(env("RCB_INSTANCE", os.path.join(HERE, "instance.json")), env("RCB_TASK") or None)

