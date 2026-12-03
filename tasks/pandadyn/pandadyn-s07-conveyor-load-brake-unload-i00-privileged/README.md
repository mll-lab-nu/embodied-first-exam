# Panda Dynamic Scenes · Conveyor pick, carriage load, braking and dock unload (S07) (privileged)

| | |
|---|---|
| Task ID | `pandadyn-s07-conveyor-load-brake-unload-i00-privileged` |
| Benchmark | [Panda Dynamic Scenes](https://www.embodied-first-exam.ai/suite/pandadyn/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | I2RT YAM, one 6-joint arm with its linear two-finger gripper |
| Mode | privileged |
| Instance | `s07_conveyor_load_brake_unload`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Grasp the part from the moving conveyor, lift it about a hand's width and set it on the coasting carriage, letting go
while the carriage is moving. Then grip the carriage's handle and stop it, with the part still on it, before it reaches
the end of its rail; finally lift the part off and set it down in the dock.

## Success criteria
The arm has no tool (its bare gripper). The gripper grips an object when both of its fingers touch it (impulse above
1e-7 N s in that physics step). The part is a 36 mm cube.

Phases, in order:
1. `moving_acquisition`: the gripper grips the part while the part moves faster than 0.025 m/s; after that, gripped,
   the part's centre is above z = 0.155 m.
2. `loaded_carriage_release`: the part touches the carriage, is not gripped, and the carriage moves faster than 0.025
   m/s.
3. `handle_braking`: the gripper grips the carriage with every finger–carriage contact point of that physics step on
   the carriage's vertical handle (its box grown by 2 mm); the carriage moves slower than 0.012 m/s; and the part
   touches the carriage within 70 mm of its centre in x and y (carriage frame); for 0.25 s.
4. `payload_regrasp`: the part is gripped, its centre above z = 0.155 m, not touching the carriage.
5. `dock_deposit`: the part is not gripped, touches the dock, its centre is within 40 mm of (-0.30, 0.22)
   horizontally, and it moves slower than 0.03 m/s, for 0.5 s.

Task failures: the carriage within 5 mm of either end of its rail (±0.30 m) before phase 4 starts; the part's centre
below z = 0.05 m during phases 3 and 4.
Allowed contacts: the fingers may touch the part and the carriage's moving body (its tray and handle); no other robot
part may touch anything.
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
