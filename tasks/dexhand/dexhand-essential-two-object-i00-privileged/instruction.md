# DexHand · Independent walnut rotation and selective release (privileged)

## Task
Keep the wrist still. Holding walnut A in the fingers, turn it a quarter turn so that its top moves toward the
fingertips, turn it back, then drop only A so it comes to rest near the middle of the catch tray. Keep walnut B held in
the hand, unmoved and unturned, the whole time, and never let the two walnuts touch.

## Goal
Success: in this order, walnut A is turned a quarter turn with its top moving toward the fingertips and then back to how
it started, held by the fingers and resting on nothing else; A is then let go into the catch tray and comes to rest on
the tray floor near its middle while the fingers still hold B; everything is still at the end. Walnut B stays where it
started and the two walnuts never touch. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- Walnut A drops toward the table or lands outside the tray.
- Before it is let go, A moves away from its place in the hand or rests on anything.
- Walnut B slips, turns, rests on anything or leaves the fingers.
- The two walnuts touch.
- The fingers squeeze hard, or a walnut is jerked violently.
- The palm moves.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` and `/app/output/gen.py`, the script that produced it. The archive holds a
numeric `actions` array of shape `(T, 69)` for Sharpa or `(T, 65)` for Wuji (at most 50,000 rows) and the `hand` it was
made for, as written by `s.save_trajectory`. An archive without `hand` is replayed as Sharpa. Each row is one control
step: the 25 Gento Luna V3.0 targets (locked at the start pose), then the left and the right hand's finger targets, in
`s.actuator_names` order. NaN, infinity, object arrays and malformed or oversized trajectories are rejected. Save it
compressed with `numpy.savez_compressed` (`s.save_trajectory` does this). An archive larger than 64 MB is rejected. Save
a valid one early and overwrite it when you have a better one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (wheeled base, two arms, a dexterous hand on each), locked in place at a bench, its right hand holding
two walnuts, A and B, above a catch tray (DexHand, MuJoCo). The scene is one fixed instance. You have the full simulator
to develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("essential_two_object")      # or Session("essential_two_object", hand="wuji")
s.hand, s.action_dim          # "sharpa", 69 (or "wuji", 65)
s.actuator_names              # action order; s.joint_names: the joint each target drives
s.state()                     # privileged qpos, qvel, ctrl, object poses and checker features
s.status()                    # success, done, reason, steps, stage, total_stages, state_sha
s.render_frame("overview")    # uint8 RGB 480 x 640; cameras: s.cameras()
s.reset()                     # exact frozen reset; unlimited during development
s.step(row)                   # execute one position-target row
s.save_trajectory(actions, "/app/output/trajectory.npz")
s.replay(actions)             # reset, execute rows and check the task
```
Robot targets are joint positions (base x / y in metres in the world frame, z up; every other target in radians); finger
position targets are in radians.

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x,
base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a
holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint`
(legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint`
(pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets
follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `left_thumb_CMC_FE` ... `left_pinky_DIP`, 22
  right ones `right_thumb_CMC_FE` ... `right_pinky_DIP` (per hand: `thumb_CMC_FE, thumb_CMC_AA, thumb_MCP_FE,
  thumb_MCP_AA, thumb_IP`, `<index|middle|ring>_MCP_FE, _MCP_AA, _PIP, _DIP`, `pinky_CMC, _MCP_FE, _MCP_AA, _PIP, _DIP`).
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3` (per hand: thumb CMC flexion, CMC abduction, MCP, IP, then
  `FFJ0..3`, `MFJ0..3`, `RFJ0..3`, `LFJ0..3` for index, middle, ring, pinky: MCP flexion, MCP abduction, PIP, DIP).

Every target must lie within `s.model.actuator_ctrlrange`. The robot stands, legs bent and torso upright, with its base
centre at x = -0.78 m, y = 0.40 m, heading 0 deg (facing +x); its right hand holds the start pose of the task, the left
arm is parked beside the body. The 25 robot targets of each hand's start are in `catalog.json`
(`parameters.luna_robot`); after `s.reset()` the current targets (`s.state()` `ctrl`) are the start row. Only the
fingers move: the 25 robot targets are locked (see Robot).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. Both hand
models hang the same way on Luna's arm flanges, and the right hand's frame starts at the same pose for both; the left
arm carries the same hand model, parked beside the body. Each hand starts from its own finger pose (Wuji:
`wuji_reset.json`), with the object held as at the Sharpa start.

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
targets before physics runs. A row that changes them otherwise is refused. Use the declared targets (`catalog.json`
`parameters.luna_robot`) rather than copying measured joint positions. Only the finger targets may change; the right
hand does the task and the left hand stays open and parked. In the checks, "the hand" is the right hand; Luna's body,
its arms and the parked left hand are other bodies. Objects have no actuators, scripted motion or grasp attachments;
they move through contact and normal gravity.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the simulator's start-up.
  At the end you are stopped without warning and only what is in `/app/output/` at that moment is graded. Time left:
  `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`). A call into a long-running process can block for its
  whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 2 CPUs, 7 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`), no
  GPU. Going over a cap can get a process killed (the CPU cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: as many as you like (`s.reset()`).
