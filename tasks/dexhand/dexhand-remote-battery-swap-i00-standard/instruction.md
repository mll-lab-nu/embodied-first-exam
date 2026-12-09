# DexHand · Replace the battery of a TV remote (standard)

## Task
Replace the battery of a TV remote that lies on the table.

## Goal
Success: in this order, the battery door is unlatched by pressing its thumb tab down and slid well open; the old gray
cell is moved out of the compartment onto the tray floor; the new green cell is laid in the compartment slot with its +
end at the gold contact; the door is slid shut and latched; then the hand is off everything, and everything stays in
place and still for a second.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- A cell, the door, the remote or the tray falls below the table top, leaves the work area or touches the floor.
- The remote or the tray slides or tilts.
- The gray cell touches the table top.
- The green cell touches the table top again after it has been lifted.
- A cell drops (catching it later does not undo it).
- The parked left arm or the left hand touches the remote, its door, the tray or a cell.
- The physics becomes unstable.

Each step of the Goal before the last one counts at the moment it happens.

When you are done, send `/finish` to end the episode and get it graded. Everything else is judged on the state at that
point.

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
Gento Luna V3.0 (a wheeled two-arm robot) with a dexterous hand on each arm, at a table (DexHand, MuJoCo). The robot
runs as a service you reach through its client or its MCP tools, as if it were real hardware.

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
links; no IK primitive is supplied. If the service connection fails, call `r.wait_ready()` and inspect `r.status()`
before continuing. Crash recovery resumes the same journaled episode, without a reset, and the wall-clock budget keeps
running.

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
gripper opening; one row is one 50 Hz control (ten 2 ms physics substeps). The robot stands behind the table's edge at
x = -0.25: base centre at (-0.60, -0.08) m facing +x (`base_yaw` 0), legs straight and torso upright (all six leg joints
at 0), the right hand at its start pose (frame `wrist_stage` at (-0.10, -0.08, 0.50) m: open, palm down, fingers
pointing forward and down, above the table near the robot) and the left arm parked. The right hand does the task;
the left arm stays parked beside the body with the left hand open (its targets are part of every row).

### Observations
You receive camera RGB, optional calibrated depth, and the robot's own joint positions, velocities, actuator efforts,
the right hand frame's (`wrist_stage`) pose and current targets; object poses, contacts are not published; the service
reports only whether the episode ended (`done`, with its reason). Quaternions in measured poses use WXYZ; world z is up
and the table top is at z = 0.30 m. Cameras are overview, closeup and top, at 640 x 480.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators per hand; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators per hand); the task is the same for both, and one hand model is used per episode. The service runs the hand
that `DEXHAND_HAND` names on the sim service (default `sharpa`); you cannot switch it during an episode. The hand in use
is `spec()["hand"]`; `spec()["action_types"]["joint_position"]` gives the row width (`69` for `sharpa`, `65` for `wuji`)
and the exact order. Both hand models sit on the same Luna V3.0 arms with the same mount and the same 25 robot start
targets, so the right hand starts at the same pose with either model.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Grasping, carrying and releasing require physical contact; the base,
legs, torso, head, arms and the other hand are bodies of the scene like any other. The controller runs at 50 Hz, with
ten 2 ms physics substeps.

The right hand's frame `wrist_stage` (the hand mount; the tcp the service reports) has no targets of its own: the hand
moves with the arm, the torso and the base. In the checks "the hand" is any part of the robot; the parked left arm and
hand must not touch the remote, its door, the tray or a cell.

### Scene
World frame: z up, metres and radians; the table top is at z = 0.30 m (the floor is at z = -0.55 m). The remote lies
flat at (0.0, 0.0, 0.32) with its long axis along world x; it is a free rigid body of 0.35 kg (a weighted handset) on
four rubber feet (shell 160 x 64 mm, battery cavity 94 x 52 mm). Its battery door slides along the remote's -x direction
on a passive slide joint (travel 0 to 0.085 m, end stops at both ends, damping 0.1 N s/m, 0.08 N friction loss) and is
latched shut: a spring-loaded thumb tab on the door (18 x 18 mm, 3 mm proud of the door, a passive slide joint pressing
down 0 to 5 mm against a 120 N/m spring) carries a hook that sits just in front of a fixed latch stop at the remote's
rear end while the door is shut. The door opens only while the tab is pressed far enough (about 2.9 to 4.5 mm) for the
hook to pass under the stop; it re-latches when it is slid fully shut and the tab is released. Under the door is a
one-cell compartment: the slot centre is at (-0.020, 0.0, -0.00244) m in the remote frame, the gray cell lies there on
two low cradle ribs with its + end toward the gold contact at the slot's +x end (the silver - contact is at the -x end;
3 mm end play). The green replacement cell (a 23 g rigid cylinder, radius 7 mm, 49 mm long, like the gray one) lies on
the table at (0.115, -0.110, 0.307) with its + end pointing 20 degrees clockwise from world +x (seen from above). The
receiving tray (free rigid body, inner 74 x 64 mm, 18 mm walls) stands at (0.16, 0.10, 0.303). Modelling scope: the
compartment holds one cell; the source's compressible negative spring is not modelled (the terminals are fixed); there
is no electrical simulation. All objects move only through contact and these passive joints.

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
- Steps: at most 6,000 control steps (120 s of simulated time) per episode, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
