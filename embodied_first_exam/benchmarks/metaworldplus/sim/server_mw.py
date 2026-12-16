"""Standard-mode sim service for the MetaWorld+ tasks (wire protocol eai-standard/3.0): robot as a service.

Derived from the MuJoCo service (embodied_first_exam/benchmarks/dextoolbench/sim/server_mj.py) and identical to it in
protocol and lifecycle: GET /spec, GET /status, POST /observe, POST /submit, binary RCB1 responses, no reset, crash
recovery (journal + per-call checkpoints, at most RCB_MAX_RESUMES resumes), startup watchdog, SIGUSR1 from the collect
hook ends the episode, /data evidence. Differences, all from Meta-World:
- the action type is the tool module's (mw_tool.ACTION_TYPE: `ee_delta`, Meta-World's native [dx, dy, dz, grip]);
  Meta-World's Sawyer has no arm actuators (the hand is driven by a mocap weld), so there is no `joint_position`;
- a hold chunk (eai-standard/3.0: /submit {"interpolate": "hold", "seconds": n}, no rows) holds the hand still
  (S.hold_targets()), since actions are deltas; /observe only reads (`last_s`, the recorder);
- cameras and proprioception come from the tool module (mw_tool.CAMERA_VIEWS, mw_tool.PROPRIO_LAYOUT);
- like the MuJoCo service: a simulator error (500) ends the episode with
  reason "error", an oversized body is answered with 413. Requests are validated in full before any physics runs: a
  malformed one (`dt` / `seconds` / `video_fps` / `last_s` not a finite JSON number, `cameras` not a list of names, ...)
  is a 400 that changes nothing. A /finish body is never parsed (only its size is checked).
- final.json is `finalized` as soon as the verdict is in it; the video is rendered after that and never changes or
  delays the verdict (`video_pending` while it renders; `video_done` tells the collect hook that nothing more comes).
- `time_s` / `time_left_s` count from the agent's first request to the service, not from the service's start.
- camera calibration: the pose is that of the viewpoint the image is rendered from (a free camera's is the mean of the
  scene's two eye cameras; scene.camera[0] alone is the left eye, 3.4 cm to the side).

What the agent gets: camera RGB (+ depth) with each camera's calibration, the robot's own state (hand position, gripper
opening, mocap target, arm and finger joints, last command) and the task's target point. Never an object's pose.
The episode is agent-ended: it runs until the agent's POST /finish, the step cap or the end of the
agent's session, and the state after the last executed control step is graded; the success is never shown.

Grading (owner 2026-10-17; docs/benchmarks/metaworldplus.md "Grading"): the verdict is the live
episode's. When the episode ends, Meta-World's own success check (`evaluate_state`, the one the privileged verifier
applies; mw_tool.Session.check()) is read on the live simulator's state after the last executed control step, and
that is `success`: nothing is replayed to grade it. The check has no hold or settle window (it is a predicate on one
state), so the live rule is the replay's rule. The frozen start is checked when the episode begins: the instance's
SHA-256 (RCB_INSTANCE_SHA) and the starting state's hash (RCB_START_SHA = SHA-256 of the instance's MuJoCo
integration state, which the scene is restored to), both recorded by scripts/metaworldplus/generate.py from the frozen
instance; a mismatch gives up before the agent is served (instance_mismatch, an infrastructure failure).

Evidence under /data: episode.jsonl (every call), calls/NNNNNN/ (meta + actions), and at the end trajectory.npz
((T, 4) per control step, the deliverable: it replays the episode from the frozen instance), final.json with the
live verdict (graded_by "live", replays 0, the live end state's hash), then replay.mp4 and replay.last.png, rendered
from trajectory.npz in one pass after the verdict is on disk (video_source "render"; for people only).
"""

from __future__ import annotations

import errno
import faulthandler
import importlib
import json
import math
import os
import signal
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blind  # noqa: E402  (the blind rule: nothing served names the simulator, its parameters or the task)
import rcb1  # noqa: E402

PROTOCOL = "eai-standard/3.0"
DATA = os.environ.get("RCB_DATA", "/data")  # RCB_DATA / RCB_PORT: test hooks (never set in tasks)
os.makedirs(os.path.join(DATA, "calls"), exist_ok=True)
TOOL = importlib.import_module(os.environ.get("RCB_TOOL", "mw_tool"))
INSTANCE = os.environ.get("RCB_INSTANCE", os.path.join(os.path.dirname(__file__), "instance.npz"))
MAX_CHUNK_S = float(os.environ.get("RCB_MAX_CHUNK_S", "10"))
MAX_CONTROL_STEPS = int(os.environ.get("RCB_MAX_CONTROL_STEPS", "0"))  # technical episode cap (0 = none)
MAX_VIDEO_FPS = 30
MAX_FRAMES_PER_CALL = 3000  # frames x cameras per response: bounds the service's memory
def _want_video() -> bool:
    """Whether post-episode video rendering runs (`RCB_VIDEO`: unset/empty or '1' -> True; '0' -> False)."""
    raw = os.environ.get("RCB_VIDEO")
    s = (raw or "").strip()
    if s in ("", "1"):
        return True
    if s == "0":
        return False
    raise ValueError(f"RCB_VIDEO={raw!r}: expected '1' or '0'")


WALL_CLOCK_S = float(os.environ.get("RCB_WALL_CLOCK_S", "3600"))
_want_video()
MAX_BODY = 64 * 1024 * 1024
MAX_RESP = 256 * 1024 * 1024
LOCK = threading.Lock()
E = {"ready": False, "calls": 0, "rows": 0, "done": False, "reason": None, "t0": time.time(), "finalized": False}
# t_first: the agent's first request (its clock starts there); video_pending: the video renders (after the verdict)
E.update({"t_first": None, "video_done": False, "video_pending": False})

# Agent-ended episodes (docs/protocol/eai-standard.md "Agent-ended episodes", docs/protocol/eai-standard.md; the same rules as
# rcb_service.py's): the service never shows the task's success and a success never ends the episode; POST /finish (JSON {}) ends it (reason "finished"),
# and so do the step cap (reason "step_limit": RCB_MAX_CONTROL_STEPS, or RCB_STEP_LIMIT=N when set, which may only lower
# it) and the end of the agent's session ("timeout"); those three ends are judged on the state they leave (END_JUDGEMENT
# says how: "state", the task's success as things stand then; "events", a goal judged on moments as they happened).
# A task's own failure rule still ends the episode with 0, after a success too.
STEP_LIMIT = int(os.environ.get("RCB_STEP_LIMIT") or 0) or None
if STEP_LIMIT is not None and STEP_LIMIT < 1:
    raise RuntimeError("RCB_STEP_LIMIT needs a positive number of steps")
if STEP_LIMIT:
    MAX_CONTROL_STEPS = min(MAX_CONTROL_STEPS or STEP_LIMIT, STEP_LIMIT)
END_STATE_REASONS = ("finished", "timeout", "step_limit")     # ends judged on the state they leave
CAP_REASON = "step_limit"                                   # the step cap's end (judged as it stands)
ENDED_BY = {"finished": "finish", "step_limit": "step_limit", "timeout": "session_end", "error": "error",
            "sim_crashed_on_call": "error", "sim_crashed": "error"}   # any other end: "failed" (the task's own rule)
