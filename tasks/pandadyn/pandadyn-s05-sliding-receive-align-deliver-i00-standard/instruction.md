# Panda Dynamic Scenes · Sliding receive, inertial staging and moving hand-off (S05) (standard)

## Task
Receive the cube that slides off the lane in the tray and slide it, keeping the tray level, to the staging point in the
tray. Carry it through the two waypoints, bring the tray to the match point beside the sliding platform, moving with it,
and put the cube onto the platform.

## Goal
Success: the cube, once off the lane, is received in the tray and settles; keeping the tray level, a brisk move of the
tray makes the cube slide inside it until it rests at the staging point; the tray passes waypoint A and then waypoint B;
the tray is brought to the match point beside the moving platform; finally the cube rests on the platform, off the tray,
riding along with it.

The steps count only in this order. Once a step is done, it stays done. The task is done when its last step is done, and
it stays done even if a failure ends the episode afterwards. The task fails, and the episode ends at once, when:
- the tray tilts while the cube is being slid to the staging point;
- the cube spills from the tray before the transfer;
- an object leaves the workspace (falls well below the table top or flies far away);
- a robot part touches what it may not: only the tray may touch anything, and only the cube;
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
One simulated I2RT YAM arm (6 joints, its linear two-finger gripper, and the task's tool where it has one) on a table
(ManiSkill 3 / SAPIEN, rigid-body physics at 1000 Hz). The robot runs as a service you reach through its client or its
MCP tools, as if it were real hardware.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py` (protocol `eai-standard/3.0`). Its docstring (`help(rcb_client)`) lists the calls and their
arguments. Where the docstring's example numbers differ, this page and `r.spec()` are right.

| call | what it does |
|---|---|
| `r = Robot()` | connects and waits until the scene is ready |
| `r.spec()` | the robot's facts: the action layout and limits, `control_dt` (0.01 s), `max_chunk_s`, the cameras and their calibration, `proprio_layout` / `proprio_groups`, `robot_spec` (bases, servo and safety limits), `budget` |
| `r.status()` | `calls`, `rows`, `control_steps`, `done`, `reason`, `elapsed_s`, and `episode`, `resets_left`, `control_steps_total` (all episodes) |
| `r.submit("joint_position", A, dt=0.01, interpolate="linear", cameras=None, video="mp4")` | runs `A`, rows of 7 targets `dt` seconds apart (a chunk covers at most 10 s), and returns what the cameras saw meanwhile; stops early when the episode ends |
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
rows = ...                                                             # (T, 7) targets, one per control step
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
- `joint_position` (7 per row): `[joint1..6, aperture]`. Each arm has 7 values: its 6 absolute joint-position targets
  (rad, `joint1..6`) and its total gripper aperture target (m, 0 = closed .. 0.0939 = open). Each finger moves at most
  0.05 m/s. Rows are `dt` apart (a multiple of the 0.01 s control period). `interpolate` is `"linear"` (the default: a
  straight line from the targets in force) or `"hold"`. A chunk may cover at most 10 s. Out-of-limit values are clipped
  and listed in `meta["clipped"]`; the limits are in `spec()["action_types"]["joint_position"]`. The service executes
  the rows as sent.
- The servo: every control step, each arm's latest target is turned into a smooth reference motion by a jerk-limited
  trajectory generator (Ruckig, the joints synchronised to arrive together) within 65 % (speed), 55 % (acceleration) and
  5 % (jerk) of the YAM's joint speed, acceleration and jerk limits, and the arm tracks that reference with torque
  control (PD + inverse dynamics, within the YAM motors' torque and torque-rate limits). A new target replans from the
  current reference motion, so a target far away is reached smoothly, not in one step. `spec()["robot_spec"]["servo"]`
  has the exact limits and gains.
- Control runs at 100 Hz (10 ms per row), physics at 1000 Hz.

### Observations
- World frame: metres, z up, the table top is the plane z = 0; quaternions are wxyz. Each arm's base pose is in the
  robot spec (`arms`).
- Cameras (640×480 RGB, static): `overview` (the whole workspace) and `closeup` (the task's working area), with their
  calibration in `spec()["cameras"]` (`intrinsic_cv`, `extrinsic_cv`, `cam2world_gl`); z-depth on request.
- The proprio columns are named in `spec()["proprio_groups"]`: `joint_pos` (per arm joint1..6, finger_left,
  finger_right), `tcp_pose` (the YAM TCP (`yam_tcp`, between the fingertips, 0.130 m beyond the flange; the fingers
  close along its y axis)), `joint_vel`, `gripper_opening`, `joint_effort` (motor torques), `tool_pose` (the task tool's
  frame), `target` (the targets in force). The arms are listed yam-0 first.

### Arms and tools
One YAM, base on the table top at (-0.05, 0.28, 0), yaw -90 deg (facing -y). Its gripper carries a blue shallow square
tray: floor 5 mm thick, inner 0.18 m x 0.18 m, walls 0.03 m high and 5 mm thick on its +x, +y and -y sides, open (no
wall) on its -x side. The tool frame is the centre of the tray floor's top surface, z up, x and y along the walls. The
tray hangs from a rigid side adapter (part of the tool): from the gripper a horizontal bar at tool z = 0.035 runs from
tool x = -0.12 to 0 at tool y = +0.12, then along y to y = 0.09, then a short 12 mm post goes down onto the middle of
the +y wall (rising 6 mm above the wall and protruding 6 mm into the tray). The YAM TCP (`yam_tcp`, between the
fingertips, 0.130 m beyond the flange; the fingers close along its y axis) is at (-0.12, 0.12, 0.04) in the tool frame,
so with the tray level the gripper points straight down, outside the tray beyond its -x/+y corner. At the start the tray
is level (tool axes aligned with the world axes), its frame origin at (0.24, -0.06, 0.10). The tool's adapter runs
between the gripper's fingertips. If you close the gripper to less than about 12 mm of aperture, the fingers touch the
adapter, and the episode ends as a collision with its own tool. The gripper starts fully open, at 0.0939 m.

### Episode clock
The scene is dynamic: from the episode's first control step on, things move by themselves, and they do not wait for the
robot. The simulated clock advances only through your calls. Every row you send and every second you hold (`hold(s)`)
runs control steps (10 ms each). Between calls the world is frozen, however long you think. A call that runs control
steps runs them all (unless the episode ends during it), whatever happens meanwhile, and returns what the cameras saw.
The episode lasts at most 25 s of robot time (the task's horizon, 2500 control steps). If the horizon is reached before
the task is complete, the task has failed.

### Safety
The task fails when an arm goes beyond the YAM's own safety limits. These limits cover joint positions, joint and finger
speeds, the hand's speed and acceleration, joint accelerations and jerks, motor torques, and how fast the torques
change. The numbers are in the robot spec's `safety_limits`. The limits apply to the motion as measured, whatever was
commanded (a catch or a strike moves the arm too). The servo's own reference motion must also stay within the same
speed, acceleration and jerk limits.

### Goal points
- The target points are not marked. All are for the tray's frame (Robot Interface): the staging point is (0.03, 0) in
  the tray's own frame, within about a centimetre; waypoint A (0.13, -0.05, 0.13), then waypoint B (0.22, -0.12, 0.13)
  in the world frame, each within a few centimetres; the match point is the centre of the platform's top surface plus
  (0.34, 0, 0.008) along the world axes, within about a centimetre.

## Others
- The cube is already sliding when the episode starts and leaves the lane within about a second.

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
