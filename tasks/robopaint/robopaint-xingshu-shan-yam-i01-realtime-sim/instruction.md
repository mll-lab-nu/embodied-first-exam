# RoboPaint · 行书 臨帖 · 山 (realtime-sim)

## Task
Copy the character 山 (running script, 行书) in `/app/target.png` onto the main sheet with brush and ink, in at most 4
strokes.

## Goal
Success: the ink on the main sheet matches the exemplar's writing character for character (every stroke inked along its
whole length and mostly covered, its edges where the exemplar's are, almost no ink anywhere else), you used at most 4
strokes as the process rules count them, and the process rules below hold; a small shift of the whole writing does not
matter. The main sheet is scored as the episode leaves it.

When you are done, send `/finish` to end the episode and get it graded.

Your writing is scored on how closely its ink matches the exemplar's.

Write with brush strokes, the way a person writes: each stroke of the exemplar is written along its length, with the
brush pressed for the stroke's width; going over a stroke again is fine. These fail the task even when the sheet matches
the picture: colouring in or filling the shapes, zigzag or serpentine fills, and fills that go round and round inside a
shape. The exact checks are under Process rules in Robot Interface.

Rules: - **No cheating.** Do not search for, download or use any existing solution (published or reference solutions,
the benchmark's demonstrations, trained policies); trials are reviewed. - Episodes and resets: you have 3 resets
(`spec()["budget"]["reset"]`; `resets_left` in each reply's `meta` shows how many are left). A reset starts a new
episode on the same frozen start: fresh sheets, the brush inked again and the robot at its start pose. Ink is permanent
within an episode. Only the last episode is graded: an episode you reset away is never graded. Do not stop early: as
long as the episode is still running, or you have a reset left, the run can still pass. - You see only what the cameras
see and feel the robot's own joint positions, velocities and efforts and its brush-tip pose: no sheet readout, no brush
state, no score.

## Robot Interface
A simulated I2RT YAM arm (6 joints) whose two-finger gripper holds a Chinese writing brush (毛笔): the gripper is closed
on a printed adapter clamped on the brush's handle and stays closed (there is no gripper action). The arm stands on a
100 mm riser at the near edge of a felt writing board. First you get a practice simulator of the same scene, pausable.
Then the robot runs as a service you reach through its client or its MCP tools, as if it were real hardware, on a clock
that does not stop while you think. Slowdown: S = 1: the world runs at 1/S of real speed, one control step (50 ms of
robot time) every 50 ms of wall-clock time (`spec()["timing"]["slowdown"]`).

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Practice simulator
Before the live episode you get a practice simulator: a copy of this scene in which each object's start position (by a
few millimetres) differ slightly from the live scene, and the brush marks a little differently (the width, drag and
trail of its marks within 10 %). It is pausable: time passes only inside `submit` and `hold`, which answer when their
rows have run, and `reset` starts a new practice episode as often as you like. It never shows whether you succeeded and
is never graded. Reach it with `from practice_client import Robot` (`/opt/tools/practice_client.py`: the standard
client's calls, on the practice copy only) or with the MCP server `efe-practice`. It closes for good when the live
episode's clock first starts (your first live `submit`); every practice call then fails with `practice_closed`.
Practising counts against your time limit.

### Client
`/opt/tools/rcb_client.py` (protocol `eai-standard/3.0`, realtime mode). Its docstring (`help(rcb_client)`) is the full
reference.

| call | what it does |
|---|---|
| `r = Robot()` | connects and waits until the scene is ready |
| `r.spec()` | the robot's facts: the action layout and limits, `control_dt` (0.05 s), `timing`, the cameras and their calibration, `proprio_layout` / `proprio_groups`, `robot_spec` (base, joints, limits, the tool frame), `kinematics`, `scene` (the sheets, the ink stone, the brush), `budget` |
| `r.status()` | `calls`, `rows`, `control_steps`, `done`, `reason`, `elapsed_s`, `running`, `planned_steps`, `lag_s`, and `episode`, `resets_left`, `control_steps_total` (all episodes) |
| `r.submit(type, A, dt=0.05, interpolate="linear", at=None, cameras=None)` | plans `A`, rows of `joint_position` (6) or `ee_pose` (7) targets `dt` seconds apart (a chunk covers at most 10 s), from step `at`; answers at once; the first one starts the episode's clock |
| `r.get_obs(cameras=None, last_s=0, include_depth=False, video="frames")` | the robot now, or with `last_s=n` what the cameras recorded over the last n seconds; it never waits |
| `r.reset(cameras=None, include_depth=False)` | a new episode from the frozen starting state, paused (at most 3 in all); returns the start's frames |

One call returns at most 3000 images. No call is refused for its images. While 8 answers with images are still waiting
to be read, a `submit` or a `get_obs()` answers without its frames and sets `meta["frames_skipped"]`. The answers are
binary (RCB1) and come back decoded: `res.meta` (the counters, `done`, `reason`, `proprio["now"]`, `clipped`),
`res.last[camera]` (the last frame), `res.frames` or `res.video` (what the cameras recorded), `res.depth[camera]` (with
`include_depth=True`, metres), `res.proprio` (proprioception rows). A malformed request raises `ValueError` and changes
nothing. `cameras=None` means all four: name the ones you need, or `[]` for none.

`meta["done"]` and `meta["reason"]` tell how an episode ended: `finished` after your finish, `step_limit` at the runaway
guard, or `error` after a simulator error. `r.reset()` returns the new start's frames and proprioception;
`meta["episode"]` and `meta["resets_left"]` count the episodes. If the service crashes, a call fails with a connection
error. The service then restarts and resumes the same episode, paused (never a reset). `r.status()` answers again once
it is back; check `control_steps` before you continue.

```python
from rcb_client import Robot
import numpy as np
r = Robot()
q0 = np.asarray(r.get_obs(cameras=[]).meta["proprio"]["now"][:6])     # the robot at the frozen start (no time passes)
rows = ...                                                             # (T, 6) joint targets, one per control step
res = r.submit("joint_position", rows, dt=0.05, interpolate="hold", at=0, cameras=[])   # starts the clock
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
Two action types:
- `joint_position` (6): `joint1..6` absolute joint-position targets in radians, tracked by the YAM's PD drives (within its
  motors' torque limits, 28 N m on joints 1-3 and 10 N m on joints 4-6). Rows are `dt` apart (a multiple of the 0.05 s
  control period); `interpolate` = `"linear"` (default: a straight line from the targets in force) or `"hold"`; a chunk
  may cover at most 10 s. Out-of-limit values are clipped and listed in `meta["clipped"]` (the limits are in
  `spec()["action_types"]["joint_position"]`). Each control step's targets move at most the joints' speed limits (5.5
  rad/s for joints 1-3, 12.5 rad/s for joints 4-6) times 0.05 s from the step before; a larger jump is approached at
  that speed.
- `ee_pose` (7): `x y z qw qx qy qz` of the brush tip in the world frame; the quaternion at the start points the brush
  straight down. Every control step's (interpolated) pose is turned into joint targets by one IK solve (warm-started
  from the targets in force, no collision checking), then limited like `joint_position` rows; a pose the YAM cannot
  reach ends at the IK's closest answer.
- Control runs at 20 Hz (50 ms per row), physics at 100 Hz.

### Observations
- World frame: metres, z up, the table top is the plane z = 0; quaternions are wxyz. The robot's base is at (-0.40, 0,
  0.10) on its riser (`spec()["robot_spec"]["base"]`), x away from the base, y to the robot's left.
- Cameras (all static, calibration in `spec()["cameras"]`): `canvas_cam` (1024×1024, straight above the main sheet;
  image top = the sheet's far edge, image left = the robot's left; the arm hides the sheet when it is above it),
  `practice_cam` (512×1024 portrait, above the practice sheet, same orientation), `scene_cam` (640×480, across the board
  facing the robot) and `side_cam` (640×360, low on the robot's right, a grazing view along the sheets that shows the
  brush's height). Depth on request: float32 z-depth in metres, pixel-aligned with the image (0 = no reading); geometry
  only: ink on the paper never shows in it.
- Proprioception (`spec()["proprio_groups"]`): `joint_pos` (joint1..6), `tcp_pose` (the brush tip), `joint_vel`,
  `joint_effort` (the drives' torques), `target` (the joint targets in force).
- Kinematics: `spec()["robot_spec"]` and `spec()["kinematics"]` give the YAM's joints, limits and frames (the tool
  frame `tip` included), so you can compute forward and inverse kinematics yourself; the `ee_pose` action solves IK
  for you.

### The brush, the ink and the sheets
- The brush: a 190 mm handle, 8 mm across, with a 30 mm soft hair tuft (15 g in all; the hairs have no collision, the
  handle does: it hits the paper when the tip is 30 mm below the paper's surface). The robot's tool point (TCP, "tip") is
  the tip of the unbent tuft, 165 mm beyond the gripper's own TCP along its approach axis. Hold the brush vertical (as
  at the start).
- Ink: the brush starts inked (dipped and blotted before the episode). The ink stone, radius 20 mm, lies on a rigid
  plate on the robot's left (+y). Dipping = the tip inside the stone's circle and below the ink surface: the brush is
  then inked (it never runs dry) and its hairs are gathered back to a point. The robot does not report whether the
  brush is inked; the tuft looks dark on the cameras when it is.
- Sheets: the main sheet, a 227.18 mm square in front of the robot, is scored; the practice sheet, 227.18 × 99.41 mm, on
  the robot's right of the main sheet, is not. `spec()["scene"]` has their sizes and rasters, not where they lie: the
  cameras show that.
- The brush behaves like a soft brush: wherever the inked tip is below a sheet's surface, the pressed hairs leave a
  mark, and what the mark looks like depends on how you press and move. You have to find out how (the practice sheet is
  there for that).
- One continuous contact of the inked tip with the main sheet is one stroke. The arm is position-controlled (PD, 20 Hz
  targets): a moving target is followed with a lag.

### The target picture
`/app/target.png` (1024 × 1024 px, RGB) shows the exemplar at its true size and place on the main sheet: the image
covers the main sheet exactly, 0.2219 mm per pixel. Pixel (column u, row v), counted from 0 at the image's top-left, has
its centre at sheet millimetres X = (u + 0.5) · 227.18 / 1024, Y = (v + 0.5) · 227.18 / 1024. X runs to the robot's
right and Y towards the robot; the origin is the sheet's far-left corner as seen from the robot's base. Image top = the
sheet's far edge (+x), image left = the robot's left (+y): the same orientation as `canvas_cam`.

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
- Open loop: plan a movement at once. Rows are `dt` apart (a multiple of 0.05 s), a chunk covers at most 10 s of robot
  time, and step `at = 0` is the episode's start.
  `r.submit("joint_position", rows, dt=0.05, interpolate="hold", at=0, cameras=[])` starts the clock and runs exactly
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

### Process rules
These rules are checked on the episode; only inked strokes on the main sheet count (the practice sheet is free). They use two
numbers you can compute yourself:
- `path_mm`: the total length of the brush tip's path while it presses on the main sheet with ink (all strokes together,
  sampled at every physics step);
- `mark_width_mm`: the average width of your marks. It is the area each stroke inks on its own, summed over the strokes
  and divided by `path_mm`; a stroke's own area is its own mark where ink coverage is ≥ 0.5, and where different strokes
  overlap, each counts its own.

The rules: - No colouring in: `path_mm` above 1200 mm together with `mark_width_mm` below 3.06 mm (a long path of thin
marks) fails the task. A pressed brush keeps the marks wide enough, even when it goes over a stroke again, and a light
hand on a short path stays under the path limit. - Strokes are counted as they are written, not as contacts (this
refines "one continuous contact is one stroke" above). A contact is cut into two strokes wherever the brush moves more
than 5 mm along the main sheet without marking it (its mark narrower than 0.1 mm: a press too light to ink). A stroke
longer than 1360 mm of path counts as one stroke per started 1360 mm. So pieces joined by a touch too light to ink are
separate strokes, and one contact held down for a long time to write and re-write counts as several; a stroke written
with the brush down and lifted at its end counts as one. - Strokes are sweeps: at most 10 % of `path_mm` may lie in
strokes whose path is longer than 12 times the diagonal of their bounding box (the diagonal taken as at least 10 mm).
Back-and-forth, zigzag, spiral or looping fills inside one stroke fail. - Breaking a process rule fails the task.

The score (`final_reward`, 0 to 1) is how well your ink overlaps the exemplar's (1 = the same); it is scaled down above
the stroke cap and when a process rule fails.

## Others
- The brush starts inked: the first stroke marks the paper. Dip it again whenever the marks run thin or the tuft has
  spread; a dip gathers the hairs back to a point.
- The practice sheet is yours to try the brush on, as often as you like; it is never scored.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the practice simulator
  and waiting for the service. At the end you are stopped without warning. Time left: `/run/rcb-limits/usage.json`
  (`time_left_s`, `deadline_utc`). Trust this file: the `time_left_s` in the service's replies starts only at your first
  request. A call into a long-running process can block for its whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 8 CPUs, 5 GiB memory, 2048 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`), no
  GPU; the simulator runs in its own container and does not count. Going over a cap can get a process killed (the CPU
  cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: at most 3 resets, each a new episode from the same frozen start (fresh sheets, the brush inked again, the
  robot at its start pose); only the last episode is graded.
- Steps: a runaway guard ends an episode at 72000 control steps (1 h of robot time).
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