SUCCESS_SIGNAL_NOTE = ("hidden: the service never tells you whether you have succeeded and a success does not end the "
                       "episode; POST /finish (JSON {}) ends it (if you never call it, the end of your session does) and "
                       "the episode is judged then, as the instruction's Goal says: on how things stand at that moment, "
                       "and on any steps the Goal says count as they happen; after /finish every call is refused (409)")
E.update({"now_success": False, "seen_step": None, "trial_seen": False, "finish_t": None})


def _hidden_success(ok, step: int) -> None:
    """The task's success as the state now is: kept, never latched and never shown; the episode's first one is logged."""
    E["now_success"] = bool(ok)
    if ok and E["seen_step"] is None:
        E["seen_step"], E["trial_seen"] = int(step), True
        log({"ev": "hidden_success", "control_steps": int(step)})


def _ae_state() -> dict:
    """The hidden success as a checkpoint (a completed call's log line) keeps it: a resume restores it."""
    return {"now_success": E["now_success"], "seen_step": E["seen_step"], "trial_seen": E["trial_seen"]}


def _ae_restore(last: dict, ev: list) -> None:
    E["now_success"], E["seen_step"] = bool(last.get("now_success")), last.get("seen_step")
    E["trial_seen"] = bool(last.get("trial_seen"))
    fin = [e for e in ev if e.get("ev") == "end" and e.get("reason") == "finished"]
    E["finish_t"] = fin[-1].get("finish_t") if fin else None


def _ae_fields() -> dict:
    """final.json's record of the agent-ended episode (evidence only)."""
    r, t0, ft = E["reason"], E.get("t_first"), E.get("finish_t")
    out = {"success_signal": "hidden", "ended_by": ENDED_BY.get(r, "failed") if r else None, "end_judgement": END_JUDGEMENT,
           "hidden_success_seen": E["seen_step"] is not None, "hidden_success_first_step": E["seen_step"],
           "trial_hidden_success_seen": bool(E["trial_seen"]),
           "finish_time_s": round(float(ft) - float(t0), 1) if ft and t0 else None}
    if STEP_LIMIT:
        out.update(step_limit=MAX_CONTROL_STEPS, steps_used=len(RECORD))
    return out


def _steps_left() -> dict:
    """With a step limit: the limit and what is left of it, in every meta and /status."""
    return {"step_limit": MAX_CONTROL_STEPS, "steps_left": max(0, MAX_CONTROL_STEPS - len(RECORD))} if STEP_LIMIT else {}


END_JUDGEMENT = "state"            # Meta-World's success check on the state the episode ends in (no hold or settle window)

# SIGUSR1 (the collect hook's "episode over") may arrive before the service is ready, e.g. during a resume replay; its
# default action would kill the process. Until the real handler is installed, only remember it.
_USR1 = {"pending": False}
signal.signal(signal.SIGUSR1, lambda *_: _USR1.__setitem__("pending", True))

# Startup watchdog (as in server_mj.py): a scene build that hangs must end the process so compose's restart retries.
# faulthandler's C watchdog thread dumps every thread's traceback and _exit(1)s; cancelled once the scene exists.
STARTUP_TIMEOUT_S = float(os.environ.get("RCB_STARTUP_TIMEOUT_S", "300"))
faulthandler.dump_traceback_later(STARTUP_TIMEOUT_S, exit=True)

MAX_RESUMES = int(os.environ.get("RCB_MAX_RESUMES", "2"))
REC_PATH = os.path.join(DATA, "record.f64")  # journal: every executed control step's action, float64 (N,) rows


def _events() -> list:
    try:
        return [json.loads(line) for line in open(os.path.join(DATA, "episode.jsonl")) if line.strip()]
    except OSError:
        return []


def _write_json(path: str, obj: dict) -> None:
    """Atomic: a reader (the collect hook, the verifier) never sees a half-written file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _verdict_on_disk(fin: dict) -> bool:
    """final.json holds a verdict: the live one (graded_by, since 2026-10-17) or, from a service of before, a replay's
    (deterministic), or the service's failure to write one (finalize_error: infrastructure, final as well). It is never
    rewritten."""
    return bool(fin.get("finalized")) and ("graded_by" in fin or "deterministic" in fin or "finalize_error" in fin)


def _give_up(reason: str, infra: bool) -> None:
    """End the trial's episode without a new one: mark it failed, keep the PID file for the collect hook, and idle."""
    log({"ev": "restart_refused", "reason": reason})
    try:
        prev = json.load(open(os.path.join(DATA, "final.json")))
    except Exception:  # noqa: BLE001
        prev = {}
    if not isinstance(prev, dict):
        prev = {}
    if not _verdict_on_disk(prev):  # a verdict already on disk is kept as it is
        prev.update({"success": False, "done": True, "reason": reason, "finalized": True, "protocol": PROTOCOL})
        if infra:
            prev["infra_error"] = 1
    prev["video_done"] = True  # nothing more will be written: the collect hook stops waiting
    prev["video_pending"] = False  # a video being rendered when the process died is not resumed
    _write_json(os.path.join(DATA, "final.json"), prev)
    open(os.path.join(DATA, "server.pid"), "w").write(str(os.getpid()))
    signal.signal(signal.SIGUSR1, lambda *_: None)
    print(f"restart refused: {reason}", flush=True)
    while True:
        time.sleep(3600)


with open(os.path.join(DATA, "startups.jsonl"), "a") as _f:
    _f.write(json.dumps({"ts": time.time(), "pid": os.getpid()}) + "\n")

# Back off before rebuilding after a failed start: compose restarts immediately.
_n_starts = sum(1 for _ in open(os.path.join(DATA, "startups.jsonl")))
if _n_starts > 1 and not os.path.exists(os.path.join(DATA, "episode.jsonl")):
    time.sleep(min(120, 20 * (_n_starts - 1)))

S = TOOL.Session(INSTANCE, enable_render=True)
E["built"] = True
faulthandler.cancel_dump_traceback_later()  # the scene exists: the startup watchdog stands down
CTRL_DT = float(TOOL.CONTROL_DT)
N = int(TOOL.N)
NAMES = list(TOOL.ACTION_NAMES)
ACTION = dict(TOOL.ACTION_TYPE)
ACTION_NAME = ACTION.pop("name")
PROPRIO_LAYOUT = list(TOOL.PROPRIO_LAYOUT)
RECORD: list = []  # the episode: one action row per control step


def _cams() -> dict:
    """name -> (mujoco camera id or None, free-camera settings or None), from the tool's CAMERA_VIEWS."""
    out = {}
    for name, view in TOOL.CAMERA_VIEWS.items():
        out[name] = (S.model.camera(view["camera"]).id, None) if "camera" in view else (None, view)
    return out


CAMS = _cams()
W, H = 320, 240
_R = {"rgb": None, "depth": None}


def _renderer(depth: bool):
    k = "depth" if depth else "rgb"
    if _R[k] is None:
        _R[k] = S.mj.Renderer(S.model, H, W)
        if depth:
            _R[k].enable_depth_rendering()
    return _R[k]


