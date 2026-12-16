# HumanoidBench · door (privileged)

| | |
|---|---|
| Task ID | `humanoidbench-manip-door-i00-privileged` |
| Benchmark | [HumanoidBench](https://humanoid-bench.github.io/) (Sferrazza et al., 2024), upstream `carlosferrazza/humanoid-bench@cb11890` |
| Robot | Unitree H1 humanoid, 19 position-controlled actuators (HumanoidBench `h1`) |
| Mode | privileged |
| Instance | `door`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Open the door by pressing the handle and pulling it towards you, then walk through the doorway.

## Success criteria
Pass mark: an episode return of at least 600, upstream's success bar, where the return is the sum of
HumanoidBench's per-step `door` reward over the episode. Each control step earns between 0 and 1, from how far the
door is swung open (the largest share), how far its handle is turned, a hand near the handle, the robot standing
upright with little actuator effort, and the robot's torso being through the doorway. An episode is at most
1,000 control steps (20 s at 50 Hz).

Termination (the episode ends at once as a failure): the robot falls, its pelvis below 0.58 m.

Graded file: `/app/output/trajectory.npz`, as `s.save_trajectory(...)` writes it: this task's name (`door`) and at
most 1,000 rows of 19 finite servo targets, one row per control step (values outside [-1, 1] are
clipped). After the agent's session it is replayed once, open-loop, from the frozen start (`tests/instance.npz`) in a
fresh process of a separate verifier container without network, the only place the reward exists. The task is passed
if the replayed episode's return reaches the pass mark. The replay stops at the first of the terminations above; rows
after it are not run. Only the trajectory is scored (`gen.py` and `NOTES.md` are not). A missing file, a file for
another task, or one that is not such an array scores 0; an error inside the grader is reported as `grader_error`
(infrastructure), not as a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 16 | 20 GiB | 2048 | no GPU | 10 GiB |
| verifier | 4 | 8 GiB | no cap | no GPU | no cap |

- GPU: not needed.

## License
HumanoidBench (Sferrazza et al., 2024; <https://github.com/carlosferrazza/humanoid-bench>) is released under the MIT
License, copyright (c) 2024 Robot Learning Lab, UC Berkeley. The image's notice is
`images/humanoidbench/LICENSE.humanoid-bench`; this task's `rewards.json` carries upstream's code under that license.
Robot models shipped with upstream: the Unitree H1 model (BSD 3-Clause, copyright Unitree Robotics) and, on the
two-handed H1, the Shadow Hand model from MuJoCo Menagerie (Apache License 2.0). No non-commercial terms apply.
