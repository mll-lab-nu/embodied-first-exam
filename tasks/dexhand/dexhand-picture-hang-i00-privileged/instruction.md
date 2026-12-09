# DexHand · Hang a large picture on two wall hooks (privileged)

## Task
Hang the framed picture on the two wall hooks.

## Goal
Success: in this order, the frame is lifted off the console; the left ring on its back is threaded on the left hook and
the right ring on the right hook, behind the hooks' lips; then the picture hangs from both hooks, each carrying part of
its weight, level and upright, off the console and the floor, with no hand touching it, and is still for a second. A
replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- The frame touches the floor, leaves the work area or tilts far from upright.
- After the lift, the frame sinks more than 10 mm below its start height.
- Once both rings are on, a ring falls off its hook.
- After the lift, the frame is held by nothing: dropped (even if caught again), let go early, dangling from one hook or
  resting on the hook lips.
- Any part of the robot other than its hands (Luna's base, legs, torso, head or arms) touches anything but the floor
  (only the hands may make contact).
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
Gento Luna V3.0 (a wheeled base, legs, torso and two arms) with a dexterous hand on each arm (both arms and both hands
do the task), facing a wall (DexHand, MuJoCo). The scene is one fixed instance. You have the full simulator to develop
with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("picture_hang")               # default hand: DEXHAND_HAND or "sharpa"
s = Session("picture_hang", hand="wuji")  # explicit hand
s.hand, s.action_dim, s.actuator_names    # selected hand, row width and exact row order
s.hold_action()                           # current motor targets
s.model.actuator_ctrlrange                # native target limits
s.model, s.data                           # privileged MuJoCo model and state
s.status()                                # success, done, reason, failure_detail, steps, stage (0-3), total_stages,
                                          # hold_steps, features (frame pose, threaded rings, hook load shares,
                                          # contacts, roll, tilt, speeds)
s.step(row)                               # ten 2 ms physics substeps; a no-op once the episode is done
s.snapshot(), s.restore(snap)             # save / restore the full physics and verdict state
s.render_frame("overview")                # RGB uint8 (480, 640, 3); also "front", "side", "hook_closeup"
s.reset()                                 # exact frozen reset
s.replay(actions)                         # reset, run rows until the episode ends, return status()
s.save_trajectory(actions, "/app/output/trajectory.npz")
```

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x,
base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a
holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint`
(legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint`
(pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets
follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left finger targets `left_thumb_CMC_FE` ... `left_pinky_DIP`, 22 right ones
  `right_thumb_CMC_FE` ... `right_pinky_DIP`. The right hand is the genuine Sharpa Wave right hand; the left hand is a
  declared mirror image of it (the right model reflected across its palm's sagittal plane, same joints, ranges and force
  limits), not a separate manufacturer left-hand model.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3` (the manufacturer's left and right models).

Each hand sits rigidly on its arm's bracket; its frame is the body `l_wrist_stage` / `r_wrist_stage` (fingers along the
frame's +z, palm normal +x, thumb +y for the right hand). No IK primitive is supplied. Every target must lie within
`s.model.actuator_ctrlrange`. The robot stands in front of the console facing the wall (+x), its wheels on the floor (z
= 0): chassis centre at (-0.04, 0.00) m, `base_yaw` 0, legs straight (all `Leg_J*` 0), head turned -0.05 rad and tilted
down 0.28 rad. Both hands hang palm-inward above the frame's side rails, fingers pointing down, thumbs toward the wall,
open: the hand frames `l_wrist_stage` at (0.46, 0.335, 1.15) m and `r_wrist_stage` at (0.46, -0.335, 1.15) m. The frozen
start row of each hand is in `task.json` (`initial_targets`).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. Two hands
of the selected model, one on each of Luna's arms.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed or
loaded hand gives way), so watch where the hand really is. The frame moves only through contact, gravity and its two
passive ring hinges, so lifting, carrying, hooking and releasing all require physical contact; the base, legs, torso,
head and arms are bodies of the scene like any other. The controller runs at 50 Hz, with ten 2 ms physics substeps.

Both arms and both hands perform the task.

In the checks, "the robot" is all of Luna (base, legs, torso, head, arms, wrist camera brackets) and both hands: only
the hands may touch anything, and any contact of another part of Luna with the frame, the hooks, the wall, the console
or a hand ends the episode (`robot_collision`); the wheels stand on the floor, and robot contact with the floor is
allowed.

### Scene
World frame: metres, z up, x pointing into the wall.

- Wall face at x = 0.74. Two installed brass picture hooks at (0.74, +0.255, 1.28) (left) and (0.74, -0.255, 1.28)
  (right): a back strap on the wall, a 6 mm wide load saddle (top face at z = 1.2805) projecting 12 mm from the wall,
  and an upturned 10 mm lip (1 mm wire radius, axis at x = 0.728) at its end.
- Console top at z = 0.62, spanning x 0.35 to 0.65 and y -0.19 to 0.19; the console stands on its two rear legs (x =
  0.615), and the space under its front half is open.
- The frame: 0.52 m wide (y), 0.52 m tall (z), 0.06 m deep (x), 2.0 kg plus two 6 g D-rings; its origin is the centre of
  its bottom edge and it starts upright at (0.50, 0, 0.62), print facing the room (-x). Each D-ring hinges about the
  frame's y axis at frame-local (0.033, +-0.255, 0.478) (3 mm behind the back face, on the side rails) and can swing
  from upright (0 rad) up to 1 rad toward the wall; its D loop (2 mm brass wire) is 18 mm wide and 20 mm tall. Felt
  bumpers sit on the back of the bottom corners.
- Luna stands in front of the console facing the wall (+x), its wheels on the floor (z = 0), chassis centre at (-0.04,
  0.00); its shoulders are 1.33 m above the floor, at y = +-0.215. Only the hands may touch anything: any contact of
  Luna's base, legs, torso, head or arms with the frame, the hooks, the wall, the console or a hand ends the episode
  (`robot_collision`).
- At the start both hands hang palm-inward above the frame's side rails, fingers pointing down, thumbs toward the wall
  (hand frames at (0.46, +-0.335, 1.15)).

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
