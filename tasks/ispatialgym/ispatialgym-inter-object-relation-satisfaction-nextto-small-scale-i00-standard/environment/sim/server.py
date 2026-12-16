"""eai-standard/3.0 sim service for iSpatialGym (tasks/ispatialgym/README.md; docs/protocol/eai-standard.md): the benchmark's
adapter of the shared layer rcb_limited.py. Owns the scene. HTTP surface (rcb_limited.serve): GET /spec, GET /status,
POST /observe, POST /submit (RCB1 bodies and responses), POST /kinematics. Logs every call to /out/episode.jsonl and keeps
/out/final.json current. Nothing about objects, targets or the world frame ever leaves this process.

As BEHAVIOR-1K's service (the same robot on the same simulator), except:
- the action is iSpatialGym's own 23-D JoyLo action (rcb_ispatialgym.py): base velocity command, trunk, both arms, one
  command per gripper; rows are streamed at the 30 Hz control rate, the trunk and arm targets interpolated, the base and
  gripper commands switched at the row; there is no ee_pose action (POST /kinematics solves IK, statelessly);
- the episode is agent-ended (rcb_agent_end.py): a success never ends it; it ends at POST /finish (finished), when its
  control steps run out (max_steps, run_isg's policy budget: step_limit), on the collect hook's signal (timeout) or on a
  simulator error (error); there is no fall rule (upstream has none); the state it ends in is judged (see finish());
- every pose leaves in the odometry frame (the robot's base at the start of the episode), never in the world frame;
- the verdict is the live episode's (owner 2026-10-17): upstream's success under settle-eval, judged
  at every control step the episode runs, is `success`; nothing replays it. When it ends the service writes
  /out/trajectory.npz + /out/episode.json, and the collect hook's SIGUSR1 makes it close the video and exit;
  finalize.sh then writes final.json from episode.json;
- the frozen start is checked when the scene is built, before the agent is served: a start that does not rebuild to
  the frozen one (facts.json: the start-state hash, else every pose within POSE_TOL) gives up as `instance_mismatch`
  (infra_error);
- the video is recorded live (/out/live.mp4): the head camera's frame that every control step renders anyway, every
  third step, encoded off the control loop (rcb_ispatialgym.LiveVideo); a resume re-records it from the start;
- crash recovery: rcb_limited.Episode, resume class `approx` (OmniGibson's rollouts are only bit-exact as the first
  episode of a fresh process): a resumed episode continues from the replayed state, which the gross-divergence guard
  bounds (RCB_RESUME_MAX_DEV_M), and its verdict is the episode it then runs."""
from __future__ import annotations
import json, math, os, sys, threading, time, traceback
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rcb_limited as L  # noqa: E402
import rcb_agent_end as AE  # noqa: E402

PROTOCOL = L.PROTOCOL
DATA = os.environ.get("RCB_DATA", "/out")   # /data holds the licensed BEHAVIOR dataset here
os.makedirs(DATA, exist_ok=True); os.makedirs(os.path.join(DATA, "calls"), exist_ok=True)
INSTANCE = os.environ.get("RCB_INSTANCE", os.path.dirname(os.path.abspath(__file__)))
TASK_TEXT = open(os.path.join(INSTANCE, "task_text.txt")).read().strip()
OBS_CALIBRATION = os.environ.get("RCB_OBS_CALIBRATION", "1") == "1"
MAX_CHUNK_S = float(os.environ.get("RCB_MAX_CHUNK_S", "10"))
MAX_FRAMES = 300                        # images per response (cameras x frames): 1080x1080 RGB is 3.5 MB a frame
LOCK = threading.Lock()
E = {"ready": False, "step": 0, "calls": 0, "done": False, "reason": None, "success": False, "t0": time.time(), "error": None}
DIM = 23                                # the R1Pro's JoyLo action (asserted once the scene exists)
EP = L.Episode(DATA, dim=DIM, resume="approx", persist=AE.persist())
EP.startup()
log = EP.log
MAX_STEPS_REASON = "failed: the episode's control steps ran out"