def _update(r, cam):
    cid, free = CAMS[cam]
    if cid is not None:
        r.update_scene(S.data, camera=cid)
    else:
        c = S.mj.MjvCamera()
        c.lookat[:] = free["lookat"]
        c.distance = free["distance"]
        c.azimuth = free["azimuth"]
        c.elevation = free["elevation"]
        r.update_scene(S.data, camera=c)


def grab(cams, depth: bool):
    imgs, dep = {}, {}
    for c in cams:
        r = _renderer(False)
        _update(r, c)
        imgs[c] = r.render().copy()
        if depth:
            r = _renderer(True)
            _update(r, c)
            dep[c] = r.render().astype(np.float16)
    return imgs, dep


def _moving(cam: str) -> bool:
    """True for a camera whose pose can change during the episode: a tracking / targeting camera, or one on a body that a
    joint or a mocap pose moves. Free cameras and cameras fixed to the world never move (all four MetaWorld+ views)."""
    cid, _ = CAMS[cam]
    if cid is None:
        return False
    m = S.model
    if int(m.cam_mode[cid]) != 0:
        return True
    b = int(m.cam_bodyid[cid])
    while b > 0:
        if int(m.body_jntnum[b]) > 0 or int(m.body_mocapid[b]) >= 0:
            return True
        b = int(m.body_parentid[b])
    return False


MOVING = {c: _moving(c) for c in CAMS}


def cam2world(cam: str) -> np.ndarray:
    """Camera-to-world pose (4x4, OpenGL convention: x right, y up, looks along -z) of the viewpoint the mono RGB / depth
    image is rendered from, in the current state. A model camera: data.cam_xpos / data.cam_xmat, which is what the
    renderer reads. A free camera: the scene's two eye cameras share their axes and sit ipd/2 to either side of the
    viewpoint, so the viewpoint is their mean (scene.camera[0] alone is the LEFT eye, 3.4 cm off)."""
    cid, _ = CAMS[cam]
    if cid is not None:
        R = np.array(S.data.cam_xmat[cid], float).reshape(3, 3)
        pos = np.array(S.data.cam_xpos[cid], float)
    else:
        r = _renderer(False)
        _update(r, cam)
        a, b = r.scene.camera[0], r.scene.camera[1]
        fwd = np.array(a.forward, float)
        up = np.array(a.up, float)
        pos = 0.5 * (np.array(a.pos, float) + np.array(b.pos, float))
        R = np.column_stack([np.cross(fwd, up), up, -fwd])
    return np.vstack([np.column_stack([R, pos]), [0.0, 0.0, 0.0, 1.0]])


def calib() -> dict:
    """Per camera: pinhole intrinsics and the camera-to-world pose in the current state (see cam2world)."""
    out = {}
    for c in CAMS:
        fovy = float(S.model.cam_fovy[CAMS[c][0]]) if CAMS[c][0] is not None else float(S.model.vis.global_.fovy)
        f = 0.5 * H / np.tan(np.deg2rad(fovy) / 2)
        out[c] = {
            "intrinsic_cv": [[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]],
            "cam2world_gl": cam2world(c).tolist(),
            "width": W,
            "height": H,
            "fovy_deg": fovy,
            "moving": MOVING[c],
        }
    return out


def proprio() -> np.ndarray:
    return np.asarray(S.proprio(), np.float32)


def task_info() -> dict:
    return {"target_pos": np.asarray(S.target_pos).tolist()}


SPEC = {
    "protocol": PROTOCOL,
    "simulator": "mujoco",
    "task_text": S.inst.get("text", ""),
    "control_dt": CTRL_DT,
    "max_chunk_s": MAX_CHUNK_S,
    **({"max_control_steps": MAX_CONTROL_STEPS} if MAX_CONTROL_STEPS else {}),   # omitted when uncapped
    "max_video_fps": MAX_VIDEO_FPS,
    "max_frames_per_call": MAX_FRAMES_PER_CALL,
    "on_service_error": (
        "if a call fails with a connection error or 5xx, the service may have crashed and resumed the same "
        "episode (never a reset): the state is the one after the last call that completed on the service, "
        "which you may not have received; check GET /status (control_steps) before continuing"
    ),
    "cameras": {c: {"rgb": True, "depth": True, "size": [W, H], "moving": MOVING[c]} for c in CAMS},
    "camera_calibration": (
        'meta["cameras"][cam] of every response: intrinsic_cv (pinhole, pixels) and cam2world_gl (4x4, OpenGL axes: x '
        "right, y up, the camera looks along -z; the viewpoint the image is rendered from). The cameras are fixed "
        "(moving = false): the calibration is the same in every response."
    ),
    "action_types": {
        ACTION_NAME: {
            "dim": N,
            "layout": NAMES,
            "lower": S.lower.tolist(),
            "upper": S.upper.tolist(),
            **ACTION,
            "rows": (
                "rows `dt` apart (a multiple of control_dt, >= control_dt); each row is applied at every control step "
                "it covers (interpolate=hold) or ramped linearly from the previous row (linear); clipped to "
                "[lower, upper]. With dt = control_dt both are the same: one row = one native action."
            ),
        },
        "not_yet": ["joint_position", "ee_pose"],
    },
    "proprio_layout": PROPRIO_LAYOUT,
    "frames": "world frame: x to the robot's right, y forward (away from the robot base), z up; metres",
    "budget": {
        "reset": 0,
        "wall_clock_s": WALL_CLOCK_S,
        "clock": (
            "meta time_s / time_left_s count from your first request to the service (any endpoint), not from the "
            "service's start, and keep running through a restart of the service; time_left_s = budget.wall_clock_s - "
            "time_s. The harness counts the same limit from the start of your session, so time_left_s never runs out "
            "before the harness stops you: your real time left is time_left_s minus the time you spent before that "
            "first request. Plan by time_left_s."
        ),
    },
    "episode": ("runs until your POST /finish or until your time is up"
                + (f", or for at most {MAX_CONTROL_STEPS} control steps (reason step_limit)" if MAX_CONTROL_STEPS else "")
                + "; the state after the last executed control step is graded"),
    "success_signal": SUCCESS_SIGNAL_NOTE,
}
if STEP_LIMIT:
    SPEC["budget"]["steps"] = MAX_CONTROL_STEPS


def _agent_time() -> float:
    """Seconds since the agent's first request to the service (0 before it): the agent's clock. The simulator is up
    before the agent starts (the harness installs the agent first), so the service's own start is not that moment."""
    return 0.0 if E["t_first"] is None else time.time() - E["t_first"]


def _touch() -> None:
    """Every request passes here: the first one starts the agent's clock (logged, so a resume keeps it)."""
    if E["t_first"] is None:
        E["t_first"] = time.time()
        log({"ev": "first_request", "ts": E["t_first"]})


def meta_common() -> dict:
    return {
        "calls": E["calls"],
        "rows": E["rows"],
        "control_steps": len(RECORD),
        "sim_steps": len(RECORD),
        "sim_time_s": round(len(RECORD) * CTRL_DT, 4),
        "time_s": round(_agent_time(), 2),
        "time_left_s": max(0.0, round(WALL_CLOCK_S - _agent_time(), 1)),
        "proprio": {"layout": PROPRIO_LAYOUT, "now": proprio().tolist()},
        "task": task_info(),
        "cameras": calib(),
        "done": E["done"],
        "reason": E["reason"],
        **_steps_left(),
    }


