# DexHand · Install a desktop DDR4 RAM module (standard)

| | |
|---|---|
| Task ID | `dexhand-ram-module-install-i00-standard` |
| Benchmark | [DexHand](https://www.embodied-first-exam.ai/suite/dexhand/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | Gento Luna V3.0: holonomic wheeled base, legs and waist, head and two 7-joint M6S Lite 615 arms with D405GA wrist camera brackets, a dexterous hand on each arm: Sharpa Wave (22 finger actuators each) by default, or Wuji Hand 2.2 (20 each) |
| Mode | standard |
| Instance | `ram_module_install`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Take the memory module out of its foam holder and install it in the motherboard's outer memory slot, the one nearest the
board edge, the right way round; press it in until the latch snaps shut, then let go.

## Success criteria
Positions in the socket are measured in the target socket's frame. Three stages, in this order, checked at the end of
each control step (50 Hz):
1. Picked: the module does not touch its foam holder, its lower edge (the module's origin) is at z = 0.851 m or
   higher, and the thumb and at least one other finger touch it.
2. Seated: both ends of the module's lower edge are 1.5 to 2.6 mm above the socket's base, at most 0.5 mm off the
   slot's centre line sideways; the module's centre is within 1.0 mm of the slot's centre along it; the module's
   height axis is within 3° of the socket's vertical, and its length axis within 3° of the socket's keyed direction
   (a reversed module never counts).
3. Latched: the module is seated as in stage 2 and the socket's latch is closed (hinge angle at most 0.08 rad).

Then, for 50 consecutive control steps (1 s): the module is seated and latched, the hand touches neither the module nor
the latch, and the module moves at most 0.01 m/s and turns at most 0.2 rad/s.

The episode fails at once, checked after every 2 ms physics substep, when: the module touches anything other than the
hand, its foam holder or the target socket (the bench, the tray, the motherboard and its components, the other
sockets, the floor); the module touches nothing while its centre of mass falls faster than 0.2 m/s, or falls more than
50 mm while touching nothing; a corner of the module is below the bench top (z = 0.825 m); within the target socket,
an end of the module's lower edge is less than 1.2 mm above the socket's base; the module's origin leaves the box
x 0.30 to 0.95 m, y -0.36 to 0.34 m, z 0.826 to 1.25 m; or the physics becomes unstable. The step budget is 3,000
control steps (60 s).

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
