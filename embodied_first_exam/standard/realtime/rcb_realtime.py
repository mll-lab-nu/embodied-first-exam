"""The realtime layer of eai-standard/3.0: the sim service of the `-realtime` tasks built on rcb_service.py
(docs/protocol/tasks.md#modes, docs/protocol/eai-standard.md "Realtime"). Entry
point of the sidecar: `python /srv/rcb_realtime.py` (the adapter is server.py's, unchanged). This service is
rcb_service's sidecar service with the realtime capability (/spec.timing.realtime); the shared layer's optional
capabilities (/kinematics, depth modes) are not served.

It extends rcb_service.Service: the same endpoints, RCB1 frames, budgets (reset, wall clock), evidence, crash recovery
and finalize. Only the time model differs. In standard mode time moves only inside calls; here the episode has a clock:

- An episode starts paused, at the frozen start with the servos holding their starting targets. Its clock starts at its
  first POST /submit (eai-standard/3.0; again after every reset, and after a crash recovery). From then
  on one control step runs every control_dt x slowdown seconds of wall time, whether or not the agent sends anything,
  until the episode ends; the clock stops there.
- The service keeps a plan: one target row per coming control step. /submit expands its chunk (rows dt apart, `linear`
  or `hold`, exactly as the sidecar layer does) into control steps and writes it into the plan from control step `at` (default: the
  next one), replacing whatever was planned from there on, and answers at once. A chunk that arrives after its `at`
  loses the rows whose steps are gone (`late_steps`). When the plan runs out the last target is held (zero-order
  hold): a slow agent's robot keeps its last servo targets.
- A simulator may have several action types (RoboOlympics: `stroke`, `toss`, `mallet`, `stop`, ...), and a plan may
  mix them. A row is only ever combined with a row of its own type: a chunk interpolates from the target of ITS type
  in force before `at` (the simulator's current command of that type when the plan holds another type there), and a
  gap before `at` is filled with held steps (the simulator's hold row, as when the plan has run out) unless the type
  is an interpolable target that is itself in force there (then that target, held). A command that is not a target
  (not interpolable: one row is one control step) is never interpolated and never repeated into a gap.
- A hold chunk (/submit {"type": <type>, "interpolate": "hold", "seconds": n} with no rows) plans the target of that
  type in force at `at` for n seconds (the simulator's hold row where none is), replacing what was planned from `at`.
  Every /submit answer adds duration_s (the robot seconds its plan covers), planned_duration_s and end_step.
- /observe is a pure read (eai-standard/3.0): it answers at once, never waits and never moves time; `seconds` > 0 is
  refused (400). It never changes the plan.
- `cameras = []` asks for no images at all (in the sidecar layer an empty list means every camera): a controller's proprio-only call.

Cameras (the recorder; docs/protocol/eai-standard.md#realtime, "Cameras"). Every realtime service records: an adapter
without the two hooks below is recorded on the simulator's thread (_ThreadCameras: the same ring, filled every
1 / RCB_CAMERA_FPS (default 10) of robot time between control steps), unless it sets record_frames to something else
than True (a rendering with effects of its own: it then answers /observe with the current frame only). Where the
adapter has render_state() (a
copy of what the cameras show, e.g. MuJoCo's qpos) and render_from(state, cameras, depth) (that copy drawn by its own
scene), and RCB_CAMERA_WORKER is not "0", the cameras are recorded by a process of its own (_Cameras,
_camera_worker_main), which builds its own copy of the scene with the same build() and never sees the simulator the
episode runs on. The simulator thread publishes after every control step what a reader needs of "now" (meta and
proprioception; _publish) and, every 1 / RCB_CAMERA_FPS of robot time, a state copy for the recorder (newest wins: a
slow recorder skips copies, it never holds the clock back). Recorded frames go into a ring of RCB_LOOKBACK_S robot
seconds tagged (episode, control step). /observe reads only that ring, on its HTTP thread (_observe_read), and never
waits: last_s = 0 the current frame, last_s = n the last n seconds recorded; `seconds` > 0 is refused. It never
reaches the simulator thread and never starts the clock (the first /submit does). A /submit answers with the newest
recorded frames. Answers with images carry frame_step (the control step the newest image shows).

Grading is the sidecar layer's: the verdict is the live episode's (docs/protocol/invariants.md H.4; owner, 2026-10-17), judged by
this service, nothing replayed. Every executed control step's sim row is journaled (trajectory_live.f64) and the graded
episode's rows are saved as the trajectory: the rows the simulator applied, not what was submitted, so the trajectory
reproduces the live run however the timing went (the video is rendered from it). Evidence added (never visible to the agent):
ticks.f64 (per journal row: wall time, and the call whose chunk gave the row, -1 for a held one), calls.jsonl (one line
per call; no calls/NNNNNN/ directories: a controller calls 50 times a second) and submitted.f64 (every row as sent:
call id, then the row). final.json adds realtime, slowdown, held_steps, late_steps, max_queue_wait_s (the longest a
request waited for the simulator thread) and how well the clock was kept: clock_s (wall seconds the clock ran, over the
whole trial), max_lag_s (the furthest a control step ran behind its time), stalls, stalled_s (the wall time the stalls
dropped: the robot stood still that long while the clock should have run) and stalled_share = stalled_s / clock_s; and
what the requests cost: requests_refused (answered 4xx), request_mb (request bodies read) and request_busy_s (simulator
thread time spent on requests). The graders copy the clock's figures into reward.json; none of them decides a verdict.

Latency (evidence only; docs/protocol/eai-standard.md#realtime, "Latency"): latency.jsonl has one line per answered
request (/observe, /submit, /reset, /finish, /status): `call`, `kind`, `t_recv` (its headers arrived), `t_answer`
(its answer was built), `t_sent` (its body was written), `step_recv` and `step_answer` (control steps run in the
episode then), `obs_step` (the step whose proprioception and frames the answer carries), and for a submit `start_step`
and `late_steps`; `episode` and `code` (0: the answer was never written). final.json adds `latency`, over the trial's
answered (200) requests: per submit, decide_s = its t_recv - the t_sent of the latest /observe, /submit or /reset answer
sent before it (the observation the agent decided on; a /status poll is no observation) and decide_steps = its
start_step - that answer's obs_step (the same span in control steps, including any `at` look-ahead), as n_submits,
decide_s_p50 / _p90 / _max and decide_steps_p50 / _p90; and queue_s_p90, over every answered request: t_answer - t_recv
(t_sent - t_recv for /status and /finish, which build no meta). The first submit of each episode is left out of
decide_* (it follows the agent's reading of the task, not an observation of the running episode).

With sim access (the `-realtime-sim` tasks; docs/protocol/eai-standard.md "Practice service"): RCB_PRACTICE_FLAG names
the file this service writes when its clock first starts, which closes the practice copy (rcb_practice.py), and
RCB_PRACTICE_DATA its data directory. The trial's time then counts from the agent's first request to either service, and
final.json adds prep_s (that first request to the live clock's first start), live_s (the live clock's first start to
the end of the last episode) and the practice copy's record (practice_calls, practice_resets, practice_control_steps,
practice_perturbed, practice_seed, and practice_perturbation: the perturbation's values as perturbation.json records
them, at most 20 kB). Without it (a plain `-realtime` task) prep_s is 0 and live_s runs from the agent's first request
to the end of the last episode. If the flag cannot be written, or a crash lost it, the practice copy still closes: it
also reads this service's event log for the clock's start (RCB_PRACTICE_LIVE_EVENTS), and a resumed service writes the
flag again.

Threads: the simulator and its GL context belong to the main thread, which runs the clock and, between control steps,
the part of a request that needs the simulator. Everything else about a request happens on its HTTP thread, off the
clock: reading the body, decoding it, every check that does not depend on the episode's state, and encoding the answer.
A request that is refused there (404, 413, a malformed body, a wrong type / shape / dt / camera ...) never reaches the
simulator thread. What a request can cost the clock is bounded:
- JSON text is parsed under this process's interpreter lock (which the simulator thread needs too) only up to
  INLINE_JSON bytes; a body with more of it is parsed by a child process, so a flood of large bodies, refused or not,
  takes no time from the clock. Bodies over LANE_BODY bytes are read, decoded and checked one at a time (one of them
  in memory at a time) and paced (LANE_PACE); while serving, the interpreter switches threads every SWITCH_INTERVAL_S.
- A control step that is due runs before any waiting request. Behind the clock (a long render, a simulator step slower
  than control_dt, a busy host) the missed steps run back to back, skipping none; a waiting request is then served only
  once the clock has caught up, or -- so that a simulator that cannot keep up at all still answers -- after
  BEHIND_PACE times the time the last request of its kind took. Requests therefore queue behind each other, not into
  the clock: an /observe may take longer to answer, the robot's time does not slow down. A request that renders and
  alone takes more than MAX_LAG_S (a stall by itself: CPU rendering) keeps the next rendering request waiting
  BEHIND_PACE times as long, clock on time or not; requests without images (cameras = [], /status) are not held
  back by it, so a controller's loop goes on. Requests can so take at most 1 / (1 + BEHIND_PACE) of the clock's time.
- Cameras are rendered (and the proprioception read) at most once per control step, however many requests ask for
  them: all of them get that step's frames. The answers not yet sent (built, or being written to a client that reads
  slowly) together hold at most max_frames_per_call images. A submit or an /observe is never refused for its images:
  past the budget, or with MAX_UNSENT_BODIES answers unsent, it is answered without its frames (meta
  frames_skipped). An answer whose client does not take it within SEND_TIMEOUT_S is dropped with its connection.
More than MAX_LAG_S behind, the service drops the debt instead of fast-forwarding the robot (a stall: counted, and its
seconds added to stalled_s).

A crash resumes the same episode from its last checkpoint (one per second of robot time while the clock runs), paused.
Whose failure it is (owner, 2026-10-17; docs/protocol/eai-standard.md#realtime): once the agent's first command has run (the first
control step that runs a row the agent sent: the "first_command" event), the robot is executing the agent's commands, as inside a
call in the sidecar layer.
- A simulator error raised by a control step after the first command ends the episode "error": the agent's 0
  (sim_error, no infra_error). Before the first command, a request's own failure (a render) and a reset whose scene
  does not rebuild are infrastructure (infra_error = 1).
- A simulator crash -- a process death with a fatal signal's record in crash.log (SIGSEGV, SIGBUS, SIGFPE, SIGILL,
  SIGABRT; rcb_service.deaths) whose crashing thread was inside a control step (_step) -- after the first command is the
  agent's: past RCB_MAX_RESUMES restarts that were all such crashes, the trial ends `sim_crashed_on_call` (the agent's
  0). A kill (SIGKILL, SIGTERM, the OOM killer: no record), a crash outside a control step (building the scene,
  resuming, resetting, rendering, finalizing; a GPU or driver fault there), a crash before the first command and a
  failed resume are infrastructure: `sim_crashed`, `resume_failed` (infra_error).
"""
from __future__ import annotations

import collections
import json
import os
import queue
import struct
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import numpy as np

import rcb1
import rcb_service
from rcb_service import MAX_BODY, Recorder, Refused, Service, bad_request