import rcb_ispatialgym as M  # noqa: E402
CTRL_HZ, SUBSTEPS = M.CTRL_HZ, M.SUBSTEPS
try:
    S = M.Session(INSTANCE)
except BaseException as exc:            # Kit ends the process with exit code 0 on an uncaught exception: exit 1 instead, so
    traceback.print_exc()               # compose restarts the service (with rcb_limited's back-off) and the start is retried
    log({"ev": "startup_error", "error": repr(exc)[:500]})
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(1)

# The served task sentence: task_text.txt's, or the family's own where the picture is not the whole goal (the head
# camera's pose is graded; the start grasp must be kept). The family is upstream.json's `task_family` (Session.up).
FAMILY_TEXT = {
    "camera_relocalization": ("Move the robot until its head camera sees the scene as the goal image /app/goal.png shows it; "
                              "its arms and grippers do not have to match it."),
    "mental_rotation": ("Make the scene look like the goal image /app/goal.png, the head camera's view once the task is done, "
                        "and keep holding what the robot holds at the start; the rest of the robot does not have to match it."),
    "object_scaling": ("Make the scene look like the goal image /app/goal.png, the head camera's view once the task is done, "
                       "and keep holding what the robot holds at the start; the rest of the robot does not have to match it."),
}
TASK_TEXT = FAMILY_TEXT.get((getattr(S, "up", None) or {}).get("task_family"), TASK_TEXT)
if not S.instance_ok:                   # before the agent is served: the episode must start from the frozen instance
    log({"ev": "instance_mismatch", "detail": f"instance_mismatch: the frozen start state did not rebuild here (start {S.start_sha}, frozen {S.facts['start_sha']})"})   # the hashes stay in the log (blind rule)
    EP.give_up("instance_mismatch: the rebuilt scene is not the frozen instance", infra=True)
assert S.action_dim == DIM, (S.action_dim, DIM)
IDX = {k: [int(i) for i in M._np(v).tolist()] for k, v in S.robot.controller_action_idx.items()}
LAYOUT = [""] * DIM
for blk, ii in IDX.items():
    for k, i in enumerate(ii):
        LAYOUT[i] = f"{blk}_{k}" if len(ii) > 1 else blk
SWITCH = IDX["base"] + IDX["gripper_left"] + IDX["gripper_right"]   # commands, switched at the row; the rest interpolated
LIMITS = {}
for blk, ii in IDX.items():
    joints = {"trunk": S.robot.trunk_control_idx, "arm_left": S.robot.arm_control_idx["left"], "arm_right": S.robot.arm_control_idx["right"]}.get(blk)
    for k, i in enumerate(ii):
        if joints is None:
            LIMITS[LAYOUT[i]] = [-1.0, 1.0]
        else:
            j = int(M._np(joints).tolist()[k])
            LIMITS[LAYOUT[i]] = [float(S.robot.joint_lower_limits[j]), float(S.robot.joint_upper_limits[j])]
LIM_ARR = np.array([LIMITS[n] for n in LAYOUT], dtype=np.float64)
CAMS = S.cameras()
L.blind.cameras(CAMS)   # the blind rule: an undocumented camera gets a generic public name
MOUNT = {c: ("head (moves with the base and trunk)" if "zed" in c else "left wrist" if "left" in c else "right wrist" if "right" in c else "on the robot") for c in CAMS}
PROPRIO, GROUPS = S.proprio_layout()
RSPEC, KSPEC = S.robot_spec(), S.kinematics_spec()
VIDEO = os.path.join(DATA, "live.mp4")   # every start records it anew (a resume replays the episode from the start)
try:
    VID = M.LiveVideo(VIDEO)
except Exception as exc:  # noqa: BLE001 -- never the verdict: no video, the episode runs on
    VID = None; log({"ev": "video_error", "error": repr(exc)[:300]})


def head_frame():
    return S.frames([S.head_camera])[S.head_camera]


def video_step() -> None:
    if VID is not None:
        VID.offer(S.n, head_frame)


