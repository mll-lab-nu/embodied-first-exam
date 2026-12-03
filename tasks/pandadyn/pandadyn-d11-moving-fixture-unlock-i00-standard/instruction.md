# Panda Dynamic Scenes · Moving fixture unlock (D11) (standard)

## Task
Grip the fixture with the left hand and lift it off its stand. While it is still moving, push the right arm's peg into
the socket; then press the latch button down until the gate opens and pull the peg out; then let the ball run out of the
outlet into the top of the chute and down into the basin.

## Goal
Success: the left gripper grips the fixture's body and moves it off its stand; while the fixture is still moving, the
right arm inserts its peg into the socket; it then presses the latch button down with the peg until the gate opens and
pulls the peg back out, the left hand still holding the fixture; then the ball leaves through the outlet while the
outlet is lined up with the top of the chute (just above its upper end, on its centre line, the fixture pointing down
the chute), runs down the chute and rests in the basin at its foot.

The steps count only in this order. Once a step is done, it stays done. The task is done when its last step is done, and
it stays done even if a failure ends the episode afterwards. The task fails, and the episode ends at once, when:
- the fixture is dropped or sinks well below its starting height;
- the ball leaves the fixture other than through the outlet lined up with the chute;
- an object leaves the workspace (falls well below the table top or flies far away);
- a robot part touches what it may not: the fingers may touch the fixture's body and the ball but not the latch, the peg
  may touch only the fixture, the latch and the ball, no other robot part may touch anything, and the two arms must
  never touch each other;
- an arm touches itself, a robot part touches the table or the floor, or a contact presses deep into anything;
- an arm goes beyond the YAM's own safety limits (Robot Interface, Safety).

When you are done, send `/finish` to end the episode and get it graded.

Rules:
- **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
  benchmark's demonstrations, trained policies); trials are reviewed.
- Episodes and resets: you have 3 resets (`spec()["budget"]["reset"]`; `resets_left` in each reply's `meta` shows how
  many are left). A reset puts the robot and the scene back on the same frozen starting state and starts a new episode.
  Rebuilding the scene takes about a second; no robot time passes. You can reset while an episode runs (it is abandoned)
  or after one has ended. Only the last episode is graded: an episode you reset away is never graded. Do not stop early:
  as long as the episode is still running, or you have a reset left, the run can still pass.
- You get only the cameras and the robot's own sensor readings: no object poses, no scene layout, no success signal.

## Robot Interface
Two simulated I2RT YAM arms (6 joints each, each with its linear two-finger gripper and the task's tool where it has
one) on a table (ManiSkill 3 / SAPIEN, rigid-body physics at 1000 Hz). `yam-0` is on the left and `yam-1` on the right.
The robot runs as a service you reach through its client or its MCP tools, as if it were real hardware.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py` (protocol `eai-standard/3.0`). Its docstring (`help(rcb_client)`) lists the calls and their
arguments. Where the docstring's example numbers differ, this page and `r.spec()` are right.

| call | what it does |
|---|---|
| `r = Robot()` | connects and waits until the scene is ready |
| `r.spec()` | the robot's facts: the action layout and limits, `control_dt` (0.01 s), `max_chunk_s`, the cameras and their calibration, `proprio_layout` / `proprio_groups`, `robot_spec` (bases, servo and safety limits), `budget` |
| `r.status()` | `calls`, `rows`, `control_steps`, `done`, `reason`, `elapsed_s`, and `episode`, `resets_left`, `control_steps_total` (all episodes) |
| `r.submit("joint_position", A, dt=0.01, interpolate="linear", cameras=None, video="mp4")` | runs `A`, rows of 14 targets `dt` seconds apart (a chunk covers at most 10 s), and returns what the cameras saw meanwhile; stops early when the episode ends |
| `r.get_obs(cameras=None, last_s=0, include_depth=False, video="frames")` | the current frames (free, no time passes), or with `last_s=n` the frames recorded over the last n seconds |
| `r.hold(seconds, cameras=None, video="mp4")` | hold the last targets for `seconds` of robot time and return the video, like a submit |
| `r.reset(cameras=None, include_depth=False)` | a new episode from the frozen starting state (at most 3 in all); returns the start's frames |

The answers are binary (RCB1) and come back decoded: `res.meta` (the counters, `done`, `reason`, `proprio["now"]`,
`clipped`), `res.last[camera]` (the last frame), `res.frames` or `res.video` (what the cameras saw during the call),
`res.depth[camera]` (with `include_depth=True`, metres), `res.proprio` (proprioception rows: one at the call's start,
one every 1/`video_fps` s of robot time, one at its end). `video_fps` (1..30, default 10) sets how many frames a call
returns. One call returns at most 3000 images. A malformed request raises `ValueError` and runs nothing; once an episode
has ended, `submit` raises `EpisodeOver` (409) and `get_obs` still answers (no time passes). `cameras=None` (or `[]`)
means both: name the one you need. `video="none"` returns only the last frame (the fastest call).

`meta["done"]` and `meta["reason"]` tell how an episode ended. `meta["reason"]` is `finished` after your finish,
`failed`, `step_limit` at the step cap, or `error` after a simulator error. The `submit` that ended the episode names
the failure in `meta["why"]`. `r.reset()` returns the new start's frames and proprioception; `meta["episode"]` and
`meta["resets_left"]` count the episodes. If the service crashes, a call fails with a connection error (or a 5xx). The
service then restarts and resumes the same episode (never a reset), in the state after the last call it completed. You
may not have received that call's answer. `r.status()` answers again once it is back; check `control_steps` before you
continue (`spec()["on_service_error"]`).

```python
from rcb_client import Robot
import numpy as np
r = Robot()
obs = r.get_obs(cameras="overview")                                    # the robot at the frozen start (no time passes)
q0 = np.asarray(obs.meta["proprio"]["now"])
rows = ...                                                             # (T, 14) targets, one per control step
res = r.submit("joint_position", rows, dt=0.01, interpolate="hold", cameras="closeup", video="frames", video_fps=25)
res.frames["closeup"], res.proprio, res.meta["done"], res.meta["reason"]
if res.meta["done"]:
    r.reset()                                                          # a new episode (while resets are left)