PROTOCOL = rcb_service.PROTOCOL   # eai-standard/3.0; the realtime capability is /spec.timing.realtime
MAX_LAG_S = 0.5          # behind the clock by more than this: drop the debt (a stall) instead of catching up
CHECKPOINT_S = 1.0       # robot time between checkpoints while the clock runs (the most a crash loses)
HELD = (None, None, -1)  # a plan entry for a step with nothing planned: the simulator's hold row, taken at that step
# What a request may cost the clock (module docstring, "Threads"):
INLINE_JSON = 1 << 20    # bytes of JSON text parsed in this process; more is parsed by a child process (off the lock)
LANE_BODY = 64 << 10     # bodies above this are decoded and checked one at a time ...
LANE_PACE = 3.0          # ... and the next one waits this many times the CPU time the last one took
BEHIND_PACE = 4.0        # behind the clock: the next request waits this many times the time the last one took
CHILD_TIMEOUT_S = 60.0   # the child process's time for one body
CHILD_MEM = 1 << 30      # ... and its memory above what its interpreter needs (a body that needs more is refused)
SWITCH_INTERVAL_S = 0.001   # the interpreter's thread switch interval while serving (default 0.005): HTTP threads
                            # hand the lock back to the simulator thread within a millisecond
MAX_UNSENT_BODIES = 8    # answers with images built or being sent at a time (more: answered without their frames)
SEND_TIMEOUT_S = 30.0    # a client that has not taken an answer within this loses it (and its connection)
# the requests latency.jsonl records (module docstring, "Latency"): (method, path) -> kind
LAT_KINDS = {("POST", "/submit"): "submit", ("POST", "/observe"): "observe", ("POST", "/reset"): "reset",
             ("POST", "/finish"): "finish", ("GET", "/status"): "status"}
FIELDS = ("type", "dt", "interpolate", "at", "cameras", "video_fps", "video", "include_depth", "note", "seconds", "last_s")
# The camera worker (module docstring, "Cameras"): used when the adapter has render_state() and render_from() and
# RCB_CAMERA_WORKER is not "0". The cameras are then rendered in a process of their own, from a copy of the state the
# simulator thread hands over, never on the simulator's thread; /observe is a pure read of what is rendered.
CAMERA_FPS = float(os.environ.get("RCB_CAMERA_FPS") or 30.0)       # snapshots handed to the worker per robot second
LOOKBACK_S = float(os.environ.get("RCB_LOOKBACK_S") or 3.0)        # robot seconds of rendered frames kept (the ring)
THREAD_CAMERA_FPS = float(os.environ.get("RCB_CAMERA_FPS") or 10.0)   # the recorder on the simulator's thread
SECONDS_GONE = ("observe reads the recorder only and never waits (eai-standard/3.0): send last_s = n for the last n "
                "seconds already recorded (0: the current frame); time runs by itself, and a hold chunk "
                '{"type": <type>, "interpolate": "hold", "seconds": n} plans holding the current target')
CAMERA_WORKER_START_S = 300.0    # the worker builds its own copy of the scene; no frames until it is up
CAMERA_WORKER_RESPAWNS = 3       # a worker that dies is started again this many times, then the answers come without frames
CAMERA_RENDER_TIMEOUT_S = max(5.0, float(os.environ.get("RCB_CAMERA_RENDER_TIMEOUT_S") or 120.0))   # one job's frames;
                                 # longer: a hung worker, killed and started again (its frames are lost, the clock goes
                                 # on); at least 5 s, so a small or zero setting never kills a healthy worker

# The child process that parses a body with more than INLINE_JSON bytes of JSON text (argv: the most elements a valid
# `actions` can have, INLINE_JSON, CHILD_MEM; stdin: the body). It answers with the fields the service reads and the
# actions as float64 -- or only their shape when no action type takes that many -- or the error a malformed body gets.
def _real(meta: dict, key: str, default=None):
    """meta[key] as a float: a JSON number (not a boolean, not a string), finite; absent or null -> `default`; else
    ValueError (a 400 inside bad_request), as rcb_service's own fields."""
    v = meta.get(key)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(float(v)):
        raise ValueError(f"{key} must be a finite number (got {v!r:.60})")
    return float(v)


_CHILD = r"""
import json, struct, sys
FIELDS = %r
def conv(np, obj, lim):
    try:
        a = np.asarray(obj, dtype=np.float64)
    except (TypeError, ValueError):
        return {"kind": "bad"}, b""
    if a.size > lim:
        return {"kind": "shape", "shape": list(a.shape)}, b""
    return {"kind": "array", "dtype": "<f8", "shape": list(a.shape)}, np.ascontiguousarray(a).astype("<f8").tobytes()
def main():
    lim, inline, mem = (int(x) for x in sys.argv[1:4])
    import numpy as np
    try:
        import resource
        with open("/proc/self/statm") as f:
            vm = int(f.read().split()[0]) * resource.getpagesize()
        resource.setrlimit(resource.RLIMIT_AS, (vm + mem, vm + mem))
    except Exception:
        pass
    blob = b""
    try:
        buf = sys.stdin.buffer.read()
        part = None
        if buf[:4] == b"RCB1":
            n = struct.unpack("<I", buf[4:8])[0]
            header = json.loads(buf[8:8 + n].decode())
            off = 8 + n
            meta = header.get("meta", {})
            for p in header["parts"]:
                if p["name"] == "actions":
                    part = (p, off)
                off += p["len"]
        else:
            meta = json.loads(buf or b"{}")
        if not isinstance(meta, dict):
            raise ValueError("the body must be a JSON object or an RCB1 frame")
        desc = {"kind": "none"}
        if part is not None:
            p, off = part
            raw = buf[off:off + p["len"]]
            if p["kind"] == "array":
                a = np.frombuffer(raw, dtype=np.dtype(p["dtype"])).reshape(p["shape"])
                if a.size > lim:
                    desc = {"kind": "shape", "shape": list(a.shape)}
                else:
                    desc, blob = {"kind": "array", "dtype": p["dtype"], "shape": list(a.shape)}, raw
            elif p["kind"] == "json":
                desc, blob = conv(np, json.loads(raw.decode()), lim)
            else:
                desc = {"kind": "bad"}
        elif "actions" in meta:
            desc, blob = conv(np, meta["actions"], lim)
        small = {k: meta[k] for k in FIELDS if k in meta}
        if "note" in small:
            small["note"] = str(small["note"] or "")[:200]
        head = json.dumps({"meta": small, "actions": desc}).encode()
        if len(head) > inline:
            raise ValueError("the request's fields other than the actions take more than %%d bytes" %% inline)
    except MemoryError:
        head, blob = json.dumps({"error": "the body takes too much memory to parse"}).encode(), b""
    except Exception as exc:
        head, blob = json.dumps({"error": str(exc)[:300] or type(exc).__name__}).encode(), b""
    sys.stdout.buffer.write(struct.pack("<I", len(head)) + head + blob)
main()
""" % (FIELDS,)


class _Job:
    """One HTTP request, handed from its HTTP thread to the simulator's thread and back."""

    def __init__(self, method: str, path: str, body: bytes = b"", content_length: int | None = None, req: tuple = ()):
        self.method, self.path, self.body, self.content_length = method, path, body, content_length
        self.req = req                   # (route, checked request) from RealtimeService.front(); () = not looked at yet
        self.queued = time.monotonic()
        self.done = threading.Event()
        self.reply: tuple = ()           # ("raw", code, ctype, body) | ("rcb1", meta, parts) | ("rec", meta, Recorder)
        self.images = 0                  # the images its answer holds until it is sent (RealtimeService._sent)

    def finish(self, *reply) -> None:
        self.reply = reply
        self.done.set()


class _Views:
    """The simulator as the Recorders see it: the cameras are rendered, and the proprioception read, at most once per
    control step, however many requests ask (each gets that step's arrays; nobody writes into them). The
    state they show changes only with a control step or a reset, which is what the cache is keyed by."""

    def __init__(self, svc: "RealtimeService"):
        self._svc, self._sim = svc, svc.sim
        self._key, self._rgb, self._dep, self._prop = None, {}, {}, None

    def __getattr__(self, name):
        return getattr(self._sim, name)

    def _fresh(self) -> None:
        key = (self._svc.journal_rows, self._svc.resets)
        if key != self._key:
            self._key, self._rgb, self._dep, self._prop = key, {}, {}, None

    def images(self, cameras, depth):
        self._fresh()
        want = depth and set(self._sim.depth_cameras)
        need = [c for c in cameras if c not in self._rgb or (want and c in want and c not in self._dep)]
        if need:
            rgb, dep = self._sim.images(list(dict.fromkeys(need)), depth)
            self._rgb.update(rgb)
            self._dep.update(dep)
        return {c: self._rgb[c] for c in cameras}, ({c: self._dep[c] for c in cameras if c in self._dep} if depth else {})

    def proprio(self):
        self._fresh()
        if self._prop is None:
            self._prop = self._sim.proprio()
        return self._prop


def _camera_worker_main(conn, build_ref: tuple[str, str], cameras: list[str], depth: bool) -> None:
    """The camera worker process: its own copy of the scene (the adapter's build()), its own GL context. Each job is a
    state copy from the simulator thread ((key, state)); it answers with the cameras' images of that state. It never
    sees the simulator the episode runs on, so nothing it does can change the journal or the verdict."""
    import importlib
    sim = getattr(importlib.import_module(build_ref[0]), build_ref[1])()
    sim.render_from(sim.render_state(), list(cameras[:1]), False)     # the GL context, before the first job
    conn.send(("ready", os.getpid()))
    while True:
        try:
            job = conn.recv()
        except EOFError:
            return
        if job is None:
            return
        key, state = job
        t = time.monotonic()
        rgb, dep = sim.render_from(state, list(cameras), depth)
        conn.send(("frame", (key, rgb, {c: np.asarray(z, np.float16) for c, z in dep.items()}, time.monotonic() - t)))


