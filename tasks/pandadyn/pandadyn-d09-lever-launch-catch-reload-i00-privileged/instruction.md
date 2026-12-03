# Panda Dynamic Scenes · Lever launch, catch and reload (D09) (privileged)

## Task
Load the ball from the right cup into the launcher's basket and move the cup well clear; strike the lever with the left
mallet so that the ball flies up, and catch it in the right cup. Do it a second time, then get the ball into the sliding
box while the box is moving. The mallet must never touch the ball.

## Goal
Success: the right arm loads the ball into the launcher's basket, where it comes to rest with the lever about level, and
moves its cup well clear of the launcher; the left mallet strikes the lever so that the ball is flung high into free
flight; the right cup catches it; the right arm loads it into the basket a second time and clears away; the left mallet
launches it again; finally the ball rests in the moving box while the box moves. A catch means the ball drops into the
cup from above after flying free and stays there.

The steps count only in this order. Once a step is done, it stays done. The replay ends as soon as the task is done or
has failed; the task also fails at once when:
- the mallet touches the ball;
- the task's horizon is reached before the task is done (Robot Interface);
- an object leaves the workspace (falls well below the table top or flies far away);
- a robot part touches what it may not: the right cup may touch only the ball, the lever and its strike pad, the mallet
  only the lever and its pad, no other robot part may touch anything, and the two arms must never touch each other;
- an arm touches itself, a robot part touches the table or the floor, or a contact presses deep into anything;
- an arm goes beyond the YAM's own safety limits (Robot Interface, Safety).

Deliverable: `/app/output/trajectory.npz`, written with `Session.save_trajectory(...)`. It holds `task` and `actions`;
`actions` is a (T, 14) float array of at most 4,500 rows, one per control step. Anything else (another shape, NaN, more
rows, a file that is not such an npz) scores 0. It is replayed open-loop from the fixed start and scores 1 if the task
succeeds in the replay, else 0. Keep the script that produced it at `/app/output/gen.py`. Save a valid one early and
overwrite it when you have a better one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

## Robot Interface
Two simulated I2RT YAM arms (6 joints each, each with its linear two-finger gripper and the task's tool where it has
one) on a table (ManiSkill 3 / SAPIEN, rigid-body physics at 1000 Hz). `yam-0` is on the left and `yam-1` on the right.
The scene is one fixed instance: everything starts the same way after every reset. Things move by themselves from the
first control step on: the scene does not wait for the robot. You have the full simulator to develop with; you hand in a
trajectory of robot actions.

### Session
`rcb_pandadyn`, already installed (run `python` from any directory):
```python
from rcb_pandadyn import Session
s = Session(instance="/app/instance.json")   # ~5-15 s: builds the scene and resets it to the frozen instance
s.reset()                          # back to the frozen initial state (exact; as often as you like)
s.step(row)                        # one control step (10 ms = 10 physics steps): row = 14 values; True once the episode is over
s.hold_action()                    # a row that commands every arm to stay where it is
s.status()                         # {'success', 'done', 'end_reason', 'phase', 'phase_name', 'phases', 'sim_time_s', 'control_steps', 'events', 'state_sha', ...}
s.state()                          # privileged: every object's pose (xyz + quaternion wxyz) and velocities, fixtures, tool poses, phase, announced goals
s.objects(); s.fixtures(); s.params()                # object poses / velocities, fixture joint positions / velocities, the instance's parameters
s.proprio()                        # per arm: joints q (8) and qd (8), hand TCP and tool poses, motor torques, current target row, aperture
s.snapshot(); s.restore(snap)      # exact save / restore of the whole episode (a restore replays its rows: it takes a moment)
s.actions()                        # (T, 14) rows executed since the last reset: the trajectory of this episode
s.replay(actions)                  # reset, run the rows open-loop until the episode ends, return status (+ executed_rows)
s.save_trajectory(actions, "/app/output/trajectory.npz")
s.fk(q6, "yam-0"); s.ik(pose7, "yam-0", frame="tool")   # stateless kinematics: hand TCP / tool world poses <-> 6 joint angles
s.robot_spec()                     # arm bases, tools and mounts, joint limits, servo limits and gains, safety limits
s.render_frame("overview")         # RGB uint8 (480, 640, 3) of "overview" (the whole workspace) or "closeup" (the working area)
s.camera_info()                    # per camera: intrinsic_cv, extrinsic_cv (world -> camera, OpenCV axes), cam2world_gl
s.render_video(actions, "/app/output/check.mp4")   # replays from the frozen state while filming the overview camera
s.u                                # the ManiSkill environment itself (`panda_dynamics` in /opt/pandadyn: read-only reference)
```

The tooling is deliberately thin: joint targets, kinematics and state. Catching, striking, carrying and timing are yours
to build. The environment's source is in `/opt/pandadyn/panda_dynamics`. Check a trajectory as the grader replays it:
`python /opt/tools/rcb_pandadyn.py replay --instance /app/instance.json --traj /app/output/trajectory.npz`. One
`Session` per process. Stepping runs at roughly 40-150 control steps per second; rendering happens only when a frame is
asked for and never moves anything. Do not call `s.close()` before writing every output.

