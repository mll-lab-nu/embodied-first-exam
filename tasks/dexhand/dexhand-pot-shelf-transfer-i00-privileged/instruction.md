# DexHand · Place a two-handle pot into a shelf (privileged)

## Task
Lift the pot by its two handles with both hands, carry it into the shelf on the left and set it down upright on the
shelf board at the target, then open both hands and move them away.

## Goal
Success: the pot is carried with both hands lifting it, off the worktop and the shelf, for a moment; then it stands
upright on the shelf board at the target (Robot Interface), fully inside the compartment except that its front handle
may stick out a little past the board's front edge, resting on the board alone, with both hands opened and moved a
little away from it, and is still for two seconds. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The pot falls or tips over.
- The pot is dropped.
- The pot leaves the work area.
- The pot touches anything but the two hands, the worktop and the shelf board.
- A robot part touches the furniture, a hand touches the floor, or two robot parts collide.
- A hand presses into the pot.
- A robot joint is pushed past its range.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` with a finite numeric `actions` array of shape `(T, 69)` for `sharpa` or
`(T, 65)` for `wuji`, 1 <= T <= 30000, plus the `hand` member (`s.save_trajectory(actions, path)` writes both), and
`/app/output/gen.py`, the script that produced it. Save it compressed with `numpy.savez_compressed` (`s.save_trajectory`
does this). An archive larger than 64 MB is rejected. Save a valid one early and overwrite it when you have a better
one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, at a kitchen worktop
(DexHand, MuJoCo). The scene is one fixed instance. You have the full simulator to develop with; you hand in a
trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("pot_shelf_transfer")          # hand="wuji" or DEXHAND_HAND=wuji for the other hand
s.actuator_names, s.joint_names    # row order (s.action_dim targets)
s.model, s.data                    # privileged MuJoCo model and state
s.hold_action()                    # current targets
s.step(row)                        # one 2 ms physics step; returns status()
s.status()                         # success, done, reason, steps, stage (0-2), carry and hold seconds
s.features()                       # pot pose/speed/tilt, hand loads and contacts, support, unmet terminal condition
s.observe()                        # joint positions/velocities/targets, wrist poses, pot pose
s.snapshot(); s.restore(snap)      # exact save/restore of physics and task state
s.reset()                          # exact frozen reset
s.render_frame("overview")         # RGB uint8 (480, 640, 3); cameras: overview, front, shelf; shadows=True
s.replay(actions)                  # reset, run rows until done, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```

### Actions
Each row is one 2 ms physics step (500 Hz): one target per actuator, in `s.actuator_names` order. The first 25 are Gento
Luna V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x,
base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a
holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint`
(legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint`
(pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets
follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `l_hand_thumb_CMC_FE` ...
  `l_hand_pinky_DIP`, 22 right ones `r_hand_thumb_CMC_FE` ... `r_hand_pinky_DIP`.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

Every target must lie within `s.model.actuator_ctrlrange`. At the start the robot stands at the worktop's -x end, beside
the shelf: chassis centre at (base_x, base_y) = (-0.225, -0.250) m, base_yaw = 0.436 rad (turned 25 degrees from +x
toward +y), legs bent with the torso leaning 17 degrees forward (`Leg_J3_Joint` -0.6, `Leg_J4_Joint` 0.3 rad, the other
leg joints 0). Both hands start open beside the pot at the height of its handles, fingers pointing forward (+x), palms
facing the pot and thumbs up: the left hand frame `l_hand_palm` at (0.473, 0.275, 0.884) m, the right hand frame
`r_hand_palm` at (0.473, -0.375, 0.884) m. `s.hold_action()` right after a reset is the start row. Both hands do the
task.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order.
Both hand models sit on the same Luna V3.0 arms with the same mount and the same robot start posture, so both hands
start at the same poses with either model.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), and the pot's weight is not compensated, so watch where the hands really are. Lifting, carrying and setting
down the pot require physical contact; the base, legs, torso, head and arms are bodies of the scene like any other.
Finger servos and every joint range and force limit are in `s.model`. The pot moves only through contact and gravity.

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
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the simulator's start-up.
  At the end you are stopped without warning and only what is in `/app/output/` at that moment is graded. Time left:
  `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`). A call into a long-running process can block for its
  whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 2 CPUs, 9 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`), no
  GPU. Going over a cap can get a process killed (the CPU cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: as many as you like (`s.reset()`).