def log(ev: dict) -> None:
    with open(os.path.join(DATA, "episode.jsonl"), "a") as f:
        f.write(json.dumps({"ts": time.time(), **ev}) + "\n")


def write_final(extra: dict | None = None) -> None:
    d = {
        "protocol": PROTOCOL,
        "tool": TOOL.__name__,
        "calls": E["calls"],
        "rows": E["rows"],
        "control_steps": len(RECORD),
        "elapsed_s": round((E.get("t_end") or time.time()) - E["t0"], 1),
        "done": E["done"],
        "reason": E["reason"],
        "finalized": E["finalized"],
        "video_done": E["video_done"],
        "video_pending": E["video_pending"],
    }
    d.update(E.get("verdict") or {})
    d.update(_ae_fields())
    d.update(extra or {})
    _write_json(os.path.join(DATA, "final.json"), d)


def _every(fps: int) -> int:
    """The Recorder's capture stride: a frame every this many control steps for the requested video_fps."""
    return max(1, int(round(1.0 / (CTRL_DT * max(1, fps)))))


class Recorder:
    def __init__(self, cams, fps, depth, ring=False):
        self.cams = cams
        self.ring = ring  # a /submit's Recorder also feeds the recorder ring (eai-standard/3.0)
        self.every = _every(fps)
        self.depth = depth
        self.frames = {c: [] for c in cams}
        self.dep = {c: [] for c in cams}
        self.prop = []
        self.n = 0

    def tick(self, force=False):
        imgs, prop = {}, None
        if force or self.n % self.every == 0:
            imgs, dep = grab(self.cams, self.depth)
            for c in self.cams:
                self.frames[c].append(imgs[c])
                if c in dep:
                    self.dep[c].append(dep[c])
            prop = proprio()
            self.prop.append(prop)
        if self.ring:
            _ring_record(imgs, prop, force)
        self.n += 1

    def parts(self, video: str, fps: int):
        """The response's parts, with one copy of the frames: no np.stack; frames/ and depth/ are written into the body
        from the lists (rcb1.frames_part, which hands them over), the mp4 is encoded from the list."""
        out = []
        for c in self.cams:
            fp = rcb1.frames_part(f"frames/{c}", self.frames[c], empty=np.zeros((0, H, W, 3), np.uint8))
            self.frames[c] = []
            fr = fp[2].arrays if isinstance(fp[2], rcb1.Frames) else []
            dt = fp[2].dtype if fr else np.uint8
            if video in ("mp4", "both") and len(fr):
                import imageio.v2 as imageio

                with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
                    path = tf.name
                try:
                    with imageio.get_writer(
                        path,
                        format="FFMPEG",
                        mode="I",
                        fps=fps,
                        codec="libx264",
                        macro_block_size=1,
                        output_params=["-movflags", "+faststart"],
                    ) as w:
                        for f in fr:
                            w.append_data(np.ascontiguousarray(f, dtype=dt))
                    data = open(path, "rb").read()
                finally:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
                out.append((f"video/{c}", "mp4", data, {"fps": round(float(fps), 3), "n": int(len(fr))}))
            last = rcb1.array_part(f"last/{c}", np.asarray(fr[-1], dtype=dt)) if len(fr) else None
            if video in ("frames", "both"):
                out.append(fp)
            else:
                fr.clear()
            if last:
                out.append(last)
            if self.dep[c]:
                out.append(rcb1.frames_part(f"depth/{c}", self.dep[c]))  # float16 at capture: 2 bytes a pixel
            self.dep[c] = []
        prop = np.stack(self.prop) if self.prop else np.zeros((0, len(PROPRIO_LAYOUT)), np.float32)
        out.append(rcb1.array_part("proprio", prop))
        return out


# ---- eai-standard/3.0 (docs/protocol/eai-standard.md): standard mode is Gym's env.step. The world is frozen between
# submits; /observe never lets time pass (`seconds` > 0 is a 400) and reads the recorder: last_s = 0 the current frame,
# last_s = n the frames recorded in the last n robot seconds. The recorder is no process of its own: during every /submit
# (a rows-free hold chunk too) it keeps every camera's RGB frame every 1 / RCB_CAMERA_FPS of robot time, with the proprio
# row and the step, in a ring of the last RCB_LOOKBACK_S robot seconds; an image the call's own Recorder grabbed at that
# step is reused, not rendered again. A rows-free hold chunk {"type", "interpolate": "hold", "seconds": n} holds the
# current target for n seconds.
HOLD_HINT = ('observe never lets time pass (eai-standard/3.0): to let n seconds pass, submit a hold chunk {"type": <type>, '
             '"interpolate": "hold", "seconds": n} with no rows; last_s = n returns the frames recorded in the last n seconds')
DEPTH_PAST = ("depth with last_s > 0: the recorder keeps no depth for these cameras (spec timing.recorder.depth lists "
              "the cameras it keeps depth for): ask for depth with last_s = 0")
RING_DT = CTRL_DT                                         # robot seconds per step of _ring_step()
RING_FPS = min(1.0 / RING_DT, max(1e-6, float(os.environ.get("RCB_CAMERA_FPS") or 10)))
RING_EVERY = max(1, int(round(1.0 / (RING_DT * RING_FPS))))
RING_S = max(0.0, float(os.environ.get("RCB_LOOKBACK_S") or 3.0))
RING_CAMS = list(CAMS)
RING: list = []      # [{"step", "imgs": {cam: uint8 HxWx3}, "prop", "pose": {cam: 4x4}}], oldest first


def _ring_step() -> int:
    return int(len(RECORD))


def _ring_record(imgs: dict, prop, force: bool = False) -> None:
    """Recorder.tick's hook during a /submit: every RING_EVERY steps (and at the call's forced first and last frame) the
    frame of every camera; `imgs` / `prop` are what the call's own Recorder has just grabbed at this step (reused)."""
    step = _ring_step()
    if not (force or step % RING_EVERY == 0) or (RING and RING[-1]["step"] == step):
        return
    if RING and step < RING[-1]["step"]:
        RING.clear()                                   # a new episode
    have = {c: imgs[c] for c in RING_CAMS if c in imgs}
    miss = [c for c in RING_CAMS if c not in have]
    if miss:
        got = grab(miss, False)[0]
        have.update({c: got[c] for c in miss if c in got})
    RING.append({"step": step, "imgs": have, "prop": proprio() if prop is None else prop, "pose": {}})
    lo = step - int(round(RING_S / RING_DT))
    while RING and RING[0]["step"] < lo:
        RING.pop(0)


def _ring_pick(last_s: float, fps: int, n_cams: int) -> list:
    """The recorded frames of the last `last_s` robot seconds (at most RING_S), `fps` apart, oldest first; [] when the ring
    does not end at the current state (nothing recorded yet in this episode)."""
    if not RING or RING[-1]["step"] != _ring_step():
        return []
    new = RING[-1]["step"]
    lo = new - int(round(min(last_s, RING_S) / RING_DT))
    gap = max(1, int(round(1.0 / (RING_DT * max(1, fps)))))
    out, nxt = [], new
    for f in reversed(RING):
        if f["step"] < lo or len(out) * max(1, n_cams) >= MAX_FRAMES_PER_CALL:
            break
        if f["step"] <= nxt:
            out.append(f)
            nxt = f["step"] - gap
    return out[::-1]


