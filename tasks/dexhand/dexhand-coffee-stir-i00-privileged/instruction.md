# DexHand · Stir milk into a mug of coffee with a teaspoon (privileged)

## Task
Mix the milk into the coffee: stir it six times with the teaspoon, then lay the spoon on the worktop beside the mug.

## Goal
Success: in this order, with the spoon held between the thumb and another finger and its bowl down in the coffee, the
bowl circles the mug six full times (leaving the coffee before the sixth turn starts the count again); then the spoon
lies roughly flat on the worktop, its bowl and handle end at least 0.10 m from the mug's axis and out of the hand, and
spoon and mug are still for a second. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The mug tips, slides or is lifted.
- The spoon touches the floor, or touches the worktop before the six turns are done.
- The spoon is dropped (it cannot be caught again).
- The mug touches the floor.
- The spoon or the mug goes below the worktop, or the spoon leaves the work area.
- A fingertip dips into the coffee.
- Luna's base, legs, torso, head or arms, or the parked left arm or hand, touches the mug, the spoon or the worktop.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` and `/app/output/gen.py`, the script that produced it. The archive holds a
finite numeric `actions` array of shape `(T, 69)` for `sharpa` or `(T, 65)` for `wuji`, at most 3000 rows, plus the
`hand` member; `s.save_trajectory` writes both. Save it compressed with `numpy.savez_compressed` (`s.save_trajectory`
does this). An archive larger than 64 MB is rejected. Save a valid one early and overwrite it when you have a better
one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled two-arm robot) with a dexterous hand on each arm, at a stone worktop (DexHand, MuJoCo). The
scene is one fixed instance. You have the full simulator to
develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("coffee_stir")                      # default hand: DEXHAND_HAND or "sharpa"
s = Session("coffee_stir", hand="wuji")         # explicit hand
s.hand, s.action_dim, s.actuator_names          # selected hand, row width and exact row order
s.hold_action()                                 # current motor targets
s.model.actuator_ctrlrange                      # native target limits
s.model, s.data                                 # privileged MuJoCo model and state
s.features()                                    # bowl position (mug frame), revolutions, contacts, speeds, failure details
s.status()                                      # success, done, reason, steps, stage (completed stages), total_stages
s.step(row)                                     # ten 2 ms physics substeps; a no-op once the episode is done
s.render_frame("overview")                      # RGB uint8 (480, 640, 3); also "closeup", "top"
s.snapshot(), s.restore(snap)                   # save / restore the full simulation and task state
s.reset()                                       # exact frozen reset
s.replay(actions)                               # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
The world frame has z up; lengths are in metres and angles in radians. The worktop top is at z = 0.75 m and the mug axis
at x = 0.48 m, y = 0.015 m; the spoon start pose is `task.json` `spoon_pos` (position, quaternion WXYZ). The right
hand's frame body is `wrist_stage` (the hand mount).

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x,
base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a
holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint`
(legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint`
(pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets
follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `left_thumb_CMC_FE` ... `left_pinky_DIP`, 22
  right ones `right_thumb_CMC_FE` ... `right_pinky_DIP`.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

Every target must lie within `s.model.actuator_ctrlrange`. The robot starts in front of the worktop with its legs
straight (all six leg joints 0) and the left arm parked. With `sharpa` the base centre is at (-0.073, -0.089) m, heading
0.524 rad (30 degrees from +x toward +y), and the right hand holds the spoon upright above the mug (frame `wrist_stage`
at (0.35, -0.02, 1.09) m); with `wuji` the base centre is at (-0.140, 0.015) m facing +x (`base_yaw` 0) and the open
right hand hangs above the mug (frame `wrist_stage` at (0.36, 0.015, 1.05) m). The frozen start state of each hand
(`task.json` `initial_qpos`) and its start row (`initial_targets`) are part of the task. The right hand does the task;
the left arm stays parked beside the body with the left hand open (its targets are part of every row).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order.
Both hand models sit on the same Luna V3.0 arms with the same mount; the two hands start in different postures (see
Actions), so each has its own 25 robot start targets.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand); its wheels stand on the floor at z = -0.1 m. Every joint is position actuated in the physics engine under
the official effort limits, with gravity compensation of the robot and the hands; the arm servos are compliant (about
0.2 s of lag at speed, and a pushed hand gives way), so watch where the hand really is. Stirring and laying the spoon
down require physical contact; the base, legs, torso, head, arms and the other hand are bodies of the scene like any
other. The controller runs at 50 Hz, with ten 2 ms physics substeps.

The right hand's frame `wrist_stage` (the hand mount; the tcp the service reports) has no targets of its own: the hand
moves with the arm, the torso and the base. In the checks "the hand" is the right hand (`wrist_stage` and every body
below it); Luna's base, legs, torso, head and arms are other bodies of the scene and must not touch the mug, the spoon
or the worktop, and neither may the parked left arm and hand.

### Scene
The mug (inner radius 50 mm, 100 mm tall, 8 mm floor), a cream glazed mug with a rounded handle pointing +x, stands on
the stone worktop (top at z = 0.75 m, front edge at x = 0.25 m) with its axis at x = 0.48 m, y = 0.015 m; the coffee
fills it to 64 mm above its base (z = 0.814 m). The teaspoon's start pose is `task.json` `spoon_pos` (position,
quaternion WXYZ). With the Wuji hand the spoon instead starts leaning in the mug (bowl on the mug floor, handle on the
rim) and the open hand hangs about 0.25 m above the mug; the task is the same. Cameras: `overview` (front right of the
mug, wide), `closeup` (front right, close) and `top` (looking down the mug axis).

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