video_step()                            # the start: a video even of an episode without actions


def ctrl_steps() -> int:
    return S.n


def check_success() -> bool:
    return bool(S.success)


def write_final() -> None:
    if L.final_verdict(DATA):           # a verdict on disk (a give-up after crashes) is never overwritten
        return
    L._write_json(os.path.join(DATA, "final.json"), {
        "success": bool(E["success"]), "steps": E["step"], "calls": E["calls"], "control_steps": S.n, "max_steps": S.max_steps,
        "elapsed_s": round((E.get("t_end") or time.time()) - E["t0"], 1), "reason": E["reason"], "done": E["done"],
        "subtask": S.up["subtask"], "protocol": PROTOCOL, "finalized": False, "n_actions": E.get("n_actions"),
        "live_sha": E.get("live_sha"), "start_sha": S.start_sha, **EP.final_fields(), **AE.final_fields(E, S.n)})


def dump() -> None:
    """The episode is over: save the recorded trajectory and the live result for the collect hook (lock held)."""
    if E.get("dumped"): return
    E["dumped"] = True
    try:
        E["live_sha"] = S.state_sha(); E["n_actions"] = len(S.rows)
        S.save_trajectory(os.path.join(DATA, "trajectory.npz"), meta={"source": "standard-mode episode (eai-standard/3.0)", "reason": E["reason"]})
    except Exception as exc:  # noqa
        traceback.print_exc(); log({"ev": "dump_error", "error": repr(exc)})
    st = S.status()
    L._write_json(os.path.join(DATA, "episode.json"), {
        "success": bool(E["success"]), "steps": E["step"], "calls": E["calls"], "control_steps": S.n, "max_steps": S.max_steps,
        "elapsed_s": round((E.get("t_end") or time.time()) - E["t0"], 1), "reason": E["reason"], "subtask": S.up["subtask"],
        "protocol": PROTOCOL, "n_actions": E.get("n_actions"), "live_sha": E.get("live_sha"), "start_sha": S.start_sha,
        "success_step": st["success_step"], "symbolic_success": st["symbolic_success"], "geometric_success": st["geometric_success"],
        "error_metric": st["error_metric"], "graded_by": "live", "replays": 0,
        "startup": EP.n_startups, "pid": os.getpid(),   # which service start wrote it (finalize.sh's late-exit check)
        "end_window_steps": E.get("end_window_steps"),
        **EP.final_fields(), **AE.final_fields(E, S.n)})
    write_final()


def finish(reason: str) -> None:
    # agent-ended episodes (docs/protocol/tasks.md#modes, rcb_agent_end.py; rcb_ispatialgym.AGENT_END): the state the episode ends in is
    # judged with upstream's success under settle-eval (the goal and every target held, the objects and the robot at
    # rest, over the last 45 control steps). At POST /finish and at the session's end the settle window runs from that
    # state: the last command held (base at 0, journaled and recorded) until upstream's success holds or 45 steps
    # have passed, so the steps already held count. max_steps is the step limit, judged as it stands; a simulator
    # error is judged as it stands
    if E["done"]: return
    if reason == MAX_STEPS_REASON:
        reason = "step_limit"
    E["done"] = True; E["reason"] = reason; E["t_end"] = time.time()
    if reason in ("finished", "timeout"):
        try:
            hold = S.hold_action(); n = 0
            while not S.success and n < M.SETTLE_STEPS:
                n += 1; S.step(hold, cap=False); EP.journal(hold); video_step()
            E["end_window_steps"] = n
        except Exception as exc:  # noqa: BLE001 -- judged as it stands
            traceback.print_exc(); log({"ev": "end_window_error", "error": repr(exc)[:300]})
    E["success"] = reason in AE.END_STATE_REASONS + ("error",) and check_success()
    log({"ev": "end", "reason": reason, "step": E["step"], "control_steps": S.n, "elapsed_s": round(E["t_end"] - E["t0"], 1),
         "success": bool(E["success"]), "end_window_steps": E.get("end_window_steps")})
    dump()


