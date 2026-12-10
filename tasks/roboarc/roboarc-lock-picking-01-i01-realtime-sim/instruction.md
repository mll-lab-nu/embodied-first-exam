# RoboARC · lock_picking (realtime-sim)

## Task
Pick up the two-tab key from its rest and push it through both rotor plates and the END plate, passing its tabs only
through the plates' slots.

## Goal
Success: the key goes through both rotor plates and the END plate at once, far enough that its leading tab is clear past
the END plate, and neither the shaft nor a tab was ever forced through solid plate. Turning a rotor past one of its
stops ends the episode as a failure. Dropping the key off the table ends the episode as a failure.

When you are done, send `/finish` to end the episode and get it graded. Only the state at that point counts. Make sure
everything is at rest when you send `/finish`.

Rules:
- **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
  benchmark's demonstrations, trained policies); trials are reviewed.
- Episodes and resets: you have 3 resets (`spec()["budget"]["reset"]`; `resets_left` in each reply's `meta` shows how
  many are left). A reset puts the robot and the scene back on the same frozen starting state and starts a new episode,
  paused until your next command. Rebuilding the scene takes a few seconds. You can reset while an episode runs (it is
  abandoned) or after one has ended. Only the last episode is graded: an episode you reset away is never graded. Do not
  stop early: as long as the episode is still running, or you have a reset left, the run can still pass.
- You get only the cameras, the robot's own sensor readings and the safety readings (Robot Interface): no object poses,
  no scene layout, no success signal.

## Robot Interface
Two 6-DoF I2RT YAM arms with linear parallel-jaw grippers on fixed bases, at a table (RoboARC, MuJoCo). First you get a
practice simulator of the same scene, pausable. Then the robot runs as a service you reach through its client or its MCP
tools, as if it were real hardware, on a clock that does not stop while you think. Slowdown: S = 6: the world runs at
1/S of real speed, one control step (25 ms of robot time) every 150 ms of wall-clock time
(`spec()["timing"]["slowdown"]`).

`POST /finish` (client `r.finish()`, MCP tool `finish`): ends the episode; it is graded right away.

### Practice simulator
Before the live episode you get a practice simulator: a copy of this scene in which each object's start position (by a
few millimetres), its start heading (by up to a few degrees) and its mass and friction (within 10 %) differ slightly
from the live scene. It is pausable: time passes only inside `submit` and `hold`, which answer when their rows have run,
and `reset` starts a new practice episode as often as you like. It never shows whether you succeeded and is never
graded. Reach it with `from practice_client import Robot` (`/opt/tools/practice_client.py`: the standard client's calls,
on the practice copy only) or with the MCP server `efe-practice`. It closes for good when the live episode's clock first
starts (your first live `submit`); every practice call then fails with `practice_closed`. Practising counts against your
time limit.

### Client
`/opt/tools/rcb_client.py` (protocol `eai-standard/3.0`, realtime mode). Its docstring (`help(rcb_client)`) is the full
reference.

| call | what it does |
|---|---|
| `r = Robot()` | connects and waits until the scene is ready |
| `r.spec()` | the robot's facts: the action layouts and limits, `control_dt` (0.025 s), `timing`, the cameras and their calibration, `proprio_layout` / `proprio_groups`, `robot_spec`, `kinematics`, `world`, `budget` |
| `r.status()` | `calls`, `rows`, `control_steps`, `done`, `reason`, `elapsed_s`, `running`, `planned_steps`, `lag_s`, and `episode`, `resets_left`, `control_steps_total` (all episodes) |
| `r.submit("joint_position", A, dt=0.025, interpolate="linear", at=None, cameras=None)` | plans `A`, rows of 14 targets `dt` seconds apart (a chunk covers at most 10 s), from step `at`; answers at once; the first one starts the episode's clock |
| `r.submit("ee_pose", P, dt=0.025, interpolate="linear", at=None, cameras=None)` | the same with rows of 16 tool-frame targets (Actions) |
| `r.hold(seconds, at=None, cameras=None)` | plans holding the targets in force for `seconds` of robot time from step `at` |
| `r.get_obs(cameras=None, last_s=0, include_depth=False, video="frames")` | the robot now, or with `last_s=n` what the cameras recorded over the last n seconds; it never waits |
| `r.reset(cameras=None, include_depth=False)` | a new episode from the frozen starting state, paused (at most 3 in all); returns the start's frames |
| `r.finish()` | ends the episode; it is graded right away |

