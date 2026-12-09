# DexHand · Fixed-wrist multi-axis marked sphere reorientation (standard)

| | |
|---|---|
| Task ID | `dexhand-essential-cube-reorient-i00-standard` |
| Benchmark | [DexHand](https://www.embodied-first-exam.ai/suite/dexhand/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | Gento Luna V3.0: holonomic wheeled base, legs and waist, head and two 7-joint M6S Lite 615 arms with D405GA wrist camera brackets, a dexterous hand on each arm: Sharpa Wave (22 finger actuators each) by default, or Wuji Hand 2.2 (20 each) |
| Mode | standard |
| Instance | `essential_cube_reorient`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Keep the wrist still. Turn the marked ball a quarter turn so that its top moves toward the fingertips, then a quarter
turn so that its top moves toward the thumb side, then back to how it started. Hold it still with at least 2 fingertips
at each of these 3 poses, and keep it in the hand with nothing else supporting it the whole time.

## Success criteria
The robot's 25 targets (base, legs, head and both arms of the Gento Luna V3.0) are locked at its start pose (`catalog.json` `parameters.luna_robot`); only the fingers move.
A request with a row that changes any of them beyond float32 rounding is refused with an error at that row; the rows before it in the same request have already run.

The ball's orientation is measured in the palm's frame, relative to its start. A fingertip counts when it presses the
ball with more than 0.01 N. Every check below runs after each 2 ms physics substep (ten per control step). Three stages,
in this order, then a final hold. A control step counts toward a stage or the final hold only when its conditions held
at every substep of that step:
1. First quarter turn, for 5 consecutive control steps: the ball is within 0.16 rad of its start orientation turned
   90° about the palm's across-palm axis (its top moving toward the fingertips); 2 to 5 fingertips touch it; and it
   turns slower than 0.25 rad/s and moves slower than 0.25 m/s.
2. Second quarter turn, for 5 consecutive control steps: within 0.16 rad of that orientation turned a further 90°
   about the palm's along-finger axis (its top moving toward the thumb side), with the same contact and speed limits.
3. Back to the start, for 5 consecutive control steps: within 0.16 rad of its start orientation, with the same
   contact and speed limits.
4. Final hold, for 25 consecutive control steps: within 0.16 rad of its start orientation, 2 to 5 fingertips touch it,
   and it moves and turns slower than 0.06 (m/s or rad/s).

The episode fails at once when: any contact force on the ball exceeds 80 N; it moves faster than 12 (m/s or rad/s);
the palm moves more than 3 mm or turns more than 0.01 rad from its start; the ball touches anything other than the
hand with more than 0.01 N; no part of the hand touches it with more than 0.005 N; its centre moves more than 70 mm
from its start place in the palm's frame, or is below z = 0.93 m or above z = 1.35 m; or the physics becomes
unstable. There is no step budget.

Graded is the live episode on the simulator service; nothing is replayed. The service runs the hand the runner
selects (Sharpa Wave unless the Wuji Hand 2.2 is selected; `spec()["hand"]` names it). The agent may reset up to
20 times, each reset starting a new episode from the same frozen start; only the last episode is graded. An
episode ends at the agent's `POST /finish`, when the agent's session ends (at the latest after 1 h), at the first
failure above (a score of 0), at the step budget where the task has one, or on a simulator error (a score of 0). A
success neither ends the episode nor is shown to the agent.

Each stage before the last counts at the moment it is completed. The last stage, with its full hold, must be met on
the state the episode ends in: every check goes on after it is first met, and a failure after it still scores 0. If
it is not met at `/finish` or at the session's end, the robot holds its current targets for up to 3 s of simulated
time, and the episode passes if the last stage completes within that time without a failure. At the step budget it
must be met at that step. Targets outside an actuator's range are clipped. Each episode's start is checked against
the frozen instance; a mismatch is an infrastructure error, not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 2 | 10 GiB | 1024 | no GPU | 10 GiB |
| `sim` | 2 | 5 GiB | 1024 | no GPU | — |
| verifier (as `main`) | 2 | 10 GiB | no cap | no GPU | 10 GiB |

- GPU: not needed.

## License
DexHand's scenes, checkers and graders are original to this repository (MIT License). Robot models: the Sharpa Wave
hand from [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie/tree/0059d4335f8156206f63a35662313385f7ad6d74/sharpa_wave)
@ `0059d43` (Apache License 2.0); the Wuji Hand 2.2 from
[wuji-technology/wuji-description](https://github.com/wuji-technology/wuji-description/tree/829c9aa27cb12c3a49d5b8d63c9869dd8f656702)
@ `829c9aa` (MIT License); the Tianji Marvin arm meshes from DexForce `embodichain_data` (Apache License 2.0) with
inertias from Genesis' `dual_arms_primitives.urdf` (MIT License), see `images/dexhand/tianji/NOTICE.md`. Object
assets are original geometry of this repository, CC0 (the Poly Haven rubber boot, the Innerscene stockpot, Monet's
public-domain Water Lilies, original page and letter artwork) or CC BY 4.0 (the Joy-Con, pen, rotary-knob and walnut
meshes; credits in each task's `object_assets/*/CREDITS.txt`); printed text uses the DejaVu fonts (Bitstream Vera
license). No non-commercial terms apply. The Gento Luna V3.0 robot of this task is built when the image is built, from Gento Robotics' official simulation model (`Gento Luna_V3.0_M6SLite_615_D405GA_Gripper urdf.rar`, docs.gentorobotics.ai, pinned by sha256 in `images/dexhand/luna/source-manifest.json`); the package states no licence, and the repository holds no Luna file (`images/dexhand/luna/NOTICE.md`).
