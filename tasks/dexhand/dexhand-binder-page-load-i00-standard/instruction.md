# DexHand · Load two punched pages into a ring binder (standard)

## Task
Open the rings of the ring binder on the desk, thread both punched pages onto them through their holes, close the rings
and let go.

## Goal
Success: in this order, the rings are opened; with the rings open, both pages are threaded on them, each hole on its own
ring, and lie over the back cover with the hand off them; the rings are closed through every hole; then the hand is off
the pages and the binder, and both pages rest still on the binder for a second.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- A page touches the floor or is dropped.
- A page falls below the desk top or leaves the work area.
- The binder is pushed away or tipped.
- A ring or a finger is pushed through a page (a ring may enter a page only through its hole).
- The left hand or the left arm touches a page or the binder.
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
Gento Luna V3.0 (a wheeled two-arm robot) with a dexterous hand on each arm, at a desk (DexHand, MuJoCo). The robot runs
as a service you reach through its client or its MCP tools, as if it were real hardware.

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
gripper opening. The robot starts beside the desk's +y edge, off its +x corner: base centre at (0.92, 0.70) m facing -y
(`base_yaw` -pi/2), legs bent with the torso leaning 10 degrees forward (`Leg_J2_Joint` ..
`Leg_J4_Joint` = 0.5, -1.2, 0.525), the right hand at its start pose (frame `wrist_stage` at (0.72, 0.00, 1.02) m,
fingers pointing down, palm facing +x) and the left arm parked. The right hand does the task; the left arm stays parked
beside the body with the left hand open (its targets are part of every row).

### Observations
You receive camera RGB, optional calibrated depth, and the robot's own joint positions, velocities, actuator efforts,
the right hand frame's (`wrist_stage`) pose and current targets. Quaternions in measured poses use WXYZ; world z is up
and the desk top is at z = 0.70 m. Cameras are overview, closeup, rings and pages, at 640 x 480.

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
gives way), so watch where the hand really is. Grasping, carrying, inserting and releasing require physical contact; the
base, legs, torso, head, arms and the other hand are bodies of the scene like any other. The controller runs at 50 Hz,
with ten 2 ms physics substeps.

The right hand's frame `wrist_stage` (the hand mount; the tcp the service reports) has no targets of its own: the hand
moves with the arm, the torso and the base. In the checks "the hand" is the right hand (`wrist_stage` and every body
below it); Luna's base, legs, torso, head and arms are other bodies of the scene, and the parked left arm and hand must
not touch a page or the binder.

### Scene
The binder is free on the desk: back cover (with the ring mechanism near its spine edge) towards +x, spine and front
cover on passive hinges towards -x. Its two toggle plates carry the three ring halves on each side; an over-centre
housing spring (a passive spatial tendon) holds them either closed (0 rad) or open (0.60 rad), and the plates and the
two booster paddles are coupled by the binder's internal linkage (passive joint couplings, never attached to the hand).
Pressing a booster paddle down opens the rings; pushing the plates back past the over-centre point (for example by
pressing the raised inner edges of the open plates down) closes them.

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
- Steps: at most 6,000 control steps (120 s of simulated time) per episode, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
