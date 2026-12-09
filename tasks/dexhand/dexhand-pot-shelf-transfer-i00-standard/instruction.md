# DexHand · Place a two-handle pot into a shelf (standard)

## Task
Lift the pot by its two handles with both hands, carry it into the shelf on the left and set it down upright on the
shelf board at the target, then open both hands and move them away.

## Goal
Success: the pot is carried with both hands lifting it, off the worktop and the shelf, for a moment; then it stands
upright on the shelf board at the target (Robot Interface), fully inside the compartment except that its front handle
may stick out a little past the board's front edge, resting on the board alone, with both hands opened and moved a
little away from it, and is still for two seconds.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The pot falls or tips over.
- The pot is dropped.
- The pot leaves the work area.
- The pot touches anything but the two hands, the worktop and the shelf board.
- A robot part touches the furniture, a hand touches the floor, or two robot parts collide.
- A hand presses into the pot.
- A robot joint is pushed past its range.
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
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, at a kitchen worktop
(DexHand, MuJoCo). The robot runs as a service you reach through its client or its MCP tools, as if it were real
hardware.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py`:
```python
from rcb_client import Robot
r = Robot()
spec = r.spec()                    # spec["hand"], spec["action_types"]["joint_position"]["layout"], cameras, limits
obs = r.get_obs(cameras=["overview", "shelf"], depth=True)
obs.last["overview"]               # RGB uint8 (480, 640, 3)
obs.last_depth["overview"]         # z-depth in metres
obs.meta["proprio"]                # named robot measurements
q = obs.group("joint_pos", now=True)
res = r.submit("joint_position", rows, dt=0.002, interpolate="hold", video="none")
r.fk(q)                            # robot-link forward kinematics (both hand frames); no physics is stepped
r.status()
# a new episode: POST /reset, or the MCP tool `reset` (this client has no reset() call)
```
Requests can return RGB frames or mp4, with depth `none`, `last` or `frames`; each call returns at most 1,000 camera
images, counting per-frame depth. Frames are rendered in software, about 0.6 s per camera image, and a call records
`video_fps` frames per simulated second (1 to 50, default 10) whatever `video` returns: lower it for long chunks.
`hold(s)` holds the current targets and records those steps; `get_obs()` only observes. No IK primitive is supplied. If
the service connection fails, call `r.wait_ready()` and inspect `r.status()` before continuing. Crash recovery resumes
the same journaled episode, without a reset, and the wall-clock budget keeps running.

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
`rows` is `(T, D)` in `spec["action_types"]["joint_position"]["layout"]` order. `dt` must be a multiple of 0.002 s,
between 0.002 and 0.5 s; a chunk covers at most 10 s. Hold interpolation holds each row for `dt`; linear interpolation
starts from the previous target. Actuator targets are clipped to the published joint limits and clipping is reported.
The robot has no scalar gripper opening. Each row has one target per actuator; the first 25 are Gento Luna V3.0's
(listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x, base_y`
(metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a holonomic
base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint` (legs and
waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint` (pitch, + =
down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets follow, left
hand first, then the right hand, in radians:

- `sharpa`: 69 values (`D`): 25 robot targets, 22 left Sharpa Wave finger targets `l_hand_thumb_CMC_FE` ...
  `l_hand_pinky_DIP`, 22 right ones `r_hand_thumb_CMC_FE` ... `r_hand_pinky_DIP`.
- `wuji`: 65 values (`D`): 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ...
  `l_wuji_l_LFJ0..3`, 20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

At the start the robot stands at the worktop's -x end, beside the shelf: chassis centre at (base_x, base_y) = (-0.225,
-0.250) m, base_yaw = 0.436 rad (turned 25 degrees from +x toward +y), legs bent with the torso leaning 17 degrees
forward (`Leg_J3_Joint` -0.6, `Leg_J4_Joint` 0.3 rad, the other leg joints 0). Both hands start open beside the pot at
the height of its handles, fingers pointing forward (+x), palms facing the pot and thumbs up: the left hand frame
`l_hand_palm` at (0.473, 0.275, 0.884) m, the right hand frame `r_hand_palm` at (0.473, -0.375, 0.884) m. Both hands do
the task.

### Observations
You receive camera RGB, optional calibrated depth, and the robot's own joint positions, velocities, actuator efforts,
both hand frames' poses (`l_hand_palm`, `r_hand_palm`) and current targets. Cameras are overview, front (looking into
the shelf compartment) and shelf, at 640 x 480.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both, and one hand is used per episode. The service runs the hand that
`DEXHAND_HAND` names on the sim service (default `sharpa`); you cannot switch it during an episode. The hand in use is
`spec()["hand"]`; `spec()["action_types"]["joint_position"]` gives the row width (`69` for `sharpa`, `65` for `wuji`)
and the exact order. Both hand models sit on the same Luna V3.0 arms with the same mount and the same robot start
posture, so both hands start at the same poses with either model.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), and the pot's weight is not compensated, so watch where the hands really are. Lifting, carrying and setting
down the pot require physical contact; the base, legs, torso, head and arms are bodies of the scene like any other.
Every joint's range and effort limit is in `spec()["robot_spec"]`. The pot moves only through contact and gravity.

Control rate: one action row is one 2 ms physics step (500 Hz). A row holds a position target for every actuator,
applied for exactly one physics step.

Each hand's frame (`l_hand_palm`, `r_hand_palm`: the hand's root on its mount) has no targets of its own: the hand moves
with its arm, the torso and the base. In the checks "a hand" is either hand (everything Luna's two D405GA brackets
carry); Luna's own links (base, legs, torso, head, arms, brackets) are other robot parts: they do not count as holding
the pot, and they must not touch it.

### Scene
World frame: metres, radians, seconds; +z up, the floor at z = 0; the worktop lies ahead of the robot's start along +x
and the shelf is to the robot's left (+y); quaternions are wxyz. The worktop top is at z = 0.75; the pot is upright on
it with its base centre at (0.52, -0.05, 0.75) and its two loop handles along the world y axis (handle loops 0.13 to
0.22 m from the pot axis, 0.133 to 0.187 m above the base); the open shelf's board top is at z = 0.79 and spans x from
-0.14 to 1.14 and y from 0.12 to 0.84; the compartment is closed by side walls (inner faces x = -0.14 and x = 1.14), a
back wall (inner face y = 0.84) and a top board (underside z = 1.465), and opens toward -y. The target for the pot's
base centre is (0.46, 0.31, 0.79).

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
- Steps: at most 30,000 rows (one per 2 ms physics step, 60 s of simulated time) per episode, then the episode ends.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
