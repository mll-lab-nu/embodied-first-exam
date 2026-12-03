# Panda Dynamic Scenes · Sliding receive, inertial staging and moving hand-off (S05) (privileged)

| | |
|---|---|
| Task ID | `pandadyn-s05-sliding-receive-align-deliver-i00-privileged` |
| Benchmark | [Panda Dynamic Scenes](https://www.embodied-first-exam.ai/suite/pandadyn/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | I2RT YAM, one 6-joint arm with its linear two-finger gripper |
| Mode | privileged |
| Instance | `s05_sliding_receive_align_deliver`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Receive the cube that slides off the lane in the tray and slide it, keeping the tray level, to the staging point in the
tray. Carry it through the two waypoints, bring the tray to the match point beside the sliding platform, moving with it,
and put the cube onto the platform.

## Success criteria
The tray is the arm's tool, 0.18 m square inside and open on its -x side; its frame's origin is the centre of its
floor. The block is a 36 mm cube. The block is on the tray when it touched the tray within the last 25 ms.

Phases, in order:
1. `source_to_tray`: after the block has touched the source lane, the block is on the tray, does not touch the lane,
   its centre is at x > 0.12 m and it moves at less than 0.05 m/s relative to the tray, for 0.10 s. Its tray-frame
   position at that moment is recorded.
2. `inertial_staging`: at some moment of this phase the YAM's TCP accelerates horizontally at more than 0.54 m/s², and
   the block has slid more than 25 mm (horizontally, tray frame) from its recorded position; then the block is on the
   tray, its centre within 14 mm of the staging point (0.03, 0) of the tray frame, moving at less than 0.045 m/s
   relative to the tray, for 0.3 s. The tray tilted more than 2.1° from level during this phase fails the task.
3. `transport_turn`: with the block on the tray, the tray's origin comes within 22 mm of waypoint A (0.13, -0.05,
   0.13), and later within 22 mm of waypoint B (0.22, -0.12, 0.13).
4. `match_receiver`: with the block on the tray, the tray's origin is within 12 mm of the point 0.34 m along +x and 8
   mm above the sliding platform's origin, and the tray's velocity differs from the platform's by less than 0.05 m/s.
   The platform slides at up to 0.04 m/s.
5. `support_transfer`: the block touches the platform, is not on the tray, its centre is within 70 mm of the platform's
   origin in x and in y, and it moves at less than 0.045 m/s relative to the platform, for 0.5 s.

Task failure: during phases 2 to 4, the block's centre more than 15 mm below the tray floor or more than 0.11 m from
its centre in x or y (tray frame).
Allowed contacts: the tray may touch the block; no other robot part may touch anything.
Horizon: 25 s of simulated time (2,500 control steps).

Phases count only in order: each phase's condition is checked after every 1 ms physics step, and only once the phase
before it is complete. A condition "for t s" must hold at every physics step over t s; a break restarts it. Positions
are in the world frame (metres, z up, the table top is the plane z = 0); "horizontally" means in x and y.

Failures shared by every task (each ends the episode at once, in any phase):
- a forbidden contact: two arms touching each other (tools included); an arm touching itself, except its two fingers
  touching each other (a finger touching the arm's own tool counts); any robot part, tool included, touching anything
  the allowed contacts above do not list (the table, the floor and the arm pedestals included); any contact in the
  scene that penetrates deeper than 4 mm;
- a violation of the I2RT YAM's safety limits by an arm, checked at every physics step: a joint more than 0.002 rad
  beyond its position limits; measured joint speeds above 101 % of the limits (5.555 rad/s for joints 1-3, 12.625 rad/s
  for joints 4-6); a finger faster than 0.102 m/s; the TCP faster than 1.01 x 1.7 m/s or 1.01 x 2.5 rad/s, measured or
  in the servo's reference motion; a motor torque above 28 N m (joints 1-3) or 10 N m (joints 4-6), or one changing
  faster than 600 N m/s (joints 1-3) or 300 N m/s (joints 4-6); reference joint speeds, accelerations or jerks above the
  YAM's limits; measured
  joint accelerations or jerks, or measured or reference TCP accelerations (13 m/s², 25 rad/s²), averaged over 20 ms,
  above 105 % of the limits;
- an object leaving the workspace (its centre below z = -0.2 m or more than 1.8 m from the world origin horizontally),
  or a non-finite object position;
- the task's horizon (above) reached before the last phase is complete.

Graded file: `/app/output/trajectory.npz`, as `Session.save_trajectory(...)` writes it: `task` naming this task and
`actions`, a finite array with one row per 10 ms control step (7 values per arm: 6 joint-position targets and the total
gripper aperture) and at most 4,500 rows. Each row's joint targets are clipped to the joint limits and its aperture to
[0, 0.0939] m before it runs. After the agent's session the verifier replays the file once, open-loop, in a fresh
process of a separate container without network, from its own copy of the frozen instance. The replay stops at the end
of the first control step in which the task has completed or failed (later rows are never run), or when the rows run
out. The task is passed if, at that point, the last phase is complete and no failure has been recorded. A missing file,
a file for another task, a file that is not such an array, a replay that ends without completing every phase, and a
simulator error on the agent's rows (for example the servo's trajectory generator failing) score 0. A rebuilt start that
does not match the frozen instance's state hash, a replay that gives no result or runs past its time limit (300 s plus
0.1 s per row), or any other error in the grader is an infrastructure error, not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 5 | 10 GiB | 1024 | 3 GiB | 10 GiB |
| verifier | 4 | 8 GiB | no cap | 3 GiB | no cap |

- GPU: any NVIDIA GPU, held by `main`.
- Recommended GPU: any 8 GB+ NVIDIA GPU with Vulkan (RTX 4090 / L4).

## License
Panda Dynamic Scenes is an original suite of Embodied First Exam. Its environment package (`images/pandadyn/panda_dynamics/`) is released
with this repository under the repository's MIT License. The simulation stack in the image: ManiSkill 3 (Apache License
2.0), the I2RT YAM arm model (`robots/yam/`, built from I2RT's URDF and meshes, MIT), SAPIEN (MIT), Ruckig community
version (MIT), PyTorch (BSD 3-Clause). No non-commercial terms apply.
