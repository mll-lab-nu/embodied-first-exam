# Panda Dynamic Scenes · Cylinder rescue, guide route and oriented delivery (S11) (realtime-sim)

| | |
|---|---|
| Task ID | `pandadyn-s11-cylinder-rescue-route-deliver-i00-realtime-sim` |
| Benchmark | [Panda Dynamic Scenes](https://www.embodied-first-exam.ai/suite/pandadyn/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | I2RT YAM, one 6-joint arm with its linear two-finger gripper |
| Mode | realtime-sim, slowdown 3 |
| Instance | `s11_cylinder_rescue_route_deliver`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Catch the rolling cylinder in the tray as it comes off the lane and settle it lying left to right. Put it into the guide
channel near its entry, let it run out past the far end by itself, catch it again in the tray, and lay it, still left to
right, into the sliding pocket while the pocket is moving.

## Success criteria
The receiver tray is the arm's tool, 0.11 m square inside with 30 mm walls and open on its -x side; its frame's origin
is the centre of its floor's top surface. The cylinder (radius 19 mm) is held when it touched the tray within the last
25 ms and its centre is less than 0.055 m from the tray's centre in x and in y and 13 to 70 mm above the floor (tray
frame). It is aligned when its long axis is within 0.2 rad of the world y axis.

Phases, in order:
1. `rolling_interception`: the cylinder is held and does not touch the source lane.
2. `axial_alignment`: the cylinder is held and aligned and moves at less than 0.06 m/s relative to the tray, for 0.3 s.
3. `guide_rail_traverse`: after the cylinder has touched the guide with its centre at x < -0.08 m, its centre is at x >
   0.02 m while it does not touch the tray.
4. `exit_reception`: the cylinder is held and aligned, does not touch the guide, and moves at less than 0.06 m/s
   relative to the tray, for 0.2 s.
5. `oriented_moving_delivery`: the cylinder touches the pocket and is not held; in the pocket's frame its centre is
   more than 16 mm above the floor, and its extent (19 mm, plus 19 mm times its axis's share in each direction) stays
   within 0.075 m of the centre in x and in y and below 63 mm above the floor; it is aligned and moves at less than
   0.06 m/s relative to the pocket; and the pocket slides at more than 0.02 m/s; for 0.7 s.

Task failure: the cylinder touching the table after phase 1 is complete.
Allowed contacts: the tray may touch the cylinder; no other robot part may touch anything.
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
  or a non-finite object position.

Before the live episode the agent has a practice copy of the scene, pausable, with resets, never graded: each free
object's start position moved by at most 3 mm and its heading by at most 2° (kept only if the scene, held still for
2 s, stays as valid as the frozen one), and its mass and friction scaled within ±10 % (with no free object, those of
the moving fixture's parts). It closes when the live episode's clock first starts.

Graded: the live episode, judged by the simulator service as it runs; nothing is replayed. The clock does not stop: an
episode starts paused at the frozen start, and from the agent's first `submit` one 10 ms control step runs every 10 ms
× S of wall time (slowdown S = 3) whether or not the agent sends anything; when the planned targets run out
the last ones are held. The task is judged as an event: once the last phase is complete at some control step with no
failure recorded by then, the episode is a success, even if a failure above ends it afterwards; a failure before that
scores 0. Completing the task neither ends the episode nor is shown to the agent. Otherwise the episode ends at the
agent's `/finish`, at the task's horizon (whether or not every phase is done by then), after 4,500 control steps, or
when the agent's time (1 h) runs out, and it is a success only if the task was completed by then. The agent has
3 resets, each starting a new, paused episode from the frozen start; only the last episode (the one after the
last reset) is graded. After the agent's first command, a simulator error or a simulator crash inside a control step
is the agent's 0; anything before the first command, a killed service, a failed resume or a reset that does not
rebuild the scene is an infrastructure failure, not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 4 | 10 GiB | 1024 | no GPU | 10 GiB |
| `sim` | 4 | 16 GiB | 1024 | 3 GiB | — |
| verifier (as `main`) | 4 | 10 GiB | no cap | no GPU | 10 GiB |

- GPU: any NVIDIA GPU, held by `sim`.
- Recommended GPU: any 8 GB+ NVIDIA GPU with Vulkan (RTX 4090 / L4).

## License
Panda Dynamic Scenes is an original suite of Embodied First Exam. Its environment package (`images/pandadyn/panda_dynamics/`) is released
with this repository under the repository's MIT License. The simulation stack in the image: ManiSkill 3 (Apache License
2.0), the I2RT YAM arm model (`robots/yam/`, built from I2RT's URDF and meshes, MIT), SAPIEN (MIT), Ruckig community
version (MIT), PyTorch (BSD 3-Clause). No non-commercial terms apply.