One call returns at most 3000 images. No call is refused for its images. While 8 answers with images are still waiting
to be read, a `submit` or a `get_obs()` answers without its frames and sets `meta["frames_skipped"]`. The answers are
binary (RCB1) and come back decoded: `res.meta` (the counters, `done`, `reason`, `proprio["now"]`, `clipped`,
`safety`), `res.last[camera]` (the last frame), `res.frames` or `res.video` (what the cameras recorded),
`res.depth[camera]` (with `include_depth=True`, z-depth in metres, 0 = no reading), `res.proprio` (proprioception rows).
A malformed request raises `ValueError` and changes nothing. `cameras=None` means all three: name the one you need, or
`[]` for none. There is no kinematics endpoint: `spec()["kinematics"]` and `spec()["robot_spec"]` give the joints,
links and tool frames, and `ee_pose` rows are solved by the service.

`meta["done"]` and `meta["reason"]` tell how an episode ended. `meta["reason"]` is `finished` after your finish,
`failed` (the task's failure rule; `meta["why"]` names it), `step_limit` at the step cap, or `error` after a simulator
error. `r.reset()` returns the new start's frames and proprioception; `meta["episode"]` and `meta["resets_left"]` count
the episodes. If the service crashes, a call fails with a connection error. The service then restarts and resumes the
same episode, paused (never a reset). `r.status()` answers again once it is back; check `control_steps` before you
continue.

```python
from rcb_client import Robot
import numpy as np
r = Robot()
q0 = np.asarray(r.get_obs(cameras=[]).meta["proprio"]["now"][:14])     # the robot at the frozen start (no time passes)
rows = ...                                                             # (T, 14) targets, one per control step
res = r.submit("joint_position", rows, dt=0.025, interpolate="hold", at=0, cameras=[])   # starts the clock
while not r.status()["done"]:
    ...                                                                # plan the next chunk (at=...) or stream rows
r.finish()
```

### MCP tools
- The same service is also an MCP server, `efe-robot` (in your tool list), with one tool per endpoint: `spec`,
  `observe`, `submit`, `reset`, `finish`. A tool takes its endpoint's request fields (any other field in `fields`) and
  returns the service's reply `meta` unchanged; images, arrays and video are written as files under `/app/obs/` (`.png`,
  `.npy`, `.mp4`) and the result lists them. Long action chunks can be passed as a file (`actions_file`).
- `observe` returns at once with what is already recorded: the current frame, or the last `last_s` seconds. `submit`
  answers at once, as the endpoint does. The clock does not wait for a tool call, and a call also takes your harness's
  own time; each result's `tool_s` is the tool's part.
