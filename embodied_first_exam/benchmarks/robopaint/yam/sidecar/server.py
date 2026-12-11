"""Sim service adapter of the RoboPaint YAM tasks (eai-standard/3.0): one file for the standard and realtime modes, as
PandaDyn's. A standard task runs it behind the shared standard service layer (`python /srv/server.py`:
rcb_service.main(build); docs/protocol/eai-standard.md); a realtime task runs the shared realtime layer
(`python /srv/rcb_realtime.py`, which imports this module and calls build(); docs/protocol/eai-standard.md#realtime).

The simulator-specific half only: `RoboPaintYAM` implements rcb_service.Sim (the contract documented in rcb_service.py)
for one frozen instance, on the benchmark's own tooling rcb_brush_strict.Session (ManiSkill 3.0.1 / SAPIEN 3.0.3, CPU
PhysX at 100 Hz, control at 20 Hz; an I2RT YAM holding a Chinese brush, the mark from the dynamic virtual brush of
rcb_brush.py). The protocol, the episode, the resets, crash recovery and the finalize are rcb_service.py's and
rcb_realtime.py's, unchanged copies of the shared sources.

What the agent gets: four static cameras (RGB, z-depth on request) with their calibration, the robot's own
proprioception (joints, the brush tip's pose, velocities, drive torques, the targets in force), two actions --
`joint_position` (the YAM's 6 absolute joint targets) and `ee_pose` (the brush tip's pose; one IK solve per control
step) -- and POST /reset within the task's budget (RCB_RESET_BUDGET). Every control step's joint targets move at most
each joint's speed limit times the control period from the targets before them (a larger jump is approached at that
speed and reported as `rate_limited` in the step's info). Nothing about the sheets except camera images leaves this
process: no score, no exact canvas, no brush state.

A reset (and every episode's start) is the frozen instance: blank sheets, the robot at its start pose, the brush loaded
with ink (the operator's reset on the real robot: a fresh sheet and a re-inked brush). Ink is permanent within an
episode.

The verdict is the live episode's: the task's rule (rcb_brush_strict: the picture rule and the process rules) on the
main sheet as the episode leaves it (end_judgement "state"). The adapter scores the main sheet whenever an inked contact
on it has ended (strokes in progress are not yet on the sheet) and reports that as step()'s success, which the service
keeps hidden. live_verdict() then commits a stroke still pressed when the episode ended and scores the sheet once more
with every metric (final.json); a stroke pressed at the end can take a success away, never give one. The video is
rendered after the verdict from the graded episode's rows by this process's Session.

Settings (environment/docker-compose.yaml): RCB_INSTANCE (the graders' frozen instance: the sidecar is trusted),
RCB_TEXTS (texts.json: the task text), RCB_DATA, RCB_RESET_BUDGET, RCB_WALL_CLOCK_S (rcb_service), and in realtime mode
RCB_SLOWDOWN (rcb_realtime).
"""
from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["RCB_SESSION_LOG"] = ""
import rcb_brush_strict as M  # noqa: E402

M.SESSION_LOG = ""            # the sidecar's Session is not the agent's interaction log
from rcb_service import InstanceMismatch, main  # noqa: E402

CAMERAS = ("canvas_cam", "practice_cam", "scene_cam", "side_cam")
MOUNT = {"canvas_cam": "static, straight down above the main sheet (its image covers the sheet)",
         "practice_cam": "static, straight down above the practice sheet",
         "scene_cam": "static, across the board towards the robot, from above",
         "side_cam": "static, a grazing view along the board's surface from the robot's right (the brush's height above "
                     "the paper)"}
METRICS = ("success", "image_success", "strict_ok", "iou", "boundary_f", "min_stroke_coverage", "stray_frac",
           "n_strokes_counted", "strokes_counted_ok", "path_mm", "max_path_mm", "mark_width_mm", "min_mark_width_mm",
           "colour_in", "scribble_share", "scribble_ok", "final_reward")


