# Embodied Olympics · fly-ball catch (realtime)

| | |
|---|---|
| Task ID | `embodied-olympics-fun-catch-i00-realtime` |
| Benchmark | [Embodied Olympics - Fun](https://github.com/CHIGUI0/roboolympics) (Embodied Olympics authors, 2026), upstream `CHIGUI0/roboolympics@7df999b` |
| Robot | Unitree H1-2 humanoid (1.78 m, 67 kg, 27 joints), with Unitree's walking policy |
| Mode | realtime, slowdown 1 |
| Instance | `catch`, seed 0 |
| Time limit | 2 h |
| Reference solution | Included |

## Task
Catch the fly ball in one hand before it touches the ground or your body, and keep it in that hand.

## Success criteria
A pitching machine 40 m in front of the robot throws a baseball at about 1.0 s, so that untouched it would come down
within 3.0 m of the robot's start. The referee's stages, in order: catch, hold.
- Catch: one hand's fingers and its thumb or palm touch the ball at the same time from opposite sides (the mean
  directions of the two contacts at least 90 degrees apart; a ball lying on an open hand is not caught), after the ball
  has passed the top of its arc and at most 0.5 s after it first touched the robot. Before the catch the ball may
  touch only the hands and forearms.
- Hold: from the catch, the ball stays enclosed in that hand for 1.0 s (breaks of at most 0.02 s allowed), touching
  nothing but that hand. The success is called when the 1.0 s are complete.

Fouls (each fails the attempt at once): before the catch, the ball touches the ground or a part other than a hand or a
forearm; the ball is touched before it has passed the top of its arc; it is not caught within 0.5 s of first touching
the robot; after the catch it is out of the hand for longer than 0.02 s, or touches anything but that hand (the other
hand, a forearm, the body, the ground). Fall (a failure at any time): the pelvis below 0.5 m, or any part other than
the feet on the ground. Time limit: 9 s (900 control steps).

Graded: the live attempt, judged by the referee in the simulator service as it runs; nothing is replayed. The clock
does not stop: an attempt starts paused at the frozen start, and from the agent's first `submit` one control step runs
every 10 ms × S of wall time (slowdown S = 1) whether or not the agent sends anything; when the planned
commands run out the last ones are held. The referee's success call is an event: once it is made at some control step,
the attempt is a success. It is never shown to the agent and does not end the attempt: the physics goes on until the
agent's `/finish`, the attempt's time limit, or the end of the agent's time (2 h), and nothing after the call
undoes it. A failure the referee calls before any success (a foul, a fall, the physics diverging) ends the attempt at
once with 0. Reaching the time limit or the end of the session without a success call scores 0. The agent has
5 resets, each starting a new, paused attempt from the frozen start; only the last attempt (the one after the
last reset) is graded. After the agent's first command, a simulator error or a simulator crash inside a control step
is the agent's 0; anything before the first command, a killed service, a failed resume or a reset that does not
rebuild the scene is an infrastructure failure, not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 4 | 10 GiB | 8192 | no GPU | 20 GiB |
| `sim` | 4 | 8 GiB | 8192 | 4 GiB | — |
| verifier | no cap | no cap | no cap | no GPU | no cap |

- GPU: any NVIDIA GPU, held by `sim`.
- Recommended GPU: any NVIDIA GPU with EGL (RTX 4090 / L4).

## License
The Embodied Olympics robot library and running-policy port ([CHIGUI0/roboolympics](https://github.com/CHIGUI0/roboolympics)
@ `7df999b`, a private repository) is released under the MIT License (`LICENSE.roboolympics` in the image); this
benchmark's venues and referees are MIT too. Third-party parts in the image: the Unitree G1 model and meshes from MuJoCo
Menagerie (BSD-3-Clause), the Unitree H1-2 model, meshes and walking policy and the G1 walking policy from
unitree_rl_gym (BSD-3-Clause), the G1 running policy from C1801SYQ/g1_running (Apache-2.0), FALCON's G1 walking policy
from LeCAR-Lab/FALCON (MIT) and the WBC-AGILE G1 walking policy from NVIDIA (Apache-2.0). No non-commercial terms apply.
