# DexHand · Independent walnut rotation and selective release (standard)

## Task
Keep the wrist still. Holding walnut A in the fingers, turn it a quarter turn so that its top moves toward the
fingertips, turn it back, then drop only A so it comes to rest near the middle of the catch tray. Keep walnut B held in
the hand, unmoved and unturned, the whole time, and never let the two walnuts touch.

## Goal
Success: in this order, walnut A is turned a quarter turn with its top moving toward the fingertips and then back to how
it started, held by the fingers and resting on nothing else; A is then let go into the catch tray and comes to rest on
the tray floor near its middle while the fingers still hold B; everything is still at the end. Walnut B stays where it
started and the two walnuts never touch.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- Walnut A drops toward the table or lands outside the tray.
- Before it is let go, A moves away from its place in the hand or rests on anything.
- Walnut B slips, turns, rests on anything or leaves the fingers.
- The two walnuts touch.
- The fingers squeeze hard, or a walnut is jerked violently.
- The palm moves.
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
Gento Luna V3.0 (wheeled base, two arms, a dexterous hand on each), locked in place at a bench, its right hand holding
two walnuts, A and B, above a catch tray (DexHand, MuJoCo). The robot runs as a service you reach through its client or
its MCP tools, as if it were real hardware.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py`:
```python
from rcb_client import Robot
r = Robot()
spec = r.spec()
obs = r.get_obs(cameras=["overview", "inhand_top"], depth=True)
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
(`base_x, base_y` in metres and `base_yaw` in radians: the chassis centre's world position and heading; `Leg_J1_Joint` ..
`Leg_J6_Joint`; `Head_J1_joint` yaw, `Head_J2_Joint` pitch; `Arm_L1_Joint` .. `Arm_L7_Joint`, `Arm_R1_Joint` ..
`Arm_R7_Joint`, radians), then the left hand's and the right hand's finger targets in radians. `D` is 69 for `sharpa`
(22 + 22 Sharpa Wave finger joints `left_thumb_CMC_FE` ... `right_pinky_DIP`) and 65 for `wuji` (20 + 20 Wuji Hand 2.2
finger joints `l_wuji_l_THJ0..3` ... `r_wuji_r_LFJ0..3`). Actuator targets are clipped to the published joint limits
and clipping is reported. `dt` must be a multiple of 0.02 s, between 0.02 and 0.5 s; a chunk covers at most 10 s. Hold
interpolation holds each row for `dt`; linear interpolation starts from the previous target. The robot has no scalar
gripper opening.

Per hand, Sharpa finger order: `thumb_CMC_FE, thumb_CMC_AA, thumb_MCP_FE, thumb_MCP_AA, thumb_IP`,
`<index|middle|ring>_MCP_FE, _MCP_AA, _PIP, _DIP` and `pinky_CMC, _MCP_FE, _MCP_AA, _PIP, _DIP` (prefix `left_` /
`right_`); Wuji: `THJ0..3` (thumb CMC flexion, CMC abduction, MCP, IP) and `FFJ0..3`, `MFJ0..3`, `RFJ0..3`, `LFJ0..3`
(index, middle, ring, pinky: MCP flexion, MCP abduction, PIP, DIP; prefix `l_wuji_l_` / `r_wuji_r_`).

The robot stands, legs bent and torso upright, with its base centre at x = -0.78 m, y = 0.40 m, heading 0 deg (facing
+x); its right hand holds the start pose of the task, the left arm is parked beside the body. Only the fingers move: the
25 robot targets are locked (see Robot).

### Observations
You receive camera RGB, optional calibrated depth, and the robot's own joint positions, velocities, actuator efforts,
hand-mount (tcp) pose and current targets. Quaternions in measured poses use WXYZ; world z is up. Cameras are overview,
side, palm (behind the hand), and two close-ups of the held object, `inhand_top` (from above the palm) and `inhand_side`
(from the thumb side), at 640 x 480; the default is overview and inhand_top. No object state is published: the close-ups
(with depth and their calibration) are how you see the object in the hand.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both, and one hand is used per episode. The service runs the hand that
`DEXHAND_HAND` names on the sim service (default `sharpa`); you cannot switch it during an episode. The hand in use is
`spec()["hand"]`; `spec()["action_types"]["joint_position"]` gives the row width (`69` for `sharpa`, `65` for `wuji`)
and the exact order. Both hand models hang the same way on Luna's arm flanges, and the right hand's frame starts at the
same pose for both; the left arm carries the same hand model, parked beside the body. Each hand starts from its own
finger pose (Wuji: `wuji_reset.json`), with the object held as at the Sharpa start.

### Robot
Palm-local axes belong to a frame fixed to the palm; with the wrist locked it is aligned with the world axes: +X points
from the wrist toward the fingertips (world +x), +Y points across the palm from the thumb side toward the little-finger
side (world +y), and +Z points out of the palm, which faces up (world +z). In the simulator it has the orientation of
the `wrist_stage` body (the identity quaternion while the wrist is locked), not that of the palm link `right_hand_C_MC`,
whose own axes are rotated relative to it. A turn about a palm-local axis is about that palm-fixed axis (it does not
turn with the object), and a positive angle follows the right-hand rule: counterclockwise when seen from the positive
end of the axis looking back toward the palm. So +90 degrees about Y carries the side of walnut A that faces up toward
the fingertips.

Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
dexterous hand of the run (see Hands) on each arm's flange (the hand's mount face on the bracket, the wrist camera
behind the back of the hand). Every joint is position actuated in the physics engine under the official effort limits,
with gravity compensation of the robot and the hands. The five fingers are thumb, index, middle, ring and pinky. The
controller runs at 50 Hz, with ten 2 ms physics substeps.

This is a fixed-wrist essential dexterity task: it tests the fingers only. The robot stands at its start pose with base,
legs, head and both arms locked by native joint constraints. Every row must repeat the 25 robot targets of the start row
exactly; if float32 rounding on the wire changes them slightly, that is accepted: they are set back to the exact fixed
targets before physics runs. A row that changes them otherwise is refused. Use the start's declared targets (the
`joint_target` group after a reset) rather than copying measured joint positions. Only the finger targets may change;
the right hand does the task and the left hand stays open and parked. In the checks, "the hand" is the right hand;
Luna's body, its arms and the parked left hand are other bodies. Objects have no actuators, scripted motion or grasp
attachments; they move through contact and normal gravity.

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
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
