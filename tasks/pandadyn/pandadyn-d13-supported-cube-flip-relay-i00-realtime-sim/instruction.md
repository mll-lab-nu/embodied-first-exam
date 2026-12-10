# Panda Dynamic Scenes · Supported cube flip relay (D13) (realtime-sim)

## Task
Bring the tray with the cube to the presentation point and, while the tray keeps moving, tip the cube over with a short
push of the pusher, so that the face toward the right arm ends up on top. Move it on the tray to a new place, tip it
once more the same way so that its original bottom face ends up on top, and bring it to the output point.

## Goal
Success: the left arm brings the tray to the presentation point; while the tray keeps moving, the pusher tips the cube
with a short push that ends before the cube is half-way over, the cube completing the tip on its own and settling on the
tray with the face that faced the right arm on top; the tray moves the cube to a new place; the pusher tips it a second
time the same way, the tray moving, so that the cube's original bottom face ends up on top; finally the tray holds the
cube, that face up and at rest, at the output point.

The steps count only in this order. Once a step is done, it stays done. The task is done when its last step is done, and
it stays done even if a failure ends the episode afterwards. The task fails, and the episode ends at once, when:
- the cube leaves the tray;
- the pusher touches the cube again after letting go and before it has tipped past half-way;
- the tray stands (nearly) still while the cube tips;
- an object leaves the workspace (falls well below the table top or flies far away);
- a robot part touches what it may not: the tray and the pusher may touch only the cube, no other robot part may touch
  anything, and the two arms must never touch each other;
- an arm touches itself, a robot part touches the table or the floor, or a contact presses deep into anything;
- an arm goes beyond the YAM's own safety limits (Robot Interface, Safety).

When you are done, send `/finish` to end the episode and get it graded.

Rules:
- **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
  benchmark's demonstrations, trained policies); trials are reviewed.
- Episodes and resets: you have 3 resets (`spec()["budget"]["reset"]`; `resets_left` in each reply's `meta` shows how
  many are left). A reset puts the robot and the scene back on the same frozen starting state and starts a new episode,
  paused until your next command. Rebuilding the scene takes about a second. You can reset while an episode runs (it is
  abandoned) or after one has ended. Only the last episode is graded: an episode you reset away is never graded. Do not
  stop early: as long as the episode is still running, or you have a reset left, the run can still pass.
- You get only the cameras and the robot's own sensor readings: no object poses, no scene layout, no success signal.

## Robot Interface
Two simulated I2RT YAM arms (6 joints each, each with its linear two-finger gripper and the task's tool where it has
one) on a table (ManiSkill 3 / SAPIEN, rigid-body physics at 1000 Hz). `yam-0` is on the left and `yam-1` on the right.
First you get a practice simulator of the same scene, pausable. Then the robot runs as a service you reach through its
client or its MCP tools, as if it were real hardware, on a clock that does not stop while you think. Slowdown: S = 3:
the world runs at 1/S of real speed, one control step (10 ms of robot time) every 30 ms of wall-clock time
(`spec()["timing"]["slowdown"]`).

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Practice simulator
Before the live episode you get a practice simulator: a copy of this scene in which each object's start position (by a
few millimetres), its start heading (by up to a few degrees) and its mass and friction (within 10 %) differ slightly
from the live scene. It is pausable: time passes only inside `submit` and `hold`, which answer when their rows have run,
and `reset` starts a new practice episode as often as you like. It never shows whether you succeeded and is never
graded. Reach it with `from practice_client import Robot` (`/opt/tools/practice_client.py`: the standard client's calls,
on the practice copy only) or with the MCP server `efe-practice`. It closes for good when the live episode's clock first
starts (your first live `submit`); every practice call then fails with `practice_closed`. Practising counts against your
time limit.

### Client
`/opt/tools/rcb_client.py` (protocol `eai-standard/3.0`, realtime mode). Its docstring (`help(rcb_client)`) is the full
reference.

