# DexHand · Plug a USB cable into a hub port (privileged)

## Task
Pick up the cable's plug and lift it a few centimetres off the desk, then plug it into the hub's rightmost port (seen
from the front) with its top face up, and let go.

## Goal
Success: in this order, the plug is grasped by the thumb and at least one other finger and lifted off the desk; it is
pushed nearly all the way into port 4, the rightmost port seen from the front, straight and with its top face up; then
it stays there with the hand off the plug, its cable and the hub, still for a second. A replay ends as soon as the task
is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The hub is moved or tilted.
- The plug falls below the desk top.
- The plug or the hub leaves the work area.
- The cable's far end falls off the desk.
- Luna's base, legs, torso, head or an arm, or the parked left hand, touches anything but the floor.
- After it was grasped, the plug is dropped (let go while it is not in a port).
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
Gento Luna V3.0 (a wheeled two-arm robot) with a dexterous hand on each arm, in front of a desk (DexHand, MuJoCo). The
scene is one fixed instance. You have the full simulator to develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("usb_plug_insert")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("usb_plug_insert", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names       # selected hand, row width and exact row order
s.hold_action()                              # current motor targets
s.model.actuator_ctrlrange                   # native target limits
s.model, s.data                              # privileged MuJoCo model and state
s.features()                                 # plug/hub poses, per-port depth/offsets, axis error, contacts, failure
s.status()                                   # success, done, reason, steps, stage (0..3), total_stages
s.step(row)                                  # ten 2 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)                # save / restore the full simulation and verdict state
s.render_frame("overview")                   # RGB uint8 (480, 640, 3); also "closeup"
s.reset()                                    # exact frozen reset
s.replay(actions)                            # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```
The full simulator state is readable (`s.model`, `s.data`, `s.features()`). The world frame has z up; lengths are in
metres and angles in radians. The desk top is at z = 0.70 m and its front edge at y = -0.114 m; the hub's port 4 mouth
starts at the hub-local point (0.033, -0.015, 0) and the plug frame origin is the centre of its metal shell tip, with
the plug axis along its local +y and its top (polarized) face +z.

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`):
`base_x, base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets
for a holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` ..
`Leg_J6_Joint` (legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw),
`Head_J2_Joint` (pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The
finger targets follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `left_thumb_CMC_FE` ... `left_pinky_DIP`, 22
  right ones `right_thumb_CMC_FE` ... `right_pinky_DIP`.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

Every target must lie within `s.model.actuator_ctrlrange`. The robot stands on the floor in front of the desk, right of
the hub: base centre at (1.07, -0.36) m facing the desk, toward -x and +y (`base_yaw` 2.618 rad, 150 degrees from +x
toward +y), legs straight, torso upright (all `Leg_J1_Joint` .. `Leg_J6_Joint` at 0), the right hand at its start pose
(frame `wrist_stage` at (0.80, -0.03, 0.95) m above the plug, fingers along its +z pointing down, palm normal +x, thumb
+y) and the left arm parked. The frozen start row of each hand is in `task.json` (`initial_targets`). The right hand
does the task; the left arm stays parked beside the body with the left hand open (its targets are part of every row). No
inverse kinematics is supplied: `s.model` / `s.data` give the robot's kinematics (the right hand's frame is the body
`wrist_stage`).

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
gives way), so watch where the hand really is. Grasping, carrying, inserting and releasing require physical contact; the
base, legs, torso, head, arms and the other hand are bodies of the scene like any other. The controller runs at 50 Hz,
with ten 2 ms physics substeps.

The right hand's frame `wrist_stage` (the hand mount; the tcp the service reports) has no targets of its own: the hand
moves with the arm, the torso and the base. Only the working right hand may touch the desk and the task objects: any
contact of Luna's base, legs, torso, head or arms, or of the parked left hand, with anything but the floor (the desk,
the hub, the plug or cable, the right hand or another part of the robot) fails the episode at once (`robot_collision`).

### Scene
- Desk: top at z = 0.70 m (0.90 m above the floor at z = -0.20), front edge at y = -0.114 m (world frame, z up, metres
  and radians); its two front legs stand back under the top (x 0.32, y 0.00 and x 1.08, y 0.46), clear of the robot's
  base.
- Hub: the original four-port USB hub (103 x 30 x 10 mm, 21.8 g) rests free on the desk on rubber pads, its port face
  flush with the desk's front edge and facing -y; it is not fixed or held. Ports 1-4 are at hub-local x = -27, -7, +13,
  +33 mm; port 4 (the target) is the rightmost seen from the front. Its own upstream cable is drawn lying on the desk
  and has no physics.
- Plug: a free USB-A plug (7 g; metal shell 12.0 x 4.5 x 12 mm, housing 15 x 20 x 8 mm, strain relief) lying on its side
  on the desk, with a passive 0.5 m cable (20 ball-jointed links, 15 g) ending in a free USB-B plug on the desk. The
  plug frame origin is the centre of the shell tip; its +y axis points out of the shell (insertion direction) and +z is
  the polarized top face. Inserted correctly, the plug's +y aligns with the hub's +y and +z with the hub's +z.
- Ports are open rectangular cavities 12.5 x 4.8 x 12 mm (0.25 mm clearance per side across, 0.15 mm in height); the
  receptacle tongue and contacts are visual only, and there are no retention springs: a seated plug stays by friction
  and its own weight.
- Cameras: `overview` (desk, hub and plug from the front left) and `closeup` (the hub's port face).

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
