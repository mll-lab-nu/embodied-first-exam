# DexHand · Paper Mate palm-to-tripod pen regrasp (privileged)

| | |
|---|---|
| Task ID | `dexhand-essential-pen-regrasp-i00-privileged` |
| Benchmark | [DexHand](https://www.embodied-first-exam.ai/suite/dexhand/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | Gento Luna V3.0: holonomic wheeled base, legs and waist, head and two 7-joint M6S Lite 615 arms with D405GA wrist camera brackets, a dexterous hand on each arm: Sharpa Wave (22 finger actuators each) by default, or Wuji Hand 2.2 (20 each) |
| Mode | privileged |
| Instance | `essential_pen_regrasp`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Keep the wrist fixed and never let go of the pen. Slide it a short way (about two finger-widths) along its length toward
the fingertips, then swing its length about an eighth of a turn away from where it pointed, and hold it still by its
marked grip band with the tips of the thumb, index and middle fingers, clear of the palm.

## Success criteria
The robot's 25 targets (base, legs, head and both arms of the Gento Luna V3.0) are locked at its start pose (`catalog.json` `parameters.luna_robot`); only the fingers move.
A trajectory with a row that changes any of them beyond float32 rounding is rejected.

The pen's slide is how far it has moved, in the palm's frame, along the direction it pointed at the start; its swing is
the angle between its axis and that start direction. A fingertip counts when it presses the pen with more than 0.01 N;
it is on the grip band when that contact lies within 15 mm of the band's centre, 24.7 mm along the pen's axis from its
origin. Every check below runs after each 2 ms physics substep (ten per control step). Two stages, in this order, then a
final hold. A control step counts toward a stage or the final hold only when its conditions held at every substep of
that step:
1. Slide, for 5 consecutive control steps: the slide is between 24 and 36 mm, the swing at most 0.2 rad, and 2 to 5
   fingertips touch the pen.
2. Swing and tripod grip, for 5 consecutive control steps: the slide is between 24 and 36 mm; the swing is between
   0.65 and 0.92 rad; the thumb, index and middle fingertips each touch the pen on the grip band, and 3 to 5
   fingertips are on the band; and the palm does not touch the pen with more than 0.01 N.
3. Final hold, for 25 consecutive control steps: the stage 2 conditions, and no part of the pen moves faster than 0.06
   (m/s or rad/s).

The episode fails at once when: any contact force on the pen exceeds 80 N; it moves faster than 12 (m/s or rad/s);
the palm moves more than 3 mm or turns more than 0.01 rad from its start; the pen touches anything other than the hand
with more than 0.01 N; no part of the hand touches it with more than 0.005 N; its centre moves more than 70 mm from
its start place in the palm's frame, or is below z = 0.93 m or above z = 1.35 m; or the physics becomes unstable. There
is no step budget.

The graded file is `/app/output/trajectory.npz`, as `s.save_trajectory` writes it: a finite numeric `actions` array
with one row of motor targets per control step (69 values for the Sharpa Wave hand, 65 for
the Wuji Hand 2.2), 1 to 50,000 rows, and a `hand` member that names the hand (an archive without it counts as
Sharpa Wave). After the agent's session, the verifier rebuilds the frozen scene with that hand in a fresh process of a
separate container without network and replays the rows once, open-loop. The replay stops at the first success or the
first failure, and later rows are not run. The task is passed if the replay ends in success; rows that run out first,
or the step budget reached first, leave it failed. Only the motor targets are read: no other member of the archive
changes the verdict.

A missing file scores 0, and so does a rejected one: larger than 64 MB, a row width that does not match the hand, a
non-finite value, no rows or too many, a target outside its actuator's range, or a `task` or `actuator_names` member
that does not match this task. A frozen scene that does not build to its recorded start is an infrastructure error,
not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 2 | 7 GiB | 1024 | no GPU | 10 GiB |
| verifier (as `main`) | 2 | 7 GiB | no cap | no GPU | 10 GiB |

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