def cam_spec(c: str) -> dict:
    f = S._cam_fixed()[c]
    return {"rgb": True, "depth": False, "mounted": MOUNT[c], "resolution": list(f["size"]), "calibration_in_obs": OBS_CALIBRATION,
            "intrinsic_cv": f["K"], "mount": {"type": "link", "parent_link": f["parent_link"], "link_T_cam_cv": f["link_T_cam_cv"]}}


SPEC = {
    "protocol": PROTOCOL, "simulator": "iSpatialGym eval v1.0 (OmniGibson / Isaac Sim, BEHAVIOR-1K fork)",
    "robot": "r1pro", "task_text": TASK_TEXT, "control_hz": CTRL_HZ, "physics_substeps": SUBSTEPS,
    "max_chunk_s": MAX_CHUNK_S, "max_control_steps": S.max_steps, "max_frames_per_call": MAX_FRAMES,
    "cameras": {c: cam_spec(c) for c in CAMS},
    "default_cameras": [S.head_camera],
    "goal_image": {"file": "/app/goal.png", "camera": S.head_camera,
                   "note": "the head camera's view once the task is done (same camera, same resolution and intrinsics)"},
    "action_types": {
        "joint_position": {"dim": DIM, "layout": LAYOUT, "blocks": {k: [min(v), max(v) + 1] for k, v in IDX.items()},
                           "units": "base_0..2: a velocity command in [-1, 1] in the robot's own frame (forward, left, yaw rate; robot_spec.base); "
                                    "trunk and arm entries: absolute joint targets in rad; gripper_left / gripper_right: one command in [-1, 1] "
                                    "(-1 closed, 1 fully open; robot_spec.grippers)",
                           "limits": LIMITS,
                           "semantics": "streamed at the 30 Hz control rate; rows `dt` apart (a multiple of 1/30 s); trunk and arm joints hold or "
                                        "linearly interpolate between rows, the base and gripper commands switch at the row and hold until the next "
                                        "one; out-of-limit values are clipped and reported"},
        "not_yet": ["ee_pose", "joint_delta", "joint_velocity", "ee_delta", "joint_torque"]},
    "proprio_layout": PROPRIO,
    "proprio_groups": GROUPS,
    "static": {"frame": "the odometry frame: the robot's base_link at the start of the episode (x forward, y left, z up), metres; "
                        "poses are position + quaternion XYZW"},
    "world": {"frame": "odometry: the robot's base_link at the start of the episode, x forward, y left, z up; the service gives no "
                       "other frame", "up": "+z", "units": {"length": "m", "angle": "rad", "time": "s"}, "quaternion_order": "xyzw",
              "camera_axes": "intrinsic_cv / extrinsic_cv: OpenCV (x right, y down, z forward); extrinsic_cv maps the odometry frame to the camera",
              "camera_timing": "a frame shows the scene as rendered 2 control steps (67 ms) before its frame_step while the robot moves; its "
                               "extrinsic_cv is the pose it was rendered with; proprio is the state at frame_step"},
    "budget": {"reset": 0, "steps": None, "wall_clock_s": float(os.environ.get("RCB_WALL_CLOCK_S", "3600"))},
    "episode": (f"one episode, no reset: it ends when you POST /finish (finished), after {S.max_steps} control steps "
                f"({S.max_steps / CTRL_HZ:.1f} s of simulated time; step_limit), when your time is up (timeout) or on a simulator error "
                "(error); reaching the goal does not end it, and the state it ends in is judged"),
    "robot_spec": RSPEC,
    "kinematics": KSPEC,
    "depth": {"modes": ["none"], "default": "none", "note": "RGB only, as the task's evaluation renders it"},
}


def proprio_row() -> np.ndarray:
    return S.proprio_row()


def grab(cams, want_depth: bool):
    if want_depth:
        raise ValueError("this service renders no depth (spec depth.modes: none)")
    return S.frames(list(cams)), {}


def extrinsics(cams) -> dict:
    return S.extrinsics(list(cams))