```

### MCP tools
- The same service is also an MCP server, `efe-robot` (in your tool list), with one tool per endpoint: `spec`,
  `observe`, `submit`, `reset`, `finish`. A tool takes its endpoint's request fields (any other field in `fields`) and
  returns the service's reply `meta` unchanged; images, arrays and video are written as files under `/app/obs/` (`.png`,
  `.npy`, `.mp4`) and the result lists them. Long action chunks can be passed as a file (`actions_file`).
- `observe` returns at once with what is already recorded: the current frame, or the last `last_s` seconds. Time passes
  only through `submit`, which answers when its rows have run; a `submit` with `interpolate` "hold", `seconds` and no
  rows lets time pass with the robot holding still.
- A call still running after 45 s returns `pending` with an `operation` id; `observe(operation=id)` collects its reply.
- The client and the tools drive the same robot in the same episode; use either, or both.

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

### Arms and tools
Two YAMs facing each other along x. yam-0 (left): base at (-0.40, -0.02, 0) on the table top, yaw 0 (facing +x), no
tool: its tool frame is the YAM TCP (`yam_tcp`, between the fingertips, 0.130 m beyond the flange; the fingers close
along its y axis). It starts with the TCP at (-0.172, -0.05, 0.185), pointing straight down (TCP x = world +x, fingers
closing along world y), above the fixture's handle: a block 16 mm long along the fixture's x axis and 34 mm wide along
its y axis at the fixture's back end, whose top is 26 mm below the TCP. Its fingers start open 0.016 m each (0.032 m
total aperture), not touching anything. For this arm the finger servo is stiffer than the default (finger PD gains kp
1875 N/m and kd 8 instead of 300 and 12; the force is still capped at 15 N per finger). Its fingers also follow their
own trajectory, not synchronized with the arm joints. yam-1 (right): base at (0.36, 0.30, 0.15), on a pedestal that
rises 0.15 m above the table top, yaw pi (facing -x). Its tool is a square peg, 16 x 16 mm in section and 70 mm long,
hanging straight down from the tool frame: the tool frame is at the peg's top end and the tip is at tool-frame (0, 0,
-0.07). A grey adapter on the hand side joins the peg: a horizontal bar from the hand (0.035 m above the tool frame,
tool x from -0.152 to -0.058), a short post at tool x = -0.07 (z from -0.005 to 0.035) and a 12 mm square bridge from
the post to the peg's back face (x from -0.064 to -0.008, z from -0.012 to 0, along the peg's top 12 mm); peg and
adapter form one rigid tool link. With the peg vertical the hand points straight down and the peg's top is 0.12 m ahead
of the gripper TCP along tool x and 0.02 m below it. Start: tool frame at (0.08, 0.13, 0.30), peg vertical, rotated -90
deg about z (tool x = world -y, so the TCP is at (0.08, 0.25, 0.32)), and the tip is at (0.08, 0.13, 0.23). On yam-1 the
peg's adapter runs between the fingertips: closing that gripper to less than about 11 mm of aperture makes its fingers
touch the adapter, which ends the episode as a collision with its own tool (it starts fully open, at 0.0939 m).

### Episode clock
The simulated clock advances only through your calls. Every row you send and every second you hold (`hold(s)`) runs
control steps (10 ms each). Between calls the world is frozen, however long you think. A call that runs control steps
runs them all (unless the episode ends during it), whatever happens meanwhile, and returns what the cameras saw. The
episode lasts at most 25 s of robot time (the task's horizon, 2500 control steps). If the horizon is reached before the
task is complete, the task has failed.

### Safety
The task fails when an arm goes beyond the YAM's own safety limits. These limits cover joint positions, joint and finger
speeds, the hand's speed and acceleration, joint accelerations and jerks, motor torques, and how fast the torques
change. The numbers are in the robot spec's `safety_limits`. The limits apply to the motion as measured, whatever was
commanded (a catch or a strike moves the arm too). The servo's own reference motion must also stay within the same
speed, acceleration and jerk limits.

## Others
- The latch springs back up, closing the gate, whenever the peg stops pressing it.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including waiting for the service.
  At the end you are stopped without warning. Time left: `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`).
  Trust this file: the `time_left_s` in the service's replies starts only at your first request. A call into a
  long-running process can block for its whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 4 CPUs, 10 GiB memory, 2048 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`),
  no GPU; the simulator runs in its own container and does not count. Going over a cap can get a process killed (the CPU
  cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: at most 3 resets, each a new episode from the same frozen starting state; only the last episode is graded.
- Steps: at most 25 s of robot time, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
