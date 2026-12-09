# DexHand · Unfold a folding sweater dryer and stand it on its legs (privileged)

## Task
Set up the folding sweater dryer on the kitchen counter with the dexterous hand.

## Goal
Success: the two halves are opened flat and all four legs are open; the rack stands upright on its four feet with no
other part on the counter; then the right hand has let go and the rack stands still for a second. A replay ends as soon
as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The rack is dropped.
- The rack falls below the counter top, leaves the counter or is lifted far above it.
- The rack touches the floor or the counter cabinet.
- Once standing, the rack falls over or folds back up.
- The left hand or the left arm touches the rack.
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
Gento Luna V3.0 (a wheeled base, two arms and a dexterous hand on each), at a kitchen counter (DexHand, MuJoCo). The
scene is one fixed instance. You have the full simulator to develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("drying_rack_unfold")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("drying_rack_unfold", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names          # selected hand, row width and exact row order
s.hold_action()                                 # current motor targets
s.model.actuator_ctrlrange                      # native target limits
s.model, s.data                                 # privileged MuJoCo model and state
s.features()                                    # fold and leg angles, tilt, foot/hand contacts, rack speeds, stage
s.status()                                      # success, done, reason, steps, stage (0-3), total_stages
s.step(row)                                     # ten 2 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)                   # save and restore the full episode state (search, planning)
s.render_frame("overview")                      # RGB uint8 (480, 640, 3); also "side", "closeup"
s.reset()                                       # exact frozen reset
s.replay(actions)                               # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
The world frame has z up; lengths are in metres and angles in radians.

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

Every target must lie within `s.model.actuator_ctrlrange`. At the start Luna stands at the counter's -y side, its
chassis centre at (0.62, -0.87) m with heading 135 degrees (facing -x, +y), knees slightly bent; the right hand's mount
(the `wrist_stage` frame) is at (0.62, -0.30, 1.20) m, 0.45 m above the counter, palm down with the fingers along +x and
the thumb toward +y, fingers open, and the left arm is parked. The frozen start row of each hand is in `task.json`
(`initial_targets`). The right hand does the task; the left arm stays parked beside the body (its targets are part of
every row).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. Both hand
models sit on Luna's two wrist flanges the same way, and both start from the same robot targets.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Lifting, turning and releasing the rack require physical contact; the
base, legs, torso, head, arms and the other hand are bodies of the scene like any other. The controller runs at 50 Hz,
with ten 2 ms physics substeps.

In the checks, "the hand" is the right hand (the `wrist_stage` frame and its fingers); Luna's body and arms are other
bodies: a rack touching only them touches neither the counter nor the hand (the parked left arm and hand must not touch
it at all), and the released rack must be untouched by the right hand.

### Scene
The rack is a folding sweater dryer: two rectangular frame halves (each 0.33 m x 0.65 m, 0.205 kg, tube rims, end poles
and corner housings; the woven net between the rims is drawn only and has no collision) joined by a passive pole hinge
on the two side rims (`fold_hinge`: 0 rad = open flat, pi rad = folded; damping 0.001 N m s/rad, dry friction 0.0005 N
m). Each half carries two offset legs (0.025 kg, 0.098 m long, ball foot) on passive hinges `fixed_leg_l_hinge`,
`fixed_leg_r_hinge`, `moving_leg_l_hinge`, `moving_leg_r_hinge` (0 rad = folded flat against the frame, 1.745 rad = 100
degrees = open stop; damping 0.03 N m s/rad, dry friction 0.003 N m). There is no latch: an open leg stays open because
its stop is 10 degrees past vertical, so the weight of the standing rack presses it onto the stop. The rack is a free
body of 0.51 kg. It starts fully folded and stored underside up on the counter (the legs of both halves are sandwiched
between them). The counter top is at z = 0.75 m and spans x in [-0.13, 1.37] m, y in [-0.48, 0.48] m; the folded rack
lies near (0.30, 0.0). Geometry, masses and contact parameters are in `/opt/tools/scene.py` and `/opt/tools/task.json`.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the simulator's start-up.
  At the end you are stopped without warning and only what is in `/app/output/` at that moment is graded. Time left:
  `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`). A call into a long-running process can block for its
  whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 2 CPUs, 7 GiB memory, 2048 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`), no
  GPU. Going over a cap can get a process killed (the CPU cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: as many as you like (`s.reset()`).
