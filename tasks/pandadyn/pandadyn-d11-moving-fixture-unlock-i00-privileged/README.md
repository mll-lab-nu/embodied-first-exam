# Panda Dynamic Scenes · Moving fixture unlock (D11) (privileged)

| | |
|---|---|
| Task ID | `pandadyn-d11-moving-fixture-unlock-i00-privileged` |
| Benchmark | [Panda Dynamic Scenes](https://www.embodied-first-exam.ai/suite/pandadyn/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | Two I2RT YAM arms, each with 6 joints and its linear two-finger gripper |
| Mode | privileged |
| Instance | `d11_moving_fixture_unlock`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Grip the fixture with the left hand and lift it off its stand. While it is still moving, push the right arm's peg into
the socket; then press the latch button down until the gate opens and pull the peg out; then let the ball run out of the
outlet into the top of the chute and down into the basin.

## Success criteria
yam-0 has no tool (its bare gripper); the peg is yam-1's tool, its tip 0.07 m below its frame. The left gripper grips
the fixture when both of its fingers touch the fixture's body (impulse above 1e-7 N s in that physics step). The peg's
depth is how far its tip is below the socket's mouth: 0.09 m minus the tip's height in the fixture's frame. The ball's
radius r is 16 mm.

Phases, in order:
1. `moving_fixture_presentation`: the fixture is gripped, its origin more than 18 mm from its start (-0.06, -0.05, 0.12)
   and moving faster than 5 mm/s.
2. `relative_pin_insertion`: the fixture is gripped and moves faster than 3 mm/s, and the peg's tip is within 5 mm of
   the socket's axis (fixture-frame point (0.020, 0.065) horizontally) at a depth of 10 to 35 mm, for 0.06 s.
3. `mechanical_latch_open`: the latch is pressed down more than 17 mm while the peg touches it.
4. `follow_and_withdraw`: the peg's tip is more than 15 mm above the socket's mouth, the peg does not touch the latch,
   and the fixture is gripped.
5. `gravity_delivery`: the ball touches the chute in this phase, after it has left the fixture; after that it is
   contained in the basin (inner half-width 0.06 m, wall height 0.028 m), for 0.7 s.

The outlet check, once, the first moment the ball leaves the fixture (in the fixture's frame its centre passes x =
0.035 m through the outlet, or leaves the fixture otherwise): it must have left through the outlet, and the outlet
point (fixture frame (0.03, 0, 0)) must lie, relative to the chute's upper end (0.065, 0.05, 0.062), 0 to 60 mm down
along the chute, within 8 mm across it and 0 to 70 mm above the chute's floor plane, with the fixture's x axis within
15° of the chute's horizontal direction; otherwise the task fails.
Contained in a receptacle of inner half-width h and wall height H: in the receptacle's frame (origin at the centre of
its floor), the ball's centre is less than h - 0.45 r from the centre in x and in y and between r - 4 mm and H - 0.12 r
above the floor, the ball touched the receptacle within the last 25 ms, and its speed relative to the receptacle is
below 0.09 m/s.

Task failures: the outlet check above; the fixture's origin below z = 0.04 m at any time.
Allowed contacts: the left fingers may touch the fixture's body and the ball, not the latch; the peg may touch the
fixture's body, the latch and the ball; no other robot part may touch anything.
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