| call | what it does |
|---|---|
| `r = Robot()` | connects and waits until the scene is ready |
| `r.spec()` | the robot's facts: the action layout and limits, `control_dt` (0.01 s), `timing`, the cameras and their calibration, `proprio_layout` / `proprio_groups`, `robot_spec` (bases, servo and safety limits), `budget` |
| `r.status()` | `calls`, `rows`, `control_steps`, `done`, `reason`, `elapsed_s`, `running`, `planned_steps`, `lag_s`, and `episode`, `resets_left`, `control_steps_total` (all episodes) |
| `r.submit("joint_position", A, dt=0.01, interpolate="linear", at=None, cameras=None)` | plans `A`, rows of 14 targets `dt` seconds apart (a chunk covers at most 10 s), from step `at`; answers at once; the first one starts the episode's clock |
| `r.get_obs(cameras=None, last_s=0, include_depth=False, video="frames")` | the robot now, or with `last_s=n` what the cameras recorded over the last n seconds; it never waits |
| `r.reset(cameras=None, include_depth=False)` | a new episode from the frozen starting state, paused (at most 3 in all); returns the start's frames |

One call returns at most 3000 images. No call is refused for its images. While 8 answers with images are still waiting
to be read, a `submit` or a `get_obs()` answers without its frames and sets `meta["frames_skipped"]`. The answers are
binary (RCB1) and come back decoded: `res.meta` (the counters, `done`, `reason`, `proprio["now"]`, `clipped`),
`res.last[camera]` (the last frame), `res.frames` or `res.video` (what the cameras recorded), `res.depth[camera]` (with
`include_depth=True`, metres), `res.proprio` (proprioception rows). A malformed request raises `ValueError` and changes
nothing. `cameras=None` means both: name the one you need, or `[]` for none.

`meta["done"]` and `meta["reason"]` tell how an episode ended. `meta["reason"]` is `finished` after your finish,
`failed`, `step_limit` at the step cap, or `error` after a simulator error. The `submit` that ended the episode names
the failure in `meta["why"]`. `r.reset()` returns the new start's frames and proprioception; `meta["episode"]` and
`meta["resets_left"]` count the episodes. If the service crashes, a call fails with a connection error. The service then
restarts and resumes the same episode, paused (never a reset). `r.status()` answers again once it is back; check
`control_steps` before you continue.

```python
from rcb_client import Robot
import numpy as np
r = Robot()
q0 = np.asarray(r.get_obs(cameras=[]).meta["proprio"]["now"])          # the robot at the frozen start (no time passes)
rows = ...                                                             # (T, 14) targets, one per control step
res = r.submit("joint_position", rows, dt=0.01, interpolate="hold", at=0, cameras=[])   # starts the clock
while not r.status()["done"]:
    ...                                                                # plan the next chunk (at=...) or stream rows
```

### MCP tools
- The same service is also an MCP server, `efe-robot` (in your tool list), with one tool per endpoint: `spec`,
  `observe`, `submit`, `reset`, `finish`. A tool takes its endpoint's request fields (any other field in `fields`) and
  returns the service's reply `meta` unchanged; images, arrays and video are written as files under `/app/obs/` (`.png`,
  `.npy`, `.mp4`) and the result lists them. Long action chunks can be passed as a file (`actions_file`).
- `observe` returns at once with what is already recorded: the current frame, or the last `last_s` seconds. `submit`
  answers at once, as the endpoint does. The clock does not wait for a tool call, and a call also takes your harness's
  own time; each result's `tool_s` is the tool's part.