def _hold_seconds(meta: dict, parts: dict):
    """A rows-free hold chunk (eai-standard/3.0): its `seconds`, or None for a chunk of rows."""
    if meta.get("seconds") is None:
        return None
    if "actions" in parts:  # an empty `actions` part is no rows (as rcb_service)
        data = parts["actions"].get("data") if isinstance(parts["actions"], dict) else parts["actions"]
        rows = data is not None and np.size(data) > 0
    else:
        rows = meta.get("actions") not in (None, []) or meta.get("rows") not in (None, [])
    if rows:
        raise ValueError("a chunk has either rows or `seconds` (a hold chunk without rows), not both")
    if meta.get("interpolate") != "hold":
        raise ValueError('a chunk without rows is a hold chunk: {"type": <type>, "interpolate": "hold", "seconds": n}')
    n = real(meta, "seconds")
    if not (0 < n <= MAX_CHUNK_S + 1e-9):
        raise ValueError(f"a hold chunk's seconds must be in (0, max_chunk_s = {MAX_CHUNK_S:g}]")
    return n


def _last_s(meta: dict) -> float:
    """/observe's request: `seconds` > 0 is refused (HOLD_HINT); last_s >= 0 (0 = the current frame)."""
    s = real(meta, "seconds")
    if s is not None and s != 0:
        raise ValueError(HOLD_HINT)
    v = real(meta, "last_s", 0.0)
    if v < 0:
        raise ValueError("last_s must be a finite number >= 0")
    return v


SPEC["timing"] = {"recorder": {"cameras": RING_CAMS, "fps": round(1.0 / (RING_DT * RING_EVERY), 3), "buffer_s": RING_S,
                               "records": "during /submit", "depth": []}}


def _ctrl_step(tg, rec) -> bool:
    """One control step with action `tg`; returns True if the episode ended (technical cap only)."""
    S.step(tg)
    row = np.asarray(S.targets, float).copy()
    RECORD.append(row)
    RECF.write(row.tobytes())
    rec.tick()
    if MAX_CONTROL_STEPS and len(RECORD) >= MAX_CONTROL_STEPS:
        finish(CAP_REASON)
        return True
    return False


# ---- request parsing: everything here runs BEFORE any physics. A malformed request is the caller's mistake: it raises
# ValueError (answered 400, nothing executed), never a simulator error (500, which ends the episode; docs/protocol/eai-standard.md#errors).
VIDEO_MODES = ("mp4", "frames", "both", "none")


def real(meta: dict, key: str, default=None):
    """meta[key] as a float: a JSON number (not true/false, not a string), finite; absent or null -> `default`. Anything
    else is a ValueError (400), the same field check as every eai-standard/3.0 layer (rcb_service.real)."""
    v = meta.get(key)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise ValueError(f"{key} must be a finite number (got {v!r:.60})")
    return float(v)


def _fps(meta: dict) -> float:
    fps = real(meta, "video_fps", 10.0)
    if not 1 <= fps <= MAX_VIDEO_FPS:
        raise ValueError(f"video_fps must be in [1, {MAX_VIDEO_FPS}]")
    return fps


def _num(meta: dict, key: str, default: float) -> float:
    """A finite numeric request field (a JSON number); anything else (a string, true/false, NaN, Infinity) is a 400."""
    return real(meta, key, default)


def _cameras(meta: dict, default: list) -> list:
    """The requested cameras, each once (unknown names are ignored; none left = the default). A repeated name is dropped
    BEFORE the frame budget and any rendering: the recorder keeps frames per name, so repeats would multiply its work."""
    cams = meta.get("cameras")
    if cams is None:
        return list(default)
    if not isinstance(cams, (list, tuple)) or not all(isinstance(c, str) for c in cams):
        raise ValueError(f"cameras must be a list of camera names: {list(CAMS)}")
    return list(dict.fromkeys(c for c in cams if c in CAMS)) or list(default)


def _video(meta: dict, default: str) -> str:
    v = meta.get("video", default)
    if v is None:
        return default
    if not isinstance(v, str) or v not in VIDEO_MODES:
        raise ValueError("video must be mp4|frames|both|none")
    return v


def _frame_budget(cams, fps: int, steps: int, depth: bool) -> None:
    """Refuse (400, before anything runs) a call of `steps` control steps whose Recorder would take more than
    MAX_FRAMES_PER_CALL images: per camera the forced first and last frame and one every _every(fps) steps (the stride
    it really films at, not the requested fps), depth counted again."""
    n = (int(steps) // _every(fps) + 2) * len(cams) * (2 if depth else 1)
    if n > MAX_FRAMES_PER_CALL:
        raise ValueError(
            f"this call would return {n} images (cameras x frames at the capture stride, depth counted again); the "
            f"limit is max_frames_per_call = {MAX_FRAMES_PER_CALL}: use fewer cameras, a lower video_fps or a shorter chunk"
        )


def _parse_hold(meta: dict, hold: float) -> dict:
    """A validated rows-free hold chunk (do_hold executes it)."""
    k = max(1, int(round(hold / CTRL_DT)))
    cams = _cameras(meta, list(CAMS)[:1])
    fps = _fps(meta)
    video = _video(meta, "mp4")
    depth = bool(meta.get("include_depth", False))
    _frame_budget(cams, fps, k, depth)
    return {"hold": hold, "k": k, "cams": cams, "fps": fps, "video": video, "depth": depth, "note": str(meta.get("note") or "")[:500]}


def parse_submit(meta: dict, parts: dict) -> dict:
    """Validate a /submit request completely; returns what do_submit executes. No physics, no state change."""
    if meta.get("type", ACTION_NAME) != ACTION_NAME:
        raise ValueError(f"type must be {ACTION_NAME} (see /spec action_types)")
    hold = _hold_seconds(meta, parts)
    if hold is not None:  # a rows-free hold chunk: the robot held still for `seconds` (eai-standard/3.0)
        return _parse_hold(meta, hold)
    raw = parts["actions"].get("data") if isinstance(parts.get("actions"), dict) else meta.get("actions", [])
    try:
        A = np.asarray(raw, dtype=np.float64)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"actions must be a numeric array (T, {N})") from None
    if A.ndim != 2 or A.shape[1] != N:
        raise ValueError(f"{ACTION_NAME} actions must be (T, {N}), got {list(A.shape)}")
    if A.shape[0] < 1:
        raise ValueError('a chunk without rows is a hold chunk: {"type": <type>, "interpolate": "hold", "seconds": n}')
    if not np.all(np.isfinite(A)):
        raise ValueError("actions contain NaN/inf")
    dt = _num(meta, "dt", CTRL_DT)
    if not 0 < dt <= 1e6:
        raise ValueError(f"dt must be a positive multiple of control_dt={CTRL_DT}")
    k = int(round(dt / CTRL_DT))
    if k < 1 or abs(k * CTRL_DT - dt) > 1e-6:
        raise ValueError(f"dt must be a positive multiple of control_dt={CTRL_DT}")
    if A.shape[0] * dt > MAX_CHUNK_S + 1e-9:
        raise ValueError(f"chunk longer than max_chunk_s={MAX_CHUNK_S}")
    interp = meta.get("interpolate", "linear")
    if interp not in ("hold", "linear"):
        raise ValueError("interpolate must be hold|linear")
    cams = _cameras(meta, list(CAMS)[:1])
    fps = _fps(meta)
    video = _video(meta, "mp4")
    depth = bool(meta.get("include_depth", False))
    _frame_budget(cams, fps, A.shape[0] * k, depth)
    note = str(meta.get("note") or "")[:500]
    return {"A": A, "dt": dt, "k": k, "interp": interp, "cams": cams, "fps": fps, "video": video, "depth": depth, "note": note}