class RoboPaintYAM:
    """One frozen RoboPaint YAM instance behind the rcb_service.Sim contract (see the module docstring)."""

    def __init__(self, instance: str, texts: dict, render: bool = True):
        self.texts = texts
        self.s = M.Session(instance=instance, render=render)
        if not self.s.yam:
            raise InstanceMismatch("this adapter serves the YAM instances (instance['robot']['kind'] == 'i2rt-yam')")
        if not self.s.instance_exact:
            raise InstanceMismatch(f"instance sha {self.s.instance_sha} != the frozen {self.s.inst.get('instance_sha')}")
        self.raw_dim = int(self.s.adim)
        self.control_dt = 1.0 / M.CONTROL_HZ
        self.max_control_steps = int(self.s.max_steps)
        self.cameras = CAMERAS
        self.depth_cameras = CAMERAS
        self.joints = list(self.s.joint_names)
        self.lim = np.asarray(self.s._qlim, np.float64)
        self.vmax = np.asarray([d[3] for d in self.s._drives], np.float64)
        self.max_dq = self.vmax * self.control_dt                  # rad per control step, the motors' speed limits
        self.proprio_layout = (self.joints + ["tip_x", "tip_y", "tip_z", "tip_qw", "tip_qx", "tip_qy", "tip_qz"]
                               + [f"{j}_vel" for j in self.joints] + [f"{j}_effort" for j in self.joints]
                               + [f"{j}_target" for j in self.joints])
        self.rs = self.s.robot_spec()
        self.kin = self.s.kinematics_spec()
        if render:
            self.cam_info = self.s.camera_info(list(self.cameras))
            self.hw = {c: list(self.s.render_frame(c).shape[:2]) for c in self.cameras}   # warms up the renderer
        self.end_judgement = "state"
        self._fresh()

    def _fresh(self) -> None:
        self.q_cmd = np.asarray(self.s.hold_action(), np.float64)        # the joint targets in force (the last sim row)
        p, q = self.s.tip_pose()
        self.cmd = {"joint_position": self.q_cmd.copy(), "ee_pose": np.concatenate([p, q]).astype(np.float64)}
        self._pending: tuple[str, np.ndarray] | None = None
        self._n_main = 0                       # main-sheet contacts already scored
        self._ok = False                       # the task's rule on the committed main sheet

    # ------------------------------------------------------------------ the rcb_service.Sim contract
    def spec(self) -> dict:
        n = self.raw_dim
        return {
            "simulator": "maniskill (RoboPaint on ManiSkill 3.0.1 / SAPIEN 3.0.3, CPU PhysX at 100 Hz, control at 20 Hz)",
            "robot": M.YAM_KIND,
            "task_text": self.texts["task_text"],
            "episode": ("an episode ends at your POST /finish, after "
                        f"{self.max_control_steps} control steps ({self.max_control_steps * self.control_dt / 60:g} min of "
                        "robot time), when your time is up, or on a simulator error; painting has no terminal state, so "
                        "nothing else ends it; the main sheet is judged as the episode leaves it"),
            "action_types": {
                "joint_position": {
                    "dim": n, "layout": self.joints, "lower": self.lim[:, 0].round(5).tolist(),
                    "upper": self.lim[:, 1].round(5).tolist(), "units": "rad (absolute joint targets)",
                    "semantics": "one row per 50 ms control step to the YAM's joint-position PD drives; rows dt apart (a "
                                 "multiple of control_dt), `linear` (default: a straight line from the targets in force) or "
                                 "`hold`; out-of-limit values are clipped and reported (meta clipped); each control step's "
                                 "targets move at most max_joint_step_rad from the step before (the motors' speed limits)"},
                "ee_pose": {
                    "dim": 7, "layout": ["x", "y", "z", "qw", "qx", "qy", "qz"],
                    "units": "m, world frame; quaternion wxyz (normalised on arrival)",
                    "semantics": "the brush tip's pose (robot_spec.tcp 'tip'); rows dt apart, `linear` (default) or `hold`: "
                                 "every control step's interpolated pose is turned into joint targets by one IK solve "
                                 "(kinematics.ik, warm-started from the targets in force, no collision checking), then "
                                 "limited like joint_position rows; a pose the YAM cannot reach ends at the IK's closest "
                                 "answer"}},
            "max_joint_step_rad": self.max_dq.round(4).tolist(),
            "cameras": {c: {"hw": self.hw[c], "mounted": MOUNT[c], "intrinsic_cv": self.cam_info[c]["intrinsic_cv"],
                            "extrinsic_cv": self.cam_info[c]["extrinsic_cv"],
                            "cam2world_gl": self.cam_info[c]["cam2world_gl"]} for c in self.cameras},
            "proprio_groups": {
                "joint_pos": [0, n, "measured joint positions joint1..6 (rad)"],
                "tcp_pose": [n, 7, "the brush tip (TCP) pose, x y z (m) + quaternion wxyz, world frame"],
                "joint_vel": [n + 7, n, "measured joint velocities (rad/s)"],
                "joint_effort": [2 * n + 7, n, "the PD drives' torques (N m)"],
                "target": [3 * n + 7, n, "the joint targets in force (rad)"]},
            "world": {"frame": "z up, the table top is the plane z = 0; the robot's base is robot_spec.base",
                      "up": "+z", "units": {"length": "m", "angle": "rad", "time": "s"}, "quaternion_order": "wxyz",
                      "camera_axes": "intrinsic_cv / extrinsic_cv: OpenCV camera axes (x right, y down, z forward); "
                                     "cam2world_gl: OpenGL axes"},
            "robot_spec": self.rs,
            "kinematics": {k: v for k, v in self.kin.items() if k != "endpoint"},
            "scene": self._static(),
            **({"practice": {"perturbs": list(self.practice_perturbs)}} if self.practice_perturbs else {}),
            "depth": {"cameras": list(self.depth_cameras), "units": "z-depth in metres along the optical axis, pixel for "
                      "pixel with the camera's image; 0 = no reading; geometry only (ink never shows in depth)"},
        }

    def _static(self) -> dict:
        """What a person at the bench knows without measuring: the sheets' sizes and rasters, the picture's frame, the
        stroke cap, the ink stone's size and the brush. Where things lie in the world is not given (the cameras show it;
        tasks/robopaint/README.md); the instance's facts, never the mark's model."""
        s, br, w = self.s, self.s.inst["brush"], self.s.inst["wells"]
        sh = {n: {k: v for k, v in f.items() if k not in ("center_xy", "surface_z")} for n, f in s.sheet_facts().items()}
        for n in sh:
            sh[n].update(scored=n == "main", note="scored" if n == "main" else "for test strokes: never scored, never counted")
        return {
            "sheets": sh,
            "paper_frame": "each sheet is axis-aligned; its millimetres: X to the robot's right, Y towards the robot, origin "
                           "at the sheet's far-left corner seen from the base",
            "target_image": {"file": "/app/target.png", "size_px": [s.geo.rows, s.geo.cols], "covers": "the whole main sheet",
                             "mm_per_px": round(s.geo.px_m * 1000, 6),
                             "pixel_to_paper_mm": "pixel (column u, row v), from 0 at the top-left: centre at X = (u + 0.5) "
                                                  "* mm_per_px, Y = (v + 0.5) * mm_per_px (main sheet millimetres)",
                             "orientation": "row 0 = the sheet's far edge, column 0 = its left edge seen from the base; = "
                                            "canvas_cam's orientation"},
            "strokes": {"max_strokes_on_main_sheet": int(s.inst["target"]["success"]["max_strokes"]),
                        "stroke": "one continuous contact of the inked tip with the main sheet",
                        "practice_sheet": "strokes there are never scored and never counted"},
            "ink_stone": {"radius_m": float(w["wells"][0]["radius_m"]), "plate_half_size_m": w["plate_half_size"],
                          "rule": w["rule"]},
            "brush": {"kind": "a Chinese writing brush (soft hair tuft) held in the YAM's gripper",
                      "tuft_length_m": float(br["bristle_m"]), "handle_stop_depth_m": float(br["bristle_m"]),
                      "hold": "vertical (the tuft points straight down at the start)",
                      "starts": "inked (dipped and blotted before the episode)",
                      "loaded": "not reported by the robot; the tuft looks dark on the cameras when it is inked"},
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
        p, q = self.s.tip_pose()
        return np.concatenate([self.s.joint_positions(), p, q, self.s.joint_velocities(), self.s.joint_efforts(),
                               self.q_cmd]).astype(np.float32)

    def clip(self, typ: str, rows: np.ndarray) -> tuple[np.ndarray, list]:
        rows = np.asarray(rows, dtype=np.float64)
        if typ == "joint_position":
            out = np.clip(rows, self.lim[:, 0], self.lim[:, 1])
            return out, [{"row": int(i), "index": int(j), "reason": f"{self.joints[j]} limit "
                          f"[{self.lim[j, 0]:.4f},{self.lim[j, 1]:.4f}]"} for i, j in np.argwhere(out != rows)]
        out, report = rows.copy(), []
        for i, r in enumerate(out):
            nq = float(np.linalg.norm(r[3:]))
            if nq < 1e-9:
                out[i, 3:] = self.cmd["ee_pose"][3:]
                report.append({"row": i, "index": 3, "reason": "zero quaternion: the orientation in force is kept"})
            else:
                out[i, 3:] = r[3:] / nq
        return out, report

    def _limit(self, q: np.ndarray) -> np.ndarray:
        """The next control step's joint targets within the joint limits and at most max_dq from the targets in force."""
        q = np.clip(np.asarray(q, np.float64), self.lim[:, 0], self.lim[:, 1])
        return self.q_cmd + np.clip(q - self.q_cmd, -self.max_dq, self.max_dq)

    def to_sim(self, typ: str, row: np.ndarray) -> np.ndarray:
        row = np.asarray(row, dtype=np.float64)
        if typ == "ee_pose":
            q = self.s.ik(row[:3], row[3:], q_init=self.q_cmd)[0]   # warm-started from the targets in force
        else:
            q = row
        self._pending = (typ, row.copy())
        return self._limit(q)

    def command(self, typ: str) -> np.ndarray:
        return self.cmd[typ]

    def hold(self) -> tuple[str, np.ndarray]:
        return "joint_position", self.cmd["joint_position"]

    def step(self, row: np.ndarray) -> tuple[bool, bool, dict]:
        row = np.asarray(row, dtype=np.float64)
        self.s.step(row.astype(np.float32))
        info = {}
        typ, agent_row = self._pending if self._pending is not None else ("joint_position", row)
        self._pending = None
        if typ == "joint_position" and np.any(np.abs(agent_row - row) > 1e-9):
            info["rate_limited"] = True
        self.q_cmd = row.copy()
        self.cmd["joint_position"] = row.copy()
        if typ == "ee_pose":
            self.cmd["ee_pose"] = agent_row
        else:
            p, q = self.s.fk(row)
            self.cmd["ee_pose"] = np.concatenate([p, q])
        n_main = sum(1 for st in self.s.painter.strokes if st["sheet"] == "main")
        if n_main != self._n_main:                     # a contact with the main sheet has ended: the sheet changed
            self._n_main = n_main
            self._ok = bool(self.s.score().get("success"))
        return False, self._ok, info

    def reset(self) -> None:
        self.s.reset()                                 # blank sheets, the start pose, the brush loaded (the instance)
        self._fresh()

    def state_sha(self) -> str:
        return self.s.state_sha()

    def live_verdict(self, rows: np.ndarray, success: bool) -> dict:
        """The main sheet as the episode left it, a stroke still pressed committed: every metric of the task's rule
        (final.json). Its "success" can only take a success away (a pressed stroke that spoils the sheet)."""
        self.s.painter.finish()
        sc = self.s.score()
        out = {f"sheet_{k}": sc[k] for k in METRICS if k in sc and sc[k] is not None}
        out["success"] = bool(sc.get("success"))
        return out

    def save_trajectory(self, rows: np.ndarray, path: str, meta: dict) -> None:
        self.s.save_trajectory(np.asarray(rows, np.float32), path, meta)

    def render_video(self, rows: np.ndarray, path: str) -> None:
        rows = np.asarray(rows, np.float32)
        self.s.render_video(rows, path, every=max(2, int(math.ceil(len(rows) / M.MAX_VIDEO_FRAMES))), fps=10)

    # ------------------------------------------------------------------ the practice copy (a -realtime-sim task)
    # docs/protocol/eai-standard.md "Realtime with sim access": the practice copy (rcb_practice.py) calls perturb(seed)
    # after every build and reset. RoboPaint has no free objects; what differs on a real bench from one setup to the next
    # is where the sheets and the ink stone lie and how the brush, ink and paper mark. So the practice scene moves each
    # sheet and the ink stone by at most PERTURB_POS_M in x and y (the sheets' surface by at most PERTURB_Z_M: paper and
    # felt thickness), and, with PERTURB_BRUSH, scales the brush model's width, drag and offset curves (ink load and paper absorbency: how wide
    # and how long a press marks; hair stiffness: how far the hairs trail) by factors in [1 - PERTURB_SCALE, 1 +
    # PERTURB_SCALE]. The sheets stay square to the robot (their rasters are axis-aligned). Each perturbation starts
    # from the frozen instance's values (never compounds); the cameras stay where they are. The live scene is never
    # perturbed.
    # perturb() records what it changed as categories (docs/protocol/eai-standard.md "Realtime with sim access"; the
    # task's instruction names them, scripts/realtime_sim_twin.py --perturbs): "position" (the sheets and the ink stone)
    # and, with PERTURB_BRUSH, "brush" (the marks' width, drag and offset curves); the practice copy's spec() reports them
    # as practice.perturbs.
    PERTURB_POS_M, PERTURB_Z_M, PERTURB_SCALE = 0.003, 0.0003, 0.10
    PERTURB_BRUSH = True
    practice_perturbs = None

    def perturb(self, seed: int) -> dict:
        import copy
        import sapien
        s, u = self.s, self.s.u
        if not hasattr(self, "_nominal"):
            self._nominal = copy.deepcopy({k: s.inst[k] for k in ("sheets", "wells", "brush")})
        rng = np.random.default_rng(np.random.SeedSequence([int(seed), 0x9A7C]))
        nom = copy.deepcopy(self._nominal)
        out = {"pos_m": self.PERTURB_POS_M, "z_m": self.PERTURB_Z_M, "scale": self.PERTURB_SCALE, "sheets": {}}
        for sh in nom["sheets"]:
            dx, dy = (float(v) for v in rng.uniform(-self.PERTURB_POS_M, self.PERTURB_POS_M, 2))
            dz = float(rng.uniform(-self.PERTURB_Z_M, self.PERTURB_Z_M))
            sh["center_xy"] = [sh["center_xy"][0] + dx, sh["center_xy"][1] + dy]
            sh["z"] = float(sh["z"]) + dz
            out["sheets"][sh["name"]] = {"dx_m": round(dx, 6), "dy_m": round(dy, 6), "dz_m": round(dz, 6)}
        dx, dy = (float(v) for v in rng.uniform(-self.PERTURB_POS_M, self.PERTURB_POS_M, 2))
        w = nom["wells"]
        w["plate_center_xy"] = [w["plate_center_xy"][0] + dx, w["plate_center_xy"][1] + dy]
        for well in w["wells"]:
            well["center_xy"] = [well["center_xy"][0] + dx, well["center_xy"][1] + dy]
        out["ink_stone"] = {"dx_m": round(dx, 6), "dy_m": round(dy, 6)}
        b = nom["brush"]
        cats = ["position"]
        if self.PERTURB_BRUSH:
            out["brush"] = {}
            for k in ("width_cm", "drag_cm", "offset_cm"):
                f = float(rng.uniform(1.0 - self.PERTURB_SCALE, 1.0 + self.PERTURB_SCALE))
                b[k] = [float(c) * f for c in b[k]]
                out["brush"][k + "_factor"] = round(f, 6)
            cats.append("brush")
        self.practice_perturbs = sorted(cats)
        out["categories"] = self.practice_perturbs
        # the scene: the sheets' and the plate's actors, then a painter on the moved geometry
        s.inst.update(nom)
        s.sheets = M.sheets_from_inst(s.inst)
        s.geo = s.sheets["main"]
        s.wells_ = M.Wells(s.inst["wells"])
        s.painter = M.make_painter(s.inst, s.sheets, s.wells_)
        u.painter, u.sheets, u.wells = s.painter, s.painter.sheets, s.painter.wells
        actors = u.scene.actors
        for name, sh in s.sheets.items():
            a = actors.get(f"sheet_{name}")
            if a is not None:
                a.set_pose(sapien.Pose(p=[sh.center[0], sh.center[1], sh.z + 2e-4]))
        if "plate" in actors:
            d = s.inst["wells"]
            hz = float(d["plate_half_size"][2])
            actors["plate"].set_pose(sapien.Pose(p=[d["plate_center_xy"][0], d["plate_center_xy"][1], float(d["plate_top_z"]) - hz]))
        s._frame_version = -1
        self._fresh()
        return out

    # ------------------------------------------------------------------ the realtime layer's camera worker
    def render_state(self) -> dict:
        """What the cameras show (a copy for the realtime layer's camera worker): the joints and the two sheets' ink
        (uint8 coverage, the stroke in progress included) and whether the brush carries ink (its colour)."""
        pt = self.s.painter
        return {"qpos": self.s.robot.get_qpos()[0].cpu().numpy().astype(np.float32),
                "ink": {n: np.round(np.clip(pt.display_ink(n), 0, 1) * 255).astype(np.uint8) for n in self.s.sheets},
                "loaded": bool(pt.loaded)}

    def render_from(self, state: dict, cameras: list[str], depth: bool) -> tuple[dict, dict]:
        """Draw a render_state() copy with this process's own scene (it never steps)."""
        import torch
        s, pt = self.s, self.s.painter
        s.robot.set_qpos(torch.as_tensor(np.asarray(state["qpos"], np.float32)[None]))
        for n, a in state["ink"].items():
            pt.ink[n] = a.astype(np.float32) / 255.0
        pt.cur, pt.loaded = None, bool(state["loaded"])
        pt.version += 1
        return self.images(cameras, depth)


def build() -> RoboPaintYAM:
    env = os.environ.get
    texts = json.load(open(env("RCB_TEXTS", os.path.join(HERE, "texts.json"))))
    return RoboPaintYAM(env("RCB_INSTANCE", os.path.join(HERE, "instance.json")), texts)


if __name__ == "__main__":
    main(build)
