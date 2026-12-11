"""Sidecar-layer adapter of the IKEA MuJoCo tasks (eai-standard/3.0): the simulator-specific half of the `-realtime`
(and `-realtime-sim` practice) services. A realtime task runs the shared realtime layer (`python /srv/rcb_realtime.py`,
which imports this module and calls build(); docs/protocol/eai-standard.md#realtime); the same adapter behind
`rcb_service.main(build)` (`python /srv/server.py`) is the pausable practice copy.

The simulator is the standard twin's: rcb_ikea.Session on the frozen scene (MuJoCo 3.14.0 on the CPU, float64; one
control step = the row applied for rcb_ikea.SUBSTEPS physics steps of the scene, its mechanism and its success monitor
included), the camera rig of ikea_rig.py, RGB from Nyx (ikea_nyx.NyxRig, a render process of its own), depth from
MuJoCo's raster. The standard service (benchmarks/roboarc/ikea/sim/server.py, on rcb_limited.py) is the reference for
every rule below; this adapter keeps its semantics on the rcb_service.Sim contract:

- Frame. The agent-facing frame is the robot frame: origin at the LEFT arm's base link on its mounting, that link's axes
  (+z up), called the world frame in every text the agent sees. Every pose given (proprio TCP poses, camera calibration,
  robot_spec.base) is in it; no position of the scene leaves this process.
- Action. `joint_position` only: the scene's actuators (per arm its arm joints, then its gripper), clipped to their
  control ranges; each limited target (rcb_ikea's speed table: the arm joints) moves at most its limit per control step
  from the target applied on the previous step (rcb_ikea.Session.applied(), the one rule of every mode and of the
  privileged grader): a plan that asks for more is followed as fast as that, so the robot runs behind it. A sim row (the
  journal, the trajectory) is the targets the step applied, so the Session's own clamp leaves it unchanged and a replay
  of the trajectory runs exactly what ran. No /kinematics in realtime: spec()["kinematics"] gives the facts.
- Cameras (the rig's: top, left_wrist, right_wrist in ikea365) and proprioception: the standard service's.
- Episode. Agent-ended (docs/protocol/eai-standard.md "Agent-ended episodes"). Success is never shown and never ends the
  episode. A simulator breakdown (rcb_ikea.Validity: a non-finite state, a MuJoCo BADQACC / BADQPOS / BADQVEL warning, a
  part contact deeper than BREAKDOWN_DEPTH_M), checked after every control step, ends it at once (#575 F1). Forced (an
  arm joint drive at FORCING_FRACTION of its force limit or more while the robot presses on a part with FORCING_PRESS_N
  or more, within FORCING_WINDOW_S before it): reason "failed", why "sim_breakdown", the agent's 0. Unforced: step()
  info "infra" = "simulator_instability", which the shared service classifies: infrastructure before the agent's first
  command of the episode, after it the agent's 0 held for review. IKEA has no review events of its own. At an end-state
  end (finish, timeout, step cap) the grader's rule (rcb_ikea.Session.final_check()) is run on the live simulator after
  the agent is gone: status() at the end (success.py AND released AND at rest AND no breakdown), then the last targets
  held SETTLE_S more and status() again; both must hold. end_window_steps is that hold (0 when the end state already
  fails: a 0 at once); step() reports the success only at its last step, the one the service judges (status() only
  there: success.py's support probe simulates on a copy and takes seconds on an assembled scene).
- Instance check: build() checks the scene against runtime_binding.json (its files, the initial-state hash, the
  actuators, the runtime), else InstanceMismatch (infrastructure). start_sha is the frozen start's state hash, so a
  reset that does not bring it back is refused.
- reset(): back to the frozen start in place: Session.set_state() of the start state (MuJoCo state, the mechanism's
  record, the recorded rows, the validity monitor, the warning counters) plus the mechanism's model fields (eq_data),
  without rebuilding the model (Session.reset() would build a new model the camera rig and the render process do not
  know); the state hash is checked by the service (start_sha).
- perturb(seed): the practice copy's perturbation (realtime-sim; never the live scene): see perturb().

Settings: RCB_TASK, RCB_BINDING (runtime_binding.json), RCB_RIG (rig.json), RCB_TEXTS (task_text.json), RCB_DATA,
RCB_RESET_BUDGET, RCB_WALL_CLOCK_S (rcb_service), RCB_SLOWDOWN (rcb_realtime), RCB_RENDER (nyx | egl: MuJoCo's raster
RGB, tests only), RCB_MAX_STEPS (the runaway guard).
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mujoco  # noqa: E402
import rcb_ikea as R  # noqa: E402
import ikea_rig  # noqa: E402

MAX_STEPS = int(os.environ.get("RCB_MAX_STEPS") or 4_320_000)   # the runaway guard: 3 h of robot time at 400 Hz
VIDEO_FPS = 10                   # the episode video (render_video): frames per second of robot time
VIDEO_CAMERA = os.environ.get("RCB_LIVE_CAMERA", "top")
# perturb(): the practice copy's magnitudes (coordinator decision 2026-12-10, as RoboARC's puzzle bases)
PERTURB_XY_M = 0.003             # each rigid group's start: uniform in +-3 mm along x and y
PERTURB_YAW_RAD = math.radians(2.0)   # and +-2 deg about the vertical through its centre (at most 3 mm of arc)
PERTURB_SCALE = 0.10             # its masses (and inertias) and sliding friction: x U(0.9, 1.1)
PERTURB_MAX_NEW_DEPTH_M = 0.0005  # a moved start may not push any contact more than 0.5 mm deeper than the frozen one
PERTURB_MAX_EQ_M = 0.0001        # ... nor open an equality constraint more than 0.1 mm
# Breakdowns (#575 F1, RoboARC's forcing rule): a breakdown within FORCING_WINDOW_S after an arm was forcing (an arm
# joint drive at FORCING_FRACTION of its force limit or more while the robot presses on a part with FORCING_PRESS_N or
# more) is forced: the agent's failure. Any other breakdown is an unforced simulator instability, reported to the
# service as infra (infrastructure before the agent's first command of the episode, the agent's 0 held for review
# after it).
FORCING_FRACTION = 0.95
FORCING_PRESS_N = 20.0
FORCING_WINDOW_S = 0.25
SIMULATOR_INSTABILITY = "simulator_instability"


def _quat(xmat) -> np.ndarray:
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(xmat, dtype=np.float64).reshape(9))
    return q


def _qmul(a, b) -> np.ndarray:
    q = np.zeros(4)
    mujoco.mju_mulQuat(q, np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64))
    return q


def _r(a, n=8) -> list:
    return [[round(float(v), n) for v in row] for row in np.asarray(a, dtype=np.float64)]


class Ikea:
    """One frozen IKEA scene behind the rcb_service.Sim contract (see the module docstring)."""

    def __init__(self, task: str, binding: dict, rig_spec: dict, texts: dict):
        from rcb_service import InstanceMismatch
        self.task = task
        files = R.scene_files(os.path.join(R.SCENES_ROOT, task))
        self.s = s = R.Session(task)
        m, d = self.m, self.d = s.model, s.data
        runtime = {"mujoco": mujoco.__version__, "numpy": np.__version__, "python": sys.version.split()[0]}
        sha = s.state_sha()
        bad = [k for k, ok in (("scene_files", files == binding["scene_files"]),
                               ("initial_state_sha256", sha == binding["initial_state_sha256"]),
                               ("nu", s.nu == int(binding["nu"])), ("actuators", s.actuators == binding["actuators"]),
                               ("runtime", runtime == binding["runtime"])) if not ok]
        if bad:
            raise InstanceMismatch(f"the scene or runtime is not the bound one: {', '.join(bad)}")
        self.control_dt = float(s.control_dt)
        self.ctrl_hz = 1.0 / self.control_dt
        self.max_control_steps = MAX_STEPS
        self.raw_dim = self.nu = int(s.nu)
        self._robot(m, d)
        self.rig = ikea_rig.Rig(m, rig_spec)
        self.rig.update(d)
        self.rig.depth(self.rig.names[0])          # MuJoCo's EGL raster now: a host without EGL fails at start-up
        self.cameras = self.depth_cameras = tuple(self.rig.names)
        self.nyx = None
        render = os.environ.get("RCB_RENDER", "nyx")
        if render not in ("nyx", "egl"):
            raise RuntimeError(f"RCB_RENDER must be nyx or egl, not {render!r}")
        if render == "nyx":
            import ikea_nyx
            log = os.path.join(os.environ.get("RCB_DATA", "/data"), "nyx.log")
            self.nyx = ikea_nyx.NyxRig(m, self.rig, rig_spec, tempfile.mkdtemp(prefix="ikea_nyx_"), log_path=log)
        self.texts = texts
        self._spec = self._make_spec()
        self.cmd = np.array(d.ctrl, dtype=np.float64)
        self._snap = mujoco.MjData(m)              # status() evaluation snapshot (restored bit-exactly)
        self._st0 = s.get_state()                  # the frozen start (reset)
        self._eq0 = m.eq_data.copy()
        self.start_sha = sha
        self._frames: dict = {}
        self._window = 0                         # control steps of the end window still to run (0: none open)
        self._end_status: dict | None = None
        self._settled_status: dict | None = None
        self.perturbation: dict | None = None
        self.perturbation_record: dict | None = None   # perturb()'s record (the practice copy only; spec()["practice"])
        # forcing (FORCING_FRACTION, FORCING_WINDOW_S): the arm joint drives (not the grippers: a firm grasp is not
        # forcing) and their force limits
        self._arm_act = np.array([i for i, a in enumerate(s.actuators) if not a.endswith("gripper")], dtype=int)
        frc = np.abs(np.asarray(m.actuator_forcerange, dtype=np.float64)[self._arm_act]).max(axis=1)
        self._arm_cap = FORCING_FRACTION * frc
        self._arm_cap[~np.asarray(m.actuator_forcelimited, dtype=bool)[self._arm_act]] = np.inf
        self._forcing_window = int(round(FORCING_WINDOW_S / self.control_dt))
        self._forcing_step: int | None = None
        self._breakdown_forced: bool | None = None

    # ------------------------------------------------------------------ the robot, from the model (standard service)
    def _robot(self, m, d) -> None:
        s = self.s
        act = self.act = list(s.actuators)
        sep = self.sep = act[0][len("left")] if act and act[0].startswith("left") else "_"
        self.arms = ["left", "right"]
        lim = [[float(m.actuator_ctrlrange[i, 0]), float(m.actuator_ctrlrange[i, 1])] if m.actuator_ctrllimited[i] else None
               for i in range(self.nu)]
        self.act_lim = lim
        self.lo = np.array([l[0] if l else -np.inf for l in lim])
        self.hi = np.array([l[1] if l else np.inf for l in lim])
        self.grip, self.arm_joints, self.fingers = {}, {}, {}
        for a in self.arms:
            idx = [i for i, n in enumerate(act) if n.startswith(a + sep)]
            g = [i for i in idx if m.actuator_trntype[i] == mujoco.mjtTrn.mjTRN_TENDON or "gripper" in act[i]]
            assert len(g) == 1, (a, g)
            self.grip[a] = g[0]
            self.arm_joints[a] = [int(m.actuator_trnid[i, 0]) for i in idx if i != g[0]]
            self.fingers[a] = [j for j in range(m.njnt) if m.joint(j).name.startswith(a + sep)
                               and m.jnt_type[j] == mujoco.mjtJoint.mjJNT_SLIDE]
        self.step_limit = np.asarray(s.step_limit, dtype=np.float64)
        self.lim_cols = np.flatnonzero(np.isfinite(self.step_limit))
        arm_act = {a: {act[i].split(sep, 1)[1] for i in range(self.nu) if act[i].startswith(a + sep) and i != self.grip[a]}
                   for a in self.arms}
        kinds = [k for k, t in R.JOINT_SPEED_LIMITS_RAD_S.items() if set(t) == arm_act["left"] == arm_act["right"]]
        assert len(kinds) == 1, ("the robot kind from the arm actuators", arm_act)
        self.kind = kinds[0]
        tcp, ee, base = {"panda": ("tcp", "hand", "link0"), "viperx": ("gripper", "gripper_link", "base_link"),
                         "yam": ("tcp", "link_6", "arm")}[self.kind]
        self.tcp = {a: f"{a}{sep}{tcp}" for a in self.arms}
        self.ee = {a: f"{a}{sep}{ee}" for a in self.arms}
        self.base = {a: f"{a}{sep}{base}" for a in self.arms}
        self.jn = [m.joint(j).name for a in self.arms for j in self.arm_joints[a]]
        self.qadr = np.array([m.jnt_qposadr[j] for a in self.arms for j in self.arm_joints[a]])
        self.vadr = np.array([m.jnt_dofadr[j] for a in self.arms for j in self.arm_joints[a]])
        self.jlim = [[float(m.jnt_range[j, 0]), float(m.jnt_range[j, 1])] if m.jnt_limited[j] else None
                     for a in self.arms for j in self.arm_joints[a]]
        self.site_id = {self.tcp[a]: m.site(self.tcp[a]).id for a in self.arms}
        root = m.body(self.base["left"]).id
        assert int(m.body_parentid[root]) == 0 and int(m.body_dofnum[root]) == 0, "the left base link is fixed"
        T = np.eye(4)
        T[:3, :3] = np.asarray(d.xmat[root]).reshape(3, 3)
        T[:3, 3] = d.xpos[root]
        self.T_WR = T                                                  # robot -> world
        self.T_RW = np.eye(4)
        self.T_RW[:3, :3] = T[:3, :3].T
        self.T_RW[:3, 3] = -T[:3, :3].T @ T[:3, 3]
        self.Q_RW = _quat(T[:3, :3]) * np.array([1.0, -1.0, -1.0, -1.0])
        nj = len(self.jn)
        self.proprio_layout = (list(self.jn) + [f"{n}_vel" for n in self.jn]
                               + [f"{a}{sep}gripper_opening_m" for a in self.arms]
                               + [f"{self.tcp[a]}_{k}" for a in self.arms for k in ("x", "y", "z", "qw", "qx", "qy", "qz")]
                               + [f"{n}_cmd" for n in act] + [f"{n}_effort" for n in act])
        assert len(self.proprio_layout) == 2 * nj + 16 + 2 * self.nu

    def to_robot(self, pose) -> np.ndarray:
        p = np.asarray(pose, dtype=np.float64).reshape(7)
        return np.concatenate([self.T_RW[:3, :3] @ p[:3] + self.T_RW[:3, 3], _qmul(self.Q_RW, p[3:])])

    def _link_pose(self, name) -> np.ndarray:
        d = self.d
        if name in self.site_id:
            i = self.site_id[name]
            return np.concatenate([d.site_xpos[i], _quat(d.site_xmat[i])])
        b = self.m.body(name).id
        return np.concatenate([d.xpos[b], d.xquat[b]])

    def _ext_to_robot(self, E34) -> np.ndarray:
        Ex = np.eye(4)
        Ex[:3] = np.asarray(E34, dtype=np.float64)
        return (Ex @ self.T_WR)[:3]

    # ------------------------------------------------------------------ spec
    def _make_spec(self) -> dict:
        m, s, A, sep = self.m, self.s, self.arms, self.sep
        nj = len(self.jn)
        speed = self.step_limit / self.control_dt
        groups: dict = {}
        for c in self.lim_cols:
            if self.act[c].startswith("left" + sep):
                groups.setdefault(float(speed[c]), []).append(self.act[c].split(sep, 1)[1])
        speed_words = "; ".join(f"{', '.join(n)}: at most {v * self.control_dt:g} rad per control step ({v:g} rad/s)"
                                for v, n in groups.items()) + " (the same for both arms)"
        if self.kind == "yam":
            grip_words = (f"I2RT linear_4310 parallel gripper: finger rail position target, 0 m = closed (pads touching) "
                          f".. 0.04695 m = open; one drive moves one finger (force limit "
                          f"{float(m.actuator_forcerange[self.grip['left'], 1]):g} N), the other finger follows it")
            arm_words = "6 joint position targets (rad) per arm: joint1, joint2, joint3, joint4, joint5, joint6"
            opening = " (0 = pads touching, 0.0939 = fully open: each finger's rail travel, 0 .. 0.04695 m)"
            robot = "dual I2RT YAM (MuJoCo Menagerie i2rt_yam) with linear_4310 grippers"
        elif self.kind == "panda":
            grip_words = ("Menagerie Panda hand, tendon-coupled fingers: command 0 = closed .. 255 = open (the hand "
                          "squeezes at its tendon force limit, about 70 N per finger, at any width when commanded 0)")
            arm_words = "7 joint position targets (rad) per arm (joint7 is not limited)"
            opening = " (0 = closed, 0.08 = fully open)"
            robot = "dual Franka Panda (MuJoCo Menagerie) with Panda hands"
        else:
            grip_words = "ViperX parallel gripper: finger rail position target, 0.002 m = closed .. 0.037 m = open"
            arm_words = ("6 joint position targets (rad) per arm: waist, shoulder, elbow, forearm_roll, wrist_angle, "
                         "wrist_rotate (not limited)")
            opening = " (finger rail travel)"
            robot = "dual ViperX 300 s (MuJoCo Menagerie ALOHA)"
        world_frame = (f"the world frame: origin at the left arm's base link ({self.base['left']}) on its mounting, +z "
                       "up, x along that arm's forward direction; no positions of the scene are given; every pose and "
                       "camera extrinsic of this service is in it (robot_spec.base: the left base link is its origin, the "
                       "right base's pose in it is the rig's fixed geometry)")
        r_spec = {
            "name": robot, "arms": A,
            "base": {a: {"link": self.base[a], "type": "fixed",
                         "pose": [round(float(v), 6) for v in self.to_robot(self._link_pose(self.base[a]))],
                         "note": "x y z qw qx qy qz in the world frame (spec world.frame)"
                                 + ("; the origin" if a == "left" else "; the rig's fixed geometry")} for a in A},
            "joints": {a: [m.joint(j).name for j in self.arm_joints[a]] for a in A},
            "grippers": {a: {"actuator": self.act[self.grip[a]], "command": grip_words, "limits": self.act_lim[self.grip[a]],
                             "finger_joints": [m.joint(j).name for j in self.fingers[a]]} for a in A},
            "tcp": {a: {"site": self.tcp[a], "note": "between the fingertips; the proprio tcp_pose"} for a in A},
            "ee_link": {a: self.ee[a] for a in A},
            "controller": {"type": "MuJoCo position actuators (the scene's own gains and force limits) tracking the "
                                   "commanded targets",
                           "speed_limit_per_s": {self.act[c]: float(speed[c]) for c in self.lim_cols},
                           "step_limit_per_control_step": {self.act[c]: float(self.step_limit[c]) for c in self.lim_cols},
                           "speed_rule": f"each limited target moves {speed_words}; clamp, not fail"},
        }
        k_spec = {"joint_names": list(self.jn), "frame": "world", "quaternion_order": "wxyz",
                  "tcp_frames": [self.tcp[a] for a in A], "ee_frames": [self.ee[a] for a in A],
                  "joint_limits": {n: l for n, l in zip(self.jn, self.jlim)},
                  "note": "facts only: this service has no kinematics endpoint; the robot's joints, limits and frames "
                          "(robot_spec) and the proprio tcp_pose of every state"}
        cams = {}
        self.rig.update(self.d)
        for c in self.cameras:
            info = self.rig.mount_info(c)
            if info["type"] == "static":
                info["extrinsic_cv"] = _r(self._ext_to_robot(info["extrinsic_cv"]))
                info["note"] = "world (spec world.frame) -> camera, OpenCV axes; the camera does not move"
            cams[c] = {"hw": [self.rig.H, self.rig.W], "resolution": [self.rig.W, self.rig.H],
                       "mounted": "static" if info["type"] == "static" else f"on the robot link {info['parent_link']}",
                       "intrinsic_cv": self.rig.intrinsic_cv(c), "fovy_deg": self.rig.fovy(c), "mount": info,
                       "depth_range_m": [round(self.rig.near, 4), round(self.rig.far, 1)],
                       "rgb_renderer": ("Nyx path tracer (RoboARC's renderer and look)" if self.nyx is not None
                                        else "MuJoCo raster (EGL)")}
        settle = R.SETTLE_S
        return {
            "simulator": "mujoco 3.14.0 (CPU, float64; the scene's own runtime and mechanism)", "robot": robot,
            "task_text": self.texts["task_text"], "control_hz": self.ctrl_hz, "physics_substeps": int(R.SUBSTEPS),
            "physics_dt": float(s.timestep),
            "episode": ("an episode ends when you call POST /finish, when your time is up, after "
                        f"{self.max_control_steps} control steps (a technical cap), on a simulator breakdown (no success: "
                        "a non-finite state, a MuJoCo BADQACC / BADQPOS / BADQVEL warning, a part contact deeper than "
                        f"{R.BREAKDOWN_DEPTH_M * 1000:g} mm) or on a simulator error. Reaching the goal does not end it and "
                        "is not shown. At finish, at the end of your session and at the cap it is judged as it stands: "
                        "the task's success requirements AND the terminal rules (no robot link touches any part, every "
                        f"part at rest: at most {R.REST_LIN_M_S:g} m/s and {R.REST_ANG_RAD_S:g} rad/s, no simulator "
                        f"breakdown), then the same again after your last targets are held {settle:g} s more"),
            "action_types": {"joint_position": {
                "dim": self.nu, "layout": self.act,
                "units": f"per arm (left{sep}, then right{sep}): {arm_words}; then the gripper command ({grip_words})",
                "limits": {n: l for n, l in zip(self.act, self.act_lim)},
                "step_limit_per_control_step": {self.act[c]: float(self.step_limit[c]) for c in self.lim_cols},
                "semantics": (f"absolute actuator targets, one control step = {self.control_dt * 1000:g} ms "
                              f"({self.ctrl_hz:g} Hz: the row is applied for {R.SUBSTEPS} physics steps of "
                              f"{s.timestep * 1000:g} ms). Rows are `dt` apart (a multiple of {self.control_dt:g} s), "
                              "`linear` (every target, the gripper's too, interpolated per control step) or `hold`. "
                              "Out-of-limit values are clipped to the actuator's control range and reported; null limits "
                              f"are never clipped. Speed rule (the robot's real limits; clamp, not fail): {speed_words}; a "
                              "plan that asks for more is followed as fast as that, so the robot runs behind it. The "
                              "position servos track the targets")}},
            "cameras": cams,
            "proprio_groups": {
                "joint_pos": [0, nj, "measured arm joint positions (rad), left arm then right arm (kinematics.joint_names)"],
                "joint_vel": [nj, nj, "measured arm joint velocities (rad/s), same order"],
                "gripper_opening": [2 * nj, 2, "measured opening of each gripper (m): the sum of its two finger joint "
                                               f"positions{opening}; a gripper closed on something stops above 0"],
                "tcp_pose": [2 * nj + 2, 14, f"measured tool-frame pose per arm (sites {self.tcp['left']}, "
                                             f"{self.tcp['right']}: between the fingertips): x y z (m) + qw qx qy qz, world "
                                             "frame (spec world.frame)"],
                "joint_cmd": [2 * nj + 16, self.nu, "the actuator targets being applied (the joint_position layout: the "
                                                    "last control step's, clipped and speed-limited)"],
                "joint_effort": [2 * nj + 16 + self.nu, self.nu, "the force of each actuator (N m for the arm joints; the "
                                                                 "gripper actuator's force): rises when the arm pushes "
                                                                 "against something"]},
            "static": {},
            "world": {"frame": world_frame, "up": "+z", "units": {"length": "m", "angle": "rad", "time": "s"},
                      "quaternion_order": "wxyz",
                      "camera_axes": "intrinsic_cv / extrinsic_cv: OpenCV camera axes (x right, y down, z forward); "
                                     "cam2world_gl: OpenGL axes (x right, y up, z backward)"},
            "robot_spec": r_spec, "kinematics": k_spec,
            "depth": {"cameras": list(self.depth_cameras), "kind": "z-depth", "unit": "m", "invalid": 0,
                      "source": "MuJoCo's OpenGL depth buffer at the same camera and pixels as the RGB (the RGB is "
                                "Nyx's; distance along the optical axis)"},
        }

    # ------------------------------------------------------------------ the rcb_service.Sim contract
    def spec(self) -> dict:
        rec = self.perturbation_record
        if rec is None:
            return self._spec
        # the practice copy: what perturb() changed
        return {**self._spec, "practice": {"perturbs": list(rec["categories"])}}

    def interpolable(self, typ: str) -> bool:
        return True

    def images(self, cameras: list[str], depth: bool) -> tuple[dict, dict]:
        now = len(self.s.rows)
        self.rig.update(self.d, key=(now, id(self._st0), self.d.time))
        todo = [c for c in cameras if self._frames.get(c, (None,))[0] != (now, self.d.time)]
        if todo:
            new = self.nyx.render(self.rig.kd, todo) if self.nyx is not None else {c: self.rig.rgb(c) for c in todo}
            for c, img in new.items():
                self._frames[c] = ((now, self.d.time), np.ascontiguousarray(np.asarray(img)[..., :3]))
        rgb = {c: self._frames[c][1] for c in cameras}
        return rgb, ({c: self.rig.depth(c) for c in cameras} if depth else {})

    def proprio(self) -> np.ndarray:
        d, m = self.d, self.m
        tcp = [self.to_robot(self._link_pose(self.tcp[a])) for a in self.arms]
        grip = [float(sum(d.qpos[m.jnt_qposadr[j]] for j in self.fingers[a])) for a in self.arms]
        return np.concatenate([d.qpos[self.qadr], d.qvel[self.vadr], grip, *tcp, d.ctrl, d.actuator_force]).astype(np.float32)

    def clip(self, typ: str, rows: np.ndarray) -> tuple[np.ndarray, list]:
        rows = np.asarray(rows, dtype=np.float64)
        out = np.clip(rows, self.lo, self.hi)
        report = [{"row": int(i), "index": int(j), "reason": f"{self.act[j]} limit [{self.lo[j]:g}, {self.hi[j]:g}]"}
                  for i, j in np.argwhere(out != rows)[:200]]
        return out, report

    def to_sim(self, typ: str, row: np.ndarray) -> np.ndarray:
        """The agent's row of this control step -> the targets it applies (rcb_ikea.Session.applied(): clipped, each
        limited target at most its step from the previous step's target). Also the row in force from now on."""
        row = np.asarray(row, dtype=np.float64)
        self.cmd = row.copy()
        return np.asarray(self.s.applied(row), dtype=np.float64).copy()

    def command(self, typ: str) -> np.ndarray:
        return self.cmd

    def hold(self) -> tuple[str, np.ndarray]:
        return "joint_position", self.cmd

    def _status(self) -> dict:
        """rcb_ikea.Session.status() on the current state, side-effect free: the live data and the mechanism's model
        fields are restored bit-exactly afterwards (as the standard service's verdict())."""
        m, d = self.m, self.d
        mujoco.mj_copyData(self._snap, m, d)
        eqd = m.eq_data.copy()
        try:
            return self.s.status()
        finally:
            mujoco.mj_copyData(d, m, self._snap)
            m.eq_data[:] = eqd

    def step(self, row: np.ndarray) -> tuple[bool, bool, dict]:
        s = self.s
        s.step(np.asarray(row, dtype=np.float64))
        f = np.abs(self.d.actuator_force[self._arm_act])
        if (f >= self._arm_cap).any() and self._press_n() >= FORCING_PRESS_N:
            self._forcing_step = len(s.rows)          # an arm forcing a part: a breakdown soon after it is forced
        if s.validity.breakdown is not None:
            self._breakdown_forced = (self._forcing_step is not None
                                      and len(s.rows) - self._forcing_step <= self._forcing_window)
            if self._breakdown_forced:
                return True, False, {"why": "sim_breakdown"}
            # unforced: reported, not classified (sidecar/rcb_service.py: infrastructure before the agent's first
            # command of the episode, the agent's 0 held for review after it)
            return True, False, {"why": "sim_breakdown", "infra": SIMULATOR_INSTABILITY}
        if self._window:
            self._window -= 1
            if self._window:
                return False, False, {}
            st = self._status()                  # the window's last step: the one rcb_service judges
            self._settled_status = st
            return False, bool(self._end_status and self._end_status["success"] and st["success"]), {}
        return False, False, {}

    def _press_n(self) -> float:
        """The largest normal force of a robot-part contact now (N)."""
        m, d, v = self.m, self.d, self.s.validity
        n = int(d.ncon)
        if not n:
            return 0.0
        c = d.contact
        b1, b2 = v.geom_body[c.geom1[:n]], v.geom_body[c.geom2[:n]]
        sel = np.flatnonzero((v.is_robot[b1] & v.is_part[b2]) | (v.is_part[b1] & v.is_robot[b2]))
        f, out = np.zeros(6), 0.0
        for i in sel:
            mujoco.mj_contactForce(m, d, int(i), f)
            out = max(out, abs(float(f[0])))
        return out

    @property
    def end_window_steps(self) -> int:
        """The grader's settle hold at an end-state end (rcb_service._finalize reads it once, then holds the last targets
        that long and judges the last step): the end state's status() first; when it fails, no window (a 0 at once)."""
        if self._window or self._end_status is not None:
            return 0
        st = self._end_status = self._status()
        if not st["success"]:
            return 0
        self._window = int(round(R.SETTLE_S / self.control_dt))
        return self._window

    def reset(self) -> None:
        s, m = self.s, self.m
        s.set_state(self._st0)
        m.eq_data[:] = self._eq0
        mujoco.mj_forward(m, self.d)
        s.slewed_ticks = 0
        self.cmd = np.array(self.d.ctrl, dtype=np.float64)
        self._frames = {}
        self._window, self._end_status, self._settled_status = 0, None, None
        self._forcing_step, self._breakdown_forced = None, None

    def state_sha(self) -> str:
        return self.s.state_sha()

    def live_verdict(self, rows: np.ndarray, success: bool) -> dict:
        """The evidence of the grader's rule on the live end state: status() at the end and after the settle hold."""
        keep = ("success", "goal", "released", "at_rest", "breakdown")

        def brief(st):
            if not st:
                return None
            out = {k: st.get(k) for k in keep}
            t = st.get("terminal") or {}
            out.update({k: t.get(k) for k in ("max_part_speed_m_s", "max_part_angular_rad_s", "fastest_part",
                                               "robot_part_contacts", "max_part_depth_mm")})
            return out
        out = {"end_status": brief(self._end_status), "settled_status": brief(self._settled_status),
               "settle_s": R.SETTLE_S, "slewed_ticks": int(self.s.slewed_ticks),
               "breakdown": self.s.validity.breakdown, "breakdown_forced": self._breakdown_forced,
               "last_forcing_step": self._forcing_step}
        if self.perturbation is not None:
            out["perturbation"] = self.perturbation
        return json.loads(json.dumps(out, default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)))

    def save_trajectory(self, rows: np.ndarray, path: str, meta: dict) -> None:
        """rcb_ikea's trajectory layout (ctrl (N, nu) float64, substeps, timestep, actuators): replayable by the
        privileged grader as it is; the service's meta as JSON beside them."""
        ctrl = np.asarray(rows, dtype=np.float64).reshape(-1, self.nu)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp.npz"
        np.savez_compressed(tmp, ctrl=ctrl, substeps=np.int64(R.SUBSTEPS), timestep=np.float64(self.s.timestep),
                            actuators=np.array(self.s.actuators), meta=np.array(json.dumps(meta, default=str)))
        os.replace(tmp, path)

    def render_video(self, rows: np.ndarray, path: str) -> None:
        """The episode's video (VIDEO_CAMERA, VIDEO_FPS frames per second of robot time) from the frozen start and the
        rows, on this scene; the live state is restored afterwards."""
        from rcb_service import encode_mp4
        cam = VIDEO_CAMERA if VIDEO_CAMERA in self.cameras else self.cameras[0]
        every = max(1, int(round(self.ctrl_hz / VIDEO_FPS)))
        live, eq = self.s.get_state(), self.m.eq_data.copy()
        last = {}

        def frames():
            self.reset()
            yield self.images([cam], False)[0][cam]
            for i, r in enumerate(np.asarray(rows, dtype=np.float64)):
                self.s.step(r)
                if (i + 1) % every == 0 or i + 1 == len(rows):
                    img = self.images([cam], False)[0][cam]
                    last["img"] = img
                    yield img
        try:
            data = encode_mp4(frames(), VIDEO_FPS)
            with open(path, "wb") as f:
                f.write(data)
            if "img" in last:
                from PIL import Image
                Image.fromarray(last["img"]).save(path[:-4] + ".last.png" if path.endswith(".mp4") else path + ".last.png")
        finally:
            self.s.set_state(live)
            self.m.eq_data[:] = eq
            mujoco.mj_forward(self.m, self.d)
            self._frames = {}

    # ------------------------------------------------------------------ the practice copy's perturbation
    @staticmethod
    def _name(m, b: int) -> str:
        return mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) or f"body{b}"

    def _subtree(self, root: int) -> list[int]:
        m, out = self.m, []
        for b in range(m.nbody):
            x = b
            while x > 0:
                if x == root:
                    out.append(b)
                    break
                x = int(m.body_parentid[x])
        return out

    def _groups(self) -> list[dict]:
        """The rigid groups the practice copy moves, each as one body (RoboARC's rule, realtime/sim/server.py _groups):
        the scene's parts on free joints, joined into one group when an active connect / weld equality links them (in
        ikea365 the mechanism's retention welds are off at the start, so every part is a group of its own) or when they
        are parts of one entity ("<entity>::..."); each part's own subtree moves with it. The robot and the station are
        never in a group (they have no free joint); no IKEA scene has a chain hanging from a clamp."""
        m, d = self.m, self.d
        free = [(int(m.jnt_bodyid[j]), j) for j in range(m.njnt) if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_FREE]
        root = {b: b for b, _ in free}

        def find(b):
            while root[b] != b:
                root[b] = root[root[b]]
                b = root[b]
            return b

        owner = {}
        for b, _ in free:
            for bb in self._subtree(b):
                owner[bb] = b
        site = int(mujoco.mjtObj.mjOBJ_SITE)

        def body_of(e: int, oid: int) -> int:         # a connect / weld names two bodies, or two sites
            return int(m.site_bodyid[oid]) if int(m.eq_objtype[e]) == site else oid

        for e in range(m.neq):
            if (int(m.eq_type[e]) in (int(mujoco.mjtEq.mjEQ_CONNECT), int(mujoco.mjtEq.mjEQ_WELD))
                    and bool(d.eq_active[e])):
                a, b = owner.get(body_of(e, int(m.eq_obj1id[e]))), owner.get(body_of(e, int(m.eq_obj2id[e])))
                if a is not None and b is not None:
                    root[find(a)] = find(b)
        by_entity: dict = {}
        for b, _ in free:
            by_entity.setdefault(self._name(m, b).split("::")[0], []).append(b)
        for bs in by_entity.values():
            for b in bs[1:]:
                root[find(b)] = find(bs[0])
        groups: dict = {}
        for b, j in free:
            groups.setdefault(find(b), {"kind": "free", "parts": []})["parts"].append((b, int(j)))
        return [dict(g, name=self._name(m, g["parts"][0][0]) + (f" (+{len(g['parts']) - 1} parts)"
                                                                 if len(g["parts"]) > 1 else ""))
                for _, g in sorted(groups.items())]

    def _bodies_of(self, g: dict) -> list[int]:
        return sorted({bb for b, _ in g["parts"] for bb in self._subtree(b)})

    def _depths(self) -> dict:
        m, d = self.m, self.d
        mujoco.mj_forward(m, d)
        out: dict = {}
        for i in range(d.ncon):
            c = d.contact[i]
            k = (min(c.geom1, c.geom2), max(c.geom1, c.geom2))
            out[k] = max(out.get(k, 0.0), -float(c.dist))
        return out

    def _eq_gap(self) -> float:
        """The widest open equality constraint now (m; after _depths' forward pass): the finger couplings and any
        retention weld that is on."""
        d = self.d
        rows = np.flatnonzero(np.asarray(d.efc_type[:d.nefc]) == int(mujoco.mjtConstraint.mjCNSTR_EQUALITY))
        return float(np.abs(d.efc_pos[rows]).max()) if len(rows) else 0.0

    @staticmethod
    def _turn(yaw: float) -> tuple[np.ndarray, np.ndarray]:
        c, s_ = math.cos(yaw), math.sin(yaw)
        return (np.array([[c, -s_, 0.0], [s_, c, 0.0], [0.0, 0.0, 1.0]]),
                np.array([math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)]))

    def _place(self, g: dict, q0: np.ndarray, scale: float) -> None:
        """Group g at `scale` of its move, from the frozen qpos q0: every part turned about the group's centre and
        shifted, as one body."""
        m, d = self.m, self.d
        d.qpos[:] = q0
        Rz, qz = self._turn(g["yaw_rad"] * scale)
        for b, j in g["parts"]:
            adr = int(m.jnt_qposadr[j])
            d.qpos[adr:adr + 3] = (g["_pivot"] + Rz @ (q0[adr:adr + 3] - g["_pivot"])
                                   + np.array([g["dx_m"], g["dy_m"], 0.0]) * scale)
            d.qpos[adr + 3:adr + 7] = _qmul(qz, q0[adr + 3:adr + 7])

    def _restore_model(self) -> None:
        o = getattr(self, "_orig", None)
        if o:
            self.m.body_mass[:] = o["mass"]
            self.m.body_inertia[:] = o["inertia"]
            self.m.geom_friction[:] = o["friction"]

    def perturb(self, seed: int) -> dict | None:
        """The practice copy's perturbation (RoboARC's rule, realtime/sim/server.py perturb(); called by
        rcb_practice.PracticeSim after the build and after every reset of the practice copy only, never on the live
        scene, always with its one seed, so every practice episode starts from the same perturbed scene). From the
        frozen start, with numpy's default_rng(seed), each rigid group (_groups) moves as one body: by U(+-PERTURB_XY_M)
        along x and y and a turn about the vertical through its centre, U(+-PERTURB_YAW_RAD) but at most PERTURB_XY_M
        of arc at the group's farthest body; heights kept. A move that pushes any contact more than
        PERTURB_MAX_NEW_DEPTH_M deeper than at the frozen start, or opens an equality constraint more than
        PERTURB_MAX_EQ_M, is halved, up to 4 times, else that group stays. Each group's bodies get masses and inertias
        x U(0.9, 1.1) and their geoms' sliding friction x U(0.9, 1.1). Then the scene's mechanism is reset on the
        perturbed start (its start record, e.g. ikea365's member B start pose, is the practice start's). Returns what
        was applied, with `categories` (what differs from the live scene: "position", "heading", "mass", "friction")
        and `max_move_mm`; None when nothing could be changed (the practice copy is then the exact twin)."""
        m, d = self.m, self.d
        rng = np.random.default_rng(int(seed))
        if self.perturbation is not None:              # a second perturb: the model's own values first
            self._restore_model()
        self._orig = {"mass": m.body_mass.copy(), "inertia": m.body_inertia.copy(), "friction": m.geom_friction.copy()}
        groups = []
        for g in self._groups():
            dx, dy = rng.uniform(-PERTURB_XY_M, PERTURB_XY_M, 2)
            yaw = rng.uniform(-PERTURB_YAW_RAD, PERTURB_YAW_RAD)
            fm, ff = rng.uniform(1 - PERTURB_SCALE, 1 + PERTURB_SCALE, 2)
            groups.append(dict(g, dx_m=float(dx), dy_m=float(dy), yaw_rad=float(yaw), mass_scale=float(fm),
                               friction_scale=float(ff)))
        q0 = d.qpos.copy()
        base = self._depths()
        eq0 = self._eq_gap()
        xpos0 = d.xpos.copy()
        for g in groups:
            bodies = self._bodies_of(g)
            g["_pivot"] = np.array([*xpos0[bodies, :2].mean(axis=0), 0.0])
            reach = float(np.linalg.norm(xpos0[bodies, :2] - g["_pivot"][:2], axis=1).max()) if bodies else 0.0
            if reach * abs(g["yaw_rad"]) > PERTURB_XY_M:  # the turn: at most PERTURB_XY_M of arc at the farthest body
                g["yaw_rad"] = math.copysign(PERTURB_XY_M / reach, g["yaw_rad"])
            scale = 1.0
            for _ in range(5):
                self._place(g, q0, scale)
                now = self._depths()
                if (all(v <= base.get(k, 0.0) + PERTURB_MAX_NEW_DEPTH_M for k, v in now.items())
                        and self._eq_gap() <= eq0 + PERTURB_MAX_EQ_M):
                    break
                scale *= 0.5
            else:
                scale = 0.0
            self._place(g, q0, scale)
            mujoco.mj_kinematics(m, d)
            g["applied"] = scale
            g["max_move_mm"] = round(1000.0 * float(np.linalg.norm(d.xpos[bodies] - xpos0[bodies], axis=1).max()), 3) \
                if bodies else 0.0
            q0 = d.qpos.copy()                        # the next group from this one's placed pose
            base = self._depths()
            eq0 = max(eq0, self._eq_gap())
            for bb in bodies:
                m.body_mass[bb] = self._orig["mass"][bb] * g["mass_scale"]
                m.body_inertia[bb] = self._orig["inertia"][bb] * g["mass_scale"]
            for gi in np.flatnonzero(np.isin(m.geom_bodyid, bodies)):
                m.geom_friction[gi, 0] = self._orig["friction"][gi, 0] * g["friction_scale"]
        d.qvel[:] = 0.0
        mech = getattr(self.s.S, "mech", None)
        if mech is not None and hasattr(mech, "reset"):
            mech.reset()                              # the mechanism's start record on the practice start
        mujoco.mj_forward(m, d)
        self.s.validity.reset()
        self._frames = {}
        self.perturbation = {"seed": int(seed), "groups": groups}
        moved = [g for g in groups if g["applied"] > 0]
        cats = set()
        if any(g["dx_m"] or g["dy_m"] for g in moved):
            cats.add("position")
        if any(g["yaw_rad"] for g in moved):
            cats.add("heading")
        if groups:
            cats |= {"mass", "friction"}
        if not cats:
            self.perturbation_record = None
            return None
        rec = {"seed": int(seed), "xy_m": PERTURB_XY_M, "yaw_rad": PERTURB_YAW_RAD, "scale": PERTURB_SCALE,
               "groups": [{k: v for k, v in g.items() if k != "parts" and not k.startswith("_")}
                          | {"bodies": len(self._bodies_of(g))} for g in groups],
               "categories": sorted(cats),
               "max_move_mm": round(max([g["max_move_mm"] for g in groups] or [0.0]), 3)}
        self.perturbation_record = rec
        return rec

def build() -> Ikea:
    env = os.environ.get
    load = lambda k, f: json.load(open(env(k, os.path.join(HERE, f))))  # noqa: E731
    return Ikea(env("RCB_TASK", "ikea365"), load("RCB_BINDING", "runtime_binding.json"), load("RCB_RIG", "rig.json"),
                load("RCB_TEXTS", "task_text.json"))


if __name__ == "__main__":
    from rcb_service import main
    main(build)
