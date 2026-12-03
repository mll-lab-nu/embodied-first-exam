# Panda Dynamic Scenes · Strike, catch and merge two balls (D02) (privileged)

## Task
Two balls roll down two lanes, one after the other. Touch each one with the left paddle once it has flown off its lane,
catch the first in the right cup and carry it away, then catch the second in the same cup and put both balls into the
basin.

## Goal
Success: the left paddle touches each ball after it has flown free off its lane (where it goes after that does not
matter); the right cup catches the first ball, carries it well away from where it caught it, and then catches the second
ball while still holding the first; finally both balls rest in the basin, the cup no longer touching them. A catch means
the ball drops into the cup from above after flying free and stays there.

The steps count only in this order. Once a step is done, it stays done. The replay ends as soon as the task is done or
has failed; the task also fails at once when:
- the first ball spills from the cup between its carry and the second catch;
- the task's horizon is reached before the task is done (Robot Interface);
- an object leaves the workspace (falls well below the table top or flies far away);
- a robot part touches what it may not: the paddle and the cup may touch only the balls, a tool must not touch its own
  arm, no other robot part may touch anything, and the two arms must never touch each other;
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
yam-0 (left): base at (0.05, -0.42, 0), yaw pi/3 (facing world (0.5, 0.87, 0)), at the front edge of the table beside
the lane exits. It carries a flat rigid paddle, 0.14 m long, 0.05 m tall and 12 mm thick. A side adapter runs forward
from the gripper and then sideways to the paddle's +y end. The tool frame is the paddle's centre, with x normal to its
faces, y along its length and z along its height. In the tool frame the YAM TCP (`yam_tcp`, between the fingertips,
0.130 m beyond the flange; the fingers close along its y axis) is at (-0.12, +0.14, +0.04): 0.12 m behind the paddle
centre (tool -x), 0.14 m to the tool +y side and 0.04 m along tool +z. Start: paddle centre at (0.14, -0.17, 0.20),
quaternion (0.8282, 0.4782, 0.1462, 0.2532): the face normal (tool x) is horizontal, along world (0.83, 0.56, 0) (yawed
34 deg from world x toward +y), and the paddle is rolled 60 deg about it, so its length (tool y) rises along world
(-0.28, 0.41, 0.87). The adapter end is the upper end, and the TCP starts about 0.14 m above the paddle centre, at
(0.02, -0.21, 0.34). yam-1 (right): base at (0.46, 0.08, 0), yaw pi (facing -x). It carries an open-top square cup, 0.14
m x 0.14 m inside, with four 0.055 m high, 5 mm thick walls and a 5 mm floor, held by an adapter on its tool -x wall.
The tool frame is the centre of the cup floor's inner surface, z up out of the cup. The TCP sits 0.12 m along tool -x
and 0.04 m above the tool frame. Start: cup frame at (0.27, -0.12, 0.05), quaternion (0, 0, 0, 1) (yawed 180 deg: tool x
= world -x, tool y = world -y, cup upright). On both arms the tool's adapter runs between the fingertips. If you close a
gripper to less than about 12 mm of aperture, its fingers touch the adapter, and the episode ends as a collision with
its own tool. Both grippers start fully open, at 0.0939 m.

### Safety
The task fails when an arm goes beyond the YAM's own safety limits. These limits cover joint positions, joint and finger
speeds, the hand's speed and acceleration, joint accelerations and jerks, motor torques, and how fast the torques
change. The numbers are in the robot spec's `safety_limits`. The limits apply to the motion as measured, whatever was
commanded (a catch or a strike moves the arm too). The servo's own reference motion must also stay within the same
speed, acceleration and jerk limits.

## Others
- State labels (`s.objects()`, `s.fixtures()`): `ball1` is the ball released first, `ball2` the other; `gate0` and
  `gate1` (in `s.fixtures()`) are their shutters.
- The first ball starts rolling almost at once; the second is released by itself a few seconds later, whatever has
  happened to the first.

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
