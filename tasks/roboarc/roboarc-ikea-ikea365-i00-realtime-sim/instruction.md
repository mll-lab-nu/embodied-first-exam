# RoboARC · IKEA 365+ serving stand (realtime-sim)

## Task
Rebuild the IKEA 365+ serving stand: take the screw out of member A and set it down by itself, away from both members,
lay member B across member A, and screw the screw back in through both members until it seats. After that, lift the
stand about a hand's width off the bench, turn it upside down in the air, set it down and put the bowl on it. Then let
go of everything and move both arms clear.

## Goal
Success: these steps were done in that order, and at the end the screw is seated through both members, member B lies
across member A, and the stand is upside down on the bench with the bowl on it, standing firmly on its own; no arm
touches any part and everything is still. Forcing parts deep into each other breaks the simulation. If the simulator
breaks down, the episode ends. Before your first command of the episode, that is an infrastructure error. After it, the
attempt scores 0 and is held for review; if an arm was forcing just before the breakdown, it is your failure. An arm is
forcing when a joint drive is near its force limit while the robot presses hard on a part.

When you are done, send `/finish` to end the episode and get it graded. Only the state at that point counts. Make sure
everything is at rest when you send `/finish`.

Rules:
- **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
  benchmark's demonstrations, trained policies); trials are reviewed.
- Episodes and resets: you have 3 resets (`spec()["budget"]["reset"]`; `resets_left` in each reply's `meta` shows how
  many are left). A reset puts the robot and the scene back on the same frozen starting state and starts a new episode,
  paused until your next command. You can reset while an episode runs (it is abandoned) or after one has ended. Only the
  last episode is graded: an episode you reset away is never graded. Do not stop early: as long as the episode is still
  running, or you have a reset left, the run can still pass.
- You get only the cameras and the robot's own sensor readings: no object poses, no scene layout, no success signal.