### Actions
- Action row (14 values per control step): `[yam-0 joint1..6, yam-0 aperture, yam-1 joint1..6, yam-1 aperture]`. Each
  arm has 7 values: its 6 absolute joint-position targets (rad, `joint1..6`) and its total gripper aperture target (m, 0
  = closed .. 0.0939 = open). Each finger moves at most 0.05 m/s. Values outside the joint limits (`s.robot_spec()`) are
  clipped to them before they are executed, and the trajectory records the clipped row.
- The servo: every control step, a jerk-limited trajectory generator (Ruckig) turns each arm's latest target into a
  smooth reference motion, with the joints synchronised to arrive together. That motion stays within 65 % (speed), 55 %
  (acceleration) and 5 % (jerk) of the YAM's joint speed, acceleration and jerk limits, and the arm tracks that
  reference with torque control (PD + inverse dynamics, within the YAM motors' torque and torque-rate limits). A new
  target replans from the current reference motion, so a target far away is reached smoothly, not in one step.
  `s.robot_spec()["servo"]` has the exact limits and gains.
- Control runs at 100 Hz (10 ms per row), physics at 1000 Hz. A simulated episode ends at the latest at the task's
  horizon (25 s, 2500 rows).

### Observations
- World frame: metres, z up, the table top is the plane z = 0; quaternions are wxyz. Each arm's base pose is in the
  robot spec (`arms`).
- Cameras: `s.render_frame("overview")` (the whole workspace) or `s.render_frame("closeup")` (the working area), RGB 640
  x 480; `s.camera_info()` has their calibration. `s.proprio()` and `s.state()` (above) give the robot's and the scene's
  state.

### Arms and tools
Two YAMs facing each other along x. yam-0 (left): base at (-0.22, -0.28, 0.10), on a block that rises 0.10 m above the
table top, yaw 0 (facing +x). Its tool is a mallet: a solid block 50 x 50 x 30 mm (along tool x, y, z), with the tool
frame at its centre and axes parallel to the hand's when the hand points straight down (x forward, z up). The mallet is
carried on a side adapter of 12 mm square bars, part of the tool: a riser from the hand down to the bar level (at tool x
= -0.114, y = -0.13, from z = 0.075 down to 0.029), a bar forward from there (y = -0.13, x from -0.12 to 0, z from 0.029
to 0.041), a cross bar along y to y = -0.02, and a post down onto the mallet's top near its -y edge (at y = -0.02, z
from 0.036 down to 0). The mallet centre is 0.12 m ahead of the YAM TCP (`yam_tcp`, between the fingertips, 0.130 m
beyond the flange; the fingers close along its y axis) along tool x, 0.13 m to its tool +y side and 0.075 m below it.
Start: mallet centre at (0.16, -0.17, 0.22), tool axes aligned with the world. yam-1 (right): base at (0.48, 0.26, 0),
yaw pi (facing -x). Its tool is an open-top square cup: inside 0.14 x 0.14 m, walls 55 mm high and 5 mm thick on all
four sides, 5 mm floor. The tool frame is the centre of the inside floor surface, z up, x pointing away from the arm's
own base. With the cup level the hand points straight down and the cup's floor centre is 0.12 m ahead of the TCP along
tool x and 0.04 m below it. The grey adapter enters at the middle of the cup's back (tool -x) wall: a 12 mm wide post
protrudes 6 mm into the cup from the floor up to 35 mm, and a bar protrudes 12 mm into the cup between 29 and 41 mm
above the floor. Start: cup floor centre at (0.14, 0.16, 0.16), level, rotated 180 deg about z (tool x = world -x).
Wrist joints 4-6 of both arms use higher damping gains (5.0, 2.0, 0.8 instead of the default 2.5, 1.0, 0.4). On both
arms the tool's adapter runs between the fingertips. If you close a gripper to less than about 12 mm of aperture, its
fingers touch the adapter, and the episode ends as a collision with its own tool. Both grippers start fully open, at
0.0939 m.

### Safety
The task fails when an arm goes beyond the YAM's own safety limits. These limits cover joint positions, joint and finger
speeds, the hand's speed and acceleration, joint accelerations and jerks, motor torques, and how fast the torques
change. The numbers are in the robot spec's `safety_limits`. The limits apply to the motion as measured, whatever was
commanded (a catch or a strike moves the arm too). The servo's own reference motion must also stay within the same
speed, acceleration and jerk limits.

## Others
- State labels (`s.objects()`, `s.fixtures()`): `ball` is the ball; `lever` and `cart` (in `s.fixtures()`) are the
  launcher's lever and the sliding box.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the simulator's start-up.
  At the end you are stopped without warning and only what is in `/app/output/` at that moment is graded. Time left:
  `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`). A call into a long-running process can block for its
  whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 5 CPUs, 10 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`),
  one GPU (3 GiB of its memory). Going over a cap can get a process killed (the CPU cap only slows you down). Usage:
  `/run/rcb-limits/usage.json`.
- Resets: as many as you like (`s.reset()`).