def parse_observe(meta: dict) -> dict:
    """Validate an /observe request completely; returns what do_observe executes."""
    cams = _cameras(meta, list(CAMS))
    last_s = _last_s(meta)
    fps = _fps(meta)
    video = _video(meta, "frames")
    depth = bool(meta.get("include_depth", False))
    if last_s > 0 and depth:  # the recorder keeps RGB only (spec timing.recorder.depth = [])
        raise ValueError(DEPTH_PAST)
    _frame_budget(cams, fps, 0, depth)
    return {"cams": cams, "last_s": last_s, "fps": fps, "video": video, "depth": depth}


def do_submit(q: dict):
    if "hold" in q:
        return do_hold(q)
    A, dt, k, interp, cams, fps, video, depth = (q[x] for x in ("A", "dt", "k", "interp", "cams", "fps", "video", "depth"))
    before = len(RECORD)
    rec = Recorder(cams, fps, depth, ring=True)
    rec.tick(force=True)
    prev = np.asarray(S.targets, float).copy()
    n_clip = 0  # rows executed that had a value clipped
    clipped: list = []  # [{row, index, reason}] of the rows executed
    done = False
    executed = 0  # rows begun: fewer than the chunk's when the step limit ends the episode inside it
    for ri, row in enumerate(A.astype(np.float64)):
        executed += 1
        tgt = np.clip(row, S.lower, S.upper)
        bad = np.flatnonzero(tgt != row)
        n_clip += int(bad.size > 0)
        clipped += [{"row": ri, "index": int(j), "reason": f"{NAMES[j] if j < len(NAMES) else j} outside "
                     f"[{S.lower[j]:g}, {S.upper[j]:g}]"} for j in bad]
        for j in range(1, k + 1):
            tg = tgt if interp == "hold" else prev + (tgt - prev) * (j / k)
            if _ctrl_step(tg, rec):
                done = True
                break
        prev = tgt
        if done:
            break
    rec.tick(force=True)
    E["calls"] += 1
    E["rows"] += executed
    RECF.flush()
    _hidden_success(S.check()["success"], len(RECORD))   # the state's success: recorded, never shown
    out = {
        **meta_common(),
        "chunk_id": E["calls"],
        "type": ACTION_NAME,
        "executed_rows": executed,
        "control_steps_chunk": len(RECORD) - before,
        "clipped": clipped[:200],
        "n_clipped": len(clipped),
        "n_clipped_rows": n_clip,
        "duration_s": round((len(RECORD) - before) * CTRL_DT, 6),
        "planned_duration_s": round(int(A.shape[0]) * dt, 6),
        "frame_step": len(RECORD),  # the control step its newest image shows (eai-standard/3.0)
        "ok": True,
    }
    log(
        {
            "ev": "submit",
            "call": E["calls"],
            "type": ACTION_NAME,
            "rows": int(A.shape[0]),
            "dt": dt,
            "interpolate": interp,
            "cameras": cams,
            "note": q["note"],
            "control_steps": len(RECORD),
            "n_clipped": len(clipped),
            "n_clipped_rows": n_clip,
            "task": task_info(),
            "rows_total": E["rows"],
            "state_sha": S.state_sha(),
            **_ae_state(),
        }
    )
    d = os.path.join(DATA, "calls", f"{E['calls']:06d}")
    os.makedirs(d, exist_ok=True)
    np.save(os.path.join(d, "actions.npy"), A.astype(np.float64))
    return out, rec.parts(video, 1.0 / (RING_DT * rec.every))   # the capture's real frame rate


def do_hold(q: dict):
    """A rows-free hold chunk (eai-standard/3.0): the robot held still (S.hold_targets()) for q["k"] control steps, answered
    as a /submit (what /observe with seconds > 0 did before)."""
    cams, fps, k = q["cams"], q["fps"], q["k"]
    before = len(RECORD)
    rec = Recorder(cams, fps, q["depth"], ring=True)
    rec.tick(force=True)
    hold = S.hold_targets()
    for _ in range(k):
        if _ctrl_step(hold, rec):
            break
    rec.tick(force=True)
    E["calls"] += 1
    RECF.flush()
    _hidden_success(S.check()["success"], len(RECORD))   # the state's success: recorded, never shown
    out = {
        **meta_common(),
        "chunk_id": E["calls"],
        "type": ACTION_NAME,
        "hold": True,
        "executed_rows": 0,
        "control_steps_chunk": len(RECORD) - before,
        "clipped": [],
        "n_clipped": 0,
        "n_clipped_rows": 0,
        "duration_s": round((len(RECORD) - before) * CTRL_DT, 6),
        "planned_duration_s": round(q["hold"], 6),
        "frame_step": len(RECORD),
        "ok": True,
    }
    log(
        {
            "ev": "submit",
            "call": E["calls"],
            "type": ACTION_NAME,
            "rows": 0,
            "hold_s": q["hold"],
            "cameras": cams,
            "note": q["note"],
            "control_steps": len(RECORD),
            "n_clipped_rows": 0,
            "task": task_info(),
            "rows_total": E["rows"],
            "state_sha": S.state_sha(),
            **_ae_state(),
        }
    )
    return out, rec.parts(q["video"], 1.0 / (RING_DT * rec.every))   # the capture's real frame rate


def do_observe(q: dict):
    """/observe never lets time pass (eai-standard/3.0): last_s = 0 the current frame, last_s = n the recorder's frames of
    the last n robot seconds (none recorded yet: the current frame)."""
    cams, last_s, fps, video = q["cams"], q["last_s"], q["fps"], q["video"]
    pick = _ring_pick(last_s, fps, len(cams)) if last_s > 0 else []
    E["calls"] += 1
    log(
        {
            "ev": "observe",
            "call": E["calls"],
            "last_s": last_s,
            "cameras": cams,
            "control_steps": len(RECORD),
            "rows_total": E["rows"],
            "state_sha": S.state_sha(),
            **_ae_state(),
        }
    )
    if not pick:
        rec = Recorder(cams, fps, q["depth"])
        rec.tick(force=True)
        out = {**meta_common(), "obs_id": E["calls"], "last_s": 0.0, "frame_step": len(RECORD), "ok": True}
        return out, rec.parts("frames" if video == "mp4" else video, fps)
    rec = Recorder(cams, fps, False)
    for f in pick:
        for c in cams:
            rec.frames[c].append(f["imgs"][c])
        rec.prop.append(f["prop"])
    steps = np.asarray([f["step"] for f in pick], np.int64)
    out = {**meta_common(), "obs_id": E["calls"], "last_s": round(float(steps[-1] - steps[0]) * CTRL_DT, 4),
           "frame_step": int(steps[-1]), "ok": True}
    gap = float(steps[-1] - steps[0]) / max(1, len(steps) - 1)
    rate = 1.0 / (RING_DT * gap) if gap else float(fps)   # the frames' real spacing, not the requested fps
    return out, rec.parts(video, rate) + [rcb1.array_part("frame_step", steps)]