- A call still running after 45 s returns `pending` with an `operation` id; `observe(operation=id)` collects its reply.
- The client and the tools drive the same robot in the same episode; use either, or both.
- The practice simulator is a second MCP server, `efe-practice`, with the tools `spec`, `observe`, `submit`, `reset` on
  the practice copy (http://localhost:8001); it closes when the live episode's clock first starts.

### Actions
- `joint_position` (14): `left/joint1`, `left/joint2`, `left/joint3`, `left/joint4`, `left/joint5`, `left/joint6`,
  `left_native_gripper`, `right/joint1`, `right/joint2`, `right/joint3`, `right/joint4`, `right/joint5`, `right/joint6`,
  `right_native_gripper`. arm `left`: 6 joint targets (rad), then `left_native_gripper` = native drive target (m, limits
  0 .. 0.04695: 0 = closed, 0.04695 = open, one finger's travel; open/closed targets in robot_spec); arm `right`: 6
  joint targets (rad), then `right_native_gripper` = native drive target (m, limits 0 .. 0.04695: 0 = closed, 0.04695 =
  open, one finger's travel; open/closed targets in robot_spec). Absolute targets tracked by PD controllers. Rows are
  `dt` apart (`1/40 ≤ dt ≤ 0.5` s, a multiple of the control period). A chunk may cover at most 10 s. Out-of-limit
  values are clipped and listed in `meta["clipped"]`; the limits are in the spec. The gripper command is not
  interpolated: it switches to its new value at the start of its row. Use `obs.meta["proprio"]["now"][:14]` as the
  starting row to move smoothly. An arm joint target moves at most 0.04 rad per control step (1.6 rad/s, the same speed
  as `ee_pose` rows): a plan that asks for more is followed as fast as that, so the robot runs behind the plan (the
  clock does not wait for it). The proprio group `gripper_opening` is the measured gap between each gripper's finger
  pads in metres (0 = the pads touch); the gripper entries of `joint_pos` are in the unit of the gripper command above.
- `ee_pose` (16): per arm, in the order ['left', 'right'], `x y z qw qx qy qz gripper`. Poses are in the world frame
  (origin at the robot's root link on its mounting, +z up), which is also the frame of the proprio TCP pose and the
  camera extrinsics. Quaternions are wxyz. At every control step the service solves that step's pose (rows interpolated
  as for `joint_position`) by inverse kinematics (with no collision checking), from the joint targets in force, and
  drives the arm there in joint space. If the IK fails for an arm, that arm holds its targets for that step. The pose is
  each gripper's **tool frame** (TCP). Its approach and finger-closing axes are in `spec["robot_spec"]["tcp"]`. This is
  the same convention as the proprio TCP poses, so an observed pose is a valid target. If a step's IK solution lies more
  than 0.5 rad from the joint targets in force on any joint, that arm holds for that step, the same way as for a failed
  IK. For a small pose change, such a jump means another IK branch, which would swing the arm. Split long moves into
  rows a few cm and degrees apart.
- Both action types: no gripper target goes lower than 15 mm below the tabletop. A target that would bring any part of a
  gripper lower is stopped at that height and listed in `meta["clipped"]`.

### Observations
- Cameras: `top` (static; it is fixed above and behind the two arm bases and looks down and forward over the whole table
  top: the far edge of the table is towards the top of its image, the arm bases are at the bottom, the left arm is on
  the left); `left_wrist` (on the robot link `left/link_6`; it sits above the left gripper and looks along its fingers,
  whose tips are at the lower edge of its image: it shows what the left gripper is about to take or is holding; it
  moves, so use the pose that comes with each frame); `right_wrist` (on the robot link `right/link_6`; it sits above the
  right gripper and looks along its fingers, whose tips are at the lower edge of its image: it shows what the right
  gripper is about to take or is holding; it moves, so use the pose that comes with each frame). Resolution 640×480.
  `spec["cameras"][cam]` gives the intrinsics and the mounting. The mounting is either a static pose, or the parent link
  and the fixed offset (world_T_cam = FK(link) · `link_T_cam_cv`). A point (X, Y, Z) in a camera's OpenCV frame (x
  right, y down, z forward) appears at u = fx·X/Z + cx, v = fy·Y/Z + cy; depth is that Z. `spec["robot_spec"]` lists the
  joints with their position, velocity and effort limits, the grippers, the PD gains and the tool frames.
  `spec["world"]` gives the frame conventions: the world frame has its origin at the robot's root link on its mounting,
  with +z up. No positions of the scene are given.
- The safety readings (`meta["safety"]`, in every response) cover the episode so far (since its start or the last reset)
  and show each value next to its limit. They report forcing (the arms' pressing loads and forcing events); for rigid
  families, the deepest task contact, the longest time above its sustained limit and the review events; for soft
  families, the lowest rope / cord volume ratio; and the table-guard stops.

### Grasping
- Assisted grasping: a gripper whose command moves towards closed takes hold of a graspable part (lock_key) once all of
  this has held for 0.05 s: both fingers touch the same part inside its grasp region, the tool frame is within 6 cm of
  it, and the penetration is at most 2 mm. The part then follows the gripper rigidly. Any command that opens the gripper
  by more than 0.2 % of its travel releases the part. A hold is lost if the fingers open more than 15 %, the part drifts
  1 cm / 0.15 rad from its held pose, the hold has to push or pull its part with more than 30 N averaged over 20 ms, or
  no finger has touched the part for 0.2 s. The gripper must then open before it can take hold again. That force is
  reached when, for example, two held parts that hook into each other are pulled apart, or a held part is pressed into
  another object. Two grippers never hold the same part. Objects that are not graspable parts are grasped physically (by
  friction).
- Grasp regions (one sphere per graspable part): lock_key: radius 32 mm, on the key's handle. Both finger contacts must
  lie inside the part's sphere; a part touched elsewhere is grasped physically.

### Safety
- The fingertips reach about 14.4 mm beyond the tool frame (TCP) along its approach axis, open or closed. Arm drive
  torques are capped (the effort limits in robot_spec), so an arm pushing against an obstacle stalls at that torque. If
  any part of an arm is more than 5 mm deep in a fixed object (a fixture, the table), the arm is stopped where it is.
  For that control step its joint targets are set to its measured joints, so it stops pushing. The response does not
  report these stops.
- Forcing means an arm drive is near its torque cap while its gripper, or a part it holds, presses hard on something.
  Forcing is recorded as evidence (`meta["safety"]`) and shown to the reviewer when a success is reviewed. By itself, it
  does not end the episode or change the grade. If the simulator breaks down, the episode ends. Before your first
  command of the episode, that is an infrastructure error. After it, the attempt scores 0 and is held for review; if an
  arm was forcing just before the breakdown, it is your failure.

### Time and streaming
- You are far too slow to steer it turn by turn. One turn of yours (a model response, a tool call) takes seconds of
  wall-clock time, which is many control steps here. Drive the robot with a program: your own controller (Python in your
  container, with numpy and the client) that plans or streams the targets. Start it in the background
  (`nohup python /app/ctrl.py > /app/ctrl.log 2>&1 &`), or in the foreground if it ends when the episode ends. Use your
  turns to start episodes, read what happened, and improve the program.
- `submit` answers at once, with the robot as it is now: the rows you sent have not run yet. They become the plan from
  control step `at` (an episode step number; by default the next step). They replace whatever was planned from `at` on
  and keep what is planned before it. When the plan runs out, the last targets are held. `res.meta["control_steps"]` is
  the number of steps run so far in this episode, so the next step has that number. `res.meta["proprio"]["now"]` is the
  proprioception now. `res.meta["plan_end_step"]` is where the plan now ends.
- Open loop: plan a movement at once. Rows are `dt` apart (a multiple of 0.025 s), a chunk covers at most 10 s of robot
  time, and step `at = 0` is the episode's start.
  `r.submit("joint_position", rows, dt=0.025, interpolate="hold", at=0, cameras=[])` starts the clock and runs exactly
  those rows from the first step. Before the plan runs out, plan the next chunk with its own `at`, at most
  `spec()["timing"]["max_ahead_steps"]` steps ahead of the next control step.
- Closed loop: send one row per control step, `r.submit("joint_position", a[None], cameras=[])`, computed from the
  proprioception the previous call returned. `cameras=[]` skips the images (the fastest call).
- Latency: a reading is a few milliseconds old when it reaches you, and a row takes effect at the next control step at
  the earliest. A row whose step has already run when the request arrives is dropped; `res.meta["late_steps"]` counts
  them. The rest of the chunk applies from the next step.
- `get_obs()` reads the robot and the cameras now; `get_obs(last_s=n)` returns, without waiting, what the cameras
  recorded over the last n seconds (the robot keeps executing its plan). Rendering the three cameras takes about 50 ms
  on the service's GPU, time the simulator is not stepping: ask only for the cameras you need. `spec()["timing"]` states
  all this; `r.status()` shows `running` and `lag_s`.

### Episode clock
Time does not stop: an episode starts paused, on the frozen starting state, the arms holding their starting joints. Its
clock starts at your first `submit` and from then on the simulator runs one control step (25 ms of robot time) every 150
ms of wall-clock time, whether or not you send anything, until the episode ends. Between your commands each arm executes
what you planned, then holds its last targets; nothing pauses for you, not your thinking, not your tool calls. The scene
itself is static: nothing moves unless the robot moves it. When the episode ends at your `/finish` (or when your time is
up), the service keeps your last targets held for whatever is left of the task's confirmation window and judges the
state then (Goal).

## Others
- Objects here (the names the safety readings use): `lock_base`, `lock_disc_0`, `lock_frame_0`, `lock_disc_1`,
  `lock_frame_1`, `key_tray`, `key_tray_post_0`, `key_cradle_0_0`, `key_cradle_0_1`, `key_tray_post_1`,
  `key_cradle_1_0`, `key_cradle_1_1`, `lock_goal_post`, `lock_goal`, `lock_key`.
- Each rotor turns between two stops: from where it starts, only slightly one way and much further the other. Seen from
  the side the key enters, looking along the key toward END, the first rotor the key reaches turns further clockwise and
  the second further counterclockwise.

## Limits
- Time: 10800 s of wall-clock time from the start of your session. Everything counts, including the practice simulator
  and waiting for the service. At the end you are stopped without warning. Time left: `/run/rcb-limits/usage.json`
  (`time_left_s`, `deadline_utc`). Trust this file: the `time_left_s` in the service's replies starts only at your first
  request. A call into a long-running process can block for its whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 4 CPUs, 16 GiB memory, 4096 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`),
  no GPU; the simulator runs in its own container and does not count. Going over a cap can get a process killed (the CPU
  cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: at most 3 resets, each a new episode from the same frozen starting state; only the last episode is graded.
- Steps: at most 200,000 control steps, then the episode ends. Holds count as control steps too.
- Finish: if you never send `/finish`, the last episode is graded when your session ends.
