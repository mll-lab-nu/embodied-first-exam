# DexHand · Replace the battery of a TV remote (privileged)

## Task
Replace the battery of a TV remote that lies on the table.

## Goal
Success: in this order, the battery door is unlatched by pressing its thumb tab down and slid well open; the old gray
cell is moved out of the compartment onto the tray floor; the new green cell is laid in the compartment slot with its +
end at the gold contact; the door is slid shut and latched; then the hand is off everything, and everything stays in
place and still for a second. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- A cell, the door, the remote or the tray falls below the table top, leaves the work area or touches the floor.
- The remote or the tray slides or tilts.
- The gray cell touches the table top.
- The green cell touches the table top again after it has been lifted.
- A cell drops (catching it later does not undo it).
- The parked left arm or the left hand touches the remote, its door, the tray or a cell.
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
Gento Luna V3.0 (a wheeled two-arm robot) with a dexterous hand on each arm, at a table (DexHand, MuJoCo). The scene is
one fixed instance. You have the full simulator to develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("remote_battery_swap")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("remote_battery_swap", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names           # selected hand, row width and exact row order
s.hold_action()                                  # current motor targets
s.model.actuator_ctrlrange                       # native target limits
s.model, s.data                                  # privileged MuJoCo model and state
s.features()                                     # door travel, tab depth, stage conditions, cell errors, contacts, failure
s.status()                                       # success, done, reason, steps, stage (latched stages), total_stages
s.step(row)                                      # ten 2 ms physics substeps; a no-op once the episode is done
s.render_frame("overview")                       # RGB uint8 (480, 640, 3); also "closeup" and "top"
s.snapshot(), s.restore(snap)                    # save / restore the full simulator and task state
s.reset()                                        # exact frozen reset
s.replay(actions)                                # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
`s.features()["conditions"]` reports the four stage conditions, `s.status()["stage"]` the number of stages completed in
order and `hold_steps` the released-hold count. You may read the full simulator state and use `s.snapshot()` /
`s.restore()` while authoring; only the rows you hand in are graded.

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

Every target must lie within `s.model.actuator_ctrlrange`. The robot stands behind the table's edge at x = -0.25: base
centre at (-0.60, -0.08) m facing +x (`base_yaw` 0), legs straight and torso upright (all six leg joints at 0), the
right hand at its start pose (frame `wrist_stage` at (-0.10, -0.08, 0.50) m: open, palm down, fingers pointing forward
and down, above the table near the robot) and the left arm parked. The frozen start row of each hand is in
`task.json` (`initial_targets`). The right hand does the task; the left arm stays parked beside the body with the left
hand open (its targets are part of every row).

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
gives way), so watch where the hand really is. Grasping, carrying and releasing require physical contact; the base,
legs, torso, head, arms and the other hand are bodies of the scene like any other. The controller runs at 50 Hz, with
ten 2 ms physics substeps.

The right hand's frame `wrist_stage` (the hand mount) has no targets of its own: the hand moves with the arm, the torso
and the base. In the checks "the hand" is any part of the robot; the parked left arm and hand must not touch the remote,
its door, the tray or a cell.

### Scene
World frame: z up, metres and radians; the table top is at z = 0.30 m (the floor is at z = -0.55 m). The remote lies
flat at (0.0, 0.0, 0.32) with its long axis along world x; it is a free rigid body of 0.35 kg (a weighted handset) on
four rubber feet (shell 160 x 64 mm, battery cavity 94 x 52 mm). Its battery door slides along the remote's -x direction
on a passive slide joint (travel 0 to 0.085 m, end stops at both ends, damping 0.1 N s/m, 0.08 N friction loss) and is
latched shut: a spring-loaded thumb tab on the door (18 x 18 mm, 3 mm proud of the door, a passive slide joint pressing
down 0 to 5 mm against a 120 N/m spring) carries a hook that sits just in front of a fixed latch stop at the remote's
rear end while the door is shut. The door opens only while the tab is pressed far enough (about 2.9 to 4.5 mm) for the
hook to pass under the stop; it re-latches when it is slid fully shut and the tab is released. Under the door is a
one-cell compartment: the slot centre is at (-0.020, 0.0, -0.00244) m in the remote frame, the gray cell lies there on
two low cradle ribs with its + end toward the gold contact at the slot's +x end (the silver - contact is at the -x end;
3 mm end play). The green replacement cell (a 23 g rigid cylinder, radius 7 mm, 49 mm long, like the gray one) lies on
the table at (0.115, -0.110, 0.307) with its + end pointing 20 degrees clockwise from world +x (seen from above). The
receiving tray (free rigid body, inner 74 x 64 mm, 18 mm walls) stands at (0.16, 0.10, 0.303). Modelling scope: the
compartment holds one cell; the source's compressible negative spring is not modelled (the terminals are fixed); there
is no electrical simulation. All objects move only through contact and these passive joints.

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
