# VLABench · select_billiards_common_sense (privileged)

| | |
|---|---|
| Task ID | `vlabench-select-billiards-common-sense-i00-privileged` |
| Benchmark | [VLABench](https://github.com/OpenMOSS/VLABench) (Zhang et al., 2024), upstream `OpenMOSS/VLABench@cf588fe` |
| Robot | Franka Emika Panda arm (7 joints) with its two-finger gripper, VLABench's model on a fixed base |
| Mode | privileged |
| Instance | `vlabench/select_billiards_common_sense`, seed 0 |
| Time limit | 30 min |
| Reference solution | Included |

## Task
Put the snooker ball worth 7 points into the middle pocket on the robot's right side of the table.

## Success criteria
Condition (VLABench's `contain` on the billiard table): the origin of the black snooker ball (`snooker_black`, worth 7
points) is inside the axis-aligned box between the two keypoint sites VLABench adds to the target pocket,
`container_mid_1` (the middle pocket on the robot's right): the points (-0.07, -0.07, 0) m and (0.07, 0.07, 0.1) m in
the pocket's frame. No other pocket counts.

Also required (EFE's term `released_at_rest`, the instance's `efe_success`): at the end of each of the last 5 control
steps, the condition held, no robot geom was in contact with any geom of `snooker_black`, it was in active contact with
a geom that is neither the robot's nor its own, on a body the robot was not touching (it rests on a support, not in the
air and not propped up by something the robot holds), and every body of it moved slower than 0.05 m/s (its origin) and
turned slower than 0.5 rad/s: it was let go and has come to rest. A ball still in the gripper, or one that pauses for an
instant while falling, does not pass.

Positions are object origins in the world frame of the instruction (metres, z up). A control step is 0.1 s (100 physics
steps of 1 ms), and VLABench checks the condition after every control step.

The graded file is `/app/output/trajectory.npz`: key `actions`, a finite (T, 9) array with 1 ≤ T ≤ 4000, one row of
joint and finger targets per control step (rows are clipped into the actuators' bounds). The verifier replays it once,
open-loop, in a fresh process from the frozen start. VLABench ends the episode at the first control step after which
the condition holds. The trajectory passes when that is its last row. A row after that step makes the trajectory
invalid (score 0), and a replay whose rows run out before the condition holds scores 0. A missing file, a file that is
not a pickle-free npz of at most 8 MiB, or an `actions` array of another shape, with a non-finite value or with more
than 4000 rows scores 0. A replay that fails with an error, runs over 3600 s, or finds a frozen scene that does not
rebuild with the recorded model and initial-state hashes is a grader error, not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 4 | 20 GiB | 1024 | no GPU | 10 GiB |
| verifier | 4 | 16 GiB | no cap | no GPU | no cap |

- GPU: not needed.

## License
VLABench ([OpenMOSS/VLABench](https://github.com/OpenMOSS/VLABench) @ `cf588fe`; Zhang et al., 2024, arXiv:2412.18194)
code: MIT License (its `LICENSE.txt`). The scene and object assets come from the Hugging Face dataset
[lerobot/vlabench-assets](https://huggingface.co/datasets/lerobot/vlabench-assets) @ `08d7a44`, which states no licence:
they are downloaded when the image is built and are never redistributed by this repository or in a published image.
MuJoCo 3.2.2 and dm_control 1.0.22: Apache-2.0. No non-commercial terms apply.
