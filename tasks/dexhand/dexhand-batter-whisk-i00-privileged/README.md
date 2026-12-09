# DexHand · Whisk batter in a bowl, drain and set the whisk down (privileged)

| | |
|---|---|
| Task ID | `dexhand-batter-whisk-i00-privileged` |
| Benchmark | [DexHand](https://www.embodied-first-exam.ai/suite/dexhand/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | Gento Luna V3.0: holonomic wheeled base, legs and waist, head and two 7-joint M6S Lite 615 arms with D405GA wrist camera brackets, a dexterous hand on each arm: Sharpa Wave (22 finger actuators each) by default, or Wuji Hand 2.2 (20 each) |
| Mode | privileged |
| Instance | `batter_whisk`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Pick up the balloon whisk, whisk the batter in the steel bowl, drain the whisk over the bowl and lay it down on the
counter.

## Success criteria
The batter is not simulated. Whisking is measured on the head point, a point inside the whisk head 20 mm from the wire
tip along the whisk axis. The head point is in the batter when it is between 3 mm and 35.7 mm above the bowl's inner
floor origin, in the bowl's frame, and at least 4 mm inside the bowl's inner wall. "The robot" below means any part of
Gento Luna V3.0 or of either hand. Five stages, in this order, checked at the end of each control step (50 Hz):
1. Picked up, for 10 consecutive control steps: the robot touches the whisk, the whisk touches neither the counter nor
   the bowl, and its lowest point is at least 30 mm above the counter top.
2. Immersed: the head point is in the batter.
3. Whisked: the head point has made at least 5 net revolutions about the bowl's axis during one continuous stay in the
   batter. Leaving the batter resets the count to zero. Steps with the head point less than 8 mm from the axis do not
   add to the count.
4. Drained, for 25 consecutive control steps: the robot touches the whisk, the wire tip is at least 10 mm above the
   bowl rim, the head point is within 55 mm of the bowl's axis, and the whisk hangs head-down with its axis within 30°
   of vertical.
5. Set down, held for 50 consecutive control steps (1 s): the whisk touches the counter top and touches neither the
   robot nor the bowl; its axis is within 30° of horizontal; its centre of mass is at least 0.12 m from the bowl's
   axis; and it moves at most 0.02 m/s and turns at most 0.3 rad/s.

The episode fails at once, checked at the end of each control step, when: the bowl tilts more than 10°, slides more
than 30 mm or lifts more than 20 mm from its start; the bowl or the whisk touches the floor, or its centre of mass is
below the counter top (z = 0.68 m) or outside the work box x 0.25 to 0.99 m, y -0.36 to 0.36 m, z 0.6 to 1.5 m; after
stage 1, the whisk touches nothing, its lowest point is more than 2 mm above the counter and it falls faster than
0.2 m/s; after stage 1 and before it is put on the counter, the whisk touches the counter, or goes more than 10
control steps in a row without robot contact. The whisk is put on the counter when, after stage 4, it first touches
the counter while the robot still touches it. After that, the episode fails if the whisk touches neither the robot nor
the counter for more than 5 control steps in a row. A physics warning in any substep also fails the episode. The step
budget is 4,000 control steps (80 s).

The graded file is `/app/output/trajectory.npz`, as `s.save_trajectory` writes it: a finite numeric `actions` array
with one row of motor targets per control step (69 values for the Sharpa Wave hand, 65 for
the Wuji Hand 2.2), 1 to 4,000 rows, and a `hand` member that names the hand (an archive without it counts as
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
| `main` (the agent's) | 2 | 10 GiB | 1024 | no GPU | 10 GiB |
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