def calib(cams) -> dict:
    ext = S.extrinsics(list(cams))
    return {c: {"intrinsic_cv": S._cam_fixed()[c]["K"], "extrinsic_cv": ext[c].tolist(), "image_size": S._cam_fixed()[c]["size"]} for c in cams}


# ---------------------------------------------------------------- request fields: checked before anything is executed
def request_number(meta: dict, key: str, default: float) -> float:
    v = meta.get(key)
    if v is None:
        return float(default)
    try:
        f = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    except OverflowError:
        f = None
    if f is None or not math.isfinite(f):
        raise ValueError(f"{key} must be a finite number, got {str(v)[:60]!r}")
    return f


def video_fps(meta: dict) -> int:
    if meta.get("video_fps") is None:
        return 5
    fps = request_number(meta, "video_fps", 5)
    if not (1 <= fps <= 30):
        raise ValueError("video_fps must be in [1, 30]")
    return int(fps)


def request_cameras(meta: dict) -> list:
    c = meta.get("cameras")
    if c is None:
        return list(SPEC["default_cameras"])
    if not isinstance(c, (list, tuple)) or not all(isinstance(x, str) for x in c):
        raise ValueError("cameras must be a list of camera names (spec['cameras'])")
    return [x for x in c if x in CAMS] or list(SPEC["default_cameras"])


def request_note(meta: dict) -> str:
    n = meta.get("note")
    if n is not None and not isinstance(n, str):
        raise ValueError("note must be a string")
    return (n or "")[:500]


def request_depth(meta: dict) -> str:
    d = L.depth_mode(meta)
    if d not in ("none",):
        raise ValueError("this service renders no depth (spec depth.modes: none)")
    return d


def recorder(cams, fps: int, meta: dict) -> L.Recorder:
    return L.Recorder(cams, max(1, int(round(CTRL_HZ / max(1, fps)))), grab, proprio_row, extrinsics, ctrl_steps,
                      depth=request_depth(meta), clock_hz=CTRL_HZ)


def meta_common(cams) -> dict:
    n = ctrl_steps()
    return {"step": E["step"], "calls": E["calls"], "control_steps": n, "physics_steps": n * SUBSTEPS, "sim_time_s": round(n / CTRL_HZ, 3),
            "control_steps_left": max(0, S.max_steps - n), **AE.steps_left(n),
            "time_s": round(L.agent_time(E), 2), "time_left_s": max(0.0, round(SPEC["budget"]["wall_clock_s"] - L.agent_time(E), 1)),
            "proprio": {"layout": SPEC["proprio_layout"], "now": proprio_row().tolist()}, "done": E["done"], "reason": E["reason"],
            **({"cameras": calib(cams)} if OBS_CALIBRATION else {})}


def save_call_evidence(idx: int, meta: dict, rec: L.Recorder) -> None:
    d = os.path.join(DATA, "calls", f"{idx:06d}"); os.makedirs(d, exist_ok=True)
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"))
    try:
        from PIL import Image
        for c in rec.cams:
            fr = [f for f in rec.frames[c] if f is not None]
            if fr: Image.fromarray(np.ascontiguousarray(fr[-1])).save(os.path.join(d, f"last_{c.replace(':', '_')}.jpg"), quality=85)
    except Exception:  # noqa
        pass


# ---------------------------------------------------------------- executing chunks
def clip_row(row: np.ndarray, clipped: list, ri: int) -> np.ndarray:
    r = row.copy()
    for j, name in enumerate(LAYOUT):
        lo, hi = LIM_ARR[j]
        if r[j] < lo or r[j] > hi:
            clipped.append({"row": ri, "index": int(j), "reason": f"{name} limit [{lo:.3f},{hi:.3f}]"}); r[j] = float(np.clip(r[j], lo, hi))
    return r


def ctrl_step(a: np.ndarray, rec: L.Recorder) -> bool:
    """One recorded and journaled control step. True when the call must stop: the episode is over, or the layer stops
    the call (max_call_wall_s, the client hung up), or the collect hook asked for the end (no further agent step runs
    after it: the end itself then runs on the main thread)."""
    if _END.is_set():
        return True
    done = S.step(a); stop = EP.journal(a); rec.tick(); video_step()
    AE.hidden_success(E, S.success, log, S.n)   # the state's success, recorded only (never shown); it never ends the episode
    if done: finish(MAX_STEPS_REASON)
    return E["done"] or stop


