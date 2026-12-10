"""Sim service adapter of Panda Dynamic Scenes' standard and realtime tasks (eai-standard/3.0): one
file for both modes. A standard task runs it behind the shared standard service layer (`python /srv/server.py`:
rcb_service.main(build); docs/protocol/eai-standard.md); a realtime task runs the shared realtime layer
(`python /srv/rcb_realtime.py`, which imports this module and calls build(); docs/protocol/eai-standard.md#realtime,
tasks/pandadyn/README.md "Interface").

The simulator-specific half only: `PandaDyn` implements rcb_service.Sim (the contract documented in rcb_service.py) for
one frozen instance, on the benchmark's own tooling rcb_pandadyn.Session (ManiSkill 3.0.1 / SAPIEN 3.0.3, CPU PhysX at
1000 Hz, one or two I2RT YAM arms behind their Ruckig + torque servos). The two modes share the scene, the action, the
cameras, the proprioception, the success rule, the reset and the trajectory, and differ only in the clock: in standard
mode the world is frozen between the agent's calls; in realtime mode rcb_realtime.py's clock runs on top of the same
service layer, which does not serve the shared layer's additions (`/kinematics`, per-frame camera poses, depth modes). The
protocol, the clock, the episode, the resets, crash recovery and the finalize are rcb_service.py's and rcb_realtime.py's,
unchanged copies of the shared sources (ci_checks/check-tooling-identity.sh).

What the agent gets: the two static cameras (RGB, z-depth on request) with their calibration, the robot's own
proprioception (joints, fingers, hand TCP and tool poses, velocities, apertures, motor torques, the targets in force), the
`joint_position` action (per arm 6 absolute joint targets + the total aperture, clipped to the limits) and POST /reset
within the task's budget (RCB_RESET_BUDGET). Nothing about objects or fixtures leaves this process.

The verdict is the live episode's (tasks/pandadyn/README.md "Grading"): the task's own check as the graded episode ended
in this process, judged by rcb_service after the agent's container is gone; nothing is replayed to grade it. The task's
check is the episode's end (the first control step where it succeeded or failed), so there is no settle window to add
(live_verdict below only records the phase and the end reason). The frozen start is checked when the first episode
begins and after every reset: `start_sha` is the instance's recorded `initial_sha` (rcb_service refuses a scene that
starts elsewhere: instance_mismatch, an infrastructure failure). The video is rendered after the verdict from the graded
episode's rows by this process's Session (render_video: the scene rebuilt, the rows filmed).

Agent-ended episodes (docs/protocol/tasks.md#modes): the task's
check is an event ledger (every phase completed in order, as it happens in a moving scene), so the episode is judged
on it as it happened (end_judgement "events"): the ledger completed at some step (a failure that ends the episode after
that does not take it back; before it, it is 0).
Completing it never ends the episode (rcb_pandadyn Session.run_on): the scene runs on until the agent's end; a
failure event, a forbidden contact, a safety-limit violation or an object out of bounds still ends it (reason "failed":
0 before the ledger completed, a success after it). The task's horizon ends the episode whether or not the ledger completed (a completed
task would otherwise run on past it, and an episode outliving its horizon would show the success), as the step cap
either way: judged on the ledger, so a horizon before completion (upstream's "timeout") is 0, but its reason does not
say so. The environment's step cap (MAX_ROWS) is the step cap too.

Settings (environment/docker-compose.yaml): RCB_INSTANCE (the frozen instance), RCB_TEXTS (texts.json: the task text),
RCB_DATA, RCB_RESET_BUDGET, RCB_WALL_CLOCK_S (rcb_service), and in realtime mode RCB_SLOWDOWN (rcb_realtime).
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["RCB_SESSION_LOG"] = ""
import rcb_pandadyn as M  # noqa: E402

M.SESSION_LOG = ""           # the sidecar's Session is not the agent's interaction log
from rcb_service import main  # noqa: E402

JOINTS = [f"joint{i}" for i in range(1, 7)]   # the I2RT YAM's six arm joints
MOUNT = {"overview": "static, looking at the whole workspace from the front right, above the table",
         "closeup": "static, closer to the task's working area"}


class PandaDyn:
    """One frozen Panda Dynamic Scenes instance behind the rcb_service.Sim contract (see the module docstring)."""

    def __init__(self, instance: str, texts: dict):
        self.instance, self.texts = instance, texts
        self.I = json.load(open(instance))
        self.s = M.Session(self.I)               # not strict: rcb_service checks start_sha when the first episode begins
        self.start_sha = str(self.I["initial_sha"])  # the frozen instance's recorded start (rcb_pandadyn make-instance)
        self.arms = list(self.s.arm_ids)
        self.raw_dim = int(self.s.dim)
        self.control_dt = 1.0 / M.CONTROL_HZ
        self.max_control_steps = int(M.MAX_ROWS)                # the environment's cap; the task's horizon ends it first
        self.horizon_s = float(self.I["horizon_s"])
        self.cameras = tuple(M.CAMERAS)
        self.depth_cameras = self.cameras
        self.layout = [f"{a}_{j}" for a in self.arms for j in JOINTS + ["aperture"]]
        L = M._limits()
        self.lim = np.array([[lo, hi] for _a in self.arms for lo, hi in list(zip(L.LOWER, L.UPPER)) + [(0.0, M.APERTURE_MAX)]],
                            dtype=np.float64)
        qpos = [f"{a}_{j}" for a in self.arms for j in JOINTS + ["finger_left", "finger_right"]]
        self.proprio_layout = (qpos + [f"{a}_tcp_{k}" for a in self.arms for k in ("x", "y", "z", "qw", "qx", "qy", "qz")]
                               + [f"{q}_vel" for q in qpos] + [f"{a}_aperture_m" for a in self.arms]
                               + [f"{a}_{j}_torque" for a in self.arms for j in JOINTS]
                               + [f"{a}_tool_{k}" for a in self.arms for k in ("x", "y", "z", "qw", "qx", "qy", "qz")]
                               + [f"{a}_target_{j}" for a in self.arms for j in JOINTS + ["aperture"]])
        self.cam_info = self.s.camera_info(list(self.cameras))
        self.hw = {c: list(self.s.render_frame(c).shape[:2]) for c in self.cameras}   # warms up the renderer
        self.rs = self.s.robot_spec()
        self.cmd = np.asarray(self.s.hold_action(), dtype=np.float64)
        self.s.run_on = True                # agent-ended episodes: completing the ledger does not end the episode
        self.end_judgement = "events"       # the ledger as it happened (see the module docstring)

    # ------------------------------------------------------------------ the rcb_service.Sim contract
    def spec(self) -> dict:
        na, nq = len(self.arms), 8 * len(self.arms)
        return {
            "simulator": "maniskill (Panda Dynamic Scenes on ManiSkill 3.0.1 / SAPIEN 3.0.3, CPU PhysX at 1000 Hz)",
            "robot": "i2rt-yam" if na == 1 else "i2rt-yam-bimanual",
            "task_text": self.texts["task_text"],
            "episode": (("an episode ends at your POST /finish, at the first control step where the task has failed (a "
                         "failure event, a forbidden contact, a safety-limit violation, an object out of bounds), at the "
                         f"task's horizon of {self.horizon_s:g} s of robot time, {int(round(self.horizon_s * M.CONTROL_HZ))} "
                         "control steps (a failure unless every phase is done by then), after "
                         f"{self.max_control_steps} control steps, when your time is up, or on a simulator error; every "
                         "phase done in order counts as it happens, and a success does not end it")),
            "action_types": {"joint_position": {
                "dim": self.raw_dim, "layout": self.layout,
                "lower": self.lim[:, 0].round(4).tolist(), "upper": self.lim[:, 1].round(4).tolist(),
                "units": "rad for <arm>_joint1..6 (absolute targets); <arm>_aperture: the total gripper opening target in "
                         "metres (0 = closed .. 0.0939 = open)",
                "semantics": "the environment's own action, one row per 10 ms control step: each arm's servo turns its "
                             "latest targets into a jerk-limited reference motion (Ruckig, joints synchronised) within its "
                             "speed, acceleration and jerk limits (robot_spec.servo) and tracks it with torque control; rows "
                             "dt apart (a multiple of control_dt), `linear` (default: a straight line from the targets in "
                             "force) or `hold`; out-of-limit values are clipped and reported (meta clipped)"}},
            "cameras": {c: {"hw": self.hw[c], "mounted": MOUNT[c], "intrinsic_cv": self.cam_info[c]["intrinsic_cv"],
                            "extrinsic_cv": self.cam_info[c]["extrinsic_cv"], "cam2world_gl": self.cam_info[c]["cam2world_gl"],
                            "depth_range_m": self.cam_info[c]["depth_range_m"]} for c in self.cameras},
            "proprio_groups": {
                "joint_pos": [0, nq, "measured joint positions per arm (yam-0 first): joint1..6 (rad), finger_left, "
                                     "finger_right (m)"],
                "tcp_pose": [nq, 7 * na, "measured hand TCP pose per arm, x y z (m) + quaternion wxyz, world frame"],
                "joint_vel": [nq + 7 * na, nq, "measured joint velocities, the joints of joint_pos"],
                "gripper_opening": [2 * nq + 7 * na, na, "measured aperture per arm (m): 0 closed .. 0.0939 open"],
                "joint_effort": [2 * nq + 8 * na, 6 * na, "the servo's commanded motor torques per arm, joint1..6 (N m)"],
                "tool_pose": [2 * nq + 14 * na, 7 * na, "each arm's task tool frame (the hand TCP without a tool), x y z + "
                                                        "wxyz, world frame"],
                "target": [2 * nq + 21 * na, 7 * na, "each arm's targets in force (joint1..6, aperture)"]},
            "static": {"arms": {a: {"role": self.rs["arms"][a]["role"], "tool": self.rs["arms"][a]["tool"]} for a in self.arms}},
            "world": {"frame": "the scene's world frame: z up, the table top is the plane z = 0; the arm bases are in "
                               "robot_spec.arms", "up": "+z", "units": {"length": "m", "angle": "rad", "time": "s"},
                      "quaternion_order": "wxyz",
                      "camera_axes": "intrinsic_cv / extrinsic_cv: OpenCV camera axes (x right, y down, z forward); "
                                     "cam2world_gl: OpenGL axes"},
            "robot_spec": self.rs,
            "depth": {"cameras": list(self.depth_cameras), "units": "z-depth in metres along the optical axis, pixel for "
                      "pixel with the camera's image; 0 = no reading"},
        }

    def interpolable(self, typ: str) -> bool:
        return True

    def images(self, cameras: list[str], depth: bool) -> tuple[dict, dict]:
        rgb, dep = {}, {}
        for c in cameras:
            rgb[c] = self.s.render_frame(c)                       # captures the camera (rendering never steps physics)
            if depth:
                dep[c] = self.s._depth_of(c)                      # the same capture's depth buffer
        return rgb, dep

    def proprio(self) -> np.ndarray:
        P, A = self.s.proprio(), self.arms
        cols = ([v for a in A for v in P[a]["q"]] + [v for a in A for v in P[a]["tcp_pose"]]
                + [v for a in A for v in P[a]["qd"]] + [P[a]["aperture"] for a in A]
                + [v for a in A for v in P[a]["torque"]] + [v for a in A for v in P[a]["tool_pose"]]
                + [v for a in A for v in P[a]["target"]])
        return np.array(cols, dtype=np.float32)

    def clip(self, typ: str, rows: np.ndarray) -> tuple[np.ndarray, list]:
        rows = np.asarray(rows, dtype=np.float64)
        out = np.clip(rows, self.lim[:, 0], self.lim[:, 1])
        report = [{"row": int(i), "index": int(j), "reason": f"{self.layout[j]} limit [{self.lim[j, 0]:.4f},{self.lim[j, 1]:.4f}]"}
                  for i, j in np.argwhere(out != rows)]
        return out, report

    def to_sim(self, typ: str, row: np.ndarray) -> np.ndarray:
        return np.asarray(row, dtype=np.float64)                  # clipped already: Session.step executes it as it is

    def command(self, typ: str) -> np.ndarray:
        return self.cmd

    def hold(self) -> tuple[str, np.ndarray]:
        return "joint_position", self.cmd

    def step(self, row: np.ndarray) -> tuple[bool, bool, dict]:
        over = self.s.step(row)
        self.cmd = np.asarray(row, dtype=np.float64).copy()
        if over:
            # a failure (its reason); or the task's horizon or the environment's step cap: one step cap, judged on the
            # ledger, whether or not every phase was done by then (horizon's own "timeout" failure included), so the
            # end's reason never tells the agent whether it succeeded
            why = self.s.u.events.failure_reason
            if why and not (why == "timeout" and self.s.horizon_end):
                return True, False, {"why": str(why)}
            return True, bool(self.s.success()), {"step_cap": True, "why": "step_cap"}
        return False, bool(self.s.success()), {}

    def reset(self) -> None:
        self.s.reset()                                            # the scene rebuilt and reset with the instance's seed
        self.cmd = np.asarray(self.s.hold_action(), dtype=np.float64)

    def state_sha(self) -> str:
        return self.s.state_sha()

    # ------------------------------------------------------------------ the practice copy (a -realtime-sim task)
    # docs/protocol/eai-standard.md "Realtime with sim access": the practice copy (rcb_practice.py) perturbs its scene
    # after every build and reset with the shared default: the start pose of every free object (Session.objects) by at
    # most 3 mm in x and y and 2 degrees about the vertical, its mass and friction by at most +-10 %. The live scene is
    # never perturbed. A reset rebuilds the scene from the instance, so each perturbation starts from the instance's values.
    # A family without free objects (D08: the robot drives a pendulum) has the mass and friction of its fixtures' links
    # perturbed instead.
    PERTURB_TRIES = 8         # candidate perturbations tried, in order, until one is physically valid
    PERTURB_CHECK_STEPS = 200  # each is first held still for 2 s of robot time (200 control steps)

    def perturb(self, seed: int) -> dict | None:
        """The shared default, physically checked. Candidate k uses the seed seed + 7919 k. A candidate is valid when its
        scene, held still for PERTURB_CHECK_STEPS control steps, stays physically valid (e.g. no object pushed into a wall
        past the 4 mm penetration rule) and ends no differently from the unperturbed scene held the same way. The first
        valid candidate is chosen once per process and reapplied after every reset. If none is valid, only the masses
        and friction are perturbed and the start poses stay the instance's."""
        import rcb_practice                       # beside this file in a -realtime-sim task's sim sidecar
        if getattr(self, "_perturb_choice", None) is None:
            base = self._hold_outcome()           # the unperturbed scene, held still
            choice = -1
            for k in range(self.PERTURB_TRIES):
                self.reset()
                rcb_practice.default_perturb(self, seed + 7919 * k)
                valid, reason = self._hold_outcome()
                if valid and reason == base[1]:
                    choice = k
                    break
            self._perturb_choice = choice
            self.reset()
        k = self._perturb_choice
        if k >= 0:
            out = rcb_practice.default_perturb(self, seed + 7919 * k)
            if out is not None:
                out["candidate"] = k
            return out
        rng = rcb_practice._rng(seed)             # no valid pose candidate: dynamics only
        dyn = {n: {kk: v * float(rng.uniform(1.0 - rcb_practice.SCALE, 1.0 + rcb_practice.SCALE))
                   for kk, v in sorted(d.items())} for n, d in sorted(self.dynamics().items())}
        self.set_dynamics(dyn)
        return {"poses": {}, "poses_note": f"no valid pose candidate in {self.PERTURB_TRIES}",
                "dynamics": {n: {kk: round(v, 6) for kk, v in d.items()} for n, d in dyn.items()},
                "scale": rcb_practice.SCALE, "candidate": -1}

    def _hold_outcome(self) -> tuple:
        """(still physically valid, failure reason) after holding the current scene still for PERTURB_CHECK_STEPS."""
        hold = np.asarray(self.s.hold_action(), dtype=np.float64)
        for _ in range(self.PERTURB_CHECK_STEPS):
            if self.s.step(hold):
                break
        ev = self.s.u.events
        return bool(ev.valid), ev.failure_reason

    def _bodies(self) -> dict:
        from panda_dynamics.props.primitives import body
        return {n: (o, body(o)) for n, o in self.s.u.objects.items()
                if not getattr(body(o), "kinematic", False)}

    def movable_poses(self) -> dict:
        return {n: [float(v) for v in np.asarray(rb.entity_pose.p).reshape(-1)]
                + [float(v) for v in np.asarray(rb.entity_pose.q).reshape(-1)] for n, (_o, rb) in self._bodies().items()}

    def set_poses(self, poses: dict) -> None:
        import sapien
        B = self._bodies()
        for n, pq in poses.items():
            B[n][0].set_pose(sapien.Pose(np.asarray(pq[:3], dtype=np.float32), np.asarray(pq[3:7], dtype=np.float32)))

    def _dyn_bodies(self) -> dict:
        """The bodies whose mass and friction the practice copy perturbs: the free objects, else the fixtures' links."""
        B = {n: rb for n, (_o, rb) in self._bodies().items()}
        if not B:
            for n, f in self.s.u.fixtures.items():
                link = getattr(f.link, "_objs", [f.link])[0]
                B[f"fixture:{n}"] = link
        return {n: rb for n, rb in B.items() if getattr(rb, "collision_shapes", None)}

    def dynamics(self) -> dict:
        if not hasattr(self, "_nominal_dyn"):     # the instance's values (a reset restores them; never compound)
            self._nominal_dyn = {n: {"mass": float(rb.mass),
                                     "friction": float(rb.collision_shapes[0].physical_material.static_friction)}
                                 for n, rb in self._dyn_bodies().items()}
        return {n: dict(d) for n, d in self._nominal_dyn.items()}

    def set_dynamics(self, dyn: dict) -> None:
        import sapien
        nominal, B = self.dynamics(), self._dyn_bodies()
        for n, d in dyn.items():
            rb = B[n]
            if "mass" in d:
                rb.mass = float(d["mass"])
            if "friction" in d:                   # static and dynamic friction scaled alike, restitution kept
                k = float(d["friction"]) / nominal[n]["friction"] if nominal[n]["friction"] else 1.0
                for sh in rb.collision_shapes:
                    m = sh.physical_material
                    sh.set_physical_material(sapien.physx.PhysxMaterial(float(m.static_friction) * k,
                                                                        float(m.dynamic_friction) * k,
                                                                        float(m.restitution)))

    def live_verdict(self, rows: np.ndarray, success: bool) -> dict:
        """The benchmark's own record of the live episode as it ended (no "success": the task's check already is the
        episode's end, so nothing is taken away): the phases completed and why the episode ended."""
        return {"phase": int(self.s.u.phase), "end_reason": self.s.end_reason() or ""}

    def save_trajectory(self, rows: np.ndarray, path: str, meta: dict) -> None:
        self.s.save_trajectory(rows, path, meta)

    def render_video(self, rows: np.ndarray, path: str) -> None:
        from PIL import Image
        self.s.render_video(rows, path, fps=25, camera="overview")
        Image.fromarray(self.s.render_frame("overview")).save(os.path.splitext(path)[0] + ".last.png")


def build() -> PandaDyn:
    env = os.environ.get
    texts = json.load(open(env("RCB_TEXTS", os.path.join(HERE, "texts.json"))))
    return PandaDyn(env("RCB_INSTANCE", os.path.join(HERE, "instance.json")), texts)


if __name__ == "__main__":
    main(build)