- A call still running after 45 s returns `pending` with an `operation` id; `observe(operation=id)` collects its reply.
- The client and the tools drive the same robot in the same episode; use either, or both.
- The practice simulator is a second MCP server, `efe-practice`, with the tools `spec`, `observe`, `submit`, `reset` on
  the practice copy (http://localhost:8001); it closes when the live episode's clock first starts.

### Actions
- `joint_position` (14 per row): `[yam-0 joint1..6, yam-0 aperture, yam-1 joint1..6, yam-1 aperture]`. Each arm has 7
  values: its 6 absolute joint-position targets (rad, `joint1..6`) and its total gripper aperture target (m, 0 = closed
  .. 0.0939 = open). Each finger moves at most 0.05 m/s. Rows are `dt` apart (a multiple of the 0.01 s control period).
  `interpolate` is `"linear"` (the default: a straight line from the targets in force) or `"hold"`. A chunk may cover at
  most 10 s. Out-of-limit values are clipped and listed in `meta["clipped"]`; the limits are in
  `spec()["action_types"]["joint_position"]`. The service executes the rows as sent.
- The servo: every control step, a jerk-limited trajectory generator (Ruckig) turns each arm's latest target into a
  smooth reference motion, with the joints synchronised to arrive together. That motion stays within 65 % (speed), 55 %
  (acceleration) and 5 % (jerk) of the YAM's joint speed, acceleration and jerk limits, and the arm tracks that
  reference with torque control (PD + inverse dynamics, within the YAM motors' torque and torque-rate limits). A new
  target replans from the current reference motion, so a target far away is reached smoothly, not in one step.
  `spec()["robot_spec"]["servo"]` has the exact limits and gains.
- Control runs at 100 Hz (10 ms per row), physics at 1000 Hz.

### Observations
- World frame: metres, z up, the table top is the plane z = 0; quaternions are wxyz. Each arm's base pose is in the
  robot spec (`arms`).
- Cameras (640×480 RGB, static): `overview` (the whole workspace) and `closeup` (the task's working area), with their
  calibration in `spec()["cameras"]` (`intrinsic_cv`, `extrinsic_cv`, `cam2world_gl`); z-depth on request.
- The proprio columns are named in `spec()["proprio_groups"]`: `joint_pos` (per arm joint1..6, finger_left,
  finger_right), `tcp_pose` (the hand TCP, between the fingertips), `joint_vel`, `gripper_opening`, `joint_effort`
  (motor torques), `tool_pose` (the task tool's frame), `target` (the targets in force). The arms are listed yam-0
  first.

### Time and streaming
- You are far too slow to steer it turn by turn. One turn of yours (a model response, a tool call) takes seconds of
  wall-clock time, which is many control steps here. Drive the robot with a program: your own controller (Python in your
  container, with numpy and the client) that plans or streams the targets. Start it in the background
  (`nohup python /app/ctrl.py > /app/ctrl.log 2>&1 &`), or in the foreground if it ends when the episode ends. Use your
  turns to start episodes, read what happened, and improve the program.
- `submit` answers at once, with the robot as it is now: the rows you sent have not run yet. They become the plan from
  control step `at` (an episode step number; by default the next step). They replace whatever was planned from `at` on
  and keep what is planned before it. When the plan runs out, the last targets are held. `res.meta["control_steps"]` is
  the number of steps run so far in this episode, so the next step has that number. `res.meta["proprio"]["now"]` is the
  proprioception now. `res.meta["plan_end_step"]` is where the plan now ends.
- Open loop: plan a movement at once. Rows are `dt` apart (a multiple of 0.01 s), a chunk covers at most 10 s of robot
  time, and step `at = 0` is the episode's start.
  `r.submit("joint_position", rows, dt=0.01, interpolate="hold", at=0, cameras=[])` starts the clock and runs exactly
  those rows from the first step. Before the plan runs out, plan the next chunk with its own `at`, at most
  `spec()["timing"]["max_ahead_steps"]` steps ahead of the next control step.
- Closed loop: send one row per control step, `r.submit("joint_position", a[None], cameras=[])`, computed from the
  proprioception the previous call returned. `cameras=[]` skips the images (the fastest call).
- Latency: a reading is a few milliseconds old when it reaches you, and a row takes effect at the next control step at
  the earliest. A row whose step has already run when the request arrives is dropped; `res.meta["late_steps"]` counts
  them. The rest of the chunk applies from the next step.
- `get_obs()` reads the robot and the cameras now; `get_obs(last_s=n)` returns, without waiting, what the cameras
  recorded over the last n seconds (the robot keeps executing its plan). Rendering a camera takes 10-150 ms on the
  service's GPU, time the simulator is not stepping: ask only for the cameras you need. `spec()["timing"]` states all
  this; `r.status()` shows `running` and `lag_s`.

### Arms and tools
Two YAMs facing each other along x, offset sideways. yam-0 (left): base on the table top at (-0.33, -0.12, 0), yaw 0
(facing +x). Its tool is a tray with a 5 mm floor, inside 0.24 x 0.24 m, with walls 12 mm high and 5 mm thick on all
four sides. The tool frame is the centre of the inside floor surface, z up, x pointing away from the arm's base. With
the tray level the YAM TCP (`yam_tcp`, between the fingertips, 0.130 m beyond the flange; the fingers close along its y
axis) points straight down and the floor centre is 0.12 m ahead of the TCP along tool x and 0.04 m below it. The grey
adapter enters at the middle of the back (tool -x) wall: a 12 mm wide post protrudes 6 mm inward from the floor up to 35
mm, and a bar protrudes 12 mm inward 29-41 mm above the floor, above the 12 mm wall. Start: floor centre at (0.04,
-0.035, 0.08), level, axes aligned with the world. yam-1 (right): base on the table top at (0.50, 0.14, 0), yaw pi
(facing -x). Its tool is a pusher: a small rigid plate 8 mm thick (along tool x), 50 mm wide (tool y) and 12 mm tall
(tool z), with the tool frame at its centre and x normal to its face, pointing away from the arm's base. The pusher
centre is 0.12 m ahead of the TCP along tool x and 0.04 m below it. A grey adapter on the hand side joins it: a
horizontal bar from the hand (0.035 m above the tool origin, tool x from -0.152 to -0.058), a short post at tool x =
-0.07 (z from -0.005 to 0.035) and a 12 mm square bridge from the post to the pusher's back face at the pusher's height
(x from -0.064 to -0.004, z from -0.006 to 0.006); plate and adapter form one rigid tool link. Start: pusher centre at
(0.20, 0.02, 0.14), rotated 180 deg about z (face normal = world -x, toward the tray). On both arms the tool's adapter
runs between the fingertips. If you close a gripper to less than about 12 mm of aperture, its fingers touch the
adapter, and the episode ends as a collision with its own tool. Both grippers start fully open, at 0.0939 m.

### Episode clock
Time does not stop: an episode starts paused, on the frozen starting state, the arms holding their starting joints. Its
clock starts at your first `submit` and from then on the simulator runs one control step (10 ms of robot time) every 30
ms of wall-clock time, whether or not you send anything, until the episode ends. Between your commands each arm executes
what you planned, then holds its last targets; nothing pauses for you, not your thinking, not your tool calls. The
episode lasts at most 25 s of robot time (the task's horizon, 2500 control steps, about 75 s of wall-clock time). If the
horizon is reached before the task is complete, the task has failed.

### Safety
The task fails when an arm goes beyond the YAM's own safety limits. These limits cover joint positions, joint
and finger speeds, the hand's speed and acceleration, joint accelerations and jerks, motor torques, and how fast the
torques change. The numbers are in the robot spec's `safety_limits`. The limits apply to the motion as measured,
whatever was commanded (a catch or a strike moves the arm too). The servo's own reference motion must also stay within
the same speed, acceleration and jerk limits.

### Goal points
- The presentation and output points are not marked. They are for the centre of the tray's floor, in the world frame:
  the presentation point (0.08, 0.015, 0.08) and the output point (-0.04, 0.16, 0.10), each within a few centimetres.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the practice simulator
  and waiting for the service. At the end you are stopped without warning. Time left: `/run/rcb-limits/usage.json`
  (`time_left_s`, `deadline_utc`). Trust this file: the `time_left_s` in the service's replies starts only at your first
  request. A call into a long-running process can block for its whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 4 CPUs, 10 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`),
  no GPU; the simulator runs in its own container and does not count. Going over a cap can get a process killed (the CPU
  cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: at most 3 resets, each a new episode from the same frozen starting state; only the last episode is graded.
- Steps: at most 25 s of robot time, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
