# RoboARC · lock_picking (realtime-sim)

| | |
|---|---|
| Task ID | `roboarc-lock-picking-01-i01-realtime-sim` |
| Benchmark | [RoboARC](https://github.com/mll-lab-nu/RoboARC) (The RoboARC authors, 2026), upstream `mll-lab-nu/RoboARC@153eb8c` |
| Robot | Two I2RT YAM arms, each with 6 joints and its linear parallel-jaw gripper (MuJoCo Menagerie) |
| Mode | realtime-sim, slowdown 6 |
| Instance | `lock_picking`, seed 0 |
| Time limit | 3 h |
| Reference solution | Included |

## Task
Pick up the two-tab key from its rest and push it through both rotor plates and the END plate, passing its tabs only
through the plates' slots.

## Success criteria
Success needs all of these:
- Keep the finite-length shaft passing through the full thickness of all three plates at once, facing the insertion
  direction. Reaching END with only the shaft tip is insufficient.
- The rear edge of the leading tab must clear the outer face of END by at least 1 mm.
- Normal contact with the bore wall and a small tilt are allowed when the shaft still fits through all three bores.
  The radial numerical contact tolerance is 0.01 mm; the shaft may not pass through solid plate material.
- Keep every tab clear of solid plate material whenever it overlaps a plate; account for the key's offset and tilt,
  not just its rotation about the shaft.
- Keep limited-travel rotor pins within their physical slot bounds (angular tolerance 0.5 degrees).
- The key may stay held. Release and zero velocity are not required; all insertion and clearance conditions must
  remain satisfied throughout confirmation.
- Confirmation window: all of these conditions hold together for at least 0.5 s of simulated time. If one stops
  holding, the window starts again.

How the grader measures it:
- Sizes: bore radius 7.5 mm, shaft radius 6.5 mm. At each of the 6 plate faces (two 10 mm rotor plates and END, 120 mm
  apart), the shaft axis' distance from the bore axis plus 6.5 mm / cos(tilt) may exceed 7.5 mm by at most 0.01 mm:
  about 1.01 mm of offset when the key is straight, which over the stack allows only about 0.46 degrees of tilt.
- The shaft reaches from 305 mm behind the leading tab to 15 mm in front of it; all 6 plate faces must lie within that
  length.
- Tabs: half-width 4 degrees; the leading tab reaches radius 36 mm and the second tab, 120 mm behind it, 22 mm. Slots:
  half-width 8 degrees, reaching radius 45 mm (deep) or 28 mm (shallow). A tab that overlaps a plate must sit inside
  one of that plate's slots that reaches beyond the tab, with an angular margin of at least asin(axis offset / tab
  radius) + the tilt.
- Rotor stops (from each rotor's start angle, seen from the side the key enters, looking along the key toward END;
  rotor 1 is the first plate the key reaches): rotor 1 4 degrees counterclockwise and 49 degrees clockwise; rotor 2 29
  degrees counterclockwise and 4 degrees clockwise. Going more than 0.5 degrees beyond a stop ends the episode.
- Forcing: an arm drive (not a gripper drive) at 95% or more of its torque cap while that arm's gripper, or a part it
  holds, presses on anything else with 20 N or more in total. Forcing alone never ends the episode and never changes
  the score.

Failures:
- A limited-travel rotor exceeding its allowed bounds ends the episode in failure.
- The key falling more than 100 mm below the tabletop ends the episode in failure.

The graded episode is the last live episode in the `sim` service; nothing is replayed. Before it the agent may use a
practice copy of the scene (pausable, with resets, the success hidden, its parts' start poses, masses and friction
slightly perturbed, each rope, chain or sheet as one piece); it closes when the live clock first starts and is never graded. The agent has 3 resets of the
live episode, each starting a new, paused episode from the frozen start; an episode reset away is never graded. The
clock does not stop: an episode starts paused at the frozen start, and from the agent's first live `submit` one control
step runs every control step's robot time x S of wall time (slowdown S = 6) whether or not the agent sends
anything; when the planned targets run out the last ones are held. The episode ends when the agent sends `/finish` or
when the agent's session ends (at the latest after 3 h, counted from the agent's first request to either
service), or after 200,000 control steps (holds count).

These ends are judged on the end state. The conditions above must hold when the episode ends and keep holding, with
the last targets held, until they have held for the whole confirmation window; the time they already held before the
end counts. Meeting them earlier in the episode does not count, and the service never reports success while the
episode runs. A task failure (above) ends the episode at once and scores 0, even after a success; so does a simulator
error caused by the agent's actions.

Slowdown: S = 6 = ceil(1.5 / 0.256), the real-time factor the realtime service reached on this base with the reference
solution and its clock flat out (an RTX 4090 host, 32 cores, at a host load of 60-74, 2026-12-10), so the simulator
keeps up with its clock.

After the agent's first live command, a simulator error or a simulator crash inside a control step is the agent's 0;
anything before it, a killed service, a failed resume or a reset that does not rebuild the scene is an infrastructure
failure, not a score. Before the agent is served, the service checks the scene against the frozen instance; a mismatch
is an infrastructure failure, not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 4 | 16 GiB | 4096 | no GPU | 10 GiB |
| `sim` | 4 | 20 GiB | 1024 | 6 GiB | — |
| verifier (as `main`) | 4 | 16 GiB | no cap | no GPU | 10 GiB |

- GPU: any NVIDIA GPU, held by `sim`.
- Recommended GPU: L40S 48GB / RTX 4090 24GB / L4 24GB (sm_86 or newer).

## Others
- Robot of this base: two I2RT YAM arms with the linear_4310 gripper (MuJoCo Menagerie `i2rt_yam`, MIT License), in
  place of the family's original robot. The puzzle, its goal and the success rule are unchanged. The lock lies across
  the table in front of the two arms, with the key rest on the left and the plates on the right as the arms see it. In
  the reference the right arm takes the key from its rest, passes it through the plates and lets it go, and the left arm
  stays at its home pose.

## License
RoboARC ([mll-lab-nu/RoboARC](https://github.com/mll-lab-nu/RoboARC) @ `153eb8c`) is released under the MIT License
(Copyright (c) 2026 The RoboARC authors). The robot models are MuJoCo Menagerie's: ALOHA 2 (BSD-3-Clause, Trossen
Robotics), Franka Emika Panda (Apache License 2.0) and Robotiq 2F-85 (BSD-2-Clause, ROS-Industrial). The furniture part
meshes of the furniture-assembly scenes are CC BY 4.0 (Hugging Face dataset `MLL-Lab/embodied-first-exam-public`,
`ikea-mujoco/`). The simulator is MuJoCo 3.14.0 (Apache License 2.0). RGB images are rendered with Nyx (`gs-nyx`), used
in the images with its owners' permission; the studio lighting is a CC0 HDRI from Poly Haven. Puzzle designs modelled
after Hanayama's Huzzle Cast puzzles and the IKEA product names and designs are used with the owners' permission. No
non-commercial terms apply.
