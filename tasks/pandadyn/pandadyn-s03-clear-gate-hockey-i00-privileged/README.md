# Panda Dynamic Scenes · Clear the blocker, recover and bank into the goal (S03) (privileged)

| | |
|---|---|
| Task ID | `pandadyn-s03-clear-gate-hockey-i00-privileged` |
| Benchmark | [Panda Dynamic Scenes](https://www.embodied-first-exam.ai/suite/pandadyn/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | I2RT YAM, one 6-joint arm with its linear two-finger gripper |
| Mode | privileged |
| Instance | `s03_clear_gate_hockey`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Touch the incoming puck with the paddle, then strike it into the blue blocker bar hard enough to push the bar aside. Let
the puck slide back toward you, then strike it again so that it banks off the green rail, without touching the grey one,
and crosses the goal line in front of the middle of the backstop while the bar is still pushed aside.

## Success criteria
The paddle is the arm's tool. The blocker is a bar on a rail; its rail position starts at 0. This instance's
designated rail is the green rail (along y at x = -0.14 m); the grey rail runs along x at y = -0.23 m. "Free" is the
time since the paddle's last contact with the puck.

Phases, in order:
1. `first_strike`: the paddle touches the puck.
2. `clear_blocker`: the puck hits the blocker while free for at least 0.15 s, at a horizontal speed (just before the
   hit) of 0.15 m/s or more; after that the blocker's rail position is above 0.065 m. A puck–blocker contact while free
   for less than 0.15 s fails the task.
3. `recover_deflection`: the puck's centre crosses x = 0.16 m heading -x, not touching the paddle and free for at least
   0.15 s.
4. `second_strike`: the paddle touches the puck.
5. `bank_and_goal`: since the paddle's last contact, the puck has begun a contact with the green rail while free for
   at least 0.1 s and has not touched the grey rail; it then crosses the goal line x = 0.46 m heading +x within 55 mm
   of y = 0.06 m, not touching the paddle, with the blocker's rail position above 0.065 m. A goal-line crossing in this
   phase without all of these fails the task.

A crossing: the puck's centre passes the line during one physics step.

Task failure: the paddle touching the blocker at any time.
Allowed contacts: the paddle may touch the puck; no other robot part may touch anything.
Horizon: 35 s of simulated time (3,500 control steps).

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