def run_rows(A: np.ndarray, dt: float, interp: str, rec: L.Recorder, clipped: list) -> None:
    steps_per_row = max(1, int(round(dt * CTRL_HZ)))
    prev = S.hold_action().astype(np.float64)   # the last command, base velocity 0
    for ri, row in enumerate(A):
        E["step"] += 1
        target = clip_row(row.astype(np.float64), clipped, ri)
        for k in range(1, steps_per_row + 1):
            a = target.copy() if interp == "hold" else prev + (target - prev) * (k / steps_per_row)
            a[SWITCH] = target[SWITCH]
            if ctrl_step(a, rec): return
        prev = target


def do_submit(meta: dict, A: np.ndarray) -> tuple[dict, list]:
    # everything about the request is checked here, before the first control step: a bad field is a 400, nothing ran
    typ = meta.get("type"); dt = request_number(meta, "dt", 1.0 / CTRL_HZ); interp = meta.get("interpolate", "linear")
    cams = request_cameras(meta); fps = video_fps(meta); video = meta.get("video", "mp4"); note = request_note(meta)
    if typ != "joint_position": raise ValueError(f"type must be joint_position (not yet: {SPEC['action_types']['not_yet']})")
    if A.ndim != 2 or A.shape[1] != DIM: raise ValueError(f"joint_position actions must be (T, {DIM}), got {list(A.shape)}")
    if not np.all(np.isfinite(A)): raise ValueError("actions contain NaN/inf")
    if not (1.0 / CTRL_HZ - 1e-9 <= dt <= 0.5): raise ValueError(f"dt must be in [{1.0 / CTRL_HZ:.4f}, 0.5] s")
    if abs(dt * CTRL_HZ - round(dt * CTRL_HZ)) > 1e-6:
        raise ValueError(f"dt must be a multiple of the 1/{CTRL_HZ} s control period (k/{CTRL_HZ} s, k = 1..{int(0.5 * CTRL_HZ)}); got {dt}")
    if A.shape[0] * dt > MAX_CHUNK_S + 1e-9: raise ValueError(f"chunk longer than max_chunk_s={MAX_CHUNK_S}: {A.shape[0]} rows x {dt} s")
    if interp not in ("hold", "linear"): raise ValueError("interpolate must be hold|linear")
    if video not in ("mp4", "frames", "both", "none"): raise ValueError("video must be mp4|frames|both|none")
    every = max(1, int(round(CTRL_HZ / max(1, fps))))
    L.check_frames(len(cams), A.shape[0] * max(1, int(round(dt * CTRL_HZ))) // every + 2, limit=MAX_FRAMES)
    rec = recorder(cams, fps, meta); clipped: list = []
    E["calls"] += 1; step0 = E["step"]
    before = ctrl_steps(); rec.tick(force=True)
    if not E["done"]:
        run_rows(A, dt, interp, rec, clipped)
    rec.tick(force=True, last=True)
    out = {**meta_common(cams), "chunk_id": E["calls"], "type": typ, "executed_rows": E["step"] - step0, "control_steps_chunk": ctrl_steps() - before,
           "physics_steps_chunk": (ctrl_steps() - before) * SUBSTEPS, "clipped": clipped[:200], "n_clipped": len(clipped), "plan": [], "rejected": None, "ok": True}
    log({"ev": "submit", "call": E["calls"], "type": typ, "rows": E["step"] - step0, "dt": dt, "interpolate": interp, "cameras": cams, "note": note,
         "control_steps": ctrl_steps() - before, "n_clipped": len(clipped), "done": E["done"]})
    save_call_evidence(E["calls"], {k: v for k, v in out.items() if k != "cameras"}, rec)
    out["done"] = E["done"]; out["reason"] = E["reason"]
    return out, rec.parts(video, fps)


def do_observe(meta: dict) -> tuple[dict, list]:
    cams = request_cameras(meta)
    seconds = request_number(meta, "seconds", 0.0); fps = video_fps(meta); video = meta.get("video", "frames")
    if seconds < 0 or seconds > MAX_CHUNK_S: raise ValueError(f"seconds must be in [0, {MAX_CHUNK_S}] (max_chunk_s)")
    if video not in ("mp4", "frames", "both", "none"): raise ValueError("video must be mp4|frames|both|none")
    L.check_frames(len(cams), int(round(seconds * CTRL_HZ)) // max(1, int(round(CTRL_HZ / max(1, fps)))) + 2, limit=MAX_FRAMES)
    rec = recorder(cams, fps, meta); before = ctrl_steps()
    if seconds > 0 and not E["done"]:
        rec.tick(force=True)
        hold = S.hold_action().astype(np.float64)   # the last command, base velocity 0
        for _ in range(int(round(seconds * CTRL_HZ))):
            if ctrl_step(hold, rec): break
        rec.tick(force=True, last=True)
    else:
        rec.tick(force=True, last=True)
    E["calls"] += 1
    out = {**meta_common(cams), "obs_id": E["calls"], "seconds": seconds, "control_steps_watch": ctrl_steps() - before,
           "physics_steps_watch": (ctrl_steps() - before) * SUBSTEPS, "ok": True}
    log({"ev": "observe", "call": E["calls"], "seconds": seconds, "cameras": cams, "control_steps": ctrl_steps() - before})
    if seconds > 0: save_call_evidence(E["calls"], {k: v for k, v in out.items() if k != "cameras"}, rec)
    return out, rec.parts(video if seconds > 0 else ("frames" if video == "mp4" else video), fps)


def do_kinematics(req: dict) -> dict:
    return S.kinematics(req)            # stateless: the model of the robot, never the live joints, never a step


def status() -> dict:
    return {"step": E["step"], "calls": E["calls"], "control_steps": ctrl_steps(), "done": E["done"], "reason": E["reason"],
            "elapsed_s": round(time.time() - E["t0"], 1), **AE.steps_left(ctrl_steps())}


# the collect hook's SIGUSR1 reaches rcb_limited.Episode._usr1, which runs on_end in a daemon thread.
# Ending the episode there steps the simulator (finish("timeout"): the settle window, og.sim.step) off the main thread,
# and Omniverse Kit then livelocks (0 steps, ~75% GPU) until the collect hook times out. The signal thread now only
# stops the HTTP loop (serve_forever finishes the call in flight, then returns); the main thread, which built the scene
# and serves every request, returns from AE.serve and ends the episode itself (_end_on_main: the original body,
# unchanged). The signal thread then waits until that end is over (it ends in os._exit, which is what the collect hook
# waits for: rcb_limited.end_episode returns once the process is gone and episode.json exists), so on_end never
# returns while the end is still running, also when the signal came before the server was bound.
_HTTPD = []                              # the listening server, once rcb_limited.bind made it
_END = threading.Event()                 # the collect hook asked for the end
_ENDED = threading.Event()               # the main thread's end is over (set only if it raised: os._exit ends it)
_END_LOCK = threading.Lock()
_T_START = time.time() - 2.0             # this process's start (2 s of slack for coarse file timestamps): an episode.json
                                         # written by this process counts as its verdict, one left by an earlier start not


def _bind_keep(*args, _bind=L.bind, **kwargs):
    httpd = _bind(*args, **kwargs)
    with _END_LOCK:
        _HTTPD.append(httpd)
        if _END.is_set():                # the signal came before the loop: stop it as soon as it starts
            threading.Thread(target=httpd.shutdown, daemon=True).start()
    return httpd


L.bind = _bind_keep                      # rcb_agent_end.serve -> L.bind: AE.serve itself (and its checks) unchanged


def _end_from_signal():
    with _END_LOCK:
        _END.set()
        httpd = _HTTPD[0] if _HTTPD else None
    if httpd is not None:
        httpd.shutdown()                 # returns once the main thread has left serve_forever (after any call in flight)
    _ENDED.wait()                        # until the main thread's end is over (the process exits there)


def _end_on_main():
    try:
        with LOCK:
            E["exiting"] = True
            if not E["done"]: finish("timeout")
            else: dump()
            if VID is not None:              # the episode is over: no frame comes any more
                v = VID.close()
                log({"ev": "video", **v})
                try:
                    ep = L._read_json(os.path.join(DATA, "episode.json")); ep.update(v)
                    L._write_json(os.path.join(DATA, "episode.json"), ep)
                except Exception as exc:  # noqa: BLE001 -- never the verdict
                    log({"ev": "video_error", "error": repr(exc)[:300]})
            log({"ev": "exit", "reason": "collect hook: episode dumped and video closed, releasing the simulator"})
    except BaseException as exc:  # noqa: BLE001
        # Once this process has written the verdict (episode.json), a failure in the cleanup after it must not make the process exit
        # non-zero: a restart would resume from the last checkpoint and could rewrite that verdict. Without a written
        # verdict, exit non-zero as before (the service's crash handling then applies).
        try:
            written = os.path.getmtime(os.path.join(DATA, "episode.json")) >= _T_START
        except OSError:
            written = False
        try:
            log({"ev": "exit_error", "error": repr(exc)[:300], "verdict_written": written})
        except Exception:  # noqa: BLE001
            pass
        try:
            sys.stdout.flush(); sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        os._exit(0 if written else 1)
    try:
        sys.stdout.flush(); sys.stderr.flush()
    except Exception:  # noqa: BLE001 -- the verdict is written: never a restart from here
        pass
    os._exit(0)          # frees the GPU and the memory: finalize.sh writes final.json once this process is gone


REPLAY = {"skipped": 0}


def replay_row(row) -> None:
    """One journaled row during a resume (rollouts are not bit-exact across processes): a row the episode can no longer
    take, because the replay already ended it, is skipped; what that means is decided right after the replay."""
    if S.done:
        REPLAY["skipped"] += 1
    else:
        S.step(row); video_step()


L.check_spec(SPEC)                      # before the episode starts: a bad /spec must not cost a resume
EP.scene_built()
resumed = EP.begin(state=E, step=replay_row, state_sha=S.state_sha, proprio=proprio_row, spec=SPEC,
                   start_event={"subtask": S.up["subtask"], "start_sha": S.start_sha, "cameras": CAMS}, on_end=_end_from_signal)
if resumed and S.done and not E["done"]:
    log({"ev": "resume_ended_early", "skipped_rows": REPLAY["skipped"], "end_reason": S.reason, "success": S.success})
    EP.give_up(f"resume_failed: the replayed episode ended ({S.reason}) before the logged one did", infra=True)
if resumed and not E["done"]:
    # the episode goes on: an episode.json from a call the crash lost (it ended there, then was rolled back to the last
    # checkpoint) is not this episode's record; finalize.sh must never take it for one
    for f in ("episode.json", "trajectory.npz"):
        try:
            os.remove(os.path.join(DATA, f))
        except OSError:
            pass
E["ready"] = True; write_final()
open(os.path.join(DATA, "server.pid"), "w").write(str(os.getpid()))
print(f"{PROTOCOL} sim ready (startup {EP.n_startups}, resumes {EP.resumes}{', resumed at call ' + str(E['calls']) if resumed else ''})", flush=True)
AE.serve(AE.Service(spec=SPEC, lock=LOCK, state=E, submit=do_submit, observe=do_observe, kinematics=do_kinematics, status=status,
                    on_submit_error=lambda exc: finish("error"), log=log, episode=EP, state_sha=S.state_sha, proprio=proprio_row,
                    finish=lambda: finish("finished"), end_step_limit=lambda: finish("step_limit")))
# AE.serve returns only when _end_from_signal stopped the loop: end the episode on this (the main) thread
try:
    _end_on_main()
finally:
    _ENDED.set()
