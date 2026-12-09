# DexHand · Operate a manual coffee grinder (privileged)

## Task
Hold the coffee grinder steady with one hand, turn its crank by the knob two full turns clockwise (seen from above) with
the other, then let go of the grinder.

## Goal
Success: the crank is turned at least two full turns clockwise (seen from above) relative to the grinder body, net of
any turning back; then both hands are off the grinder, which stands upright on the counter, still, for a second. A
replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The grinder tilts, slides or lifts off its spot, or falls below the counter top.
- The grinder body turns on its spot by more than an eighth of a turn.
- The crank is turned more than a quarter turn the wrong way (counter-clockwise).
- Any part of the robot other than the hands (chassis, legs, torso, head or arms) touches anything but the floor under
  its wheels (only the hands may make contact).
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
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, at a counter with a manual
coffee grinder (DexHand, MuJoCo). The scene is one fixed instance. You have the full simulator to develop with; you hand
in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("grinder_crank")                 # default hand model: DEXHAND_HAND or "sharpa"
s = Session("grinder_crank", hand="wuji")    # explicit hand model
s.hand, s.action_dim, s.actuator_names       # selected model, row width and exact row order
s.hold_action()                              # current motor targets
s.model.actuator_ctrlrange                   # native target limits
s.model, s.data                              # privileged MuJoCo model and state
s.status()                                   # success, done, reason, stage, crank angle, tilt, slide, contacts ...
s.step(row)                                  # ten 2 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)                # save / restore the full integration and verdict state
s.render_frame("overview")                   # RGB uint8 (480, 640, 3); also "closeup" and "top"
s.reset()                                    # exact frozen reset
s.replay(actions)                            # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
The world frame has z up; lengths are in metres and angles in radians. The counter top is at z = 0.70 m; the crank axis
is the grinder's own axis (vertical at the start), 0.175 m above its base, and the knob starts at (0.45, -0.08, 0.89) m.
"Clockwise" is seen from above, i.e. a negative rotation about the grinder's +z axis.

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x,
base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a
holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint`
(legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint`
(pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets
follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `l_hand_thumb_CMC_FE` ...
  `l_hand_pinky_DIP`, 22 right ones `r_hand_thumb_CMC_FE` ... `r_hand_pinky_DIP`. The left Sharpa Wave is the right
  model reflected in y.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

No IK primitive is supplied. Every target must lie within `s.model.actuator_ctrlrange`. At the start the robot stands
with its chassis centre at (base_x, base_y) = (-0.250, -0.025) m, base_yaw = 0 rad (facing the counter along +x), knees
slightly bent with the torso upright. Both hands start open: the right hand at (0.30, -0.20, 1.10) m, 0.40 m above the
counter top, fingers pointing forward (+x) and palm down; the left hand at (0.20, 0.15, 0.85) m, 0.15 m above the
counter top, fingers pointing toward -y, palm facing forward (+x) and thumb down. The left hand counterholds the
grinder, the right hand turns the crank (the right hand is `right_wrist_stage`, the left hand `left_wrist_stage`). The
frozen start of each hand is in `task.json` (`initial_targets[<hand>]`: start targets; `initial_qpos[<hand>]`: joint
positions).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. Two hands of
the selected model, one on each of Luna's arms: the left hand holds the grinder, the right hand turns the crank.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Grasping, carrying, inserting and releasing require physical contact; the
base, legs, torso, head and arms are bodies of the scene like any other. The controller runs at 50 Hz, with ten 2 ms
physics substeps. The robot stands on the floor (z = -0.1 m) in front of the counter.

The left hand counterholds the grinder, the right hand turns the crank. Only the hands may touch anything: a contact of
any other part of Luna (chassis, legs, torso, head or arms) with anything but the floor under its wheels ends the
episode (`robot_collision`).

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
