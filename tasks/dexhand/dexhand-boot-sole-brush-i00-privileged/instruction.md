# DexHand · Brush the debris off a boot sole (privileged)

## Task
Brush all six soil clods off the upward-facing sole of the boot into the collection tray.

## Goal
Success: in this order, the brush's bristles sweep the boot while the hand holds the brush off the counter; all six
clods land in the tray, however they leave the sole; then the brush is drawn back from the sole, touching neither the
boot nor a clod, and the clods lie still in the tray for a second. A replay ends as soon as the task is done; later rows
are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The boot moves or tilts.
- A clod touches the counter or the floor, falls below the counter top or leaves the work area.
- Any part of the right hand touches a clod (brush the clods; do not pick them).
- The brush touches the floor, the tray or the rack, falls below the counter top or leaves the work area.
- The brush is let go in the air.
- Any part of the robot other than its right hand (Luna's base, legs, torso, head, either arm, the parked left hand)
  touches anything, the robot itself included; the wheels standing on the floor do not count.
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
Gento Luna V3.0 (a wheeled two-arm robot) with a dexterous hand on each arm, at a counter (DexHand, MuJoCo). The scene is one fixed instance. You have the full simulator to develop
with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("boot_sole_brush")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("boot_sole_brush", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names       # selected hand, row width and exact row order
s.hold_action()                              # current motor targets
s.model.actuator_ctrlrange                   # native target limits
s.model, s.data                              # privileged MuJoCo model and state
s.status()                                   # success, done, reason, steps, stage, clods in tray/brushed, features
s.step(row)                                  # ten 2 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)                # save / restore the full physics and task state
s.render_frame("overview")                   # RGB uint8 (480, 640, 3); also "closeup" and "side"
s.reset()                                    # exact frozen reset
s.replay(actions)                            # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
You may read the full simulator state (`s.model`, `s.data`); `task.json` has the frozen geometry and the clod start
poses. The world frame has z up; lengths are in metres and angles in radians. The counter top is at z = 0.886 m; the
brush starts bristles-down on the counter at (0.68, -0.28); the boot's sole plane is at about z = 1.292 m with the toe
towards -x and the sole centre at (0.53, 0.10); the clod start poses are in `task.json`.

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

Every target must lie within `s.model.actuator_ctrlrange`. The robot stands at the counter's -y side: base centre at (0.197, -0.881) m, `base_yaw` 1.047 rad (60 degrees from
+x toward +y), legs bent, torso upright (`Leg_J2_Joint` .. `Leg_J4_Joint` = 0.5, -1.2, 0.7), the right hand at its
start pose (frame `wrist_stage` at (0.68, -0.35, 1.10) m: open, palm down, fingers pointing +y, above the brush) and
the left arm parked. The frozen start row of each hand is in
`task.json` (`initial_targets`).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators per hand; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators per hand); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. Both hand models sit on the same Luna V3.0 arms with the same mount, and the right hand starts at the same
pose with either model.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Grasping, carrying, brushing and releasing require physical contact. The
controller runs at 50 Hz, with ten 2 ms physics substeps. The frozen reset lets the boot, the clods, the brush and the
robot settle for 0.5 s before control 1.

The right hand's frame `wrist_stage` (the hand mount; fingers along its +z, palm normal +x, thumb +y) has no targets of
its own: the hand moves with the arm, the torso and the base. The task is done by the right hand alone; the left arm
stays parked beside the body with the left hand open (its targets are part of every row), and no other part of the
robot may touch anything.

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
