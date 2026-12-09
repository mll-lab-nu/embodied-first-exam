# DexHand · Sweep debris into a held dustpan (privileged)

## Task
Sweep all six pieces of debris on the floor into the dustpan and lift the loaded pan.

## Goal
Success: every one of the six pieces has been touched by the broom's bristles; all six lie on the pan floor, touching
the pan; the pan is held up off the floor; and everything is still for a second. A replay ends as soon as the task is
done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- A piece leaves the floor work area.
- Any part of the robot touches a piece (sweep with the broom only).
- After the short settling period at the start, a tool slips in its hand or falls out of it.
- A tool is pressed by any robot part other than its own hand.
- Two parts of the robot touch each other, other than two parts of the same hand.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` with a finite numeric `actions` array of shape `(T, 69)` (Sharpa) or `(T, 65)`
(Wuji), 1 <= T <= 160000, as a compressed archive of at most 64 MB, and `/app/output/gen.py`, the script that produced
it. Use `s.save_trajectory(actions, "/app/output/trajectory.npz")`, which compresses and records the hand. Row `i` holds
the motor targets for physics step `i` after the frozen reset, in `s.actuator_names` order, within
`s.model.actuator_ctrlrange`. Save it compressed with `numpy.savez_compressed` (`s.save_trajectory` does this). An
archive larger than 64 MB is rejected. Save a valid one early and overwrite it when you have a better one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, over a floor (DexHand,
MuJoCo).
The scene is one fixed instance. You have the full simulator to develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("sweep_dustpan")          # Sharpa Wave hands (default); Session("sweep_dustpan", hand="wuji") for Wuji
s.actuator_names, s.action_dim        # row order and width
s.model.actuator_ctrlrange            # target limits (radians)
s.hold_action()                       # current targets; at the reset they hold the tools
s.step(row)                           # one 0.5 ms physics step; no-op once the episode is done
s.step_many(rows)                     # several rows; stops when the episode is done
s.hold(n)                             # keep the current targets for n physics steps
s.status()                            # success, done, failed, reason, steps, in_pan, terminal_run
s.features()                          # task diagnostics: containment, pan contact, lift, grip, speeds
s.observe()                           # joints, targets, palm/tool/debris poses and the diagnostics
snap = s.snapshot(); s.restore(snap)  # exact copies of simulator and task state
s.render_frame("work")                # RGB uint8 (480, 640, 3); cameras: overview, work, pan, side
s.reset()                             # exact frozen reset (of the selected hand)
s.replay(rows)                        # reset, then execute rows as the grader does
s.save_trajectory(rows, "/app/output/trajectory.npz")
s.model, s.data                       # privileged MuJoCo model and state
```
World frame: metres and radians, z up, the floor the plane z = -0.10 m; quaternions are `wxyz`. The base targets are
the chassis centre's world position and heading, every other target a joint angle; there is no Cartesian or
inverse-kinematics controller.

### Actions
Each row is one 0.5 ms physics step (2000 Hz): one target per actuator, in `s.actuator_names` order. The first 25 are
Gento Luna V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`):
`base_x, base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets
for a holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` ..
`Leg_J6_Joint` (legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw),
`Head_J2_Joint` (pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The
finger targets follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `l_hand_thumb_CMC_FE` ...
  `l_hand_pinky_DIP`, 22 right ones `r_hand_thumb_CMC_FE` ... `r_hand_pinky_DIP`.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0 ... l_wuji_l_LFJ3`, 20
  right ones `r_wuji_r_THJ0 ... r_wuji_r_LFJ3` (thumb CMC flexion, CMC abduction, MCP, IP, then index/middle/ring/
  pinky MCP flexion, MCP abduction, PIP, DIP).

Every target must lie within `s.model.actuator_ctrlrange`. At the start the robot stands beside the work area with its
chassis centre at (base_x, base_y) = (0.056, -0.036) m, base_yaw = 0 (facing +x, toward the debris), legs slightly bent
with the torso upright (`Leg_J2_Joint` .. `Leg_J4_Joint` = 0.3, -0.6, 0.3) and the head turned toward the floor in front
of it. The right hand holds the broom with its palm (`r_hand_palm`) at (0.464, -0.383, 0.843) m; the left hand holds the
dustpan with its palm (`l_hand_palm`) at (0.648, 0.311, 0.914) m; the broom's head and the pan's ramp rest on the floor.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. This task
uses two hands of one model, one on each of Luna's arms: Sharpa Wave (default) or Wuji Hand 2.2. With Wuji the start
differs only in the finger joints and the motor targets: both Wuji hands start closed on the same broom and dustpan (the
robot, tool, debris and bristle coordinates are those of the Sharpa start; Luna's targets differ by a few milliradians
so that it holds the same pose with the other hands), and `s.hold_action()` keeps them.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. The left hand holds the dustpan by its handle; the right hand holds the
broom by its shaft. The broom, the dustpan and the debris move only through contact and gravity. In the checks "the
robot" is Luna (base, legs, torso, head, arms) and both hands; the wheels stand on the floor. At the reset the motor
targets (`s.hold_action()`) keep both tools in the hands; the first 1.2 s are a settling period in which the grip is not
yet judged. MuJoCo 3.4.0 integrates at 0.5 ms (implicitfast, elliptic friction cones), and every control row is applied
for exactly one physics step, so a row is a 2000 Hz control. Simulating one second of this scene costs a few seconds of
CPU: plan with `snapshot()`/`restore()` instead of replaying from the start. Save a deliverable early and improve it.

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