def finalize() -> None:
    """The episode is over (the agent's container is stopped first: task.toml's collect hooks). The verdict is the live
    episode's: Meta-World's success check on the live state after the last executed control step, written with
    "finalized": true in one atomic step, nothing replayed. Then, and only then, the video (render_video())."""
    A = None
    want = _want_video()
    with LOCK:
        try:
            A = np.asarray(RECORD, float).reshape(-1, N)
            live_sha = S.state_sha()
            live = S.check()
            np.savez(
                os.path.join(DATA, "trajectory.npz"),
                actions=A,
                tool=TOOL.__name__,
                meta=json.dumps({"source": "standard-mode episode", "reason": E["reason"]}),
            )
            # An episode ended by a simulator error is no success: Session.step raised before Meta-World's check was
            # updated, so check() still reports the step before while the state is the failed step's.
            ok = bool(live["success"]) and E["reason"] != "error" and E["reason"] in END_STATE_REASONS
            E["verdict"] = {
                "graded_by": "live",
                "replays": 0,
                "live_success": ok,
                "success": ok,
                "state_sha": live_sha,
                "live_state_sha": live_sha,
                "final_reward": float(live.get("reward") or 0.0),
                "n_actions": int(len(A)),
                "video": False,
                "video_source": "render",
            }
            E["video_pending"] = want  # announced with the verdict: whoever sees it knows a video is on its way
        except Exception as exc:  # noqa: BLE001 -- the service failed to record the verdict (not the agent's doing)
            traceback.print_exc()
            log({"ev": "finalize_error", "error": repr(exc)})
            E["verdict"] = {"finalize_error": repr(exc)[:300]}
            A = None
        E["finalized"] = True
        if A is None or not want:
            E["video_done"] = True
        write_final()  # the verdict and "finalized": true, in one atomic write; nothing below changes them
        log({"ev": "verdict", **{k: v for k, v in E["verdict"].items() if isinstance(v, (bool, int, float, str))}})
        if A is not None and want:
            render_video(A)  # under the lock, as before: no request renders on the live scene meanwhile


