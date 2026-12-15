# Embodied Olympics · standing long jump (privileged)

| | |
|---|---|
| Task ID | `embodied-olympics-fun-standing-long-jump-i00-privileged` |
| Benchmark | [Embodied Olympics - Fun](https://github.com/CHIGUI0/roboolympics) (Embodied Olympics authors, 2026), upstream `CHIGUI0/roboolympics@7df999b` |
| Robot | Unitree G1 humanoid (1.32 m, 33 kg, 29 joints), with Unitree's walking and running policies |
| Mode | privileged |
| Instance | `standing_long_jump`, seed 0 |
| Time limit | 2 h |
| Reference solution | Included |

## Task
Do a standing long jump: from both feet, without a step, jump at least your own height (1.32 m) past the line, land on
your feet and stand.

## Success criteria
The robot stands with its feet side by side, their front ends 0.05 m behind the take-off line, facing the jump
direction. The jump is the first flight (no part of the robot on the ground) of at least 0.1 s. The referee's stages,
in order: take-off, landing, stand.
- Take-off: until the jump, no part of a foot on the ground is on or over the line (the whole foot counts, also its
  parts in the air); every ground contact of a foot is within 0.03 m of where that sole stood at the start (no run-up,
  no step); neither foot is off the ground for more than 0.05 s while the other is on it, so both feet leave within
  0.05 s of each other. Rising on the toes is allowed. The pelvis rises at least 0.05 m above its height at lift-off.
- Landing: the first contact after the flight is with the feet only. The mark is the point nearest the line at which
  any part of the robot touches the ground from that landing until the stand; it must stay at least 1.32 m beyond the
  line.
- Stand: steps after the landing are allowed; then for 1 s without a break, only the feet on the ground, the torso
  within 20 degrees of vertical, the pelvis slower than 0.35 m/s. The success is called when the 1 s is complete.

Fouls (each fails the attempt): a foot on or over the line, a step or shuffle, or one foot leaving the ground more than
0.05 s before the other, before the take-off; a flight whose pelvis does not rise 0.05 m; a landing not on the feet;
a mark short of 1.32 m. Fall (a failure at any time): the pelvis below 0.35 m, or any part other than the feet on the
ground. Time limit: 20 s (2,000 control steps).

Graded file: `/app/output/trajectory.npz`, as `s.save_trajectory()` writes it: an `actions` array of sim rows, one per
10 ms control step, and the task's family name. After the agent's session it is replayed once, open-loop, from the
frozen start, in a fresh process of a separate verifier container without network. Rows run one per control step
until the referee calls the attempt; rows after the call, and rows past the attempt's time limit, are not run. The
task is passed if the referee has called a success when the replay stops. If the rows run out before the referee's
call, the task is not passed. A row the robot cannot run (its first value, the mode, is not one of the robot's modes)
ends the replay at that row without a pass.

The physics diverging (a non-finite state, a bad acceleration, or the robot or a prop faster than 150 m/s) ends the
attempt as a failure, unless a success was called in an earlier control step. Only the trajectory is scored (`gen.py`
and `NOTES.md` are not). A missing file, a file that is not such an array (a link, over 64 MB, more than 40,000 rows,
the wrong row width), a file for another task, or a non-finite value in the rows that are used scores 0. An image that
no longer rebuilds the frozen start, or a replay that crashes or runs over 600 s, is an infrastructure failure, not a
score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 8 | 16 GiB | 1024 | no GPU | 10 GiB |
| verifier | 4 | 8 GiB | no cap | no GPU | no cap |

- GPU: not needed.

## License
The Embodied Olympics robot library and running-policy port ([CHIGUI0/roboolympics](https://github.com/CHIGUI0/roboolympics)
@ `7df999b`, a private repository) is released under the MIT License (`LICENSE.roboolympics` in the image); this
benchmark's venues and referees are MIT too. Third-party parts in the image: the Unitree G1 model and meshes from MuJoCo
Menagerie (BSD-3-Clause), the Unitree H1-2 model, meshes and walking policy and the G1 walking policy from
unitree_rl_gym (BSD-3-Clause), the G1 running policy from C1801SYQ/g1_running (Apache-2.0), FALCON's G1 walking policy
from LeCAR-Lab/FALCON (MIT) and the WBC-AGILE G1 walking policy from NVIDIA (Apache-2.0). No non-commercial terms apply.
