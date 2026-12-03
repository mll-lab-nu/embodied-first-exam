# Panda Dynamic Scenes · Cylinder rescue, guide route and oriented delivery (S11) (privileged)

## Task
Catch the rolling cylinder in the tray as it comes off the lane and settle it lying left to right. Put it into the guide
channel near its entry, let it run out past the far end by itself, catch it again in the tray, and lay it, still left to
right, into the sliding pocket while the pocket is moving.

## Goal
Success: the tray intercepts the cylinder once it is off the lane and brings it to rest in the tray, its long axis
pointing left to right; the tray puts it into the guide channel near the channel's entry and lets it travel out past the
far end, not touching it then; the tray catches it again at the exit, lying left to right and settled; finally the
cylinder lies left to right in the moving pocket and rests there, off the tray, while the pocket moves.

The steps count only in this order. Once a step is done, it stays done. The replay ends as soon as the task is done or
has failed; the task also fails at once when:
- the cylinder touches the table after it has been caught;
- the task's horizon is reached before the task is done (Robot Interface);
- an object leaves the workspace (falls well below the table top or flies far away);
- a robot part touches what it may not: only the tray may touch anything, and only the cylinder;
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
  5 % (jerk) of the YAM's joint speed, acceleration and jerk limits, and the arm tracks that reference with torque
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
One YAM, base at (-0.30, -0.05, 0.15) facing +x (yaw 0): it stands on a pedestal, its base 0.15 m above the table top.
Its gripper carries a 'receiver': a square tray 0.11 m x 0.11 m inside, walls 30 mm high and 5 mm thick, floor 5 mm
thick. The wall on the tool frame's -x side is missing (open side). The tool frame is the centre of the floor's top
surface, z up out of the tray. The tray is side-mounted: a short riser drops from the gripper to an L-shaped adapter
bar, which runs to the top of the tray's -y wall. In the tool frame the YAM TCP (`yam_tcp`, between the fingertips,
0.130 m beyond the flange; the fingers close along its y axis) is at (-0.12, -0.12, +0.08), so the tray sits 12 cm ahead
of, 12 cm to the side of and 8 cm below the TCP. At the start the tray is level (identity orientation; open side facing
world -x), centre at (0.10, 0.0, 0.09). The tool's adapter runs between the gripper's fingertips. If you close the
gripper to less than about 12 mm of aperture, the fingers touch the adapter, and the episode ends as a collision with
its own tool. The gripper starts fully open, at 0.0939 m.

### Safety
The task fails when an arm goes beyond the YAM's own safety limits. These limits cover joint positions, joint and finger
speeds, the hand's speed and acceleration, joint accelerations and jerks, motor torques, and how fast the torques
change. The numbers are in the robot spec's `safety_limits`. The limits apply to the motion as measured, whatever was
commanded (a catch or a strike moves the arm too). The servo's own reference motion must also stay within the same
speed, acceleration and jerk limits.

## Others
- State labels (`s.objects()`, `s.fixtures()`): `cylinder` is the cylinder; `pocket` (in `s.fixtures()`) the sliding
  pocket.
- The cylinder is already rolling when the episode starts and leaves the lane about 0.6 s later.
- The pocket slides back and forth along world x by itself, starting near the middle of its stroke and moving toward
  +x; it slows down and reverses at each end, and it moves fast enough for the delivery except near its turning
  points.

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
