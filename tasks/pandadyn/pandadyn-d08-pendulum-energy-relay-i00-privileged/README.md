# Panda Dynamic Scenes · Pendulum energy relay (D08) (privileged)

| | |
|---|---|
| Task ID | `pandadyn-d08-pendulum-energy-relay-i00-privileged` |
| Benchmark | [Panda Dynamic Scenes](https://www.embodied-first-exam.ai/suite/pandadyn/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | Two I2RT YAM arms, each with 6 joints and its linear two-finger gripper |
| Mode | privileged |
| Instance | `d08_pendulum_energy_relay`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Push the hanging pendulum with the left paddle so that it swings toward the right arm. Catch it with the right paddle
while it still swings fast, brake most of its swing and push it back toward the left arm; touch it again with the left
paddle and bring it to hang still, straight down.

## Success criteria
The left fork is yam-0's tool and the right fork yam-1's. q is the pendulum's hinge angle (0 = hanging straight
down; q < 0 is a swing toward the right arm, q > 0 toward the left arm) and ω its angular velocity. The swing energy
is the pendulum's potential and kinetic energy relative to hanging at rest.

Phases, in order:
1. `left_excitation`: the left fork touches the pendulum while the fork moves faster than 0.03 m/s; after that q <
   -0.18 rad.
2. `right_braking`: a brake starts when the right fork begins to touch the pendulum (it did not touch it in the physics
   step before), the left fork not touching it, while |ω| (in the step before) is at least 1.0 rad/s; the swing energy
   then is recorded. Within 0.5 s of that start, with no left-fork contact in between, the right fork touches the
   pendulum, |ω| < 0.45 rad/s and the swing energy is at most 40 % of the recorded one. A left-fork contact or the 0.5 s
   passing cancels the brake; a new start is needed.
3. `right_return_impulse`: the right fork touches the pendulum while moving faster than 0.03 m/s; after that q > 0.12
   rad and ω > 0.25 rad/s, the right fork not touching it.
4. `left_recovery`: the left fork touches the pendulum.
5. `low_energy_hold`: |q| < 0.055 rad and |ω| < 0.12 rad/s, the right fork not touching the pendulum, for 1.0 s.

Allowed contacts: each fork may touch the pendulum's swinging rod and ball, not its hinge base; no other robot part may
touch anything.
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
