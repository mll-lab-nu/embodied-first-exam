# DexHand · Fold a sheet of paper in half with a permanent crease (standard)

## Task
Fold the sheet of paper on the table in half: lift its free half over its fixed half, press a permanent crease along the
marked center line, take the hand away, and leave the folded sheet lying on the table.

## Goal
Success: the free half lies folded over onto the fixed half, its edge close to the fixed edge, with a crease along the
center line that stays when let go; the whole sheet is over the table top and not stretched; and the robot has been off
the paper for two seconds.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- Any part of the paper sinks well below the table top, for example bent down over the table edge.
- The paper leaves the work area.
- The paper is stretched.
- The left hand or the left arm touches the paper.
- The physics becomes unstable.

When you are done, send `/finish` to end the episode and get it graded. Only the state at that point counts.

Rules:
- **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
  benchmark's demonstrations, trained policies); trials are reviewed.
- Episodes: 20 resets (`spec()["budget"]["reset"]`), each a new episode from the same starting state; within an episode
  what you knock over stays knocked over until you reset. Only the last episode is graded. No reset is possible after
  `/finish`.
- You get only the cameras and the robot's own sensor readings: no live object poses, no score, no success signal.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled base, two arms and a dexterous hand on each), at a table (DexHand, MuJoCo). The robot runs as
a service you reach through its client or its MCP tools, as if it were real hardware.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py`:
```python
from rcb_client import Robot
r = Robot()
spec = r.spec()
spec["hand"]                   # "sharpa" or "wuji" (set by the service)
obs = r.get_obs(cameras=["overview"], depth=True)
obs.last["overview"]           # RGB uint8 (480, 640, 3)
obs.last_depth["overview"]     # z-depth in metres
obs.meta["proprio"]            # named robot measurements
q = obs.group("joint_pos", now=True)
res = r.submit("joint_position", rows, dt=0.02, interpolate="hold", video="none")
r.fk(q)                       # robot-link forward kinematics; no physics is stepped
r.status()
# a new episode: POST /reset, or the MCP tool `reset` (this client has no reset() call)
```
Requests can return RGB frames or mp4, with depth `none`, `last` or `frames`. Each call returns at most 1,000 camera
images, counting per-frame depth; reduce cameras, fps or duration for larger chunks. `hold(s)` holds the current targets
and records those steps (they count toward the 1500 controls). `get_obs()` only observes the current state. Forward
kinematics uses only the robot's own links; no IK primitive is supplied. If the service connection fails, call
`r.wait_ready()` and inspect `r.status()` before continuing. Crash recovery resumes the same journaled episode, without
a reset, and the wall-clock budget keeps running.

Resets: `POST /reset` (MCP tool `reset`) starts a new episode from the same starting state. You can call it during a
running episode, which it abandons, or after one has ended. It takes no simulated time and returns the start's images
and proprioception. Once an episode has ended, `submit` raises `EpisodeOver` until you reset. `meta["episode"]` and
`meta["resets_left"]` count the episodes. `meta["control_steps"]` counts the current episode's control steps,
`meta["control_steps_total"]` those of all episodes.

### MCP tools
- The same service is also an MCP server, `efe-robot` (in your tool list), with one tool per endpoint: `spec`,
  `observe`, `submit`, `reset`, `kinematics`, `finish`. A tool takes its endpoint's request fields (any other field in
  `fields`) and returns the service's reply `meta` unchanged; images, arrays and video are written as files under
  `/app/obs/` (`.png`, `.npy`, `.mp4`) and the result lists them. Long action chunks can be passed as a file
  (`actions_file`).
- `observe` returns at once with what is already recorded: the current frame, or the last `last_s` seconds. Time passes
  only through `submit`, which answers when its rows have run; a `submit` with `interpolate` "hold", `seconds` and no
  rows lets time pass with the robot holding still.
- A call still running after 45 s returns `pending` with an `operation` id; `observe(operation=id)` collects its reply.
- The client and the tools drive the same robot in the same episode; use either, or both.

### Actions
`rows` is `(T, D)` in `spec["action_types"]["joint_position"]["layout"]` order: Gento Luna V3.0's 25 targets first
(`base_x, base_y` in metres and `base_yaw` in radians: the chassis centre's world position and heading; `Leg_J1_Joint`
.. `Leg_J6_Joint`; `Head_J1_joint` yaw, `Head_J2_Joint` pitch; `Arm_L1_Joint` .. `Arm_L7_Joint`, `Arm_R1_Joint` ..
`Arm_R7_Joint`, radians), then the left hand's and the right hand's finger targets in radians. `D` is 69 for `sharpa`
(22 + 22 Sharpa Wave finger joints `left_thumb_CMC_FE` ... `right_pinky_DIP`) and 65 for `wuji` (20 + 20 Wuji Hand 2.2
finger joints `l_wuji_l_THJ0..3` ... `r_wuji_r_LFJ0..3`). Actuator targets are clipped to the published joint limits and
clipping is reported. `dt` must be a multiple of 0.02 s, between 0.02 and 0.5 s; a chunk covers at most 10 s. Hold
interpolation holds each row for `dt`; linear interpolation starts from the previous target. The robot has no scalar
gripper opening. The right hand does the task; the left arm stays parked beside the body (its targets are part of every
row).

### Observations
You receive camera RGB, optional calibrated depth, and the robot's own joint positions, velocities, actuator efforts,
wrist pose and current targets; paper state is not published. Quaternions in measured poses use WXYZ; world z is up.
Cameras are overview and side, at 640 x 480.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both, and one hand is used per episode. The service runs the hand that
`DEXHAND_HAND` names on the sim service (default `sharpa`); you cannot switch it during an episode. The hand in use is
`spec()["hand"]`; `spec()["action_types"]["joint_position"]` gives the row width (`69` for `sharpa`, `65` for `wuji`)
and the exact order. Both hand models sit on Luna's two wrist flanges the same way. Sharpa starts in a near-edge
pregrasp; Wuji starts at the same robot targets with its fingers curled clear of the paper.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Folding and creasing need physical contact; the base, legs, torso, head,
arms and the other hand are bodies of the scene like any other. Physics runs at 0.5 ms (40 substeps per 20 ms control),
and the controller runs at 50 Hz. At the start Luna stands past the table's hand-side edge, its chassis centre at (0.78,
-0.48) m facing -x, knees slightly bent; the right hand's mount (the `wrist_stage` frame) is at (0.283, -0.080, 0.793) m
and the left arm is parked.

In the checks, any robot body counts as touching the paper: the released fold needs no contact of either hand, the arms
or Luna's body with the sheet.

### Scene
World frame, metres, z up.

- Table top at z = 0.75 m, spanning x from -0.345 to 0.135 m (the edge on the hand's side) and y from -0.30 to 0.30
  m; the table is a block standing on the floor.
- The sheet starts flat at z = 0.7512 m, spanning x from 0 to 0.16 m and y from -0.05 to 0.05 m. The half with x <= 0.08
  m is glued down and never moves; the fold line is at x = 0.08 m (an orange guide line marks it). A fold brings the
  free edge (x = 0.16 m) back over the glued edge (x = 0): the free half rotates by more than 2.6 rad about the fold
  line, upward and over.
- The paper is a passive elastic/plastic sheet: it bends elastically about 0.5 rad beyond its rest shape and then
  yields, so a crease becomes permanent only when the paper is bent well past its current rest shape, and a fold that is
  merely held springs partly back when released. Contact compliance gives it an effective thickness of 0.7 mm.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including waiting for the service.
  At the end you are stopped without warning. Time left: `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`).
  Trust this file: the `time_left_s` in the service's replies starts only at your first request. A call into a
  long-running process can block for its whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 2 CPUs, 10 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`),
  no GPU; the simulator runs in its own container and does not count. Going over a cap can get a process killed (the CPU
  cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: at most 20 (`spec()["budget"]["reset"]`), each a new episode from the same starting state.
- Steps: at most 1,500 control steps (30 s of simulated time) per episode, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