def render_video(A: np.ndarray) -> None:
    """The episode's video, for people: one pass over the recorded trajectory in a fresh simulator, after the verdict is
    on disk. It never changes the verdict: success adds "video": true, and any failure (an exception; a crash, after
    which the restarted service finds the verdict and idles; the collect hook giving up on it) leaves only the video
    missing."""
    t = time.time()
    try:
        ver = TOOL.Session(INSTANCE, enable_render=True)
        tmp = os.path.join(DATA, "replay.tmp.mp4")  # rendered aside: a half-written replay.mp4 is never collected
        ver.render_video(A, tmp, every=max(2, len(A) // 600), fps=25)
        os.replace(tmp, os.path.join(DATA, "replay.mp4"))
        if os.path.exists(os.path.join(DATA, "replay.tmp.last.png")):
            os.replace(os.path.join(DATA, "replay.tmp.last.png"), os.path.join(DATA, "replay.last.png"))
        E["verdict"]["video"] = True
        log({"ev": "video", "video_s": round(time.time() - t, 1)})
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        try:
            log({"ev": "video_error", "error": repr(exc)[:300]})
        except Exception:  # noqa: BLE001
            pass
    E["video_pending"] = False
    E["video_done"] = True
    try:
        write_final()
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def finish(reason: str) -> None:
    if E["done"]:
        return
    E["done"] = True
    E["reason"] = reason
    E["t_end"] = time.time()
    if reason == "finished":
        E["finish_t"] = E["t_end"]
    log({"ev": "end", "reason": reason, "control_steps": len(RECORD), **({"finish_t": E["finish_t"]} if reason == "finished" else {})})
    write_final()


def _status() -> dict:
    return {"calls": E["calls"], "control_steps": len(RECORD), "sim_steps": len(RECORD), "rows": E["rows"], "done": E["done"],
            "reason": E["reason"], "elapsed_s": round(time.time() - E["t0"], 1), **_steps_left()}


def start_finalize() -> None:
    if E.get("finalizing"):
        return
    E["finalizing"] = True
    threading.Thread(target=finalize, daemon=True).start()


class Hd(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(blind.public(obj)).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _rcb1(self, meta, parts):
        if rcb1.size(meta, parts) > MAX_RESP:  # known before anything is built: the body is built once
            for p in parts:
                if p[0].startswith(("frames/", "depth/")) and isinstance(p[2], rcb1.Frames):
                    p[2].arrays.clear()
            parts = [p for p in parts if not (p[0].startswith("frames/") or p[0].startswith("depth/"))]
            meta = {**meta, "degraded": "frames/depth dropped (response too large)"}
        body = rcb1.encode(blind.public(meta), blind.parts(parts))
        self.send_response(200)
        self.send_header("Content-Type", "application/x-rcb1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        meta, parts = self._body_raw()
        return blind.private(meta), parts   # the public names of blind_names.json back to the simulator's

    def _body_raw(self):
        raw = self.rfile.read(self._n) if self._n else b""
        if raw[:4] == rcb1.MAGIC:
            return rcb1.decode(raw)
        b = json.loads(raw or b"{}")
        if not isinstance(b, dict):
            raise ValueError("body must be a JSON object or an RCB1 frame")
        return b, {}

    def do_GET(self):
        _touch()
        if self.path == "/spec":
            return self._json(200, SPEC)
        if self.path == "/status":
            return self._json(200, _status())
        return self._json(404, {"error": "no such endpoint"})

    def do_POST(self):
        _touch()
        if self.path not in ("/submit", "/observe") + ("/finish",):
            return self._json(404, {"error": "no such endpoint"})
        try:
            self._n = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            self._n = -1
        if self._n < 0:  # read(-1) would read until the client hangs up, without any bound
            return self._json(400, {"error": "bad Content-Length"})
        if self._n > MAX_BODY:
            return self._json(413, {"error": f"request body over {MAX_BODY} bytes"})
        try:
            if self.path == "/finish":  # its body is ignored, never parsed (only its size was checked)
                if self._n:
                    self.rfile.read(self._n)
                self._req = ({}, {})
            else:
                self._req = self._body()
        except Exception as exc:  # noqa: BLE001
            return self._json(400, {"error": str(exc)[:200]})
        with LOCK:
            log({"ev": "call_begin", "path": self.path, "call": E["calls"] + 1})
            try:
                return self._serve()
            finally:
                log({"ev": "call_end", "path": self.path})

    def _serve(self):
        meta, parts = self._req
        if self.path == "/finish":  # agent-ended episodes: the agent ends the episode; the state it leaves is graded
            if E["done"] or E.get("finalizing"):
                return self._json(409, {"error": "episode finished", "reason": E["reason"]})
            finish("finished")
            return self._json(200, {"ok": True, **_status()})
        if self.path == "/observe" and E["done"] and E["reason"] == "finished":
            return self._json(409, {"error": "episode finished", "reason": E["reason"]})  # after /finish: /spec, /status only
        if self.path == "/observe" and E.get("finalizing"):  # after the session's end (as rcb_service)
            return self._json(409, {"error": "trial finished: your time is up", "reason": E["reason"]})
        if self.path == "/submit" and E["done"]:
            return self._json(409, {"error": "episode finished", "reason": E["reason"]})
        try:  # the whole request is checked before any physics: whatever is wrong with it is a 400 and changes nothing
            if not isinstance(meta, dict) or not isinstance(parts, dict):
                raise ValueError("the request's meta must be a JSON object")
            q = parse_submit(meta, parts) if self.path == "/submit" else parse_observe(meta)
        except (ValueError, TypeError, OverflowError, AttributeError, KeyError, IndexError) as exc:
            return self._json(400, {"error": (str(exc) or type(exc).__name__)[:300]})
        try:
            out, blobs = do_submit(q) if self.path == "/submit" else do_observe(q)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            log({"ev": "error", "error": repr(exc)})
            finish("error")  # protocol v1.0 §4.6: a simulator error ends the episode
            return self._json(500, {"error": "simulator error", "detail": blind.error_text(exc)})
        return self._rcb1(out, blobs)


def _end_from_signal():
    with LOCK:
        if not E["done"]:
            finish("timeout")
    start_finalize()


def _check_start() -> None:
    """The frozen start, checked when the episode begins (the verdict is the live episode's, so no later replay checks
    it): the instance is the frozen one (its SHA-256, RCB_INSTANCE_SHA) and the scene was restored to its recorded state
    (RCB_START_SHA, the state hash of the instance's MuJoCo integration state). Both come from the generator; a
    mismatch is no trial of this task: an infrastructure failure, before the agent is served."""
    want = os.environ.get("RCB_INSTANCE_SHA")
    got = str(getattr(S, "instance_sha", ""))
    if want and got != want:
        log({"ev": "instance_mismatch", "detail": f"instance_mismatch: the instance's SHA-256 is {got[:16]}, the frozen one's {want[:16]}"})   # the hashes stay in the log (blind rule)
        _give_up("instance_mismatch: the rebuilt scene is not the frozen instance", infra=True)
    want = os.environ.get("RCB_START_SHA")
    if want and S.state_sha() != want:
        log({"ev": "instance_mismatch", "detail": f"instance_mismatch: the scene started at {S.state_sha()[:16]}, the frozen instance at {want[:16]}"})   # the hashes stay in the log (blind rule)
        _give_up("instance_mismatch: the rebuilt scene is not the frozen instance",
                 infra=True)


def _resume_or_start() -> None:
    """Fresh start, or (after a crash: compose restarts the container) resume the SAME episode. The journal holds every
    executed control step; the log holds, per completed call, the step count and the state hash. Replaying the journal up
    to the last completed call rebuilds that exact state (MuJoCo on the CPU is bit-exact) and the hash is checked. A call
    in flight when the service died is lost as a whole; its caller got an error, not a result, so nothing is gained. No
    reset: the episode never goes back to its start. More than MAX_RESUMES crashes end it; if every crash happened while
    serving a call, it counts as the agent's (sim_crashed_on_call), else as infrastructure (sim_crashed)."""
    ev = _events()
    starts = [e for e in ev if e.get("ev") == "start"]
    if not starts:
        try:
            os.remove(REC_PATH)
        except OSError:
            pass
        _check_start()
        log({"ev": "start", "tool": TOOL.__name__, "state_sha": S.state_sha(), "protocol": PROTOCOL})
        write_final()
        E["t0"] = time.time()
        return
    try:
        fin = json.load(open(os.path.join(DATA, "final.json")))
    except Exception:  # noqa: BLE001
        fin = {}
    if _verdict_on_disk(fin):  # the verdict is on disk: nothing is replayed, redone or rewritten (at most the video
        _give_up("restarted after finalize", infra=False)  # is lost)
    resumes = [e for e in ev if e.get("ev") == "resumed"]
    in_call = bool(ev) and ev[-1].get("ev") == "call_begin"
    crashes_in_calls = sum(1 for e in resumes if e.get("crashed_in_call")) + int(in_call)
    if len(resumes) >= MAX_RESUMES:
        all_in_calls = crashes_in_calls == len(resumes) + 1
        _give_up("sim_crashed_on_call" if all_in_calls else "sim_crashed", infra=not all_in_calls)
    done = [e for e in ev if e.get("ev") in ("submit", "observe") and "state_sha" in e]
    last = done[-1] if done else starts[0]
    n = int(last.get("control_steps", 0))
    try:
        R = np.fromfile(REC_PATH, dtype=np.float64)
    except OSError:
        R = np.zeros(0)
    if R.size < n * N:
        _give_up("resume_failed: journal shorter than the log", infra=True)
    R = R[: n * N].reshape(n, N)
    for row in R:
        S.step(row)
        RECORD.append(row.copy())
    if S.state_sha() != last["state_sha"]:
        _give_up("resume_failed: replayed state differs from the logged one", infra=True)
    R.tofile(REC_PATH)  # drop the steps of the call that was in flight
    E["calls"] = int(last.get("call", 0))
    E["rows"] = int(last.get("rows_total", 0))
    E["t0"] = float(starts[0]["ts"])
    first = [e for e in ev if e.get("ev") == "first_request"]
    if first:
        E["t_first"] = float(first[0]["ts"])  # the agent's clock keeps running through a crash
    # the episode's end, if it is within the last completed call: an end past it (the step limit hit by the call that was
    # in flight) was lost with that call, as the call itself
    ended = [e for e in ev if e.get("ev") == "end" and int(e.get("control_steps") or 0) <= n]
    if ended:
        E["done"] = True
        E["reason"] = ended[-1].get("reason")
        E["t_end"] = float(ended[-1]["ts"])
    _ae_restore(last, ev)  # the hidden success of the episode, as the checkpoint had it
    log(
        {
            "ev": "resumed",
            "control_steps": n,
            "calls": E["calls"],
            "state_sha": S.state_sha(),
            "crashed_in_call": in_call,
            "downtime_s": round(time.time() - float(ev[-1]["ts"]), 1),
        }
    )
    write_final()


def _bind(port: int, handler) -> HTTPServer:
    """The listening server. Under Harbor's egress control the agent's container shares this network namespace, so a
    process of the agent may hold the port when the service (re)starts. Wait for the port instead of failing: an
    exception here would count as a crash of the service (the collect hook's signal is still served meanwhile)."""
    said = False
    while True:
        try:
            return HTTPServer(("0.0.0.0", port), handler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
        if not said:
            said = True
            print(f"[sim] port {port} is in use (a process in the agent's container?): waiting for it to be free", flush=True)
        time.sleep(1.0)


_resume_or_start()
signal.signal(signal.SIGUSR1, lambda *_: threading.Thread(target=_end_from_signal, daemon=True).start())
if _USR1["pending"]:
    threading.Thread(target=_end_from_signal, daemon=True).start()
RECF = open(REC_PATH, "ab")
E["ready"] = True
open(os.path.join(DATA, "server.pid"), "w").write(str(os.getpid()))
print(f"{PROTOCOL} MetaWorld+ sim ready ({TOOL.__name__}: {S.inst.get('env_id')})", flush=True)
_bind(int(os.environ.get("RCB_PORT", "8000")), Hd).serve_forever()
