# DexHand · Whisk batter in a bowl, drain and set the whisk down (privileged)

## Task
Pick up the balloon whisk, whisk the batter in the steel bowl, drain the whisk over the bowl and lay it down on the
counter.

## Goal
Success: in this order, the whisk is picked up and held clear of the bowl and the counter; its head circles the bowl at
least five full times inside the batter (leaving the batter before that starts the count again); it hangs head-down over
the bowl for a moment to drain; then it is laid down roughly flat on the counter, away from the bowl, and lies there
still and untouched for a second. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The bowl tips, slides or lifts.
- After the pickup, the whisk is dropped.
- Before it is laid down, the whisk touches the counter or is out of the hand for more than a moment.
- Once laid down, the whisk is tossed rather than let go on the counter.
- The bowl or the whisk touches the floor, falls below the counter top or leaves the work area.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` with a finite numeric `actions` array of shape `(T, 69)` for `sharpa` or
`(T, 65)` for `wuji`, at most 4000 rows, plus the `hand` member (`s.save_trajectory` writes both), and
`/app/output/gen.py`, the script that produced it. Save it compressed with `numpy.savez_compressed` (`s.save_trajectory`
does this). An archive larger than 64 MB is rejected. Save a valid one early and overwrite it when you have a better
one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm, at a counter with a steel
bowl of batter (DexHand, MuJoCo). The scene is one fixed instance. You have the full simulator to develop with; you hand
in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("batter_whisk")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("batter_whisk", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names    # selected hand, row width and exact row order
s.hold_action()                           # current motor targets
s.model.actuator_ctrlrange                # native target limits
s.model, s.data                           # privileged MuJoCo model and state
s.features()                              # stage, pickup/revolutions/drain/hold counters, contacts, bowl tilt/slide
s.status()                                # success, done, reason, steps, stage, total_stages (5)
s.step(row)                               # ten 2 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)             # save / restore the simulation and verdict state (planning)
s.render_frame("overview")                # RGB uint8 (480, 640, 3); also "closeup" and "side"
s.reset()                                 # exact frozen reset
s.replay(actions)                         # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
The counter top is at z = 0.68 m (front edge x = 0.25 m), the bowl origin (its outer bottom) starts at (0.58, 0.0,
0.6805) m, its rim is 78 mm above that origin; the whisk frame has its origin at the wire tip and +z along the handle
(handle from 230 mm to 345 mm); at reset the wire tip is at about (0.576, -0.005, 0.813) m and the handle points down to
the counter toward (-0.30, -0.88, -0.36) (`task.json` `reset_state`).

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
(base_x, base_y) = (-0.205, 0.000) m, base_yaw = 0 rad (facing the counter along +x), legs straight with the torso
upright. Both hands start open, 0.21 m above the counter top: the right hand at (0.295, -0.299, 0.889) m, the left hand
at (0.295, 0.299, 0.889) m, fingers pointing forward (+x) and palms down. The frozen start of each hand (joint positions
and start targets) is in `task.json` (`reset_state[<hand>]`); `s.hold_action()` at reset keeps it. The right hand picks
up and uses the whisk (the right hand is `right_hand_mount`, the left hand `left_hand_mount`); the left hand may steady
the bowl.

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order.
Two hands of the selected model, one on each of Luna's arms: the right hand works the whisk, the left hand may steady
the bowl.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Grasping, carrying, inserting and releasing require physical contact; the
base, legs, torso, head and arms are bodies of the scene like any other. The controller runs at 50 Hz, with ten 2 ms
physics substeps. World frame: metres and radians, +z up.

The right hand picks up and uses the whisk; the left hand may steady the bowl. The whisk does not start in a hand: it
rests against the bowl rim with its handle end on the counter. In the checks, "the robot" is any part of Gento Luna
V3.0 or of either hand.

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