class _Cameras:
    """The service's side of the camera worker: the newest state copy waits for the worker (newer ones replace it: a
    worker slower than CAMERA_FPS skips states, it never holds the simulator back), and the frames it renders go into a
    ring of LOOKBACK_S robot seconds. Each frame is tagged with (episode, control step) and is never written again, so
    readers take it without copying. Requests only read the ring (RealtimeService._ring_answer)."""

    def __init__(self, svc: "RealtimeService", build_ref: tuple[str, str]):
        sim = svc.sim
        self.svc, self.build_ref = svc, build_ref
        self.cams, self.depth = list(sim.cameras), bool(getattr(sim, "depth_cameras", ()))
        self.every = max(1, int(round(1.0 / (sim.control_dt * CAMERA_FPS))))   # control steps between snapshots
        self.ring: collections.deque = collections.deque(
            maxlen=max(2, int(LOOKBACK_S / (sim.control_dt * self.every)) + 1))
        self.cv = threading.Condition()
        self.pending: tuple | None = None
        self.ready = threading.Event()
        self.failed: str | None = None
        self.render_s: collections.deque = collections.deque(maxlen=200)
        self.rendered = self.skipped = self.deaths = 0
        self.proc = self.conn = None
        threading.Thread(target=self._pump, name="cameras", daemon=True).start()

    def _spawn(self) -> None:
        import multiprocessing as mp
        ctx = mp.get_context("spawn")                # a fresh interpreter: no inherited GL state or threads
        a, b = ctx.Pipe()
        self.proc = ctx.Process(target=_camera_worker_main, args=(b, self.build_ref, self.cams, self.depth),
                                name="rcb-cameras", daemon=True)
        self.proc.start()
        b.close()
        self.conn = a
        if not a.poll(CAMERA_WORKER_START_S):
            raise RuntimeError("the camera worker did not start in time")
        kind, pid = a.recv()
        self.svc.log("camera_worker_ready", pid=pid, camera_fps=round(1.0 / (self.svc.sim.control_dt * self.every), 3),
                     lookback_frames=self.ring.maxlen)
        self.ready.set()

    def publish(self, key: tuple, state) -> None:
        """Simulator thread: hand over a state copy (never waits)."""
        with self.cv:
            if self.pending is not None:
                self.skipped += 1
            self.pending = (key, state)
            self.cv.notify()

    def _pump(self) -> None:
        """One job in flight: the newest pending state to the worker, its frames into the ring."""
        while True:
            try:
                if self.conn is None:
                    self._spawn()
                with self.cv:
                    while self.pending is None:
                        self.cv.wait()
                    job, self.pending = self.pending, None
                self.conn.send(job)
                if not self.conn.poll(CAMERA_RENDER_TIMEOUT_S):   # a hung worker: killed and respawned below
                    raise TimeoutError(f"the camera worker sent no frames in {CAMERA_RENDER_TIMEOUT_S:g} s")
                kind, (key, rgb, dep, took) = self.conn.recv()
                frame = {"epoch": key[0], "step": key[1], "rgb": rgb, "dep": dep, "done_t": time.monotonic()}
                with self.cv:
                    self.ring.append(frame)
                    self.rendered += 1
                    self.render_s.append(took)
                    self.cv.notify_all()
            except Exception as exc:  # noqa: BLE001 -- a dead worker: answers go without frames, the clock goes on
                self.ready.clear()
                self.deaths += 1
                self.svc.log("camera_worker_error", error=repr(exc)[:300], deaths=self.deaths)
                try:
                    if self.proc is not None:
                        self.proc.kill()
                        self.proc.join(5.0)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    if self.conn is not None:
                        self.conn.close()            # the dead worker's pipe end (a respawn opens a new one)
                except Exception:  # noqa: BLE001
                    pass
                self.proc = self.conn = None
                if self.deaths > CAMERA_WORKER_RESPAWNS:
                    self.failed = repr(exc)[:200]
                    return
                time.sleep(1.0)

    def frames(self, epoch: int) -> list[dict]:
        with self.cv:
            return [f for f in self.ring if f["epoch"] == epoch]

    def close(self) -> None:
        try:
            if self.proc is not None:
                self.proc.kill()
        except Exception:  # noqa: BLE001
            pass


class _ThreadCameras:
    """The recorder of an adapter without render_state() / render_from() (module docstring, "Cameras"): the simulator
    thread renders the cameras itself every `every` control steps (and at an episode's start and end) into the same
    ring of LOOKBACK_S robot seconds that _Cameras fills, so /observe is the same pure read for every realtime task.
    Each render costs the clock its time, as a watch did; THREAD_CAMERA_FPS sets how often."""

    def __init__(self, svc: "RealtimeService"):
        sim = svc.sim
        self.svc = svc
        self.cams, self.depth = list(sim.cameras), bool(getattr(sim, "depth_cameras", ()))
        self.every = max(1, int(round(1.0 / (sim.control_dt * THREAD_CAMERA_FPS))))
        self.ring: collections.deque = collections.deque(
            maxlen=max(2, int(LOOKBACK_S / (sim.control_dt * self.every)) + 1))
        self.cv = threading.Condition()
        self.ready = threading.Event()
        self.ready.set()
        self.failed: str | None = None
        self.render_s: collections.deque = collections.deque(maxlen=200)
        self.rendered = self.skipped = self.deaths = 0

    def publish(self, key: tuple, state=None) -> None:
        """Simulator thread: render the cameras now (the state is the simulator's own)."""
        t = time.monotonic()
        try:
            rgb, dep = self.svc.views.images(self.cams, self.depth)
        except Exception as exc:  # noqa: BLE001 -- a failed render is no simulator error: answers go without it
            self.svc.log("camera_render_error", error=repr(exc)[:300])
            return
        frame = {"epoch": key[0], "step": key[1], "rgb": dict(rgb),
                 "dep": {c: np.asarray(z, np.float16) for c, z in dep.items()}, "done_t": time.monotonic()}
        with self.cv:
            self.ring.append(frame)
            self.rendered += 1
            self.render_s.append(time.monotonic() - t)

    def frames(self, epoch: int) -> list[dict]:
        with self.cv:
            return [f for f in self.ring if f["epoch"] == epoch]

    def close(self) -> None:
        pass


