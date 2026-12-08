# DexHand · Remove and reinstall a vacuum dust bin (privileged)

## Task
Remove the dust bin from the handheld vacuum on the counter and reinstall it.

## Goal
Success: in this order, the red release button is pressed nearly all the way down while the bin is still seated, and the
bin is taken clear of its seat; the bin is put back exactly in its seat with the button back up and the bin's catch
behind the latch tooth; then no hand touches the bin, the vacuum or the button, and both are still for a second. A
replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The vacuum body is moved or tilted.
- The bin falls, touches the floor or a table leg, drops below the counter top or leaves the work area.
- The bin and the vacuum are pressed into each other.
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
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, at a counter (DexHand,
MuJoCo). The scene is one fixed instance. You have the full simulator to develop with; you hand in a trajectory of motor
targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("vacuum_bin_reseat")                # default hand: DEXHAND_HAND or "sharpa"
s = Session("vacuum_bin_reseat", hand="wuji")   # explicit hand
s.hand, s.action_dim, s.actuator_names          # selected hand, row width and exact row order
s.hold_action()                                 # current motor targets
s.model.actuator_ctrlrange                      # native target limits
s.model, s.data                                 # privileged MuJoCo model and state
s.features()                                    # seat error, button travel, catch clearance, contacts, speeds
s.status()                                      # success, done, reason, steps, stage (0..3), total_stages
s.step(row)                                     # twenty 1 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)                   # save / restore the full simulator and task state
s.render_frame("overview")                      # RGB uint8 (480, 640, 3); also "closeup"
s.reset()                                       # exact frozen reset
s.replay(actions)                               # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
`s.features()` reports `seat_distance_m`, `seat_angle_rad`, `button_travel_m`, `released_in_seat`,
`catch_behind_tooth_m`, `hand_contacts`, the bin and vacuum speeds and `body_displacement_m`.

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

Every target must lie within `s.model.actuator_ctrlrange`. At the start the robot stands with its chassis centre at
(base_x, base_y) = (-0.047, 0.402) m, base_yaw = -0.349 rad (facing the counter, turned 20 degrees from +x toward -y),
legs in the `stand_lean20` posture. The right hand starts at (0.45, 0.0, 1.05) m (its frame `wrist_stage` turned 20
degrees about z) and the left hand at (0.55, 0.3, 0.95) m (`left_wrist_stage`, unturned), exactly where the two hands
started before. The frozen start row of each hand is in `task.json` (`initial_targets`). Both hands do the task (the
right hand is `wrist_stage`, the left hand `left_wrist_stage`): one steadies the vacuum (or works the button) while the
other handles the bin.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Grasping, carrying, inserting and releasing require physical contact. The
controller runs at 50 Hz, with twenty 1 ms physics substeps.

Both hands are needed as in the real task (the left hand is the right hand's mirror image): one hand steadies the vacuum
(or works the button) while the other handles the bin. The vacuum body, the dust bin and the release button move only
through contact and their passive dynamics (the button is a spring-loaded slide). In the checks, a hand contact is a
contact with any part of the robot: both hands and Luna's own links (base, legs, torso, head, arms) all count as the
robot.

### Scene
The world frame has z up; lengths are in metres, angles in radians, quaternions WXYZ. A handheld vacuum (free body
`vacuum_body`, 0.752 kg) stands on its base skid on the counter (top at z = 0.65 m); its transparent dust bin (free body
`dust_container`, 0.18 kg) sits in front of the motor housing, with the nozzle overhanging the counter edge. The bin is
held at the bottom by two tabs resting on two ledges inside its mouth and at the top by the latch tooth of the red
release button (`release_button`, spring-loaded slide joint `button_depression`, 0 to 6 mm of travel, 600 N/m). The
tooth's ramp lets the bin's catch push it down while the bin is closed; pressing the button (nearly its full 6 mm)
lowers the tooth below the catch. Latch tooth, catch and bridge have the source's plastic friction 0.55, so pushing the
catch over the raised tooth needs a large closing force. A fixed lip on the housing sits 0.7 mm above the catch's
bridge, so the seated bin cannot be lifted straight out: its top has to tilt out from under the lip, which the raised
tooth prevents. Cameras: `overview` (the counter from the front left) and `closeup` (the latch and the bin).

## Others
- The bin comes out only with its top tilted out from under a lip, and only while the release button is held down.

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
