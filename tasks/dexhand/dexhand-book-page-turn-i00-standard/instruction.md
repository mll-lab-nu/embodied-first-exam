# DexHand · Turn one page of a board book (standard)

## Task
Turn one page of the board book lying open on the desk in front of the robot.

## Goal
Success: the next right-hand page is turned over and laid on the left-hand stack, so that the book shows pages 6 and 7
instead of 4 and 5; every other page and both covers stay as they started, no part of the robot touches the book, and
the turned page lies still for a second.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The book is shoved, lifted or turned on the desk.
- A second page turns.
- A cover swings up (the book closing).
- A part of the book drops below the desk top.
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
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm (both arms may be used), at a
desk (DexHand, MuJoCo). The robot runs as a service you reach through its client or its MCP tools, as if it were real
hardware.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py`:
```python
from rcb_client import Robot
r = Robot()
spec = r.spec()
spec["hand"]                   # "sharpa" or "wuji"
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
and records those steps. `get_obs()` only observes the current state. Forward kinematics uses only the robot's own
links; no IK primitive is supplied. If the service connection fails, call `r.wait_ready()` and inspect
`r.status()` before continuing. Crash recovery resumes the same journaled episode, without a reset, and the wall-clock
budget keeps running.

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
gripper opening. The robot stands on the desk's -x side, its wheels on the floor at z = -0.10 m: base centre at (-0.075, -0.172) m facing
30 degrees from +x toward +y (`base_yaw` 0.524 rad), legs folded low with the torso upright (`Leg_J2_Joint` ..
`Leg_J4_Joint` = 0.92, -1.76, 0.84). The right hand starts palm up beside the book (frame `wrist_stage` at (0.47, -0.44,
0.93) m); the left hand hangs beside the chassis, fingers pointing down (frame `left_hand_mount` at (0.00, 0.22, 0.42)
m). Both arms and both hands may be used.

### Observations
You receive camera RGB, optional calibrated depth, and the robot's own joint positions, velocities, actuator efforts,
the right hand frame's (`wrist_stage`) pose and current targets. Quaternions in measured poses use WXYZ; world z is up and the desk top is at z = 0.78 m.
Cameras are overview, closeup, front and top, at 640 x 480.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both, and one hand is used per episode. The service runs the hand that
`DEXHAND_HAND` names on the sim service (default `sharpa`); you cannot switch it during an episode. The hand in use is
`spec()["hand"]`; `spec()["action_types"]["joint_position"]` gives the row width (`69` for `sharpa`, `65` for `wuji`)
and the exact order.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Lifting, carrying and laying the page down require physical contact; the
base, legs, torso, head and arms are bodies of the scene like any other. The controller runs at 50 Hz, with ten 2 ms
physics substeps. The book is not attached to anything: it rests on the desk under gravity and friction, and a push on
its pages moves it unless something holds it.

In the checks, "the robot" is all of Luna (base, legs, torso, head, arms) and both hands: no part of it may touch
the book when the page is laid.

The frozen start row of each hand variant (robot targets and finger targets) is the robot's `joint_target`
proprioception right after a reset.

### Scene
World frame: z up, metres and radians; the robot starts on the desk's -x side, +y to its left. The desk top is the
plane z = 0.78 m (desk x in [0.22, 0.82] m, y in [-0.26, 0.26] m). The board book lies open on the desk as one free body
(`book_spine`, nothing anchors it): its spine runs along the world x axis through y = 0, from x = 0.434 to x = 0.586
(centre x = 0.51). Every board is a 0.1524 m x 0.1524 m (6 x 6 in), 1.2 mm thick laminated board of 16 g; the right-hand
boards extend from the spine toward -y (the robot's right; fore-edge at y = -0.152), the left-hand boards toward +y
(fore-edge at y = +0.152). Boards hinge at the spine about the world x axis (`<board>_binding`, passive friction 0.002 N
m and damping 0.006 N m s/rad) on a small vertical binding compliance (`<board>_binding_compliance`, 200 N/m).
Hinge-root heights above the desk top: leaf 0 2.0 mm, leaf 1 3.4 mm (left stack, leaf 1 on top), leaf 2 9.0 mm, leaf 3
7.6 mm, leaf 4 6.2 mm, leaf 5 4.8 mm, leaf 6 3.4 mm, leaf 7 2.0 mm (right stack, leaf 2 on top), both covers 0.6 mm.
Every board lies flat on its stack, 0.2 mm above the board below it: the top board's fore-edge face (1.2 mm tall, at y =
-0.152, top at z = 0.7884) sits directly above leaf 3's. Covers are glued to the spine (hinge spring 0.5 N m/rad). Leaf
hinge angles are measured from the flat right-hand position for right-hand boards (0 = flat right, pi = flat left) and
from the flat left-hand position for left-hand boards (negative = lifted toward the right). At the start the right hand
(frame `wrist_stage` / `right_hand_C_MC`, palm up, index straight) is at about (0.47, -0.44, 0.93) and the left hand
(frame `left_hand_mount`) hangs beside Luna's chassis at about (0.00, 0.22, 0.42).

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including waiting for the service.
  At the end you are stopped without warning. Time left: `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`).
  Trust this file: the `time_left_s` in the service's replies starts only at your first request. A call into a
  long-running process can block for its whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 2 CPUs, 4 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`), no
  GPU; the simulator runs in its own container and does not count. Going over a cap can get a process killed (the CPU
  cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: at most 20 (`spec()["budget"]["reset"]`), each a new episode from the same starting state.
- Steps: at most 3,000 control steps (60 s of simulated time) per episode, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