## Robot Interface
Two 6-DoF I2RT YAM arms with linear parallel-jaw grippers (MuJoCo Menagerie `i2rt_yam`), side by side and facing the
same way at a table (RoboARC's IKEA furniture-assembly suite, MuJoCo). First you get a practice simulator of the same
scene, pausable. Then the robot runs as a service you reach through its client or its MCP tools, as if it were real
hardware, on a clock that does not stop while you think. Slowdown: S = 4: the world runs at 1/S of real speed, one
control step (2.5 ms of robot time) every 10 ms of wall-clock time (`spec()["timing"]["slowdown"]`).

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
| `r.spec()` | the robot's facts: the action layout and limits, `control_dt` (0.0025 s), `timing`, the cameras and their calibration, `proprio_layout` / `proprio_groups`, `robot_spec`, `kinematics`, `world`, `budget` |
| `r.status()` | `calls`, `rows`, `control_steps`, `done`, `reason`, `elapsed_s`, `running`, `planned_steps`, `lag_s`, and `episode`, `resets_left`, `control_steps_total` (all episodes) |
| `r.submit("joint_position", A, dt=0.0025, interpolate="linear", at=None, cameras=None)` | plans `A`, rows of 14 targets `dt` seconds apart (a chunk covers at most 10 s), from step `at`; answers at once; the first one starts the episode's clock |
| `r.hold(seconds, at=None, cameras=None)` | plans holding the targets in force for `seconds` of robot time from step `at` |
| `r.get_obs(cameras=None, last_s=0, include_depth=False, video="frames")` | the robot now, or with `last_s=n` what the cameras recorded over the last n seconds; it never waits |
| `r.reset(cameras=None, include_depth=False)` | a new episode from the frozen starting state, paused (at most 3 in all); returns the start's frames |
| `r.finish()` | ends the episode; it is graded right away |

One call returns at most 3000 images. No call is refused for its images. While 8 answers with images are still waiting
to be read, a `submit` or a `get_obs()` answers without its frames and sets `meta["frames_skipped"]`. The answers are
binary (RCB1) and come back decoded: `res.meta` (the counters, `done`, `reason`, `proprio["now"]`, `clipped`),
`res.last[camera]` (the last frame), `res.frames` or `res.video` (what the cameras recorded), `res.depth[camera]` (with
`include_depth=True`, z-depth in metres, 0 = no reading), `res.proprio` (proprioception rows). A malformed request
raises `ValueError` and changes nothing. `cameras=None` means all three: name the one you need, or `[]` for none. There
is no kinematics endpoint: `spec()["kinematics"]` and `spec()["robot_spec"]` give the joints, their limits and the tool
frames.

`meta["done"]` and `meta["reason"]` tell how an episode ended. `meta["reason"]` is `finished` after your finish,
`failed` (a simulator breakdown; `meta["why"]` names it), `step_limit` at the step cap, or `error` after a simulator
error. `r.reset()` returns the new start's frames and proprioception; `meta["episode"]` and `meta["resets_left"]` count
the episodes. If the service crashes, a call fails with a connection error. The service then restarts and resumes the
same episode, paused (never a reset). `r.status()` answers again once it is back; check `control_steps` before you
continue.

```python
from rcb_client import Robot
import numpy as np
r = Robot()
now = np.asarray(r.get_obs(cameras=[]).meta["proprio"]["now"])          # the robot at the frozen start (no time passes)
i, n = r.spec()["proprio_groups"]["joint_cmd"][:2]; q0 = now[i:i + n]  # the targets in force: a smooth first row
rows = ...                                                             # (T, 14) targets, one per control step
res = r.submit("joint_position", rows, dt=0.0025, interpolate="hold", at=0, cameras=[])   # starts the clock
while not r.status()["done"]:
    ...                                                                # plan the next chunk (at=...) or stream rows
r.finish()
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
- **Action** `joint_position`: rows of 14 values, float32 or float64, layout
  `spec()["action_types"]["joint_position"]["layout"]`: per arm (`left_`, then `right_`): `joint1`..`joint6` = joint
  position targets (rad), `gripper` = finger position target (m): one finger's travel, 0 = closed (the pads touching) ..
  0.04695 = open; one drive moves one finger, with a force limit of 30 N, and the other finger follows it. One control
  step is 2.5 ms (400 Hz: the row is applied for 4 physics steps of 0.625 ms). `dt` must be a multiple of 0.0025 s (at
  most 0.5 s); `hold` keeps each row for its `dt`, `linear` interpolates every target (the gripper's too) per control
  step. A chunk covers at most 10 s. Out-of-range values are clipped to the actuator's control range and reported in
  `meta["clipped"]`. Speed rule (the robot's real limits; clamp, not fail): arm joint targets move at most 0.01375 rad
  per control step on joints 1-3 (`joint1`..`joint3`: 5.5 rad/s) and 0.03125 rad on joints 4-6 (`joint4`..`joint6`: 12.5
  rad/s). These are the I2RT YAM's joint speed limits (`spec()["robot_spec"]["controller"]`). A plan that asks for more
  is followed as fast as that, so the robot runs behind the plan (the clock does not wait for it). The gripper command
  is not limited. The arms are position servos with the scene's gains and force limits; use the proprio group
  `joint_cmd` (`spec()["proprio_groups"]`) as the starting row to move smoothly.

### Observations
- **Cameras** (the YAMLab station's three, 640 x 480, vertical field of view about 63 deg): `top` (static; it is fixed
  above and behind the two arm bases and looks down and forward over the whole table top: the far edge of the table is
  towards the top of its image, the arm bases are at the bottom, the left arm is on the left), `left_wrist` and
  `right_wrist` (on each arm's last link, above its gripper, looking along its fingers; they move, so use the pose that
  comes with each frame). Intrinsics and mounts in `spec()["cameras"]`, the per-frame world -> camera pose in every
  response; depth on request.
- **Proprioception** (`spec()["proprio_layout"]`, groups in `spec()["proprio_groups"]`): per arm the 6 joint positions
  and velocities, the gripper opening (m), the tool-frame pose (`left_tcp` / `right_tcp`, between the fingertips; x y z
  + qw qx qy qz, world frame), the applied commands and the actuator forces.
- **World frame**: origin at the left arm's base link (`left_arm`) on its mounting, +z up, x along that arm's forward
  direction; metres, quaternions **WXYZ**. The proprio tool-frame poses, the camera extrinsics and mounts are all in it;
  no positions of the scene are given. `spec()["robot_spec"]["base"]` gives the right arm's base pose in it (the rig's
  fixed geometry).
- Not available (simulator privilege): part poses, positions of anything in the scene, the scene files, contact forces
  on parts, the success check itself.

### Grasping
- Grasps are physical: only the friction of the finger contacts holds a part; nothing attaches it to a gripper.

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
- Open loop: plan a movement at once. Rows are `dt` apart (a multiple of 0.0025 s), a chunk covers at most 10 s of
  robot time, and step `at = 0` is the episode's start.
  `r.submit("joint_position", rows, dt=0.0025, interpolate="hold", at=0, cameras=[])` starts the clock and runs
  exactly those rows from the first step. Before the plan runs out, plan the next chunk with its own `at`, at most
  `spec()["timing"]["max_ahead_steps"]` steps ahead of the next control step.
- Closed loop: send rows a few control steps at a time, `r.submit("joint_position", a, cameras=[])`, computed from the
  proprioception the previous call returned. `cameras=[]` skips the images (the fastest call).
- Latency: a reading is a few milliseconds old when it reaches you, and a row takes effect at the next control step at
  the earliest. A row whose step has already run when the request arrives is dropped; `res.meta["late_steps"]` counts
  them. The rest of the chunk applies from the next step.
- `get_obs()` reads the robot and the cameras now; `get_obs(last_s=n)` returns, without waiting, what the cameras
  recorded over the last n seconds (the robot keeps executing its plan). Rendering the cameras takes tens of
  milliseconds on the service's GPU, time the simulator is not stepping: ask only for the cameras you need.
  `spec()["timing"]` states all this; `r.status()` shows `running` and `lag_s`.

### Episode clock
Time does not stop: an episode starts paused, on the frozen starting state, the arms holding their starting targets. Its
clock starts at your first `submit` and from then on the simulator runs one control step (2.5 ms of robot time) every 10
ms of wall-clock time, whether or not you send anything, until the episode ends. Between your commands each arm executes
what you planned, then holds its last targets; nothing pauses for you, not your thinking, not your tool calls. When the
episode ends at your `/finish` (or when your time is up), it is judged as it stands, then again after your last targets
have been held 1 s more (Goal).

## Others
- The screw goes in only by being turned. Once it is seated, the screw and member B lock to member A where they are.

## Limits
- Time: 10800 s of wall-clock time from the start of your session. Everything counts, including the practice simulator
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
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
