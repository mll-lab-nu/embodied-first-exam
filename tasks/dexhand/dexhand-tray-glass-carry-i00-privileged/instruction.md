# DexHand · Carry a tray with two filled glasses around a bottle to the other counter (privileged)

## Task
Carry the serving tray with the two filled glasses from the source counter to the receiving counter.

## Goal
Success: in this order, the tray is lifted off the source counter with both glasses standing on it; it is carried around
the steel bottle and set down in the middle of the receiving counter, level and turned the same way as at the start,
both glasses still on it; then no hand touches the tray or a glass, the glasses stand upright, and everything is still
for a second. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- A glass tilts far enough to spill, or slides off its place on the tray.
- The steel bottle touches the tray, a glass or a hand.
- After lift-off, the tray touches the source counter again.
- The tray touches the receiving counter away from its middle (no dragging).
- The tray or a glass is dropped.
- The tray tilts steeply.
- The tray or a glass goes below the counter tops, touches the floor or leaves the work area.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` with a finite numeric `actions` array of shape `(T, 69)` for `sharpa` or
`(T, 65)` for `wuji`, at most 3000 rows, plus the `hand` member (`s.save_trajectory` writes both), and
`/app/output/gen.py`, the script that produced it. Save it compressed with `numpy.savez_compressed` (`s.save_trajectory`
does this). An archive larger than 64 MB is rejected. Save a valid one early and overwrite it when you have a better
one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, at a serving tray
(DexHand, MuJoCo). The scene is one fixed instance. You have the full simulator to develop with; you hand in a
trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("tray_glass_carry")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("tray_glass_carry", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names        # selected hand, row width and exact row order
s.hold_action()                               # current motor targets
s.model.actuator_ctrlrange                    # native target limits
s.model, s.data                               # privileged MuJoCo model and state
s.status()                                    # success, done, reason, steps, stage (0..3), hold_steps, features
s.step(row)                                   # ten 2 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)                 # save / restore the simulator and task state
s.render_frame("overview")                    # RGB uint8 (480, 640, 3); also "side", "top", "handle_left"
s.reset()                                     # exact frozen reset
s.replay(actions)                             # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
In this mode you may read the complete simulator state (`s.model`, `s.data`: object poses, contacts, velocities) and the
progress (`s.status()`: `stage` 0 start, 1 lifted, 2 placed, 3 released and held; `hold_steps` counts the 50-control
release window; `reason` names the first failure). The world frame has z up; lengths are in metres and angles in
radians. Both counter tops are at z = 0.88 m; the tray's body frame sits at the bottom centre of its floor, its long
axis along world y.

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x,
base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a
holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint`
(legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint`
(pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets
follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `l_hand_thumb_CMC_FE` ...
  `l_hand_pinky_DIP`, 22 right ones `r_hand_thumb_CMC_FE` ... `r_hand_pinky_DIP`.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

Every target must lie within `s.model.actuator_ctrlrange`. At the start the robot stands with its chassis centre at
(base_x, base_y) = (-0.220, -0.003) m, base_yaw = -0.262 rad (facing the source counter, turned 15 degrees from +x
toward -y), legs in the `stand_lean10` posture. Both hands start open where they started before: the left hand above the
+y end of the tray at (0.35, 0.272, 1.15) m, the right hand above the -y end at (0.35, -0.272, 1.15) m, fingers pointing
down and palms facing the tray. The frozen start row of each hand is in `task.json` (`initial_targets`). Both hands do
the task (the right hand is `r_wrist_stage`, the left hand `l_wrist_stage`).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. Two hands of
the selected model, one on each of Luna's arms: the left hand starts at the +y end of the tray, the right hand at the -y
end.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Grasping, carrying, inserting and releasing require physical contact; the
base, legs, torso, head and arms are bodies of the scene like any other. The controller runs at 50 Hz, with ten 2 ms
physics substeps.

The left hand starts above the +y end of the tray, the right hand above the -y end, fingers pointing down and palms
facing the tray; lifting, carrying and setting down the tray require physical contact. In the checks, "a hand" is either
hand (everything Luna's two D405GA brackets carry); Luna's own links (base, legs, torso, head, arms) are other bodies:
they do not count as holding the tray or a glass.

## Others
- The work area is too low to lift the tray over the steel bottle.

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
