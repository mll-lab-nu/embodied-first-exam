# RoboARC · cast_keyhole (realtime-sim)

| | |
|---|---|
| Task ID | `roboarc-cast-keyhole-01-yam-i01-realtime-sim` |
| Benchmark | [RoboARC](https://github.com/mll-lab-nu/RoboARC) (The RoboARC authors, 2026), upstream `mll-lab-nu/RoboARC@153eb8c` |
| Robot | Two I2RT YAM arms, each with 6 joints and its linear parallel-jaw gripper (MuJoCo Menagerie) |
| Mode | realtime-sim, slowdown 4 |
| Instance | `cast_keyhole`, seed 0 |
| Time limit | 3 h |
| Reference solution | Included |

## Task
Take the silver keyhole piece out of the puzzle and put all of it inside the green dashed goal square. Leave the gold
piece behind, no closer to the goal than it was at the start.

## Success criteria
Success needs all of these:
- Put every part of the entire silver keyhole piece inside the fixed goal volume, leaving at least 1 mm inside its
  horizontal border. The centre alone is insufficient; no tip, spike, ring segment or cord segment may remain outside.
- Keep the target above the tabletop (contact tolerance 1 mm below the surface) and within the goal volume's height.
  It need not touch the table. The goal volume extends 244.54 mm above the tabletop.
- Keep the gold piece, and every other remaining puzzle component, entirely on the system side of the fixed separator.
  Moving the whole puzzle into the goal is not completion.
- Keep each target rigid part's linear speed at most 1 mm/s and angular speed at most 0.02 rad/s. Holding the target
  with the gripper is allowed; release is not required.
- Confirmation window: all of these conditions hold together for at least 0.5 s of simulated time. If one stops
  holding, the window starts again.

How the grader measures it:
- Goal square in this instance: the inner edge of the 2 mm wide dashed green line is the containment limit (the
  region's border runs along the middle of the line); it encloses a 252.5 mm x 252.5 mm square. Every point counts:
  for a rigid part every vertex of its visual and collision meshes.
- The separator is an invisible, fixed vertical plane parallel to the goal square's near edge, 5 mm beyond the point
  of all remaining components that was closest to the goal square at the start; the square's near edge is at least 30
  mm beyond it. The gold piece is free to move (its speed is not checked), but no point of it may cross that plane.
- Contact penetration is read from the contacts at the end of every physics tick (2.5 ms; 10 ticks per control step).
  "Held" is decided anew at every tick: a zero-force touch counts, and if one finger loses contact (with no active
  assisted grasp), the other finger is back at the non-held limits in the same tick.
- Simulator breakdown (a non-finite state or a task contact deeper than 10 mm): the episode ends as an infrastructure
  error, not the agent's failure, unless an arm was forcing (even for one tick) within the 0.25 s before it: then it
  is the agent's failure (forced_breakdown: what broke and what forced it).
- Forcing: an arm drive (not a gripper drive) at 95% or more of its torque cap while that arm's gripper, or a part it
  holds, presses on anything else with 20 N or more in total. Forcing alone never ends the episode and never changes
  the score.

Failures:
- A task piece falling more than 100 mm below the tabletop ends the episode in failure. Contact penetration never ends
  the episode by itself: a success with a task contact deeper than 3 mm, or deeper than 2 mm for at least 0.25 s (100
  consecutive physics ticks), is not credited automatically: it scores 0, is flagged for human review, and the
  evidence and frames are kept for a reviewer (for a finger contact with a held movable piece: 4 mm, or 2 mm for 0.25
  s; holding requires both fingers of the same hand to contact the same piece, or an active assisted grasp by that
  hand); a clean success is credited automatically. A task contact deeper than 10 mm is a simulator breakdown.

The graded episode is the last live episode in the `sim` service; nothing is replayed. Before it the agent may use a
practice copy of the scene (pausable, with resets, the success hidden, its parts' start poses, masses and friction
slightly perturbed, each rope, chain or sheet as one piece); it closes when the live clock first starts and is never graded. The agent has 3 resets of the
live episode, each starting a new, paused episode from the frozen start; an episode reset away is never graded. The
clock does not stop: an episode starts paused at the frozen start, and from the agent's first live `submit` one control
step runs every control step's robot time x S of wall time (slowdown S = 4) whether or not the agent sends
anything; when the planned targets run out the last ones are held. The episode ends when the agent sends `/finish` or
when the agent's session ends (at the latest after 3 h, counted from the agent's first request to either
service), or after 200,000 control steps (holds count).

These ends are judged on the end state. The conditions above must hold when the episode ends and keep holding, with
the last targets held, until they have held for the whole confirmation window; the time they already held before the
end counts. Meeting them earlier in the episode does not count, and the service never reports success while the
episode runs. A task failure (above) ends the episode at once and scores 0, even after a success; so does a simulator
error caused by the agent's actions.

Slowdown: S = 4 = ceil(1.5 / 0.828) + 2, from the real-time factor the realtime service reached on this base with the
reference solution and its clock flat out (an RTX 4090 host, 32 cores, at a host load of 20-21, 2026-12-10), so the
simulator keeps up with its clock. Two notches above that rule: the oracle's clock stalled 15% of the live time at S = 2
and 8% at S = 3 on a loaded host (2026-12-10), and the pool's hosts are often loaded.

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
  place of the family's original robot (ALOHA 2). The puzzle, its goal and the success rule are unchanged. The puzzle
  lies near the middle of the table, a little toward the right arm, its long side pointing away from the arms, with the
  gold piece farther out and the silver piece nearer the arms; the goal square lies to its right, in front of the right
  arm. In the reference the right arm takes the gold piece and the left arm takes the silver piece, each across its
  thickness inside its grasp region. The two arms lift the pair, turn it in front of them, and the left arm works the
  silver keyhole piece free of the gold piece while the right arm holds the gold piece still. The right arm then lowers
  the gold piece, lying flat, to a few centimetres above the table on the side away from the goal, lets it drop, and
  goes back home, and the left arm carries the silver piece over the goal square and holds it there.

## License
RoboARC ([mll-lab-nu/RoboARC](https://github.com/mll-lab-nu/RoboARC) @ `153eb8c`) is released under the MIT License
(Copyright (c) 2026 The RoboARC authors). The robot models are MuJoCo Menagerie's: ALOHA 2 (BSD-3-Clause, Trossen
Robotics), Franka Emika Panda (Apache License 2.0) and Robotiq 2F-85 (BSD-2-Clause, ROS-Industrial). The furniture part
meshes of the furniture-assembly scenes are CC BY 4.0 (Hugging Face dataset `MLL-Lab/embodied-first-exam-public`,
`ikea-mujoco/`). The simulator is MuJoCo 3.14.0 (Apache License 2.0). RGB images are rendered with Nyx (`gs-nyx`), used
in the images with its owners' permission; the studio lighting is a CC0 HDRI from Poly Haven. Puzzle designs modelled
after Hanayama's Huzzle Cast puzzles and the IKEA product names and designs are used with the owners' permission. No
non-commercial terms apply.
