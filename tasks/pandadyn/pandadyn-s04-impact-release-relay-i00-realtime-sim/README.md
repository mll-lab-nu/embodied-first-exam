# Panda Dynamic Scenes · Impact release, interception and passage relay (S04) (realtime-sim)

| | |
|---|---|
| Task ID | `pandadyn-s04-impact-release-relay-i00-realtime-sim` |
| Benchmark | [Panda Dynamic Scenes](https://www.embodied-first-exam.ai/suite/pandadyn/) (Wang et al., 2026), upstream `mll-lab-nu/embodied-first-exam@b2280d8` |
| Robot | I2RT YAM, one 6-joint arm with its linear two-finger gripper |
| Mode | realtime-sim, slowdown 2 |
| Instance | `s04_impact_release_relay`, seed 0 |
| Time limit | 1 h |
| Reference solution | Included |

## Task
Strike the sliding block with the paddle so that it hits the gate's latch and releases the ball on the chute. Once the
ball has left the chute, hit it through the passage between the two walls, then touch it again and stop it in the target
zone beyond the passage.

## Success criteria
The paddle is the arm's tool. The cue is the sliding block; the ball (radius 18 mm) rests behind the latch gate at the
top of the chute. The latch turns about a pivot at (-0.185, 0, 0.102); q is its angle.

Phases, in order:
1. `cue_strike`: the paddle touches the cue.
2. `mechanical_unlatch`: the cue hits the latch; then the latch opens beyond |q| = 0.45 rad while the ball's centre is
   at x > -0.165 m; and, within 1.0 s of the cue's first hit on the latch, the ball's centre is more than 0.125 m × sin
   |q| + 24 mm beyond the pivot in x, moving down the chute at 0.4 m/s or faster. If the 1.0 s passes first, the task
   fails.
3. `payload_interception`: after the ball has touched the chute in this phase, the paddle touches the ball while its
   centre is at x > 0.10 m.
4. `passage_redirection`: the ball, not touching the paddle, is more than 0.105 m into the passage between the two
   walls and within 45 mm of the passage's centre line, measured from the passage entry (0.298, -0.233) along the
   direction (0.343, -0.939).
5. `payload_braking`: after the paddle has touched the ball in this phase, the ball's centre is within 50 mm of the
   target (0.367, -0.437) horizontally, the ball moves slower than 0.035 m/s and touches the table, for 0.5 s.

Task failure: the paddle touching the latch at any time.
Allowed contacts: the paddle may touch the cue and the ball; no other robot part may touch anything.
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
× S of wall time (slowdown S = 2) whether or not the agent sends anything; when the planned targets run out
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
