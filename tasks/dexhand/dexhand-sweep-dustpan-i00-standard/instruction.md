# DexHand · Sweep debris into a held dustpan (standard)

## Task
Sweep all six pieces of debris on the floor into the dustpan and lift the loaded pan.

## Goal
Success: every one of the six pieces has been touched by the broom's bristles; all six lie on the pan floor, touching
the pan; the pan is held up off the floor; and everything is still for a second.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- A piece leaves the floor work area.
- Any part of the robot touches a piece (sweep with the broom only).
- After the short settling period at the start, a tool slips in its hand or falls out of it.
- A tool is pressed by any robot part other than its own hand.
- Two parts of the robot touch each other, other than two parts of the same hand.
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
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, over a floor (DexHand,
MuJoCo).
The robot runs as a service you reach through its client or its MCP tools, as if it were real hardware.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py`:
```python
from rcb_client import Robot
r = Robot()
spec = r.spec()
spec["hand"], spec["action_types"]["joint_position"]["layout"]
obs = r.get_obs(cameras=["work"], depth=True)
obs.last["work"]               # RGB uint8 (480, 640, 3)
obs.last_depth["work"]         # z-depth in metres
q = obs.group("joint_pos", now=True)
res = r.submit("joint_position", rows, dt=0.0005, interpolate="hold", video="none")
r.fk(q)                        # robot-link forward kinematics; no physics is stepped
r.status()
# a new episode: POST /reset, or the MCP tool `reset` (this client has no reset() call)
```
The client sends rows as float32. Requests return at most 1,000 camera images; ask for fewer cameras or a lower
`video_fps` for long chunks. `hold(s)` holds the current targets and records those steps; `get_obs()` only observes.
Forward kinematics covers the robot's own links; no IK primitive is supplied. If the service connection fails, call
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
`rows` is `(T, D)` in `spec["action_types"]["joint_position"]["layout"]` order. `dt` must be a multiple of
`1 / spec["control_hz"]` (0.0005 s), at most 0.5 s; a chunk covers at most `spec["max_chunk_s"]` seconds. `hold` keeps
each row for `dt`; `linear` interpolates from the previous target. Targets are clipped to the published joint limits and
clipping is reported.

Gento Luna V3.0's 25 targets come first (`base_x, base_y` in metres and `base_yaw` in radians: the chassis centre's
world position and heading; `Leg_J1_Joint` .. `Leg_J6_Joint`; `Head_J1_joint` yaw, `Head_J2_Joint` pitch; `Arm_L1_Joint`
.. `Arm_L7_Joint`, `Arm_R1_Joint` .. `Arm_R7_Joint`, radians), then the left hand's and the right hand's finger targets
in radians. `D` is 69 for `sharpa` (22 + 22 Sharpa Wave finger joints `l_hand_thumb_CMC_FE` ... `r_hand_pinky_DIP`) and
65 for `wuji` (20 + 20 Wuji Hand 2.2 finger joints `l_wuji_l_THJ0 ... l_wuji_l_LFJ3`, `r_wuji_r_THJ0 ... r_wuji_r_LFJ3`:
thumb CMC flexion, CMC abduction, MCP, IP, then index/middle/ring/pinky MCP flexion, MCP abduction, PIP, DIP). The base
is a position servo (force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s). At the start the robot
stands beside the work area with its chassis centre at (base_x, base_y) = (0.056, -0.036) m, base_yaw = 0 (facing +x,
toward the debris), legs slightly bent with the torso upright (`Leg_J2_Joint` .. `Leg_J4_Joint` = 0.3, -0.6, 0.3) and
the head turned toward the floor in front of it. The right hand holds the broom with its palm (`r_hand_palm`) at (0.464,
-0.383, 0.843) m; the left hand holds the dustpan with its palm (`l_hand_palm`) at (0.648, 0.311, 0.914) m; the broom's
head and the pan's ramp rest on the floor.

### Observations
You receive camera RGB, optional calibrated depth, and the robot's own joint positions, velocities, actuator efforts,
both palm poses (`l_hand_palm`, `r_hand_palm`) and current targets. Object poses, contacts are not published. Cameras
are overview, work (the floor area and the pan), pan and side, 640 x 480, fixed in the world. Measured poses use WXYZ
quaternions; world z is up, metres, the floor the plane z = -0.10 m.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both, and one hand is used per episode. The service runs the hand that
`DEXHAND_HAND` names on the sim service (default `sharpa`); you cannot switch it during an episode. The hand in use is
`spec()["hand"]`; `spec()["action_types"]["joint_position"]` gives the row width (`69` for `sharpa`, `65` for `wuji`)
and the exact order. This task uses two hands of one model, one on each of Luna's arms: Sharpa Wave (default) or Wuji
Hand 2.2. With Wuji the start differs only in the finger joints and the motor targets: both Wuji hands start closed on
the same broom and dustpan (the robot, tool, debris and bristle coordinates are those of the Sharpa start; Luna's
targets differ by a few milliradians so that it holds the same pose with the other hands), and the targets at the start
keeps them.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. The left hand holds the dustpan by its handle; the right hand holds the
broom by its shaft. The broom, the dustpan and the debris move only through contact and gravity. In the checks "the
robot" is Luna (base, legs, torso, head, arms) and both hands; the wheels stand on the floor. At the start the current
targets keep both tools in the hands; the first 1.2 s are a settling period in which the grip is not yet judged. The
simulator integrates at 0.5 ms and every action row is one physics step, so rows are a 2000 Hz control. The service
simulates slower than real time (several seconds of CPU per simulated second).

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
- Steps: at most 160,000 rows (one per 0.5 ms physics step, 80 s of simulated time) per episode, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
