# RoboARC · IKEA 365+ serving stand (standard)

## Task
Rebuild the IKEA 365+ serving stand: take the screw out of member A and set it down by itself, away from both members,
lay member B across member A, and screw the screw back in through both members until it seats. After that, lift the
stand about a hand's width off the bench, turn it upside down in the air, set it down and put the bowl on it. Then let
go of everything and move both arms clear.

## Goal
Success: these steps were done in that order, and at the end the screw is seated through both members, member B lies
across member A, and the stand is upside down on the bench with the bowl on it, standing firmly on its own; no arm
touches any part and everything is still. Forcing parts deep into each other breaks the simulation and ends the episode
at once, without success.

When you are done, send `/finish` to end the episode and get it graded. Only the state at that point counts. Make sure
everything is at rest when you send `/finish`.

Rules:
- **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
  benchmark's demonstrations, trained policies); trials are reviewed.
- One episode, no reset: what you knock over stays knocked over.
- You get only the cameras and the robot's own sensor readings: no object poses, no scene layout, no success signal.

## Robot Interface
Two 6-DoF I2RT YAM arms with linear parallel-jaw grippers (MuJoCo Menagerie `i2rt_yam`), side by side and facing the
same way at a table (RoboARC's IKEA furniture-assembly suite, MuJoCo). The robot runs as a service you reach through its
client or its MCP tools, as if it were real hardware: one live episode.

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Client
`/opt/tools/rcb_client.py` (already installed; `python` from any directory):
```python
from rcb_client import Robot
r = Robot()                                    # finds the service (sim:8000 / localhost:8000), waits until it is ready
spec = r.spec()                                # action layout and limits, cameras (intrinsics, mounts), proprio layout, world frame, budget
obs = r.get_obs()                              # current frames: obs.last[cam] -> uint8 (480, 640, 3)
obs = r.get_obs(depth=True)                    # + obs.last_depth[cam] -> float32 (480, 640) z-depth in metres (0 = no reading)
obs.meta["cameras"][cam]                       # intrinsic_cv, extrinsic_cv (world -> camera, OpenCV axes), cam2world_gl
obs.group("tcp_pose", now=True)                # proprio groups: joint_pos, joint_vel, gripper_opening, tcp_pose, joint_cmd, joint_effort
res = r.submit("joint_position", rows, dt=0.0025, interpolate="linear", cameras=["top"], video="mp4")
res.meta["executed_rows"], res.meta["clipped"], res.meta["done"], res.meta["reason"], res.meta["time_left_s"]
res.video["top"]                               # mp4 bytes of the chunk; video="frames" gives res.frames[cam] (N, H, W, 3)
obs = r.hold(2.0)                              # hold the last command, simulate 2 s and return the video
obs = r.get_obs(last_s=1.0)                    # the frames recorded over the last 1 s (reading moves no time)
r.fk(q); r.ik({"left_tcp": [x, y, z, qw, qx, qy, qz]})   # stateless kinematics on the robot's model
r.status()                                     # calls, control steps, done, reason, time left
```

A connection error means the service crashed and is resuming the SAME episode: call `r.wait_ready()` and check
`r.status()` before you continue (`spec()["on_service_error"]`). One call returns at most 1000 images.

One control step takes about 6.1 ms of wall clock here (the simulation runs at about 0.41x real time), so a `submit` of
the maximum 10 s chunk takes about 24 s. The client waits long enough for any call; a client timeout or a connection
error means the connection or the service failed (above), not that the call is still on its way: do not resend it
blindly. `r.operation_status()` (the last call's operation, or `r.operation_status(operation_id)`) asks the service what
became of a call.

### MCP tools
- The same service is also an MCP server, `efe-robot` (in your tool list), with one tool per endpoint: `spec`,
  `observe`, `submit`, `kinematics`, `finish`. A tool takes its endpoint's request fields (any other field in `fields`)
  and returns the service's reply `meta` unchanged; images, arrays and video are written as files under `/app/obs/`
  (`.png`, `.npy`, `.mp4`) and the result lists them. Long action chunks can be passed as a file (`actions_file`).
- `observe` returns at once with what is already recorded: the current frame, or the last `last_s` seconds. Time passes
  only through `submit`, which answers when its rows have run; a `submit` with `interpolate` "hold", `seconds` and no
  rows lets time pass with the robot holding still.
- A call still running after 45 s returns `pending` with an `operation` id; `observe(operation=id)` collects its reply.
- The client and the tools drive the same robot in the same episode; use either, or both.

### Actions
- **Action** `joint_position`: rows of 14 values, float32 or float64, layout
  `spec()["action_types"]["joint_position"]["layout"]`: per arm (`left_`, then `right_`): `joint1`..`joint6` = joint
  position targets (rad), `gripper` = finger position target (m): one finger's travel, 0 = closed (the pads touching) ..
  0.04695 = open; one drive moves one finger, with a force limit of 30 N, and the other finger follows it. One control
  step is 2.5 ms (400 Hz: the row is applied for 4 physics steps of 0.625 ms). `dt` must be a multiple of 0.0025 s (at
  most 0.5 s); `hold` keeps each row for its `dt`, `linear` interpolates the arm targets. A chunk covers at most 10 s.
  Out-of-range values are clipped to the actuator's control range and reported in `meta["clipped"]`. Speed rule (the
  robot's real limits; clamp, not fail): arm joint targets move at most 0.01375 rad per control step on joints 1-3
  (`joint1`..`joint3`: 5.5 rad/s) and 0.03125 rad on joints 4-6 (`joint4`..`joint6`: 12.5 rad/s). These are the I2RT
  YAM's joint speed limits (`spec()["robot_spec"]["controller"]`). A row that asks for more takes the control steps it
  needs, and `meta["clipped"]` says so. The gripper command is not limited; it switches to its new value at the start of
  its row. The arms are position servos with the scene's gains and force limits; use `obs.group("joint_cmd", now=True)`
  as the starting row to move smoothly.

### Observations
- **Cameras** (the YAMLab station's three, 640 x 480, vertical field of view about 63 deg): `top` (static; it is fixed
  above and behind the two arm bases and looks down and forward over the whole table top: the far edge of the table is
  towards the top of its image, the arm bases are at the bottom, the left arm is on the left), `left_wrist` and
  `right_wrist` (on each arm's last link, above its gripper, looking along its fingers; they move, so use the pose that
  comes with each frame). Intrinsics and mounts in `spec()["cameras"]`, the per-frame world -> camera pose in every
  response; depth on request.
- **Proprioception** (`spec()["proprio_layout"]`, groups in `spec()["proprio_groups"]`): per arm the 6 joint positions
  and velocities, the gripper opening (m), the tool-frame pose (`left_tcp` / `right_tcp`, between the fingertips; x y z
  + qw qx qy qz, world frame), the applied commands and the actuator forces.
- **World frame**: origin at the left arm's base link (`left_arm`) on its mounting, +z up, x along that arm's forward
  direction; metres, quaternions **WXYZ**. The proprio tool-frame poses, the camera extrinsics and mounts and
  `/kinematics` are all in it; no positions of the scene are given. `spec()["robot_spec"]["base"]` gives the right arm's
  base pose in it (the rig's fixed geometry).
- Not available (simulator privilege): part poses, positions of anything in the scene, the scene files, contact forces
  on parts, the success check itself.

### Grasping
- Grasps are physical: only the friction of the finger contacts holds a part; nothing attaches it to a gripper.

## Others
- The screw goes in only by being turned. Once it is seated, the screw and member B lock to member A where they are.

## Limits
- Time: 10800 s of wall-clock time from the start of your session. Everything counts, including waiting for the service.
  At the end you are stopped without warning. Time left: `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`).
  Trust this file: the `time_left_s` in the service's replies starts only at your first request. A call into a
  long-running process can block for its whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 4 CPUs, 10 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`),
  no GPU; the simulator runs in its own container and does not count. Going over a cap can get a process killed (the CPU
  cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: none. You get one episode.
- Finish: if you never send `/finish`, the episode is graded when your session ends.
