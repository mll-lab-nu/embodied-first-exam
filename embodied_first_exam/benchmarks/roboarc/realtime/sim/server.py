"""Sidecar-layer adapter of RoboARC's YAM puzzle bases (eai-standard/3.0): the simulator-specific half of the
`-realtime` (and `-realtime-sim` practice) services. A realtime task runs the shared realtime layer
(`python /srv/rcb_realtime.py`, which imports this module and calls build(); docs/protocol/eai-standard.md#realtime);
the same adapter behind `rcb_service.main(build)` (`python /srv/server.py`) is the pausable practice copy.

The simulator is the standard twin's: rcb_topogym.Session on the frozen instance (MuJoCo on the CPU in float64, the
blanket cloth on its own solver, Nyx RGB through render_bridge.py), built with strict instance checks. The standard
service (benchmarks/roboarc/standard/sim/server.py, on rcb_limited.py) is the reference for every rule below; this
adapter keeps its semantics on the rcb_service.Sim contract:

- Frame. The agent-facing frame is the robot frame (origin at the robot's kinematic root link, axes as the simulator's
  world, +z up), called the world frame in every text the agent sees. Every pose given or taken (proprio TCP poses,
  ee_pose rows, camera calibration) is in it; no position of the scene leaves this process.
- Action. `joint_position` (per arm 6 joint targets + the gripper in the instance's command space), clipped to the joint
  limits; an arm joint target moves at most rcb_topogym.JOINT_STEP_LIMIT_RAD per control step (the standard service's
  speed rule; here a servo that runs behind a faster plan instead of stretching the row, since the plan's timing is the
  clock's), then Session.step's own robot speed limits, table guard and static guard. `ee_pose` (per arm x y z qw qx qy
  qz + gripper, robot frame) is solved by inverse kinematics (Session.ik, the standard service's solver) once per
  control step from the targets in force; an arm whose IK fails, or whose solution is more than IK_JUMP_LIMIT_RAD away,
  holds. A sim row (the journal, the trajectory) is the 14 joint targets the step executed.
- Cameras and proprioception: the standard service's (top, left_wrist, right_wrist; RGB + z-depth; the proprio layout
  of the standard service, poses in the robot frame).
- Safety readings: extra_meta() returns {"safety": ...} (Session.safety() over the episode; the shared layer merges it
  into meta where it serves that hook).
- Episode. Agent-ended (docs/protocol/eai-standard.md "Agent-ended episodes"). The task's own success never ends the
  episode: its stable_duration_s is raised out of reach and this adapter counts the confirmation window itself from the
  task's per-tick _goal_active (HOLD), as the standard service does. step() reports the success as "the goal has held
  for the whole window". The task's failure predicates (a part off the table, ...) and a simulator breakdown end the
  episode at once (reason "failed", 0). At an end-state end (finish, timeout, step cap) the rest of the window is run
  by the service with the last targets held (end_window_steps: the control steps still missing, the time the goal
  already held counting; 0 when the goal does not hold at the end, so the end is a 0 at once).
- live_verdict(): a success whose episode has review events (a deep task contact, rcb_topogym.CONTACT_RULE) is held
  for review, as the standard grader holds it: not credited (success false) and recorded as final.json `task_review`
  ({"reason": "deep_task_contact", "review": ...}); the RoboARC realtime grader (realtime/tests/grade.py) reports it as
  held_for_review = 1, held_reason_code = 2. The review / forcing / instability evidence goes into final.json.
- Instance check: start_sha is the scene's state hash after the build (with the adapter's window setup), so a reset
  that does not bring the scene back is refused (instance_mismatch); Session(strict=True) already refused a scene that
  does not realize the frozen instance (InstanceMismatch at build).
- Grasp assist: the instance's (contact_weld_v1 and kin), inside Session.step, unchanged.
- reset(): Session.reset() (a rewind to the frozen first tick, controller targets back to the reset pose).
- Cloth warm-up: the blanket's GPU solver compiles its kernels on its first tick (minutes on a fresh container); build()
  runs one held control step and rewinds (start state checked) so that this happens before the service is ready.
- perturb(seed): the practice copy's perturbation (realtime-sim; never the live scene): see perturb().

Settings: RCB_TASK, RCB_INSTANCE (the staged frozen instance), RCB_DATA, RCB_RESET_BUDGET, RCB_WALL_CLOCK_S
(rcb_service), RCB_SLOWDOWN (rcb_realtime), RCB_EE_POSE ("1", default: serve ee_pose; "0": joint_position only).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("RCB_SESSION_LOG", "")
import rcb_topogym as M  # noqa: E402

M.SESSION_LOG = ""               # the sidecar's Session is not the agent's interaction log

EE_POSE = os.environ.get("RCB_EE_POSE", "1") != "0"
FAST_STATE_SHA = os.environ.get("RCB_FAST_STATE_SHA", "1") != "0"
FAST_SETTLING = os.environ.get("RCB_FAST_SETTLING", "1") != "0"
WINDOW_MARGIN_STEPS = 1          # one control step beyond the window's own length (float rounding of the hold counter)
# perturb(): the practice copy's magnitudes (coordinator decision 2026-12-10, REALTIME_DESIGN.md A)
PERTURB_XY_M = 0.003             # start position of each rigid group: uniform in +-3 mm along x and y (table plane)
PERTURB_YAW_RAD = math.radians(2.0)   # and +-2 deg about the vertical through its centre, at most PERTURB_XY_M of arc
PERTURB_SCALE = 0.10             # masses (and inertias) and sliding friction of each group: x U(0.9, 1.1)
PERTURB_MAX_NEW_DEPTH_M = 0.0005  # a jittered start may not push any contact more than 0.5 mm deeper than the frozen one
PERTURB_MAX_EQ_M = 0.0001        # ... nor open any equality constraint (a rope's links) more than 0.1 mm wider


def _qmul(a, b) -> np.ndarray:
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array([w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                     w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2])


class RoboARC:
    """One frozen RoboARC (YAM) instance behind the rcb_service.Sim contract (see the module docstring)."""

    def __init__(self, task: str, instance: str):
        self.task, self.instance = task, instance
        self._cap_torch_threads()
        self.S = S = M.Session(task, instance=instance, strict=True, max_steps=M.MAX_STEPS + 100000)
        self.control_dt = 1.0 / float(S.control_hz)
        self.ctrl_hz = float(S.control_hz)
        self.max_control_steps = int(M.MAX_STEPS)      # the runaway guard (the standard service's cap)
        self._window_setup()
        self.arms = list(S.robot.arms)
        self.layout = list(S.action_layout)
        self.n = len(self.layout)
        self.raw_dim = self.n
        self.grips = [S.robot.grip_index[a] for a in self.arms]
        self.arm_cols = [j for j in range(self.n) if j not in self.grips]
        self.arm_slice = {a: S.robot.arm_slice[a] for a in self.arms}
        self.lim = np.array([[float(l[0]), float(l[1])] for l in S.robot.limits], dtype=np.float64)
        self.cameras = tuple(S.VIDEO_CAMERAS)
        self.depth_cameras = self.cameras
        self.cam_info = S.camera_info(list(self.cameras))
        self.r_spec, self.k_spec = S.robot_spec(), S.kinematics_spec()
        base = S.robot.entity.links[0].name
        self.T_WR = M._T(self.r_spec["base"]["pose"][:3], self.r_spec["base"]["pose"][3:])   # robot frame -> world
        self.T_RW = np.eye(4)
        self.T_RW[:3, :3] = self.T_WR[:3, :3].T
        self.T_RW[:3, 3] = -self.T_WR[:3, :3].T @ self.T_WR[:3, 3]
        self.Q_WR = M.mat_to_quat(self.T_WR[:3, :3])
        self.Q_RW = self.Q_WR * np.array([1.0, -1.0, -1.0, -1.0])
        self.r_spec["base"] = {"type": "fixed", "pose": [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
                               "note": f"the origin of the world frame (the robot's kinematic root link {base}; "
                                       "x y z qw qx qy qz)"}
        self.base_link = base
        ee = [f"{a}_{k}" for a in self.arms for k in ("x", "y", "z", "qw", "qx", "qy", "qz")]
        self.proprio_layout = (self.layout + ee + [f"{n}_cmd" for n in self.layout] + [f"{n}_vel" for n in self.layout]
                               + [f"{a}_gripper_opening_m" for a in self.arms] + [f"{n}_effort" for n in self.layout])
        self.types = ("joint_position", "ee_pose") if EE_POSE else ("joint_position",)
        self.cmd = {"joint_position": np.asarray(S.hold_action(), dtype=np.float64)}
        self.last_type = "joint_position"
        self.ik_notes: list[dict] = []
        self.perturbation: dict | None = None
        self._mj_state_buf: np.ndarray | None = None
        self.start_sha = self.state_sha()              # the frozen start as this adapter runs it (after _window_setup)
        self._warm_up()
        S.record_start()

    def _warm_up(self) -> None:
        """A cloth scene (VBD on CUDA, Warp) compiles its GPU kernels on its first physics tick: minutes, during which
        the main thread serves nothing (status calls time out). One held control step before the service is ready,
        then back to the start (rewind; the start state is checked)."""
        if not getattr(self.S.env._world, "_cloths", None):
            return
        self.S.step(np.asarray(self.S.hold_action(), dtype=np.float32))
        self.S.reset()
        self.hold_s = 0.0
        if self.state_sha() != self.start_sha:
            from rcb_service import InstanceMismatch
            raise InstanceMismatch("cloth warm-up: the rewind does not restore the start state")

    @staticmethod
    def _cap_torch_threads() -> None:
        """Cap torch's CPU pool (nyx_direct imports torch for CPU camera arithmetic; rcb_topogym only caps it for
        Genesis scenes, leaving MuJoCo containers with a host-sized pool inside cpus: 4)."""
        try:
            import torch
            if torch.get_num_threads() > 4:
                torch.set_num_threads(4)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ the confirmation window (agent-ended)
    def _window_setup(self) -> None:
        """The standard service's ae_setup: the task's own success must never end (freeze) the scene, so its
        stable_duration_s goes out of reach and the window is counted here from the task's per-tick _goal_active."""
        T = getattr(self.S.env, "_task", None)
        cfg = getattr(T, "config", None)
        if T is None or not hasattr(T, "_goal_active") or not isinstance(cfg, dict) or "stable_duration_s" not in cfg:
            from rcb_service import InstanceMismatch
            raise InstanceMismatch("agent_end_unsupported: the task has no _goal_active / config.stable_duration_s")
        self.window_s = float(cfg["stable_duration_s"])
        cfg["stable_duration_s"] = 1e9
        self.hold_s = 0.0
        own = T.update

        def counting_update(state, physics_dt_s):
            result = own(state, physics_dt_s)
            self.hold_s = self.hold_s + float(physics_dt_s) if T._goal_active else 0.0
            return result
        T.update = counting_update
        self.end_judgement = "state"
        if FAST_SETTLING and callable(getattr(T, "final_settling_spec", None)) and T.final_settling_spec() is not None:
            self._install_fast_settling()

    @staticmethod
    def _spec_clearance_m(spec) -> float:
        """Conservative clearance threshold from final_settling_spec (falls back to 20 mm if unknown)."""
        vals = []
        for attr in ("robot_clearance_m", "min_robot_clearance_m", "clearance_m", "min_clearance_m",
                     "release_clearance_m"):
            v = spec.get(attr) if isinstance(spec, dict) else getattr(spec, attr, None)
            if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) >= 0.0:
                vals.append(float(v))
        return (max(vals) + 1e-3) if vals else 0.02

    @classmethod
    def _prefilter_fem_release_state(cls, state: dict, spec) -> dict:
        """Exact coarse-AABB prefilter for schema-3 FEM release clearance (knot_untying: 127,335 tets x ~80 robot
        collision geoms). A robot geom whose world AABB is strictly farther than `margin` from the whole FEM target's
        AABB cannot overlap or lie within `clearance_m` of any tetrahedron; when close geoms exist, only tetrahedra
        whose own AABB overlaps the close geoms' grown union box can contribute. Always keeps at least one movable
        robot geom and one tet so upstream schema checks see a valid non-empty release_geometry."""
        rg = state.get("release_geometry")
        if not isinstance(rg, dict) or rg.get("schema_version") != 3 or not rg.get("robot_present"):
            return state
        fem_elems = rg.get("fem_elements")
        fem = state.get("fem")
        rb = rg.get("robot_bounds_m")
        if not fem_elems or not isinstance(fem, dict) or rb is None:
            return state
        rb = np.asarray(rb, dtype=np.float64)
        if rb.ndim != 3 or rb.shape[0] <= 1 or rb.shape[1:] != (2, 3):
            return state
        mins, maxs = [], []
        for name in fem_elems:
            entry = fem.get(name)
            if not isinstance(entry, dict) or "position_m" not in entry:
                return state
            pos = np.asarray(entry["position_m"], dtype=np.float64)
            if pos.ndim != 2 or pos.shape[1] != 3 or len(pos) == 0:
                return state
            mins.append(pos.min(axis=0))
            maxs.append(pos.max(axis=0))
        fem_min = np.min(np.stack(mins, axis=0), axis=0)
        fem_max = np.max(np.stack(maxs, axis=0), axis=0)
        margin = cls._spec_clearance_m(spec)
        gap = np.maximum(0.0, np.maximum(rb[:, 0] - fem_max, fem_min - rb[:, 1]))
        dist = np.linalg.norm(gap, axis=1)
        solids = rg.get("robot_solids") or ()
        movable = [i for i in range(rb.shape[0]) if i >= len(solids) or not solids[i].get("fixed_to_world")]
        close = np.flatnonzero(dist <= margin)
        if len(close) == 0:
            pick = min(movable, key=lambda i: float(dist[i])) if movable else int(np.argmin(dist))
            keep_idx = [int(pick)]
            new_elems = {name: np.asarray(el)[:1] for name, el in fem_elems.items()}
        else:
            keep_idx = [int(i) for i in close]
            if movable and not any(i in movable for i in keep_idx):
                keep_idx.append(int(min(movable, key=lambda i: float(dist[i]))))
            u_min = rb[close, 0].min(axis=0) - margin
            u_max = rb[close, 1].max(axis=0) + margin
            new_elems = {}
            for name, el in fem_elems.items():
                el_arr = np.asarray(el)
                if len(el_arr) <= 1:
                    new_elems[name] = el_arr
                    continue
                tv = np.asarray(fem[name]["position_m"], dtype=np.float64)[el_arr]
                hit = np.all((tv.min(axis=1) <= u_max) & (tv.max(axis=1) >= u_min), axis=1)
                new_elems[name] = el_arr[hit] if hit.any() else el_arr[:1]
        rg_fast = dict(rg)
        rg_fast["robot_bounds_m"] = rb[keep_idx]
        for key in ("robot_convex_planes_m", "robot_solids", "robot_solid_poses"):
            if key in rg and rg[key] is not None:
                seq = rg[key]
                rg_fast[key] = [seq[i] for i in keep_idx]
        rg_fast["fem_elements"] = new_elems
        return {**state, "release_geometry": rg_fast}

    def _install_fast_settling(self) -> None:
        """Wrap topogym.evaluation.terminal.evaluate_settling in-process (like rcb_topogym._speed_up_knot_predicate;
        leaves /opt/topogym untouched so runtime_binding.json stays valid)."""
        import topogym.evaluation.terminal as term
        if getattr(term.evaluate_settling, "_rcb_fast_prefilter", False):
            return
        orig = term.evaluate_settling

        def fast_evaluate_settling(state, spec, reference):
            return orig(self._prefilter_fem_release_state(state, spec), spec, reference)

        fast_evaluate_settling._rcb_fast_prefilter = True
        term.evaluate_settling = fast_evaluate_settling

    def _held(self) -> bool:
        return self.S.episode_end is None and self.hold_s + 1e-9 >= self.window_s

    @property
    def end_window_steps(self) -> int:
        """The control steps of the window still to run at an end-state end (rcb_service._finalize reads it once, then
        holds the last targets that long and judges the last step): none when the goal holds for the whole window
        already, or when it does not hold now (a 0 at once, as the standard service's judge_end)."""
        S = self.S
        if S.episode_end is not None or not getattr(S.env._task, "_goal_active", False) or self._held():
            return 0
        return int(math.ceil((self.window_s - self.hold_s) * self.ctrl_hz - 1e-6)) + WINDOW_MARGIN_STEPS

    # ------------------------------------------------------------------ frames
    def to_robot(self, pos, quat):
        T = self.T_RW
        return T[:3, :3] @ np.asarray(pos, dtype=np.float64) + T[:3, 3], _qmul(self.Q_RW, np.asarray(quat, dtype=np.float64))

    def to_world(self, pos, quat):
        T = self.T_WR
        return T[:3, :3] @ np.asarray(pos, dtype=np.float64) + T[:3, 3], _qmul(self.Q_WR, np.asarray(quat, dtype=np.float64))

    def camera_to_robot(self, info: dict) -> dict:
        out = dict(info)
        if "extrinsic_cv" in out:
            E = np.eye(4)
            E[:3] = np.asarray(out["extrinsic_cv"], dtype=np.float64)
            out["extrinsic_cv"] = M._r((E @ self.T_WR)[:3])
        if "cam2world_gl" in out:
            out["cam2world_gl"] = M._r(self.T_RW @ np.asarray(out["cam2world_gl"], dtype=np.float64))
        if isinstance(out.get("mount"), dict):
            out["mount"] = self.camera_to_robot(out["mount"])
        return out

    # ------------------------------------------------------------------ the rcb_service.Sim contract
    def spec(self) -> dict:
        S, N, A = self.S, self.n, self.arms
        native = S.gripper_space == "native"
        world_frame = (f"RoboARC's world frame: origin at the robot's root link ({self.base_link}) on its mounting, +z "
                       "up, the table top horizontal; no positions of the scene are given; every pose and camera "
                       "extrinsic of this service is in it (robot_spec.base)")
        grip_words = "; ".join(f"{self.layout[S.robot.grip_index[a]]}: {g['command_unit']}, {g['open_target']:g} = open .. "
                               f"{g['closed_target']:g} = closed" for a, g in ((a, self.r_spec["grippers"][a]) for a in A)) \
            if native else ""
        lim = M.JOINT_STEP_LIMIT_RAD
        types = {"joint_position": {
            "dim": N, "layout": self.layout,
            "limits": {n: [float(l[0]), float(l[1])] for n, l in zip(self.layout, self.lim)},
            "units": ("rad for the arm joints; the gripper in its native drive coordinate, see robot_spec.grippers"
                      if native else "rad for the arm joints; gripper opening width in metres, 0 = closed .. the limit = open"),
            "semantics": (f"absolute joint targets tracked by the robot's PD controllers at the {self.ctrl_hz:g} Hz control "
                          f"rate; rows `dt` apart (a multiple of 1/{self.ctrl_hz:g} s), `linear` or `hold` between rows "
                          "(the gripper switches at the row); out-of-limit values are clipped and reported. An arm joint "
                          f"target moves at most {lim:g} rad per control step ({lim * self.ctrl_hz:g} rad/s) and at most the "
                          "joint's own speed limit (robot_spec.joints velocity_limit): a plan that asks for more is "
                          "followed as fast as that, so the robot runs behind it. No gripper target goes lower than "
                          f"{M.table_guard_words()} (it is stopped there)")}}
        if EE_POSE:
            types["ee_pose"] = {
                "dim": 8 * len(A), "layout": [f"{a}_{k}" for a in A for k in ("x", "y", "z", "qw", "qx", "qy", "qz", "gripper")],
                "frame": world_frame, "quaternion": "wxyz, unit norm",
                "gripper_units": "same command space and limits as joint_position / robot_spec.grippers",
                "semantics": ("each control step's pose (rows `dt` apart, `linear`: positions and quaternions blended, "
                              "then normalised, or `hold`) is solved by inverse kinematics (bounded least squares on the "
                              "robot's forward kinematics, no collision checking) from the joint targets in force, and "
                              "driven to as a joint_position row would be (the same speed limits). An arm whose IK fails "
                              "(more than 2 cm / 20 deg off) or whose solution is more than "
                              f"{M.IK_JUMP_LIMIT_RAD:g} rad from the joint targets in force on any joint holds its targets "
                              "for that step. The pose is each gripper's tool frame (TCP; robot_spec.tcp), as the proprio "
                              "TCP poses: an observed pose is a valid target")}
        groups = {
            "joint_pos": [0, N, "measured joint positions in the joint_position layout: per arm its arm joints (rad) + "
                                + (f"its gripper's native drive coordinate ({grip_words}); see gripper_opening for the gap"
                                   if native else "its gripper opening (m)")],
            "tcp_pose": [N, 7 * len(A), "measured tool-frame (TCP) pose per arm, in the order of the arms: x y z (m) + "
                                        "qw qx qy qz, world frame; the ee_pose action's frame"],
            "joint_cmd": [N + 7 * len(A), N, "the joint targets being tracked (joint_position layout): the last control "
                                             "step's, after the speed limits and guards"],
            "joint_vel": [2 * N + 7 * len(A), N, "measured joint velocities (rad/s; gripper entries: the rate of its "
                                                 "coordinate)"],
            "gripper_opening": [3 * N + 7 * len(A), len(A), "measured opening of each gripper (m): the gap between the "
                                                            "finger pads (0 = touching); always metres"],
            "joint_effort": [3 * N + 8 * len(A), N, "the force each PD drive applied (N m; gripper entries: the actuated "
                                                    "finger drive): rises when the arm pushes against something"],
        }
        mount = {c: ("static" if self.cam_info[c]["mount"]["type"] == "static"
                     else f"on the robot link {self.cam_info[c]['mount']['parent_link']}") for c in self.cameras}
        out = {
            "simulator": f"topogym ({S.engine_name(True)}, Nyx RGB)", "robot": self.r_spec["name"],
            "task_text": S.spec["text"], "control_hz": self.ctrl_hz, "physics_substeps": int(S.physics_substeps),
            "gripper_space": S.gripper_space,
            "instance_binding_id": (S.runtime_binding or {}).get("binding_id"),
            "episode": ("an episode ends when you call POST /finish, when your time is up, after "
                        f"{self.max_control_steps} control steps (a technical cap), when the task's own failure predicate "
                        "fires (a piece off the table, ...: no success, whatever came before) or on a simulator error. "
                        "Reaching the goal does not end it and is not shown. At finish, at the end of your session and "
                        "at the cap it is judged as it stands: the task's success predicate must hold at the end and go "
                        "on holding, with your last targets held, until it has held for the task's confirmation window "
                        f"({self.window_s:g} s; the time it already held before the end counts). A success with a deep "
                        "task contact (meta safety review) is not credited"),
            "action_types": types,
            "cameras": {c: {"hw": [int(self.cam_info[c]["image_size"][1]), int(self.cam_info[c]["image_size"][0])],
                            "mounted": mount[c], "resolution": list(self.cam_info[c]["image_size"]),
                            "intrinsic_cv": self.cam_info[c]["intrinsic_cv"],
                            "mount": self.camera_to_robot(self.cam_info[c]["mount"]),
                            "depth_range_m": self.cam_info[c]["depth_range_m"]} for c in self.cameras},
            "proprio_groups": groups,
            "static": {},
            "world": {"frame": world_frame, "up": "+z", "units": {"length": "m", "angle": "rad", "time": "s"},
                      "quaternion_order": "wxyz",
                      "camera_axes": "intrinsic_cv / extrinsic_cv: OpenCV camera axes (x right, y down, z forward); "
                                     "cam2world_gl: OpenGL axes (x right, y up, z backward); a wrist camera's pose is "
                                     "its link's pose times mount.link_T_cam_cv"},
            "robot_spec": self.r_spec,
            "kinematics": {k: v for k, v in self.k_spec.items() if k not in ("endpoint", "stateless")},
            "depth": {"cameras": list(self.depth_cameras), "kind": "z-depth", "unit": "m", "invalid": 0,
                      "source": f"{S.engine_name()} geometric depth at the same camera rig and pixels as the Nyx RGB"},
        }
        rec = getattr(self, "perturbation_record", None)
        if rec is not None:                           # the practice copy: what perturb() changed
            out["practice"] = {"perturbs": list(rec["categories"])}
        return out

    def interpolable(self, typ: str) -> bool:
        return True

    def images(self, cameras: list[str], depth: bool) -> tuple[dict, dict]:
        f = self.S.env.sensor_frame(depth=depth)
        rgb = {c: np.ascontiguousarray(np.asarray(f.rgb[c])[..., :3]) for c in cameras}
        return rgb, ({c: np.asarray(f.depth[c], dtype=np.float32) for c in cameras} if depth else {})

    def proprio(self) -> np.ndarray:
        S = self.S
        ep = [np.concatenate(self.to_robot(*S.ee_pose(a))) for a in self.arms]
        return np.concatenate([S.joint_positions(), *ep, S.hold_action(), S.joint_velocities(),
                               [S.gripper_width(a) for a in self.arms], S.joint_efforts()]).astype(np.float32)

    def extra_meta(self) -> dict:
        """meta["safety"]: the standard service's published safety fields, over the episode so far (maxima since the
        last reset; reading never resets them)."""
        s = self.S.safety(episode=True)
        return {"safety": {k: v for k, v in s.items() if k in SAFETY_PUBLISHED}}

    def clip(self, typ: str, rows: np.ndarray) -> tuple[np.ndarray, list]:
        rows = np.asarray(rows, dtype=np.float64)
        report: list = []
        if typ == "joint_position":
            out = np.clip(rows, self.lim[:, 0], self.lim[:, 1])
            report = [{"row": int(i), "index": int(j),
                       "reason": f"{self.layout[j]} limit [{self.lim[j, 0]:.4f},{self.lim[j, 1]:.4f}]"}
                      for i, j in np.argwhere(out != rows)]
            return out, report
        out = rows.copy()
        for i, a in enumerate(self.arms):
            off, gi = 8 * i, self.S.robot.grip_index[a]
            q = out[:, off + 3:off + 7]
            out[:, off + 3:off + 7] = q / np.maximum(1e-9, np.linalg.norm(q, axis=1, keepdims=True))
            g = np.clip(out[:, off + 7], self.lim[gi, 0], self.lim[gi, 1])
            report += [{"row": int(r), "index": off + 7, "reason": f"{a}_gripper limit [{self.lim[gi, 0]:.4f},"
                                                                   f"{self.lim[gi, 1]:.4f}]"}
                       for r in np.nonzero(g != out[:, off + 7])[0]]
            out[:, off + 7] = g
        return out, report

    def _speed_limited(self, target: np.ndarray) -> np.ndarray:
        """The standard service's joint speed rule on one control step: arm joint targets move at most
        JOINT_STEP_LIMIT_RAD from the targets in force (the gripper switches at once)."""
        cur = np.asarray(self.S.hold_action(), dtype=np.float64)
        a = np.asarray(target, dtype=np.float64).copy()
        d = a[self.arm_cols] - cur[self.arm_cols]
        a[self.arm_cols] = cur[self.arm_cols] + np.clip(d, -M.JOINT_STEP_LIMIT_RAD, M.JOINT_STEP_LIMIT_RAD)
        return a

    def _ik_row(self, row: np.ndarray) -> np.ndarray:
        """An ee_pose row (robot frame) -> joint targets, per arm from the targets in force (the standard service's
        run_ee_pose rules: 2 cm / 20 deg, IK_JUMP_LIMIT_RAD from the targets in force; else that arm holds)."""
        S = self.S
        cur = np.asarray(S.hold_action(), dtype=np.float64)
        goal = cur.copy()
        for i, arm in enumerate(self.arms):
            sl, gi, off = self.arm_slice[arm], S.robot.grip_index[arm], 8 * i
            goal[gi] = float(np.clip(row[off + 7], self.lim[gi, 0], self.lim[gi, 1]))
            pos, quat = self.to_world(row[off:off + 3], row[off + 3:off + 7])
            frame = S.robot.tcp_frames[arm]
            seed = np.asarray(S.robot.arm_q(), dtype=np.float64).copy()
            cols = [S.robot.arm_joints.index(n) for n in S.robot.groups[arm].arm_joints]
            seed[cols] = cur[sl]                       # from the targets in force, not the measured joints
            try:
                q, err = S.robot.ik({frame: np.r_[pos, quat]}, seed, 1e-4, 1e-3, 50)
                ep, er = err[frame]
                qa = np.clip(q[cols], self.lim[sl, 0], self.lim[sl, 1])
                if ep > 0.02 or er > 0.35 or float(np.max(np.abs(qa - cur[sl]))) > M.IK_JUMP_LIMIT_RAD:
                    continue
                goal[sl] = qa
            except Exception:  # noqa: BLE001 -- a failed solve: that arm holds
                continue
        return goal

    def to_sim(self, typ: str, row: np.ndarray) -> np.ndarray:
        """The agent's row of this control step -> the joint targets it executes. It is also the row in force from now
        on (command(), hold()): rcb_service calls this once per control step, just before step()."""
        row = np.asarray(row, dtype=np.float64)
        self.cmd[typ] = row.copy()
        self.last_type = typ
        target = self._ik_row(row) if typ == "ee_pose" else row
        return np.asarray(self._speed_limited(target), dtype=np.float32).astype(np.float64)   # as Session.step casts

    def command(self, typ: str) -> np.ndarray:
        if typ in self.cmd and (typ == self.last_type or typ == "joint_position"):
            return self.cmd[typ]
        if typ == "joint_position":
            return np.asarray(self.S.hold_action(), dtype=np.float64)
        # ee_pose in force: the targets' TCP poses (forward kinematics of the joint targets), robot frame
        tgt = np.asarray(self.S.hold_action(), dtype=np.float64)
        q_arms = np.concatenate([tgt[self.arm_slice[a]] for a in self.arms])
        frames = [self.S.robot.tcp_frames[a] for a in self.arms]
        poses = self.S.robot.fk(q_arms, frames)
        out = []
        for a, f in zip(self.arms, frames):
            p = np.asarray(poses[f], dtype=np.float64)
            pos, quat = self.to_robot(p[:3], p[3:])
            out += [*pos, *quat, tgt[self.S.robot.grip_index[a]]]
        return np.asarray(out, dtype=np.float64)

    def hold(self) -> tuple[str, np.ndarray]:
        return self.last_type, self.command(self.last_type)

    def step(self, row: np.ndarray) -> tuple[bool, bool, dict]:
        S = self.S
        S.episode_done = False                        # the cap is the service's (max_control_steps); the window may follow
        S.step(np.asarray(row, dtype=np.float32))
        info: dict = {}
        if S.episode_end is not None and S.episode_end != "success":
            info["why"] = str(S.episode_end)
            if S.episode_end == M.SIMULATOR_INSTABILITY:
                # reported, not classified: the shared service makes it infrastructure before the agent's first
                # command of the episode and the agent's 0 held for review after it (sidecar/rcb_service.py)
                info["infra"] = M.SIMULATOR_INSTABILITY
            return True, False, info
        return False, self._held(), info

    def reset(self) -> None:
        self.S.reset()
        self.hold_s = 0.0
        self.cmd = {"joint_position": np.asarray(self.S.hold_action(), dtype=np.float64)}
        self.last_type = "joint_position"
        self.S.record_start()

    def state_sha(self) -> str:
        """Fast (< 0.5 ms) binary hash of the full MuJoCo integration state, cloth vertices, and task state.
        Session.state_sha() converts 29,806 FEM vertices + 127,335 static tets + robot solid meshes via recursive
        _plain() + json.dumps(), stalling the realtime clock by ~2.9 s at every 1 s checkpoint. Session.__init__
        already verified instance.json['state_sha'] with Session.state_sha(); live_verdict() records the canonical
        Session.state_sha() off the clock at finalize."""
        if not FAST_STATE_SHA:
            return self.S.state_sha()
        import mujoco
        w = self.S.env._world
        m, d = self._mj()
        spec = mujoco.mjtState.mjSTATE_INTEGRATION
        sz = mujoco.mj_stateSize(m, spec)
        if self._mj_state_buf is None or self._mj_state_buf.size != sz:
            self._mj_state_buf = np.empty(sz, dtype=np.float64)
        mujoco.mj_getState(m, d, self._mj_state_buf, spec)
        h = hashlib.sha256()
        h.update(b"roboarc-fast-sha/1\0")
        h.update(self._mj_state_buf.tobytes())
        h.update(np.ascontiguousarray(m.eq_data, dtype=np.float64).tobytes())
        h.update(np.ascontiguousarray(m.eq_obj2id, dtype=np.int32).tobytes())
        plastic = getattr(w, "_plastic", None)
        if plastic is not None:
            h.update(np.ascontiguousarray(m.qpos_spring[plastic["qidx"]], dtype=np.float64).tobytes())
        for name, cloth in sorted((getattr(w, "_cloths", None) or {}).items()):
            h.update(name.encode() + b"\0")
            try:
                verts = cloth.vertices(d)
            except TypeError:
                verts = cloth.vertices()
            h.update(np.ascontiguousarray(verts, dtype=np.float64).tobytes())
            if getattr(cloth, "tick_start", None) is not None:
                h.update(np.ascontiguousarray(cloth.tick_start, dtype=np.float64).tobytes())
        h.update(np.ascontiguousarray(self.S.hold_action(), dtype=np.float64).tobytes())
        task = getattr(self.S.env, "_task", None)
        t_state = task.get_state() if callable(getattr(task, "get_state", None)) else None
        meta = {"physics_step": int(getattr(w, "physics_step", 0)), "n_steps": int(self.S.n_steps),
                "episode_end": self.S.episode_end, "hold_s": round(float(self.hold_s), 9), "task": t_state}
        h.update(json.dumps(meta, sort_keys=True, separators=(",", ":"),
                            default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)).encode())
        return h.hexdigest()[:16]

    def live_verdict(self, rows: np.ndarray, success: bool) -> dict:
        """The standard service's evidence of the live episode; a success with review events (deep task contacts) is
        held for review: not credited here, recorded as task_review (the realtime grader holds it)."""
        S = self.S
        review, forcing = S.monitor.review(), S.monitor.forcing()
        out = {"review": review, "forcing": forcing, "instability": S.instability,
               "simulator_instability": S.episode_end == M.SIMULATOR_INSTABILITY, "episode_end": S.episode_end,
               "ae_window_s": self.window_s, "ae_end_held_s": round(self.hold_s, 4),
               "canonical_state_sha": S.state_sha(),
               "task_review": ({"reason": "deep_task_contact", "review": review}
                               if success and isinstance(review, dict) else None)}
        if getattr(self, "perturbation_record", None) is not None:
            out["perturbation"] = self.perturbation_record
        out["success"] = out["task_review"] is None
        return json.loads(json.dumps(out, default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)))

    def save_trajectory(self, rows: np.ndarray, path: str, meta: dict) -> None:
        self.S.save_trajectory(np.asarray(rows, dtype=np.float32), path, meta)

    def render_video(self, rows: np.ndarray, path: str) -> None:
        self.S.render_video(np.asarray(rows, dtype=np.float32), path, fps=15)

    # ------------------------------------------------------------------ the practice copy's perturbation
    def _mj(self):
        w = self.S.env._world
        for m, d in (("model", "data"), ("mj_model", "mj_data"), ("_model", "_data")):
            if hasattr(w, m) and hasattr(w, d):
                return getattr(w, m), getattr(w, d)
        raise RuntimeError("no MuJoCo model on this world")

    @staticmethod
    def _name(model, b: int) -> str:
        import mujoco
        return mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, b) or f"body{b}"

    @staticmethod
    def _top(model, b: int) -> int:
        while int(model.body_parentid[b]) != 0:
            b = int(model.body_parentid[b])
        return b

    def _groups(self, model) -> list[dict]:
        """The rigid groups the practice copy moves, each as one body (one transform for all its bodies):
        - "free": task parts on free joints, joined into one group when an active connect / weld equality links them (a
          rope of separate segments) or when they are parts of one entity ("<entity>::..."; a chain with the beads and
          ring threaded on it); each part's own subtree (a chain under its root link) moves with it;
        - "clamped": a chain hanging from a fixed clamp (ball-jointed bodies whose parent is welded to the world, a cable
          bundle in its terminal), turned about its clamp point; the clamp itself (drawn where it was built) stays.
        The robot and the station are never in a group."""
        import mujoco
        free = [(int(model.jnt_bodyid[j]), j) for j in range(model.njnt)
                if model.jnt_type[j] == mujoco.mjtJoint.mjJNT_FREE]
        root = {b: b for b, _ in free}

        def find(b):
            while root[b] != b:
                root[b] = root[root[b]]
                b = root[b]
            return b

        def union(a, b):
            root[find(a)] = find(b)

        owner = {}                                    # body -> its free part (the free-jointed ancestor)
        for b, _ in free:
            for bb in self._subtree(model, b):
                owner[bb] = b
        _, data = self._mj()
        site = int(mujoco.mjtObj.mjOBJ_SITE)

        def body_of(e: int, oid: int) -> int:         # a connect / weld names two bodies, or two sites
            return int(model.site_bodyid[oid]) if int(model.eq_objtype[e]) == site else oid

        for e in range(model.neq):
            if int(model.eq_type[e]) in (int(mujoco.mjtEq.mjEQ_CONNECT), int(mujoco.mjtEq.mjEQ_WELD)) \
                    and bool(data.eq_active[e]):
                a = owner.get(body_of(e, int(model.eq_obj1id[e])))
                b = owner.get(body_of(e, int(model.eq_obj2id[e])))
                if a is not None and b is not None:
                    union(a, b)
        by_entity = {}
        for b, _ in free:
            by_entity.setdefault(self._name(model, b).split("::")[0], []).append(b)
        for bs in by_entity.values():
            for b in bs[1:]:
                union(b, bs[0])
        groups = {}
        for b, j in free:
            groups.setdefault(find(b), {"kind": "free", "parts": []})["parts"].append((b, int(j)))
        out = [dict(g, name=self._name(model, g["parts"][0][0]) + (f" (+{len(g['parts']) - 1} parts)"
                                                                   if len(g["parts"]) > 1 else ""))
               for _, g in sorted(groups.items())]
        clamped = {}
        for j in range(model.njnt):
            b = int(model.jnt_bodyid[j])
            pb = int(model.body_parentid[b])
            if (model.jnt_type[j] == mujoco.mjtJoint.mjJNT_BALL and pb != 0 and int(model.body_weldid[pb]) == 0
                    and b not in owner and not self._name(model, b).startswith(("left/", "right/", "robot"))):
                clamped.setdefault(self._top(model, b), []).append((b, int(j)))
        for t, links in sorted(clamped.items()):
            out.append({"kind": "clamped", "parts": links, "name": self._name(model, t)})
        return out

    def _bodies_of(self, model, g: dict) -> list[int]:
        return sorted({bb for b, _ in g["parts"] for bb in self._subtree(model, b)})

    def _subtree(self, model, root: int) -> list[int]:
        return [b for b in range(model.nbody) if self._ancestor(model, b, root)]

    @staticmethod
    def _ancestor(model, b: int, root: int) -> bool:
        while b > 0:
            if b == root:
                return True
            b = int(model.body_parentid[b])
        return False

    def _depths(self, model, data) -> dict:
        import mujoco
        mujoco.mj_forward(model, data)
        out = {}
        for i in range(data.ncon):
            c = data.contact[i]
            k = (min(c.geom1, c.geom2), max(c.geom1, c.geom2))
            out[k] = max(out.get(k, 0.0), -float(c.dist))
        return out

    @staticmethod
    def _eq_gap(model, data) -> float:
        """The widest open equality constraint now (m; after _depths' forward pass): a rope's links, a chain's joints."""
        import mujoco
        rows = np.flatnonzero(np.asarray(data.efc_type[:data.nefc]) == int(mujoco.mjtConstraint.mjCNSTR_EQUALITY))
        return float(np.abs(data.efc_pos[rows]).max()) if len(rows) else 0.0

    def perturb(self, seed: int) -> dict | None:
        """The practice copy's perturbation (REALTIME_DESIGN.md A, coordinator 2026-12-10; called after build and after
        every reset of the practice copy only, never on the live scene). From the frozen start, with numpy's
        default_rng(seed), each rigid group (_groups: a rigid part, a rope with all its segments, a chain with what is
        threaded on it; a chain hanging from its clamp) moves as one body: a free group by U(+-PERTURB_XY_M) along x
        and y and a turn about the vertical through its centre, a clamped chain by a turn about its clamp point; the
        turn is U(+-PERTURB_YAW_RAD), at most PERTURB_XY_M of arc at the group's farthest body. A move that pushes any
        contact more than PERTURB_MAX_NEW_DEPTH_M deeper than at the frozen start, or opens an equality constraint more
        than PERTURB_MAX_EQ_M, is halved, up to 4 times, else that group stays. Each group's bodies get masses and
        inertias x U(0.9, 1.1) and their geoms' sliding friction x U(0.9, 1.1). A cloth (the blanket, on its own solver)
        is moved and turned the same way as one sheet, with its mass and its friction against everything else x
        U(0.9, 1.1). The model's values stay changed in this process (the practice copy only); the practice copy
        (rcb_practice.PracticeSim) calls this on the frozen start after the build and after every reset, always with
        its one seed, so every practice episode starts from the same perturbed scene. Returns what was applied, with
        `categories` (what differs from the live scene: "position", "heading", "mass", "friction") and `max_move_mm`;
        None when nothing could be changed (the practice copy is then the exact twin)."""
        rng = np.random.default_rng(int(seed))
        model, data = self._mj()
        if self.perturbation is not None:              # a second perturb: the model's own values first
            self._restore_model(model)
        self._orig = {"mass": model.body_mass.copy(), "inertia": model.body_inertia.copy(),
                      "friction": model.geom_friction.copy()}
        groups = []
        for g in self._groups(model):
            dx, dy = rng.uniform(-PERTURB_XY_M, PERTURB_XY_M, 2) if g["kind"] == "free" else (0.0, 0.0)
            yaw = rng.uniform(-PERTURB_YAW_RAD, PERTURB_YAW_RAD)
            fm, ff = rng.uniform(1 - PERTURB_SCALE, 1 + PERTURB_SCALE, 2)
            groups.append(dict(g, dx_m=float(dx), dy_m=float(dy), yaw_rad=float(yaw), mass_scale=float(fm),
                               friction_scale=float(ff)))
        p = {"seed": int(seed), "xy_m": PERTURB_XY_M, "yaw_rad": PERTURB_YAW_RAD, "scale": PERTURB_SCALE,
             "groups": groups, "cloth": None}
        for name, cloth in sorted((getattr(self.S.env._world, "_cloths", None) or {}).items()):
            dx, dy = rng.uniform(-PERTURB_XY_M, PERTURB_XY_M, 2)
            yaw = rng.uniform(-PERTURB_YAW_RAD, PERTURB_YAW_RAD)
            fm, ff = rng.uniform(1 - PERTURB_SCALE, 1 + PERTURB_SCALE, 2)
            p["cloth"] = {"name": name, "dx_m": float(dx), "dy_m": float(dy), "yaw_rad": float(yaw),
                          "mass_scale": float(fm), "friction_scale": float(ff)}
        self._apply_perturbation(p)
        self.perturbation = p
        moved = [g for g in groups if g["applied"] > 0] + ([p["cloth"]] if p["cloth"] else [])
        cats = set()
        if any(g["dx_m"] or g["dy_m"] for g in moved):
            cats.add("position")
        if any(g["yaw_rad"] for g in moved):
            cats.add("heading")
        if groups or p["cloth"]:
            cats |= {"mass", "friction"}
        if not cats:
            self.perturbation_record = None
            return None
        rec = {k: v for k, v in p.items() if k != "groups"}
        rec["groups"] = [{k: v for k, v in g.items() if k != "parts" and not k.startswith("_")}
                         | {"bodies": len(self._bodies_of(model, g))} for g in groups]
        rec["categories"] = sorted(cats)
        rec["max_move_mm"] = round(max([g.get("max_move_mm", 0.0) for g in groups]
                                       + [(p["cloth"] or {}).get("max_move_mm", 0.0)]), 3)
        self.perturbation_record = rec
        return rec

    def _restore_model(self, model) -> None:
        o = getattr(self, "_orig", None)
        if o:
            model.body_mass[:] = o["mass"]
            model.body_inertia[:] = o["inertia"]
            model.geom_friction[:] = o["friction"]
        c = getattr(self, "_cloth_orig", None)
        if c:
            cloth = c["cloth"]
            cloth.mass0[:], cloth.inv_mass0[:] = c["mass0"], c["inv_mass0"]
            cloth._apply_masses()
            cloth.model.shape_material_mu.assign(c["shape_mu"])

    @staticmethod
    def _turn(yaw: float) -> tuple[np.ndarray, np.ndarray]:
        c, s = math.cos(yaw), math.sin(yaw)
        return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]), np.array([math.cos(yaw / 2), 0.0, 0.0,
                                                                                  math.sin(yaw / 2)])

    def _place(self, model, data, g: dict, q0: np.ndarray, scale: float) -> None:
        """Group g at `scale` of its move, from the frozen qpos q0."""
        data.qpos[:] = q0
        R, qz = self._turn(g["yaw_rad"] * scale)
        if g["kind"] == "free":
            for b, j in g["parts"]:
                adr = int(model.jnt_qposadr[j])
                data.qpos[adr:adr + 3] = (g["_pivot"] + R @ (q0[adr:adr + 3] - g["_pivot"])
                                          + np.array([g["dx_m"], g["dy_m"], 0.0]) * scale)
                data.qpos[adr + 3:adr + 7] = _qmul(qz, q0[adr + 3:adr + 7])
        else:                                         # the turn in each link's parent frame, about its clamp point
            for b, j in g["parts"]:
                adr, qp = int(model.jnt_qposadr[j]), g["_parent_quat"][b]
                local = _qmul(_qmul(qp * np.array([1.0, -1.0, -1.0, -1.0]), qz), qp)
                data.qpos[adr:adr + 4] = _qmul(local, q0[adr:adr + 4])

    def _apply_perturbation(self, p: dict) -> None:
        import mujoco
        model, data = self._mj()
        q0 = data.qpos.copy()
        base = self._depths(model, data)
        eq0 = self._eq_gap(model, data)
        xpos0 = data.xpos.copy()
        for g in p["groups"]:
            bodies = self._bodies_of(model, g)
            if g["kind"] == "free":
                g["_pivot"] = np.array([*xpos0[bodies, :2].mean(axis=0), 0.0])
            else:
                g["_pivot"] = np.array([*data.xanchor[g["parts"][0][1], :2], 0.0])
                g["_parent_quat"] = {b: data.xquat[int(model.body_parentid[b])].copy() for b, _ in g["parts"]}
            reach = float(np.linalg.norm(xpos0[bodies, :2] - g["_pivot"][:2], axis=1).max()) if bodies else 0.0
            if reach * abs(g["yaw_rad"]) > PERTURB_XY_M:  # the turn: at most PERTURB_XY_M of arc at the farthest body
                g["yaw_rad"] = math.copysign(PERTURB_XY_M / reach, g["yaw_rad"])
            scale = 1.0
            for _ in range(5):
                self._place(model, data, g, q0, scale)
                now = self._depths(model, data)
                if (all(d <= base.get(k, 0.0) + PERTURB_MAX_NEW_DEPTH_M for k, d in now.items())
                        and self._eq_gap(model, data) <= eq0 + PERTURB_MAX_EQ_M):
                    break
                scale *= 0.5
            else:
                scale = 0.0
            self._place(model, data, g, q0, scale)
            mujoco.mj_kinematics(model, data)
            g["applied"] = scale
            g["max_move_mm"] = round(1000.0 * float(np.linalg.norm(data.xpos[bodies] - xpos0[bodies], axis=1).max()), 3) \
                if bodies else 0.0
            q0 = data.qpos.copy()                     # the next group from this one's placed pose
            base = self._depths(model, data)
            eq0 = max(eq0, self._eq_gap(model, data))
            for bb in bodies:
                model.body_mass[bb] = self._orig["mass"][bb] * g["mass_scale"]
                model.body_inertia[bb] = self._orig["inertia"][bb] * g["mass_scale"]
            for gi in range(model.ngeom):
                if int(model.geom_bodyid[gi]) in set(bodies):
                    model.geom_friction[gi, 0] = self._orig["friction"][gi, 0] * g["friction_scale"]
        data.qvel[:] = 0.0
        if p["cloth"]:
            self._perturb_cloth(p["cloth"])
        self._state_changed()

    def _perturb_cloth(self, c: dict) -> None:
        """The sheet as one body: every vertex moved and turned about the sheet's centre (heights kept), at rest; its
        particle masses x mass_scale; its friction against everything else x friction_scale (Newton's VBD mixes the
        sheet's and a shape's coefficients by their geometric mean: each collider's coefficient x friction_scale^2)."""
        cloth = self.S.env._world._cloths[c["name"]]
        if getattr(self, "_cloth_orig", None) is None:
            self._cloth_orig = {"cloth": cloth, "mass0": cloth.mass0.copy(), "inv_mass0": cloth.inv_mass0.copy(),
                                "shape_mu": cloth.model.shape_material_mu.numpy().copy()}
        X0 = cloth.vertices()
        pivot = np.array([*X0[:, :2].mean(axis=0), 0.0])
        reach = float(np.linalg.norm(X0[:, :2] - pivot[:2], axis=1).max())
        if reach * abs(c["yaw_rad"]) > PERTURB_XY_M:
            c["yaw_rad"] = math.copysign(PERTURB_XY_M / reach, c["yaw_rad"])
        R, _ = self._turn(c["yaw_rad"])
        X = pivot + (X0 - pivot) @ R.T + np.array([c["dx_m"], c["dy_m"], 0.0])
        cloth.set_vertices(X)
        if cloth.tick_start is not None:
            cloth.tick_start = X.copy()
        cloth.rebuild_bvh()
        o = self._cloth_orig
        cloth.mass0[:] = o["mass0"] * c["mass_scale"]
        cloth.inv_mass0[:] = np.where(o["inv_mass0"] > 0, o["inv_mass0"] / c["mass_scale"], 0.0)
        cloth._apply_masses()
        cloth.model.shape_material_mu.assign((o["shape_mu"] * c["friction_scale"] ** 2).astype(o["shape_mu"].dtype))
        c["max_move_mm"] = round(1000.0 * float(np.linalg.norm(cloth.vertices() - X0, axis=1).max()), 3)
        c["applied"] = 1.0

    def _state_changed(self) -> None:
        """After writing the MuJoCo state outside a step: the world's forward pass and version (the renderer shows it),
        and the sensors' cached sample of this state dropped."""
        w = self.S.env._world
        w._state_changed()
        self.S.env._sensors.invalidate()


# RoboARC's published safety fields (the standard service's SAFETY_PUBLISHED)
SAFETY_PUBLISHED = ("rules", "scope", "forcing", "task_contact_mm", "held_finger_contact_mm", "review", "soft_volume_ratio",
                    "attachment_stretch_mm", "table_guard", "ik_jumps")


def build() -> RoboARC:
    env = os.environ.get
    return RoboARC(env("RCB_TASK", "cast_coil"), env("RCB_INSTANCE", os.path.join(HERE, "instance.json")))


if __name__ == "__main__":
    from rcb_service import main
    main(build)
