# Panda Dynamic Scenes · Impact release, interception and passage relay (S04) (privileged)

## Task
Strike the sliding block with the paddle so that it hits the gate's latch and releases the ball on the chute. Once the
ball has left the chute, hit it through the passage between the two walls, then touch it again and stop it in the target
zone beyond the passage.

## Goal
Success: the paddle strikes the block so that it hits the gate's latch and swings the gate open; promptly after that
impact the ball is past the gate and rolling down the chute; once the ball has left the chute, the paddle intercepts it
and sends it through the passage between the walls, free of the paddle; then the paddle touches it again and brings it
to rest on the table in the target zone beyond the passage.

The steps count only in this order. Once a step is done, it stays done. The replay ends as soon as the task is done or
has failed; the task also fails at once when:
- the paddle touches the latch;
- the ball is not past the gate and rolling down the chute within about a second of the block hitting the latch;
- the task's horizon is reached before the task is done (Robot Interface);
- an object leaves the workspace (falls well below the table top or flies far away);
- a robot part touches what it may not: only the paddle may touch anything, and only the block and the ball;
- an arm touches itself, a robot part touches the table or the floor, or a contact presses deep into anything;
- an arm goes beyond the YAM's own safety limits (Robot Interface, Safety).

Deliverable: `/app/output/trajectory.npz`, written with `Session.save_trajectory(...)`. It holds `task` and `actions`;
`actions` is a (T, 7) float array of at most 4,500 rows, one per control step. Anything else (another shape, NaN, more
rows, a file that is not such an npz) scores 0. It is replayed open-loop from the fixed start and scores 1 if the task
succeeds in the replay, else 0. Keep the script that produced it at `/app/output/gen.py`. Save a valid one early and
overwrite it when you have a better one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

## Robot Interface
One simulated I2RT YAM arm (6 joints, its linear two-finger gripper, and the task's tool where it has one) on a table
(ManiSkill 3 / SAPIEN, rigid-body physics at 1000 Hz). The scene is one fixed instance: everything starts the same way
after every reset. Things move by themselves from the first control step on: the scene does not wait for the robot. You
have the full simulator to develop with; you hand in a trajectory of robot actions.

### Session
`rcb_pandadyn`, already installed (run `python` from any directory):
```python
from rcb_pandadyn import Session
s = Session(instance="/app/instance.json")   # ~5-15 s: builds the scene and resets it to the frozen instance
s.reset()                          # back to the frozen initial state (exact; as often as you like)
s.step(row)                        # one control step (10 ms = 10 physics steps): row = 7 values; True once the episode is over
s.hold_action()                    # a row that commands every arm to stay where it is
s.status()                         # {'success', 'done', 'end_reason', 'phase', 'phase_name', 'phases', 'sim_time_s', 'control_steps', 'events', 'state_sha', ...}
s.state()                          # privileged: every object's pose (xyz + quaternion wxyz) and velocities, fixtures, tool poses, phase, announced goals
s.objects(); s.fixtures(); s.params()                # object poses / velocities, fixture joint positions / velocities, the instance's parameters
s.proprio()                        # per arm: joints q (8) and qd (8), hand TCP and tool poses, motor torques, current target row, aperture
s.snapshot(); s.restore(snap)      # exact save / restore of the whole episode (a restore replays its rows: it takes a moment)
s.actions()                        # (T, 7) rows executed since the last reset: the trajectory of this episode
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
- Action row (7 values per control step): `[joint1..6, aperture]`. Each arm has 7 values: its 6 absolute joint-position
  targets (rad, `joint1..6`) and its total gripper aperture target (m, 0 = closed .. 0.0939 = open). Each finger moves
  at most 0.05 m/s. Values outside the joint limits (`s.robot_spec()`) are clipped to them before they are executed, and
  the trajectory records the clipped row.
- The servo: every control step, each arm's latest target is turned into a smooth reference motion by a jerk-limited
  trajectory generator (Ruckig, the joints synchronised to arrive together) within 65 % (speed), 55 % (acceleration) and
  3 % (jerk) of the YAM's joint speed, acceleration and jerk limits, and the arm tracks that reference with torque
  control (PD + inverse dynamics, within the YAM motors' torque and torque-rate limits). A new target replans from the
  current reference motion, so a target far away is reached smoothly, not in one step. `s.robot_spec()["servo"]` has the
  exact limits and gains.
- Control runs at 100 Hz (10 ms per row), physics at 1000 Hz. A simulated episode ends at the latest at the task's
  horizon (25 s, 2500 rows).

### Observations
- World frame: metres, z up, the table top is the plane z = 0; quaternions are wxyz. Each arm's base pose is in the
  robot spec (`arms`).
- Cameras: `s.render_frame("overview")` (the whole workspace) or `s.render_frame("closeup")` (the working area), RGB 640
  x 480; `s.camera_info()` has their calibration. `s.proprio()` and `s.state()` (above) give the robot's and the scene's
  state.

### Arms and tools
One YAM, base on the table top at (0.05, -0.15, 0), yaw 90 deg (facing +y). Its gripper carries a blue upright paddle: a
box 12 mm thick (tool x) x 0.10 m wide (tool y) x 50 mm tall (tool z), centred at the tool frame origin; its striking
faces are normal to the tool x axis. The paddle hangs from a rigid adapter (part of the tool): a 14 mm x 14 mm vertical
post on the tool z axis, from the paddle's centre up through its top edge to tool z = 0.05. The YAM TCP (`yam_tcp`,
between the fingertips, 0.130 m beyond the flange; the fingers close along its y axis) is at (0, 0, 0.05) in the tool
frame, so with the paddle upright the gripper points straight down, right above the paddle's centre, and its fingers
close along the paddle's width (tool y). At the start the paddle is upright, rotated 0.2 rad (11.5 deg) about world z
(tool x axis along (cos 0.2, sin 0.2, 0)), its centre at (0.20, 0.15, 0.16). The post runs between the gripper's
fingertips. If you close the gripper to less than about 14 mm of aperture, the fingers touch the post, and the episode
ends as a collision with its own tool. The gripper starts fully open, at 0.0939 m.

### Safety
The task fails when an arm goes beyond the YAM's own safety limits. These limits cover joint positions, joint and finger
speeds, the hand's speed and acceleration, joint accelerations and jerks, motor torques, and how fast the torques
change. The numbers are in the robot spec's `safety_limits`. The limits apply to the motion as measured, whatever was
commanded (a catch or a strike moves the arm too). The servo's own reference motion must also stay within the same
speed, acceleration and jerk limits.

### Goal points
- The target zone is not marked: it is a circle about a hand's width across, centred on the table at (0.37, -0.44) in
  the world frame.

## Others
- State labels (`s.objects()`, `s.fixtures()`): `cue` is the sliding block, `payload` the ball; `latch` (in
  `s.fixtures()`) the gate.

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