class RealtimeService(Service):
    """rcb_service.Service with the realtime clock (module docstring)."""

    build_ref: tuple[str, str] | None = None         # (module, function) that builds the simulator: main() sets it

    def __init__(self, sim, *, slowdown: float | None = None, **kw):
        self.slowdown = float(os.environ.get("RCB_SLOWDOWN") or 1.0) if slowdown is None else float(slowdown)
        if not self.slowdown > 0:
            raise ValueError("RCB_SLOWDOWN must be > 0")
        self.wall_dt = sim.control_dt * self.slowdown
        self.max_ahead = int(round(float(kw.get("max_chunk_s", 10.0)) / sim.control_dt))   # how far ahead `at` may be
        self.plan: collections.deque = collections.deque()   # (type, row, call id) per coming control step, or HELD
        self.running = False
        self.anchor_t = self.anchor_n = 0                  # the clock: control step anchor_n was due at anchor_t
        self.q: queue.Queue = queue.Queue()
        self.max_lag = self.lag = 0.0
        self.stalls = self.held_steps = self.late_steps = 0
        self.stalled_s = 0.0                               # wall time the stalls dropped
        self.clock_s = 0.0                                 # wall time the clock ran, up to its last start
        self._clock_t0 = 0.0                               # ... and when that was
        self.max_queue_wait = 0.0
        self.requests_refused, self.request_bytes, self.request_busy_s = 0, 0, 0.0
        self._ticks: list[tuple[float, float]] = []        # (wall time, call id) per journal row not yet on disk
        self.commanded = False                             # a row the agent planned has run (the first command)
        self.ep_commanded = False                          # ... in this episode (an adapter "infra" end: _commanded)
        # The camera worker (module docstring, "Cameras"): the adapter can copy its state and render a copy elsewhere
        self.decoupled = (os.environ.get("RCB_CAMERA_WORKER", "1") != "0" and self.build_ref is not None
                          and callable(getattr(sim, "render_state", None)) and callable(getattr(sim, "render_from", None)))
        # every realtime service records (eai-standard/3.0): a recorder process (decoupled) or the simulator's thread,
        # unless the adapter's rendering has effects of its own (record_frames not True): then /observe reads now
        self.recording = self.decoupled or getattr(sim, "record_frames", True) is True
        self.cameras: _Cameras | _ThreadCameras | None = None
        self._pub: dict | None = None                      # the newest published "now" (simulator thread -> readers)
        self._prop_ring: collections.deque = collections.deque()   # (episode, step, proprio row) of recent steps
        self._calls_lock = threading.Lock()
        self.clock_first_t: float | None = None          # wall time the clock first started (the live run's start)
        self._lat_tls = threading.local()                  # latency.jsonl: the record of the request this thread serves
        self._dispatch_lat: dict | None = None             # ... and of the one the simulator thread serves
        self._sim_thread = threading.main_thread()         # (loop() sets it to the thread that runs the clock)
        self._lat_lock = threading.Lock()
        self._lat: list[tuple] = []                        # (kind, t_recv, t_answer, t_sent, obs_step, start_step, episode)
        self._practice_cache: dict | None = None
        super().__init__(sim, **kw)
        self.ticks_path = os.path.join(self.data, "ticks.f64")
        self.ckpt_every = max(1, int(round(CHECKPOINT_S / sim.control_dt)))
        # the HTTP threads' side (front()): what they need of the simulator is read once, here
        self.views = _Views(self)
        self._interp = {t: bool(sim.interpolable(t)) for t in self.types}
        self._max_rows = int((self.max_chunk_s + 1e-9) / sim.control_dt)      # of any chunk that can be valid
        self._max_elems = max([self._max_rows * int(v["dim"]) for v in self.types.values()] or [0])
        self._spec_reply: tuple | None = None
        self._t_seen: float | None = None                  # the first request's time, as its HTTP thread saw it
        self._stat_lock, self._lane, self._child_lock = threading.Lock(), threading.Lock(), threading.Lock()
        self._lane_free_at = 0.0
        # the simulator thread's side (loop()): requests by kind -- True: it renders cameras, False: it does not
        self._gate = {True: 0.0, False: 0.0}               # behind the clock, none of the kind is served before this
        self._render_gate = 0.0                            # ... and no rendering request before this, behind or not
        self._held: collections.deque = collections.deque()   # requests taken from the queue before their time
        # answers with images that are done but not sent yet (their HTTP thread builds and writes them): their images
        # count against max_frames_per_call until the body is sent or dropped
        self._unsent_lock = threading.Lock()
        self.unsent_images = self.unsent_bodies = 0
        self._obs_slots = threading.BoundedSemaphore(MAX_UNSENT_BODIES)   # observations with images being answered
        if self.recording:
            self._prop_ring = collections.deque(maxlen=int(LOOKBACK_S / sim.control_dt) + 2)
            self.cameras = _Cameras(self, self.build_ref) if self.decoupled else _ThreadCameras(self)

    # ------------------------------------------------------------------ spec, status, evidence
    def _spec(self) -> dict:
        spec = super()._spec()
        cdt = self.sim.control_dt
        spec["timing"] = {
            "realtime": True, "slowdown": self.slowdown, "control_dt": cdt,
            "wall_s_per_control_step": cdt * self.slowdown,
            "clock": "an episode starts paused; its clock starts at its first submit (also after a reset) and then "
                     "runs one control step every wall_s_per_control_step seconds, whatever you do, until the "
                     "episode ends",
            "submit": "answers at once: the chunk (rows dt apart, linear or hold) becomes the plan from control step "
                      "`at` (default: the next one), replacing what was planned from there; rows for steps already "
                      "gone are dropped (meta.late_steps); after the plan's last row that target is held; a hold "
                      'chunk {"type": <type>, "interpolate": "hold", "seconds": n} with no rows plans holding the '
                      "target in force for n seconds; meta.duration_s, end_step: what the plan covers",
            "observe": "a pure read, answered at once, never waits and never moves time: the current frame and the "
                       "proprioception of now (this service records no frames: last_s is answered with the current "
                       "frame, meta.last_s = 0); `seconds` > 0 is refused",
            "max_ahead_steps": self.max_ahead,
            "no_images": "cameras = [] returns no images, only proprioception (the fastest call)",
            # declared also without a recorder (as the sidecar layer's record_frames = False): nothing is recorded
            "recorder": {"cameras": [], "fps": round(1.0 / (cdt * max(1, int(round(1.0 / (cdt * THREAD_CAMERA_FPS))))), 3),
                         "buffer_s": LOOKBACK_S,
                         "records": "nothing: last_s returns the current frame", "depth": []}}
        if self.recording:                           # (the recorder itself is made after the spec)
            every = max(1, int(round(1.0 / (cdt * (CAMERA_FPS if self.decoupled else THREAD_CAMERA_FPS)))))
            spec["timing"].update({
                "observe": "reads the recorder only, answered at once, never waits and never moves time: last_s = 0 "
                           "(default) the current frame (meta.frame_step: the control step it shows; the recorder may be "
                           "behind meta.control_steps) and the proprioception of now; last_s = n: the "
                           "frames recorded in the last n seconds of robot time (at most recorder.buffer_s), video_fps "
                           "apart, with the proprioception of their steps",
                "recorder": {"cameras": list(self.sim.cameras), "fps": round(1.0 / (cdt * every), 3),
                             "buffer_s": LOOKBACK_S,
                             "records": "continuously: every 1 / fps of robot time while the clock runs, and at the "
                                        "episode's start and end",
                             "depth": list(getattr(self.sim, "depth_cameras", ()) or ()),
                             "resolution": {c: (v.get("hw") if isinstance(v, dict) else None)
                                            for c, v in (spec.get("cameras") or {}).items()},
                             "rendered_by": ("a process of its own, from a copy of the state; never the simulator's "
                                             "thread, never the simulator's state") if self.decoupled else
                                            "the simulator's thread, between control steps"}})
        return spec

    def _realtime_counters(self) -> dict:
        return {"running": self.running, "planned_steps": len(self.plan), "lag_s": round(self.lag, 4)}

    def status(self) -> dict:
        return {**super().status(), **self._realtime_counters()}

    def meta(self) -> dict:
        return {**super().meta(), **self._realtime_counters()}

    def _clock_seconds(self) -> float:
        """Wall seconds the clock has run, over the whole trial."""
        return self.clock_s + (time.monotonic() - self._clock_t0 if self.running else 0.0)

    def _timing(self) -> dict:
        """The counters a checkpoint keeps (and _resume restores)."""
        return {"max_lag_s": self.max_lag, "stalls": self.stalls, "stalled_s": self.stalled_s,
                "clock_s": self._clock_seconds(), "held_steps": self.held_steps, "late_steps": self.late_steps,
                "max_queue_wait_s": self.max_queue_wait, "requests_refused": self.requests_refused,
                "request_bytes": self.request_bytes, "request_busy_s": self.request_busy_s}

    def _timing_record(self) -> dict:
        clock = self._clock_seconds()
        return {"protocol": PROTOCOL, "realtime": 1, "slowdown": self.slowdown, "max_lag_s": round(self.max_lag, 4),
                "stalls": self.stalls, "stalled_s": round(self.stalled_s, 3), "clock_s": round(clock, 3),
                "stalled_share": round(min(1.0, self.stalled_s / clock), 4) if clock > 0 else 0.0,
                "held_steps": self.held_steps, "late_steps": self.late_steps,
                "max_queue_wait_s": round(self.max_queue_wait, 4), "requests_refused": self.requests_refused,
                "request_mb": round(self.request_bytes / 1e6, 3), "request_busy_s": round(self.request_busy_s, 3),
                **self._evidence()}

    def _evidence(self) -> dict:
        """The evidence-only parts of the timing record (camera worker, run times, latency): whatever goes wrong in them
        is logged and left out, never a trial's failure (they sit on final.json's path, finalize's included)."""
        out: dict = {}
        for name, fn, when in (("camera_worker", self._camera_record, self.cameras is not None),
                               (None, self._run_times, True), ("latency", self._latency_summary, self.finalized)):
            if not when:
                continue
            try:
                v = fn()
                out.update({name: v} if name else v)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                if not getattr(self, "_evidence_failed", False):
                    self._evidence_failed = True
                    self.log("evidence_error", part=name or "run_times", error=repr(exc)[:300])
        return out

    # ------------------------------------------------------------------ latency and the run's two times
    def _note_answer(self, meta: dict) -> None:
        """A logged call's answer is built: complete the latency record of the request being served."""
        try:                                         # evidence only: never the answer's failure
            self._note_answer_rec(meta)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _note_answer_rec(self, meta: dict) -> None:
        rec = getattr(self._lat_tls, "rec", None)
        if rec is None and threading.current_thread() is self._sim_thread:   # the simulator thread (loop())
            rec = self._dispatch_lat
        if rec is None:
            return
        rec.update(call=int(meta.get("chunk_id", meta.get("obs_id", self.calls))), t_answer=time.time(),
                   step_answer=int(meta.get("control_steps", len(self.episode)) or 0),
                   obs_step=int(meta.get("frame_step", meta.get("control_steps", len(self.episode))) or 0),
                   episode=self.resets + 1,
                   **{k: meta[k] for k in ("start_step", "late_steps") if k in meta})

    def _lat_sent(self, rec: dict, code: int) -> None:
        """After the body was written (or dropped): one latency.jsonl line, kept in memory for the summary."""
        rec.update(t_sent=time.time(), code=int(code))
        rec.setdefault("episode", self.resets + 1)
        try:
            with self._lat_lock:
                with open(os.path.join(self.data, "latency.jsonl"), "a") as f:
                    f.write(json.dumps(rec) + "\n")
                if code == 200:
                    self._lat.append((rec["kind"], rec["t_recv"], rec.get("t_answer", rec["t_sent"]), rec["t_sent"],
                                      rec.get("obs_step", rec.get("step_answer", rec["step_recv"])),
                                      rec.get("start_step"), rec["episode"]))
        except OSError:                              # evidence only: a full disk loses the line, never an answer
            traceback.print_exc()

    def _latency_summary(self) -> dict:
        """final.json `latency` (module docstring): decide_s / decide_steps per submit, after the episode's first."""
        with self._lat_lock:
            recs = sorted(self._lat, key=lambda r: r[1])
        sent = sorted((r[3], r[4]) for r in recs if r[0] in ("observe", "submit", "reset"))   # observations only
        decide_s, decide_steps, queue, first = [], [], [], set()
        j, last = 0, None
        for kind, t_recv, t_answer, t_sent, obs_step, start_step, ep in recs:
            queue.append(t_answer - t_recv)
            while j < len(sent) and sent[j][0] < t_recv:
                last, j = sent[j], j + 1
            if kind != "submit":
                continue
            if ep not in first:                      # the episode's first submit
                first.add(ep)
                continue
            if last is not None:
                decide_s.append(t_recv - last[0])
                if start_step is not None:
                    decide_steps.append(int(start_step) - int(last[1]))

        def q(v: list, f: float):
            if not v:
                return None
            v = sorted(v)
            return round(float(v[min(len(v) - 1, int(f * (len(v) - 1) + 0.5))]), 4)
        return {"n_submits": sum(1 for r in recs if r[0] == "submit"), "decide_s_p50": q(decide_s, 0.5),
                "decide_s_p90": q(decide_s, 0.9), "decide_s_max": q(decide_s, 1.0),
                "decide_steps_p50": q(decide_steps, 0.5), "decide_steps_p90": q(decide_steps, 0.9),
                "queue_s_p90": q(queue, 0.9)}

    def _practice(self) -> dict:
        """The practice copy's record (with sim access only), read once the episode is over."""
        pdata = os.environ.get("RCB_PRACTICE_DATA") or ""
        if not pdata:
            return {}
        if self._practice_cache is not None:
            return self._practice_cache
        out: dict = {"practice_calls": 0, "practice_resets": 0, "practice_control_steps": 0,
                     "practice_perturbed": False, "practice_seed": None}
        try:
            with open(os.path.join(pdata, "final.json")) as f:
                d = json.load(f)
            if isinstance(d, dict):
                out.update(practice_calls=int(d.get("calls") or 0), practice_resets=int(d.get("resets") or 0),
                           practice_control_steps=int(d.get("control_steps_total") or 0))
        except (OSError, ValueError, TypeError):
            pass
        try:
            with open(os.path.join(pdata, "perturbation.json")) as f:
                d = json.load(f)
            if isinstance(d, dict):
                seed = d.get("seed")
                out.update(practice_perturbed=bool(d.get("perturbed")),
                           practice_seed=int(seed) if isinstance(seed, (int, float)) else None)
                pert = {"declared": bool(d.get("declared")), "values": d.get("values")}
                if len(json.dumps(pert)) > 20000:    # bounded: the whole record stays in perturbation.json
                    pert = {"declared": pert["declared"], "values": None, "truncated": True}
                out["practice_perturbation"] = pert
        except (OSError, ValueError, TypeError):
            pass
        if self.finalized:
            self._practice_cache = out
        return out

    def _practice_t0(self) -> float | None:
        """The agent's first request to the practice copy (with sim access only)."""
        pdata = os.environ.get("RCB_PRACTICE_DATA") or ""
        try:
            with open(os.path.join(pdata, "episode.jsonl")) as f:
                for line in f:
                    if '"first_request"' in line:
                        return float(json.loads(line)["t0"])
        except (OSError, ValueError, KeyError):
            pass
        return None

    def _run_times(self) -> dict:
        """prep_s and live_s (module docstring); the practice copy's record once the episode is over."""
        start, t0 = self.clock_first_t, self.t0
        end = self.t_end if self.done and self.t_end else time.time()
        if not os.environ.get("RCB_PRACTICE_DATA"):  # no practice copy: no preparation phase; live from the first request
            prep, live = 0.0, (max(0.0, end - t0) if t0 is not None else 0.0)
        elif start is None or t0 is None:
            prep = live = 0.0
        else:
            prep, live = max(0.0, start - t0), max(0.0, end - start)
        out = {"prep_s": round(prep, 1), "live_s": round(live, 1)}
        if self.done or self.finalized:
            out.update(self._practice())
        return out

    def _camera_record(self) -> dict:
        """The camera worker's record (evidence only): frames rendered, state copies it skipped, its render time."""
        c = self.cameras
        r = sorted(c.render_s)
        return {"camera_fps": round(1.0 / (self.sim.control_dt * c.every), 3), "rendered": c.rendered,
                "skipped": c.skipped, "deaths": c.deaths, "failed": bool(c.failed),
                "render_s_p50": round(r[len(r) // 2], 4) if r else None, "render_s_max": round(r[-1], 4) if r else None}

    def _write_final(self) -> None:
        self.verdict.update(self._timing_record())   # final.json merges the verdict; none of these keys is a verdict's
        super()._write_final()                       # infra_error for an "error" only when error_infra (rcb_service)

    def _checkpoint(self, ev: str, **kw) -> None:
        if self._ticks:                              # the tick log first: a crash in between leaves it too long
            with open(self.ticks_path, "ab") as f:
                f.write(np.asarray(self._ticks, dtype=np.float64).tobytes())
            self._ticks = []
        super()._checkpoint(ev, **kw, timing=self._timing())

    def _save_call(self, meta: dict, actions: np.ndarray | None) -> None:
        keep = ("type", "n_rows", "dt", "interpolate", "at", "start_step", "late_steps", "planned_steps", "seconds",
                "control_steps", "episode", "done", "reason", "n_clipped", "lag_s", "note")
        call = int(meta.get("chunk_id", meta.get("obs_id", self.calls)))
        line = {"call": call, "ts": time.time(), **{k: meta[k] for k in keep if k in meta}}
        self._note_answer(meta)
        with open(os.path.join(self.data, "calls.jsonl"), "a") as f:
            f.write(json.dumps(line) + "\n")
        if actions is not None:
            rows = np.concatenate([np.full((len(actions), 1), float(call)), actions], axis=1)
            with open(os.path.join(self.data, "submitted.f64"), "ab") as f:
                f.write(np.asarray(rows, dtype=np.float64).tobytes())

    # ------------------------------------------------------------------ start, clock
    def start(self) -> None:
        super().start()
        rows = np.fromfile(self.ticks_path, dtype=np.float64) if os.path.exists(self.ticks_path) else np.zeros(0)
        n = self.journal_rows
        if rows.size > 2 * n:                        # the steps a crash lost from the journal go from the tick log too
            rows[: 2 * n].tofile(self.ticks_path)
        elif rows.size < 2 * n:                      # (an older tick log, short of the journal: pad it as unknown)
            np.concatenate([rows, np.full(2 * n - rows.size, np.nan)]).tofile(self.ticks_path)
        self.running = False                         # a resumed episode waits, paused, for the agent's next call
        self._publish(True)

    def _publish(self, frame: bool) -> None:
        """Simulator thread, after a control step, a start or a reset: what a pure read returns as "now" -- the meta
        and proprioception of this step -- and, every CAMERA_FPS-th of a robot second (and at the episode's end), a
        copy of the state for the camera worker. Reading the state copies it; nothing here changes the simulator."""
        if not self.recording:
            return
        m = self.meta()
        step, epoch = len(self.episode), self.resets
        self._prop_ring.append((epoch, step, np.asarray(m["proprio"]["now"], np.float32)))
        self._pub = {"epoch": epoch, "step": step, "meta": m}
        if frame:
            self.cameras.publish((epoch, step), self.sim.render_state() if self.decoupled else None)

    def _resume(self, ev: list[dict]) -> None:
        """Service._resume, with the realtime counters as of the checkpoint the episode resumes from (what the lost
        steps had added goes with them): final.json's stalls, stalled_s, clock_s, held_steps, late_steps, max_lag_s,
        max_queue_wait_s and the request counters cover the whole trial, not only the part after the last restart."""
        cp = next((e for e in reversed(ev) if "state_sha" in e and "journal_rows" in e), {})
        t = cp.get("timing") if isinstance(cp.get("timing"), dict) else {}
        self.stalls, self.held_steps, self.late_steps, self.requests_refused, self.request_bytes = (
            int(t.get(k) or 0) for k in ("stalls", "held_steps", "late_steps", "requests_refused", "request_bytes"))
        self.max_lag, self.max_queue_wait, self.stalled_s, self.clock_s, self.request_busy_s = (
            float(t.get(k) or 0.0) for k in ("max_lag_s", "max_queue_wait_s", "stalled_s", "clock_s", "request_busy_s"))
        self.commanded = any(e["ev"] == "first_command" for e in ev)
        self.clock_first_t = next((float(e["ts"]) for e in ev if e["ev"] == "clock_start"), None)
        self.error_infra = bool(cp.get("error_infra", True))   # (before 2026-10-17 every "error" was infrastructure)
        super()._resume(ev)
        self.ep_commanded = bool(self.episode)       # a resumed episode with steps: they ran the agent's commands
        if self.clock_first_t is not None:           # fail-closed: a flag lost with the crash is written again
            self._write_practice_flag()

    def _agent_crashes(self, ev: list[dict], died: list[dict], in_calls: int) -> int:
        """The deaths since the episode began that were simulator crashes inside a control step (a fatal signal's
        record whose crashing thread is in _step: not building the scene, resuming, resetting, rendering, finalizing)
        after the agent's first command: the robot was running its commands, as inside a call in the sidecar layer (owner,
        2026-10-17). A GPU or driver fault outside the step stays infrastructure too."""
        first = [e["ts"] for e in ev if e["ev"] == "first_command"]
        return sum(1 for d in died if d["fatal_signal"] and d["in_step"] and first and first[0] < d["restart_ts"])

    def _start_clock(self) -> None:
        if not self.running and not self.done and not self.stopping:
            self.running, self.anchor_t, self.anchor_n = True, time.monotonic(), len(self.episode)
            self._clock_t0 = self.anchor_t
            self.log("clock_start", control_steps=len(self.episode), episode=self.resets + 1)
            if self.clock_first_t is None:           # the live run starts: the practice copy closes (with sim access)
                self.clock_first_t = time.time()
                self._write_practice_flag()

    def _write_practice_flag(self) -> None:
        """The file that closes the practice copy (with sim access): written at the clock's first start and again on a
        resume; a failure is logged (the practice copy also reads this service's event log, so it closes anyway)."""
        flag = os.environ.get("RCB_PRACTICE_FLAG") or ""
        if not flag or os.path.exists(flag):
            return
        for _ in range(3):
            try:
                os.makedirs(os.path.dirname(flag) or ".", exist_ok=True)
                with open(flag, "w") as f:
                    f.write(json.dumps({"ts": self.clock_first_t}) + "\n")
                return
            except OSError:
                traceback.print_exc()
                time.sleep(0.05)
        self.log("practice_flag_error", path=flag)

    def _stop_clock(self, why: str) -> None:
        if self.running:
            self.clock_s = self._clock_seconds()
            self.running = False
            self.log("clock_stop", why=why, control_steps=len(self.episode), max_lag_s=round(self.max_lag, 4),
                     stalls=self.stalls, stalled_s=round(self.stalled_s, 3), clock_s=round(self.clock_s, 3))
        self.plan.clear()

    def _end(self, reason: str) -> None:
        super()._end(reason)
        self._stop_clock(reason)
        pub = self._pub
        if self.recording and pub is not None:      # what /observe reads as now: the end (done, reason) at once, also
            try:                                     # after an error end (no control step publishes it then)
                m = self.meta()
            except Exception:  # noqa: BLE001 -- a broken simulator: the last published meta, with the end
                traceback.print_exc()
                m = {**pub["meta"], "done": True, "reason": reason}
            self._pub = {**pub, "meta": m}

    def due_in(self, now: float) -> float | None:
        """Seconds until the next control step is due (<= 0: due now); None while the clock is stopped."""
        if not self.running or self.done or self.stopping:
            return None
        return self.anchor_t + (len(self.episode) - self.anchor_n) * self.wall_dt - now

    def tick(self) -> None:
        """One control step of the clock: the plan's row for it, or the held target."""
        now = time.monotonic()
        lag = -(self.due_in(now) or 0.0)
        self.max_lag = max(self.max_lag, lag)
        if lag > MAX_LAG_S:                          # far behind: re-anchor rather than rush the robot through the debt
            self.stalls += 1
            self.stalled_s += lag                    # the robot stood still this long while its clock should have run
            self.log("stall", behind_s=round(lag, 3), control_steps=len(self.episode))
            self.anchor_t, self.anchor_n, lag = now, len(self.episode), 0.0
        self.lag = max(lag, 0.0)
        typ, row, src = self.plan.popleft() if self.plan else HELD
        if typ is None:                              # nothing planned for this step (the plan ran out, or a gap in it)
            typ, row = self.sim.hold()
            self.held_steps += 1
        elif src >= 0 and not self.commanded:        # the first control step that runs a row the agent sent: from
            self.commanded = True                    # here the robot runs its commands (logged first: a crash in this
                                                     # step is after it; a gap's held target, call -1, is not one)
            self.log("first_command", control_steps=len(self.episode), journal_rows=self.journal_rows, call=int(src))
        if src >= 0:
            self.ep_commanded = True
        before = self.journal_rows
        self._ticks.append((time.time(), float(src)))
        try:
            self._step(typ, row)
        except Exception as exc:  # noqa: BLE001 -- it ran and failed: the episode ends, as on hardware
            traceback.print_exc()
            if self.journal_rows == before:
                self._ticks.pop()
            self.log("error", path="clock", error=repr(exc)[:500], agent=self.commanded)
            self.error_infra = not self.commanded    # after the first command: the agent's commands raised it
            self._end("error")
            return
        if self.recording:
            self._publish(self.done or len(self.episode) % self.cameras.every == 0)
        if not self.done and len(self.episode) % self.ckpt_every == 0:
            self._checkpoint("tick")

    # ------------------------------------------------------------------ requests, off the clock (HTTP threads)
    def first_request(self) -> None:
        if self.t0 is None:
            self.t0 = self._t_seen or time.time()    # when its HTTP thread saw it (front), logged by this thread
            p = self._practice_t0() if os.environ.get("RCB_PRACTICE_DATA") else None
            if p is not None and p < self.t0:         # with sim access the trial's time began at the practice copy
                self.t0 = p
            self.log("first_request", t0=self.t0, **({"practice_t0": p} if p is not None else {}))

    def _count(self, refused: int = 0, read: int = 0) -> None:
        with self._stat_lock:
            self.requests_refused += refused
            self.request_bytes += read

    def _refusal(self, exc: Refused) -> tuple:
        self._count(refused=1)
        return ("reply", *self._reply_json(exc.code, exc.body))

    def front(self, method: str, path: str, n: int = 0, read=None) -> tuple:
        """Everything about a request that needs no simulator, on the caller's thread (an HTTP thread): the route, the
        body (`read(n)`, called only for a body that will be decoded, or read and dropped: /finish's), its decoding,
        and every check that does not depend on the episode's state. Returns ("reply", status, content type, body) for
        a request that ends here -- every refusal but the ones only the episode's state can decide (409, an `at` too
        far ahead, too many frames) -- or (route, checked request) for the simulator thread."""
        if self._t_seen is None:
            with self._stat_lock:
                self._t_seen = self._t_seen or time.time()
        path = urlparse(path).path
        if method == "GET" and path == "/spec":      # fixed for the service's life
            if self._spec_reply is None:
                self._spec_reply = self._reply_json(200, self.spec)
            return ("reply", *self._spec_reply)
        if method == "GET" and path == "/status":
            return ("/status", None)
        if method == "POST" and path == "/finish":   # agent-ended episodes
            if n < 0:                                # its length is checked as every POST's; its body is read and
                return self._refusal(Refused(400, {"error": "bad Content-Length"}))   # dropped, never parsed
            if n > MAX_BODY:
                return self._refusal(Refused(413, {"error": f"request body over {MAX_BODY} bytes"}))
            while n > 0:
                got = read(min(n, 1 << 20))
                if not got:
                    break
                self._count(read=len(got))
                n -= len(got)
            return ("/finish", None)
        if method != "POST" or path not in ("/submit", "/observe") + (("/reset",) if self.reset_budget else ()):
            return self._refusal(Refused(404, {"error": "no such endpoint"}))
        if n < 0:
            return self._refusal(Refused(400, {"error": "bad Content-Length"}))
        if n > MAX_BODY:
            return self._refusal(Refused(413, {"error": f"request body over {MAX_BODY} bytes"}))
        try:
            if n <= LANE_BODY:
                body = read(n) if n else b""
                self._count(read=len(body))
                out = self._prepare(path, body)
                return out if isinstance(out, tuple) and out and out[0] == "reply" else (path, out)
            with self._lane:                         # large bodies: one at a time (also in memory: the next one is
                wait = self._lane_free_at - time.monotonic()   # read when this one is done), paced by what the last took
                if wait > 0:
                    time.sleep(wait)
                body = read(n)
                self._count(read=len(body))
                t = time.thread_time()
                try:
                    out = self._prepare(path, body)
                    return out if isinstance(out, tuple) and out and out[0] == "reply" else (path, out)
                finally:
                    self._lane_free_at = time.monotonic() + LANE_PACE * (time.thread_time() - t)
        except Refused as exc:
            # After a body that cannot be read at all, what the simulator thread answers before it looks at a
            # request's fields (409) comes first here too.
            return self._refusal(exc if getattr(exc, "malformed", False) else self._state_refusal(path) or exc)

    def _state_refusal(self, path: str) -> Refused | None:
        """The refusal a request to `path` gets whatever it says, as things stand (read without the simulator thread:
        a request that races the episode's end may get either answer, as it always could)."""
        if path == "/submit" and (self.done or self.stopping):
            return self._conflict()
        if path == "/observe":
            return self._observe_refusal()
        if path == "/reset":
            try:
                self._reset_view({})
            except Refused as exc:
                return exc
        return None

    def _prepare(self, path: str, body: bytes):
        try:
            meta, actions = self._decode_rt(body)
        except Exception as exc:  # noqa: BLE001 -- any malformed body is the caller's error
            refused = Refused(400, {"error": f"malformed body: {exc}"[:300]})
            refused.malformed = True
            raise refused from None
        if path == "/submit":
            return self._check_submit(meta, actions)
        if path == "/observe":
            req = self._check_observe(meta)
            if self.recording:                       # a pure read: answered here, never by the simulator thread
                return self._observe_read(req)
            return req                               # (no recorder: the simulator thread answers with now)
        with bad_request():                          # /reset: its view; the budget is the simulator thread's to check
            self._view(meta, "frames")
        return meta

    def _decode_rt(self, body: bytes) -> tuple[dict, object]:
        """Service._decode for this service: (meta, the actions as sent -- the RCB1 part `actions`, else meta's -- or
        None). Only the part the service reads is decoded. More than INLINE_JSON bytes of JSON text go to the child."""
        actions, part = None, None
        if body[:4] == rcb1.MAGIC:
            (n,) = struct.unpack("<I", body[4:8])
            if n > INLINE_JSON:
                return self._decode_child(body)
            header = json.loads(body[8:8 + n].decode())
            meta, off = header.get("meta", {}), 8 + n
            for p in header["parts"]:
                if p["name"] == "actions":
                    part = (p, off)
                off += p["len"]
        else:
            if len(body) > INLINE_JSON:
                return self._decode_child(body)
            meta = json.loads(body or b"{}")
        if not isinstance(meta, dict):
            raise ValueError("the body must be a JSON object or an RCB1 frame")
        if part is not None:
            p, off = part
            blob = body[off:off + p["len"]]
            if p["kind"] == "array":
                actions = np.frombuffer(blob, dtype=np.dtype(p["dtype"])).reshape(p["shape"])
            elif p["kind"] == "json":
                if len(blob) > INLINE_JSON:
                    return self._decode_child(body)
                actions = json.loads(blob.decode())
            else:
                actions = blob
        else:
            actions = meta.get("actions")
        return meta, actions

    def _decode_child(self, body: bytes) -> tuple[dict, object]:
        """_decode_rt by the child process (_CHILD): the same answer, without holding this process's interpreter lock
        for the time a large JSON text takes to parse. One at a time."""
        with self._child_lock:
            try:
                env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
                out = subprocess.run([sys.executable, "-c", _CHILD, str(self._max_elems), str(INLINE_JSON),
                                      str(CHILD_MEM)], input=body, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     timeout=CHILD_TIMEOUT_S, env=env).stdout
                (n,) = struct.unpack("<I", out[:4])
                head, blob = json.loads(out[4:4 + n].decode()), out[4 + n:]
            except Exception as exc:  # noqa: BLE001 -- no child, no answer: refused; never parsed on the clock's lock
                raise ValueError(f"more than {INLINE_JSON} bytes of JSON text, which this service could not parse "
                                 f"({type(exc).__name__}): send the rows as an RCB1 array part") from None
        if "error" in head:
            raise ValueError(head["error"])
        d = head["actions"]
        if d["kind"] == "array":
            actions = np.frombuffer(blob, dtype=np.dtype(d["dtype"])).reshape(d["shape"])
        elif d["kind"] == "shape":                   # more elements than any action type takes: its shape is all that
            shape = tuple(int(x) for x in d["shape"])   # matters (it is refused for it), so none of them came back
            actions = np.lib.stride_tricks.as_strided(np.zeros(1), shape=shape, strides=(0,) * len(shape),
                                                      writeable=False)
        else:
            actions = None if d["kind"] == "none" else b"?"     # b"?": not numbers (refused as such)
        return head["meta"], actions

    def _check_submit(self, meta: dict, actions) -> dict:
        """/submit's checks that do not depend on the episode's state; the chunk, ready for the simulator thread."""
        with bad_request():
            typ = meta.get("type")
            if not isinstance(typ, str) or typ not in self.types:
                raise ValueError(f"type must be one of {sorted(self.types)}")
            dim = int(self.types[typ]["dim"])
            cdt = self.sim.control_dt
            if meta.get("seconds") is not None:      # a hold chunk: no rows, "interpolate": "hold", seconds
                return self._check_hold(meta, typ, actions)

            def shape_ok(a) -> None:                 # before any pass over the rows: a refusal costs nothing
                if a.ndim != 2 or a.shape[0] < 1 or a.shape[1] != dim:
                    raise ValueError(f"{typ} actions must be (T, {dim}) with T >= 1, got {list(a.shape)}")
                if a.shape[0] > self._max_rows:
                    raise ValueError(f"the chunk covers {a.shape[0] * cdt:g} s: "
                                     f"more than max_chunk_s = {self.max_chunk_s:g}")

            if isinstance(actions, np.ndarray):
                shape_ok(actions)
            elif isinstance(actions, list) and len(actions) > self._max_rows:
                raise ValueError(f"the chunk covers {len(actions) * cdt:g} s: "
                                 f"more than max_chunk_s = {self.max_chunk_s:g}")
            try:
                A = np.asarray(actions, dtype=np.float64)
            except (TypeError, ValueError, KeyError):
                raise ValueError("send the actions as an RCB1 array part `actions` or a JSON list of rows") from None
            shape_ok(A)
            if not np.all(np.isfinite(A)):
                raise ValueError("actions contain NaN or inf")
            dt = _real(meta, "dt", cdt)
            k = round(dt / cdt) if np.isfinite(dt / cdt) else 0
            if k < 1 or abs(k * cdt - dt) > 1e-9:
                raise ValueError(f"dt must be a positive whole multiple of control_dt = {cdt} s (never rounded)")
            if k > 1 and not self._interp[typ]:
                raise ValueError(f"{typ}: one row is one control step, so dt must be control_dt = {cdt} s")
            if len(A) * k * cdt > self.max_chunk_s + 1e-9:
                raise ValueError(f"the chunk covers {len(A) * k * cdt:g} s: "
                                 f"more than max_chunk_s = {self.max_chunk_s:g}")
            interp = meta.get("interpolate", "linear")
            if interp not in ("linear", "hold"):
                raise ValueError("interpolate must be linear or hold")
            return {"type": typ, "actions": A, "dt": dt, "k": k, "interpolate": interp, "at": self._at(meta),
                    "view": self._view_rt(meta, "none"), "note": str(meta.get("note") or "")[:200]}

    @staticmethod
    def _at(meta: dict) -> int | None:
        at = meta.get("at")
        if at is not None:
            if isinstance(at, bool) or not isinstance(at, (int, float)) or at != int(at) or at < 0:
                raise ValueError("at must be a control step of this episode (an integer >= 0), "
                                 "or null for the next one")
            at = int(at)
        return at

    def _check_hold(self, meta: dict, typ: str, actions) -> dict:
        """A hold chunk's checks (inside _check_submit's bad_request): no rows, "hold", 0 < seconds <= max_chunk_s."""
        rows = actions is not None and not (isinstance(actions, (list, tuple)) and not actions) and not (
            isinstance(actions, np.ndarray) and actions.size == 0)
        if rows:
            raise ValueError("a chunk with rows takes no `seconds` (its rows and dt say how long it runs); a hold chunk "
                             '{"type": <type>, "interpolate": "hold", "seconds": n} has no rows')
        if meta.get("interpolate") != "hold":
            raise ValueError('a chunk without rows is a hold chunk: {"type": <type>, "interpolate": "hold", "seconds": n}')
        sec = _real(meta, "seconds")
        if not 0.0 < sec <= self.max_chunk_s + 1e-9:
            raise ValueError(f"a hold chunk's seconds must be in (0, {self.max_chunk_s:g}] (max_chunk_s)")
        cdt = self.sim.control_dt
        return {"type": typ, "actions": None, "hold_steps": max(1, int(round(sec / cdt))), "seconds": sec, "dt": cdt,
                "k": 1, "interpolate": "hold", "at": self._at(meta), "view": self._view_rt(meta, "none"),
                "note": str(meta.get("note") or "")[:200]}

    def _check_observe(self, meta: dict) -> dict:
        """/observe is a pure read (eai-standard/3.0): last_s looks back, nothing waits; `seconds` > 0 is refused."""
        with bad_request():
            if _real(meta, "seconds", 0.0) != 0.0:
                raise ValueError(SECONDS_GONE)
            last_s = _real(meta, "last_s", 0.0)
            if not 0.0 <= last_s:
                raise ValueError("last_s must be >= 0")
            view = self._view_rt(meta, "frames")
            # depth with last_s > 0 (as every layer): only for cameras the recorder keeps depth for
            # (timing.recorder.depth); a service without a recorder answers last_s with the current frame
            if last_s > 0 and view[3] and self.recording:
                keep = set(getattr(self.sim, "depth_cameras", ()) or ())
                if any(c not in keep for c in view[0]):
                    raise ValueError(rcb_service.DEPTH_PAST)
            return {"last_s": min(last_s, LOOKBACK_S), "seconds": 0.0, "view": view}

    # ------------------------------------------------------------------ /observe as a pure read (HTTP threads)
    def _observe_read(self, req: dict) -> tuple:
        """/observe with the recorder (the camera worker), on the request's HTTP thread; the simulator thread never sees
        it, and it never waits: last_s = 0 the current frame (the newest recorded) and the proprioception of now; last_s
        = n the frames recorded in the last n seconds of robot time (at most the ring's lookback_s), video_fps apart,
        with the proprioception of their steps."""
        last_s, (cams, fps, video, depth) = req["last_s"], req["view"]
        refused = self._observe_refusal()            # after /finish, the session's end or a give-up: 409
        if refused:
            return self._refusal(refused)
        pub = self._pub                              # published by start(), before the first request is served
        cdt = self.sim.control_dt
        slot = bool(cams) and self._obs_slots.acquire(blocking=False)
        try:
            frames = self.cameras.frames(pub["epoch"]) if slot else []
            n = int(round(last_s / cdt))
            if n and frames:
                every = max(1, int(round(1.0 / (fps * cdt))))
                sel: list = []
                for f in reversed(frames):           # newest first, video_fps apart, back to now - last_s
                    if f["step"] < pub["step"] - n:
                        break
                    if not sel or sel[-1]["step"] - f["step"] >= every:
                        sel.append(f)
                frames = sel[::-1] or frames[-1:]   # nothing recorded in the window: the newest frame, age-tagged
            else:
                frames = frames[-1:]
            meta, parts = self._ring_answer(pub, cams if slot else [], video, depth, frames, pub["step"], n > 0)
            covered = (frames[-1]["step"] - frames[0]["step"]) if (n and frames) else 0
            meta.update({"last_s": round(covered * cdt, 4), "seconds": 0.0, "control_steps_watch": 0})
            if cams and not slot:
                meta["frames_skipped"] = 1
            with self._calls_lock:
                self.calls += 1
                out = {**meta, "obs_id": self.calls, "ok": True}
                self._save_call(out, None)
            code, ctype, body = self._reply_rcb1(out, parts)
        finally:
            if slot:
                self._obs_slots.release()
        return ("reply", code, ctype, body)

    def _ring_answer(self, pub: dict, cams: list[str], video: str, depth: bool, frames: list[dict], k0: int,
                     window: bool) -> tuple[dict, list]:
        """The answer's meta and RCB1 parts from rendered frames (the sidecar layer's layout: frames/, video/, last/, depth/, proprio).
        Proprioception: the rows of the frames' steps (a window), else now's."""
        cdt, epoch = self.sim.control_dt, pub["epoch"]
        meta = dict(pub["meta"])
        t = self.clock()
        meta.update(time_s=round(t, 2), time_left_s=max(0.0, round(self.wall_clock_s - t, 1)), lag_s=round(self.lag, 4))
        parts: list = []
        if cams and frames:
            last = frames[-1]
            gap = (frames[-1]["step"] - frames[0]["step"]) / (len(frames) - 1) if len(frames) > 1 else 0
            rate = 1.0 / (cdt * max(gap or self.cameras.every, 1e-9))   # the frames' real rate, as the sidecar layer's
            for c in cams:
                rgbs = [f["rgb"][c] for f in frames]
                if window and video in ("mp4", "both"):
                    parts.append((f"video/{c}", "mp4", rcb_service.encode_mp4(rgbs, rate),
                                  {"fps": round(rate, 3), "n": len(rgbs)}))
                if video in ("frames", "both") or (not window and video == "mp4"):   # no time, no video: frames (as the sidecar layer)
                    parts.append(rcb1.frames_part(f"frames/{c}", rgbs))
                parts.append(rcb1.array_part(f"last/{c}", last["rgb"][c]))
                if depth and c in last["dep"]:
                    parts.append(rcb1.frames_part(f"depth/{c}", [f["dep"][c] for f in frames if c in f["dep"]]))
            meta["frame_step"] = int(last["step"])  # the control step the images show (meta.control_steps: now)
        elif cams:
            meta["frames_skipped"] = 1
            meta["frames_pending"] = ("the camera worker failed" if self.cameras.failed else
                                      "no frame of this episode rendered yet")
        rows = {k: r for e, k, r in list(self._prop_ring) if e == epoch}
        steps = [int(f["step"]) for f in frames] if (window and frames) else []
        prop = [rows[k] for k in steps if k in rows] or [np.asarray(meta["proprio"]["now"], np.float32)]
        parts.append(rcb1.array_part("proprio", np.stack(prop)))
        return meta, parts

    # ------------------------------------------------------------------ requests (simulator thread)
    def dispatch(self, job: _Job) -> None:
        """Serve one queued request. A job that front() has not seen (handed over whole: tests, tools) is taken through
        it here."""
        self.max_queue_wait = max(self.max_queue_wait, time.monotonic() - job.queued)
        self._dispatch_lat = getattr(job, "lat", None)
        try:
            if not job.req:
                n = len(job.body) if job.content_length is None else job.content_length
                job.req = self.front(job.method, job.path, n, lambda _n: job.body)
            self.first_request()
            route = job.req[0]
            if route == "reply":
                return job.finish("raw", *job.req[1:])
            if route == "/status":
                return job.finish("raw", *self._reply_json(200, self.status()))
            if route == "/finish":                   # the clock stops with the episode
                try:
                    out = self._agent_finish()
                except Refused as exc:
                    self._count(refused=1)
                    return job.finish("raw", *self._reply_json(exc.code, exc.body))
                return job.finish("raw", *self._reply_json(200, out))
            try:
                {"/submit": self._rt_submit, "/observe": self._rt_observe,
                 "/reset": self._rt_reset}[route](job.req[1], job)
            except Refused as exc:                   # 409, or a 400 only the episode's state decides: nothing changed
                self._count(refused=1)
                job.finish("raw", *self._reply_json(exc.code, exc.body))
            except Exception as exc:  # noqa: BLE001 -- it ran and failed: the episode ends, as on hardware
                traceback.print_exc()
                self.log("error", path=route, error=repr(exc)[:500])
                if not self.done:                    # a request's own work failed (a render, a reset's rebuild), not
                    self.error_infra = True          # a control step of the agent's commands: infrastructure
                self._end("error")
                if not job.done.is_set():
                    job.finish("raw", *self._reply_json(500, {"error": "simulator error", "detail": repr(exc)[:200]}))
        except Exception as exc:  # noqa: BLE001 -- never leave an HTTP thread waiting forever
            traceback.print_exc()
            if not job.done.is_set():
                job.finish("raw", *self._reply_json(500, {"error": "service error", "detail": repr(exc)[:200]}))

    def _view_rt(self, meta: dict, default_video: str) -> tuple[list[str], int, str, bool]:
        """The sidecar layer's _view, plus cameras = [] for no images."""
        none = isinstance(meta.get("cameras"), list) and not meta["cameras"]
        cams, fps, video, depth = self._view(meta, default_video)
        return ([], fps, "none", False) if none else (cams, fps, video, depth)

    def _in_force(self, step: int, nxt: int, typ: str) -> np.ndarray | None:
        """The `typ` row in force at control step `step` (>= nxt - 1) as things stand: the plan's row for it, else the
        plan's last row before it (held); with nothing planned up to there, or a step already run, the simulator's
        current command of that type. None when the row in force there is of ANOTHER action type: rows of different
        types have different layouts and are never combined, and what that row leaves in force for `typ` is not
        known before it runs."""
        for i in range(min(step - nxt, len(self.plan) - 1), -1, -1):
            t, row, _ = self.plan[i]
            if t is not None:                        # (a held step leaves in force what was before it)
                return np.asarray(row, dtype=np.float64) if t == typ else None
        return np.asarray(self.sim.command(typ), dtype=np.float64)

    def _rt_submit(self, req: dict, job: _Job) -> None:
        """A checked chunk (_check_submit) into the plan: what depends on the episode's state, and the planning."""
        if self.done or self.stopping:
            raise self._conflict()
        nxt = len(self.episode)
        typ, A, dt, k, interp, at = (req[x] for x in ("type", "actions", "dt", "k", "interpolate", "at"))
        cams, fps, video, depth = req["view"]
        if at is not None and at - nxt > self.max_ahead:
            raise Refused(400, {"error": f"at = {at} is more than max_ahead_steps = {self.max_ahead} control steps "
                                         f"ahead of the next one ({nxt})"})
        at = nxt if at is None else at
        late = max(0, nxt - at)
        keep = at - nxt if at > nxt else 0
        hold = int(req.get("hold_steps") or 0)
        if hold:                                     # a hold chunk: the target of `typ` in force at `at`, n seconds
            clipped = []
            held = self._in_force(at - 1, nxt, typ) if self._interp[typ] else None
            if held is not None and held.shape != (int(self.types[typ]["dim"]),):
                held = None                          # (an adapter whose command() has not the type's layout: as rows)
            steps = [HELD if held is None else (typ, held, -1)] * hold
            head = list(self.plan)[:keep]
            head += [HELD if held is None else (typ, held, -1)] * (keep - len(head))
        try:
            if not hold:
                with bad_request():                      # planning runs nothing: whatever fails here changed nothing (400)
                    rows, clipped = self.sim.clip(typ, A)
                    rows = np.asarray(rows, dtype=np.float64)
                    target = self._interp[typ]           # a target can be interpolated and held; a command cannot
                    held = self._in_force(at - 1, nxt, typ) if target else None
                    if held is not None and held.shape != rows.shape[1:]:
                        held = None                      # (an adapter whose command() has not the type's layout)
                    if target and interp == "linear":    # linear starts from the target in force just before `at`
                        prev = np.asarray(self.sim.command(typ), dtype=np.float64) if held is None else held
                        if rows.ndim != 2 or prev.shape != rows.shape[1:]:
                            raise ValueError(f"{typ}: cannot interpolate rows of shape {list(rows.shape[1:])} from the "
                                             f"command in force, of shape {list(prev.shape)}; send interpolate='hold'")
                        steps = []
                        for row in rows:
                            steps += [prev + (row - prev) * (j / k) for j in range(1, k + 1)]
                            prev = row
                    else:                                # hold; and a command stands for itself, one row one control step
                        steps = [row for row in rows for _ in range(k)]
                    head = list(self.plan)[:keep]
                    if len(head) < keep:
                        # A gap before `at`. A target of this type in force there is held through it (rows of call -1).
                        # Anything else -- a command (repeating it would issue it again at every step of the gap), or a
                        # plan that holds another action type there -- leaves the gap to the simulator's hold row, as
                        # when the plan has run out.
                        head += [HELD if held is None else (typ, held, -1)] * (keep - len(head))
        except Refused as exc:                       # the request itself passed its checks: keep it on the record
            self.log("plan_refused", type=typ, at=at, error=str(exc)[:300])
            raise
        with self._calls_lock:
            self.calls += 1
            cid = self.calls
        n_rows = 0 if hold else int(len(A))
        self.rows += n_rows
        if hold:
            self.plan = collections.deque(head + steps[late:])
        else:
            self.plan = collections.deque(head + [(typ, s, cid) for s in steps[late:]])
        self.late_steps += min(late, len(steps))
        self._start_clock()
        cdt, ran = self.sim.control_dt, max(0, len(steps) - late)
        extra = {"chunk_id": cid, "type": typ, "n_rows": n_rows, "dt": dt, "interpolate": interp, "at": at,
                 "start_step": max(at, nxt), "late_steps": late, "plan_end_step": nxt + len(self.plan),
                 "end_step": nxt + len(self.plan), "duration_s": round(ran * cdt, 4),
                 "planned_duration_s": round(req["seconds"] if hold else len(A) * k * cdt, 4),
                 **({"hold": True, "executed_rows": 0} if hold else {}),
                 "clipped": clipped[:200], "n_clipped": len(clipped), "ok": True}
        if self.recording:                           # the frames of now: the newest rendered ones, read, not rendered
            pub = self._pub
            frames = self.cameras.frames(pub["epoch"])[-1:] if cams else []
            meta, parts = self._ring_answer(pub, cams, "none", depth, frames, pub["step"], False)
            out = {**meta, **self._realtime_counters(), **extra}
            self._save_call({**out, "note": req["note"]}, A)
            return job.finish("rcb1", out, parts)
        rec = Recorder(self.views, cams, fps, depth, "none")
        full = not self._submit_fits(rec.images_per_call(0))
        if full:                                     # a submit is never refused for its images: answered without them
            rec = Recorder(self.views, [], fps, False, "none")
        rec.start()
        rec.finish()
        out = {**self.meta(), **extra, **({"frames_skipped": 1} if full else {}),
               **({"frame_step": len(self.episode)} if cams and not full else {})}   # the step the images show
        self._save_call({**out, "note": req["note"]}, A)
        self._finish_rec(job, out, rec, rec.images_per_call(0))

    def _rt_observe(self, req: dict, job: _Job) -> None:
        """/observe of a service without a recorder (record_frames not True), on the simulator thread: the present
        only (last_s is answered with it, meta.last_s = 0); never refused for its images (past the budget it comes
        without its frames, as a submit)."""
        refused = self._observe_refusal()            # after /finish, the session's end or a give-up: 409
        if refused:
            raise refused
        with bad_request():
            cams, fps, video, depth = req["view"]
            rec = Recorder(self.views, cams, fps, depth, video if video != "mp4" else "frames")   # no time: no video
            self._frame_budget(rec, 0)
        full = False
        if not self._submit_fits(rec.images_per_call(0)):
            full, rec = True, Recorder(self.views, [], fps, False, "frames")
        self.calls += 1
        rec.start()
        rec.finish()
        out = {**self.meta(), "obs_id": self.calls, "last_s": 0.0, "frame_step": len(self.episode), "seconds": 0.0,
               "control_steps_watch": 0, "ok": True, **({"frames_skipped": 1} if full else {})}
        self._save_call(out, None)
        return self._finish_rec(job, out, rec, rec.images_per_call(0))

    def _submit_fits(self, images: int) -> bool:
        """Whether a submit's or an /observe's answer may carry its `images`: they fit in max_frames_per_call with the
        unsent answers', and fewer than MAX_UNSENT_BODIES answers wait to be sent. Otherwise it is answered without
        them (meta frames_skipped), never refused."""
        if not images:
            return True
        with self._unsent_lock:
            unsent, bodies = self.unsent_images, self.unsent_bodies
        return unsent + images <= self.max_frames and bodies < MAX_UNSENT_BODIES

    def _finish_rec(self, job: _Job, out: dict, rec: Recorder, images: int) -> None:
        """Answer with a Recorder: its images count as in flight until the HTTP thread has sent the body (_sent)."""
        if images:
            with self._unsent_lock:
                self.unsent_images += images
                self.unsent_bodies += 1
            job.images = images
        job.finish("rec", out, rec)

    def _sent(self, job: _Job) -> None:
        """The body of `job` was written, or dropped (an error, a client gone or too slow): its images are out."""
        n, job.images = getattr(job, "images", 0), 0
        if n:
            with self._unsent_lock:
                self.unsent_images -= n
                self.unsent_bodies -= 1

    def _commanded(self) -> bool:
        """Has a row the agent sent run in this episode (a held step before it is not the agent's)?"""
        return self.ep_commanded

    def _rt_reset(self, meta: dict, job: _Job) -> None:
        self._reset_view(meta)                       # a refused reset (409, 400) changes nothing
        out, prts = self._reset(meta, {})            # the sidecar layer's reset: abandons the episode, a new one (paused)
        self.ep_commanded = False
        self._stop_clock("reset")
        self._publish(True)                          # the new episode's start, for the readers and the cameras
        job.finish("rcb1", {**out, **self._realtime_counters()}, prts)

    # ------------------------------------------------------------------ the loop (simulator thread) and HTTP
    def poll(self) -> None:
        """After SIGUSR1: end the episode, finalize (Service.poll), close the camera worker."""
        if self.stopping and not self.finalized:
            if not self.done:
                self._end("timeout")
            self._finalize()
            if self.cameras is not None:
                self.cameras.close()

    @staticmethod
    def _renders(job: _Job) -> bool:
        """Does serving this request render cameras? (What a request without images costs is bounded by its checks.)"""
        route, req = (job.req + (None, None))[:2]
        if route in ("/submit", "/observe"):
            return bool(req["view"][0])
        return route == "/reset" and not (isinstance(req.get("cameras"), list) and not req["cameras"])

    def _may_serve(self, job: _Job, behind: bool, now: float) -> bool:
        if not self.running or self.done or self.stopping:
            return True                              # no clock to keep
        kind = self._renders(job)
        return not (kind and now < self._render_gate) and not (behind and now < self._gate[kind])

    def _take(self, behind: bool, timeout: float) -> _Job | None:
        """The next request to serve now, waiting up to `timeout` for one: the oldest held one whose time has come,
        else the queue's next -- which is held instead, if its time has not come."""
        now = time.monotonic()
        for job in self._held:
            if self._may_serve(job, behind, now):
                self._held.remove(job)
                return job
        if self._held and self.running:              # do not sleep past a held request's time
            gates = [self._gate[k] for k in (True, False)] + [self._render_gate]
            timeout = min([timeout] + [g - now for g in gates if g > now])
        try:
            job = self.q.get(timeout=timeout) if timeout > 0 else self.q.get_nowait()
        except queue.Empty:
            return None
        if job.req and not self._may_serve(job, behind, time.monotonic()):
            self._held.append(job)
            return None
        return job

    def loop(self, until: threading.Event | None = None) -> None:
        """The simulator thread: control steps when due, requests in between, the wrap-up after SIGUSR1."""
        self._sim_thread = threading.current_thread()
        while until is None or not until.is_set():
            self.poll()
            if self.t0 is None and self._t_seen is not None:
                self.first_request()                 # a request that ended on its HTTP thread started the trial's time
            wait = self.due_in(time.monotonic())
            if wait is not None and wait <= 0:
                self.tick()
                # Behind the clock still (the next step is due at once): the steps come first. A waiting request is
                # served once the clock has caught up -- so requests queue behind each other, not into the clock --
                # or, for a simulator that cannot keep up by itself, BEHIND_PACE times the last request's time after
                # it (a cheap request: at once, one per step; a long render: a fifth of the time at most).
                wait = self.due_in(time.monotonic())
                job = self._take(wait is not None and wait <= 0, 0.0)
            else:
                job = self._take(False, 0.25 if wait is None else min(wait, 0.25))
            if job is None:
                continue
            kind, t = bool(job.req) and self._renders(job), time.monotonic()
            self.dispatch(job)
            now = time.monotonic()
            self.request_busy_s += now - t
            self._gate[kind] = now + BEHIND_PACE * (now - t)
            if kind and now - t > MAX_LAG_S:         # a stall by itself: the next render waits, clock on time or not
                self._render_gate = self._gate[kind]

    def submit_job(self, job: _Job) -> tuple[int, str, bytes]:
        """From an HTTP thread: queue the request, wait for the simulator thread, encode the answer here."""
        self.q.put(job)
        job.done.wait()
        kind, *rest = job.reply
        if kind == "raw":
            return tuple(rest)
        meta, payload = rest                         # a Recorder's parts are encoded here, off the simulator's thread
        job.reply = ()                               # the body takes the frames over (one copy: rcb1.Frames)
        return self._reply_rcb1(meta, payload.parts() if kind == "rec" else payload)

    def http_server(self, address: tuple[str, int]) -> ThreadingHTTPServer:
        svc = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 120

            def log_message(self, *a):
                pass

            def _send(self, code: int, ctype: str, body: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.connection.settimeout(SEND_TIMEOUT_S)   # a client that does not read keeps no body for long
                try:
                    self.wfile.write(body)
                finally:
                    self.connection.settimeout(self.timeout)

            def do_GET(self):
                self._serve("GET", 0)

            def do_POST(self):
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if not 0 <= n <= MAX_BODY:           # refused unread: drop the connection with it
                    self.close_connection = True
                self._serve("POST", n)

            def _serve(self, method: str, n: int) -> None:
                try:
                    path = urlparse(self.path).path
                except ValueError:                   # a malformed path: no latency record; front() answers it
                    path = ""
                kind = LAT_KINDS.get((method, path))
                lat = svc._lat_tls.rec = ({"kind": kind, "t_recv": time.time(), "step_recv": len(svc.episode)}
                                          if kind else None)
                try:
                    self._serve_one(method, n, lat)
                finally:
                    svc._lat_tls.rec = None

            def _serve_one(self, method: str, n: int, lat: dict | None) -> None:
                code = [0]
                send = self._send

                def sent(c: int, ctype: str, body: bytes) -> None:
                    send(c, ctype, body)
                    code[0] = c                      # only once written (a send that raises is logged as code 0)
                try:
                    self._serve_req(method, n, lat, sent)
                finally:
                    if lat is not None:
                        svc._lat_sent(lat, code[0])

            def _serve_req(self, method: str, n: int, lat: dict | None, _send) -> None:
                try:
                    req = svc.front(method, self.path, n, self.rfile.read)   # all that needs no simulator: here
                except OSError:                      # the client went away mid-body
                    raise
                except Exception as exc:  # noqa: BLE001 -- never an HTTP thread's traceback instead of an answer
                    traceback.print_exc()
                    req = ("reply", *svc._reply_json(500, {"error": "service error", "detail": repr(exc)[:200]}))
                if req[0] == "reply":
                    return _send(*req[1:])
                job = _Job(method, self.path, req=req)
                job.lat = lat
                try:
                    _send(*svc.submit_job(job))
                finally:
                    svc._sent(job)                   # sent or dropped: its images are no longer in flight

        class Server(ThreadingHTTPServer):
            daemon_threads = True

        return Server(address, Handler)

    def serve(self, port: int = 8000) -> None:
        import signal
        signal.signal(signal.SIGUSR1, self.on_sigusr1)
        srv = self.bind(port)
        if self.cameras is not None:                 # the first frame exists before the first request is answered
            for _ in range(int(CAMERA_WORKER_START_S * 10)):
                if self.cameras.ring or self.cameras.failed:
                    break
                time.sleep(0.1)
        sys.setswitchinterval(SWITCH_INTERVAL_S)     # the HTTP threads give the simulator thread its turn quickly
        threading.Thread(target=srv.serve_forever, name="http", daemon=True).start()
        print(f"{rcb_service.PROTOCOL} sim service (realtime, slowdown {self.slowdown:g}) ready on :{port}", flush=True)
        self.loop()


def main(build, port: int = 8000) -> None:
    """rcb_service.main -- the start count, back-off, startup watchdog, resume -- with this service in place of
    Service (RCB_SLOWDOWN: 1 = real time)."""
    RealtimeService.build_ref = (build.__module__, build.__name__)   # the camera worker builds its own copy
    rcb_service.Service = RealtimeService
    rcb_service.main(build, port)


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import server  # noqa: E402 -- the HumanoidBench adapter; picks the GL backend and restores the reward on import

    main(server.build)
