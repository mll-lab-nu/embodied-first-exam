# DexHand · Align and staple three paper sheets (privileged)

## Task
Square up the 3 loose A5 sheets and staple them together at a corner with the desk stapler, then let go.

## Goal
Success: in this order, the three sheets are squared up and stacked in order; the stack sits in the stapler's throat
with the staple point near one of its corners, inside every sheet; the stapler head is pressed all the way down onto the
top sheet; then the head is back up, no part of the robot touches the sheets or the stapler, and the sheets are still
for a second. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- A sheet drops below the desk top, or leaves the desk or the work area.
- A sheet or the stapler touches the floor or a desk leg, or is dropped.
- The stapler is pushed away or tipped.
- Luna's base, legs, torso, head or an arm touches anything but the robot itself or the floor (the desk, the stapler or
  a sheet).
- The left hand or the left arm touches a sheet or the stapler.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` with a finite numeric `actions` array of shape `(T, 69)` for `sharpa` or
`(T, 65)` for `wuji`, at most 6000 rows, plus the `hand` member (`s.save_trajectory` writes both), and
`/app/output/gen.py`, the script that produced it. Save it compressed with `numpy.savez_compressed` (`s.save_trajectory`
does this). An archive larger than 64 MB is rejected. Save a valid one early and overwrite it when you have a better
one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled two-arm robot) with a dexterous hand on each arm, at a desk (DexHand, MuJoCo). The scene is
one fixed instance. You have the full simulator to develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("paper_staple")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("paper_staple", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names          # selected hand, row width and exact row order
s.hold_action()                                 # current motor targets
s.model.actuator_ctrlrange                      # native target limits
s.model, s.data                                 # privileged MuJoCo model and state
s.features()                                    # corner offsets, staple margins, head angle, contacts, failure details
s.status()                                      # success, done, reason, steps, stage (0-4), total_stages
s.step(row)                                     # ten 2 ms physics substeps; a no-op once the episode is done
s.render_frame("overview")                      # RGB uint8 (480, 640, 3); also "closeup", "throat"
s.reset()                                       # exact frozen reset
s.replay(actions)                               # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
Cameras for `render_frame`: `overview`, `closeup` (stapler and stack) and `throat` (the stapler mouth).

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`):
`base_x, base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets
for a holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` ..
`Leg_J6_Joint` (legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw),
`Head_J2_Joint` (pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The
finger targets follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `left_thumb_CMC_FE` ... `left_pinky_DIP`, 22
  right ones `right_thumb_CMC_FE` ... `right_pinky_DIP`.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

Every target must lie within `s.model.actuator_ctrlrange`. The robot stands beside the desk's -y edge: base centre at
(0.65, -0.72) m facing +y (`base_yaw` 1.571 rad, 90 degrees from +x toward +y), legs bent, torso upright (`Leg_J2_Joint`
.. `Leg_J4_Joint` = 0.5, -1.2, 0.7), the right hand at its start pose (frame `wrist_stage` at (0.80, -0.22, 1.02) m,
above the desk with the fingers pointing down) and the left arm parked. The frozen start row of each hand is in
`task.json` (`initial_targets`). The right hand does the task; the left arm stays parked beside the body with the left
hand open (its targets are part of every row). No inverse kinematics is supplied: `s.model` / `s.data` give the robot's
kinematics (the right hand's frame is the body `wrist_stage`).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators per hand; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators per hand); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment
variable `DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as
the `hand` member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is
rejected. Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order.
Both hand models sit on the same Luna V3.0 arms with the same mount and the same 25 robot start targets, so the right
hand starts at the same pose with either model.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Pushing, pressing and releasing require physical contact; the base, legs,
torso, head, arms and the other hand are bodies of the scene like any other. The controller runs at 50 Hz, with ten 2 ms
physics substeps.

The right hand's frame `wrist_stage` (the hand mount; the tcp the service reports) has no targets of its own: the hand
moves with the arm, the torso and the base. Every robot contact (either hand, Luna's body) counts as hand contact for
the released hold. Luna's base, legs, torso, head and arms must touch nothing but the robot itself and the floor, and
the parked left arm and hand must not touch the sheets or the stapler.

### Scene
World frame.

World frame: z up, metres and radians. The floor is at z = 0. Luna stands on the floor beside the desk's -y edge, base
centre at (0.65, -0.72) facing +y; the right hand's frame `wrist_stage` starts at (0.80, -0.22, 1.02) with the fingers
pointing down. The desk top is at z = 0.78 m and spans x 0.25-0.99 m, y -0.36-0.36 m (friction: paper on paper 0.4,
paper on desk 0.15, paper on the chrome anvil and stop 0.1). The NOVUS B2-style desk stapler is a free body (0.173 kg)
whose base origin is at (0.575, -0.100, 0.783) with its nose toward +x. Its anvil top is at z = 0.795 m; the staple
point (base frame (0.063, 0, 0.012) m) is at (0.638, -0.100, 0.795) in the reset pose. A steel paper stop (insertion
guide) stands behind the anvil: its front face is at base-frame x = 0.0525 m (world x = 0.6275 m) for |y - y_base| <=
0.012 m, z 0.790-0.800 m; a stack whose corner is fed against it puts the staple point about 10.5 mm inside both edges.
The handle with its driver blade turns on one passive hinge about the base-frame y axis at (-0.052, 0, 0.020): return
spring 7.0 N m/rad with 0.115 rad preload against the open stop (0 rad), bottom stop 0.1701 rad (the blade 0.2 mm into a
three-sheet stack lying on the anvil). The handle top is about 6.6 cm above the desk; pressed 8 cm in front of the
hinge, the head needs about 10 N to start moving and about 25 N at the bottom stop. The magazine is rigid with the base.

The three sheets are rigid A5 plates (0.210 x 0.148 m, 0.5 mm thick, 2.5 g each), indexed bottom (0) to top (2). At
reset they rest as a loose, misaligned stack: the bottom sheet's (-x, -y) corner lies on the anvil mouth in front of the
paper stop, its +x edge on the desk; sheets 1 and 2 are shifted 4 mm and 8 mm toward +x. Rest poses (centre; all three
pitched 0.0733 rad about +y, i.e. the -x end raised, yaw 0): sheet 0 (0.7440, -0.0360, 0.7879), sheet 1 (0.7480,
-0.0356, 0.7881), sheet 2 (0.7520, -0.0364, 0.7883); exact values in `task.json` `sheets[i].pose` (position, wxyz
quaternion).

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the simulator's start-up.
  At the end you are stopped without warning and only what is in `/app/output/` at that moment is graded. Time left:
  `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`). A call into a long-running process can block for its
  whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 2 CPUs, 10 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`),
  no GPU. Going over a cap can get a process killed (the CPU cap only slows you down). Usage:
  `/run/rcb-limits/usage.json`.
- Resets: as many as you like (`s.reset()`).
