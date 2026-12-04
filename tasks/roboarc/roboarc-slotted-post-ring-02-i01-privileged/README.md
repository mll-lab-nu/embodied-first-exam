# RoboARC · slotted_post_ring (privileged)

| | |
|---|---|
| Task ID | `roboarc-slotted-post-ring-02-i01-privileged` |
| Benchmark | [RoboARC](https://github.com/mll-lab-nu/RoboARC) (The RoboARC authors, 2026), upstream `mll-lab-nu/RoboARC@153eb8c` |
| Robot | Two I2RT YAM arms, each with 6 joints and its linear parallel-jaw gripper (MuJoCo Menagerie) |
| Mode | privileged |
| Instance | `slotted_post_ring`, seed 0 |
| Time limit | 3 h |
| Reference solution | Included |

## Task
Take the removable metal ring out of the puzzle and put all of it inside the green dashed goal square. Leave the post,
cord, beads and end discs behind, no closer to the goal than they were at the start.

## Success criteria
Success needs all of these:
- Put every part of the entire removable metal ring inside the fixed goal volume, leaving at least 1 mm inside its
  horizontal border. The centre alone is insufficient; no tip, spike, ring segment or cord segment may remain outside.
- Keep the target above the tabletop (contact tolerance 1 mm below the surface) and within the goal volume's height.
  It need not touch the table. The goal volume extends 230.257 mm above the tabletop.
- Keep the post, cord, beads and end discs, and every other remaining puzzle component, entirely on the system side of
  the fixed separator. Moving the whole puzzle into the goal is not completion.
- Keep each target rigid part's linear speed at most 1 mm/s and angular speed at most 0.02 rad/s. Holding the target
  with the gripper is allowed; release is not required.
- Confirmation window: all of these conditions hold together for at least 0.5 s of simulated time. If one stops
  holding, the window starts again.

How the grader measures it:
- Goal square in this instance: the inner edge of the 2 mm wide dashed green line is the containment limit (the
  region's border runs along the middle of the line); it encloses a 238.3 mm x 238.3 mm square. Every point counts:
  for a rigid part every vertex of its visual and collision meshes; for the cord every vertex of its links (capsules).
- The separator is an invisible, fixed vertical plane parallel to the goal square's near edge, 5 mm beyond the point
  of all remaining components that was closest to the goal square at the start; the square's near edge is at least 30
  mm beyond it. The cord, beads and end discs are free to move (their speed is not checked), but no point of them may
  cross that plane.
- Simulator breakdown (a MuJoCo instability: a non-finite or diverging acceleration, position or velocity): the
  episode ends as an infrastructure error, not the agent's failure, unless an arm was forcing (even for one tick)
  within the 0.25 s before it: then it is the agent's failure (forced_breakdown: what broke and what forced it).
- Forcing: an arm drive (not a gripper drive) at 95% or more of its torque cap while that arm's gripper, or a part it
  holds, presses on anything else with 20 N or more in total. Forcing alone never ends the episode and never changes
  the score.

The verifier, in a separate sandbox without network, replays `/app/output/trajectory.npz` once, open-loop, in a fresh
process from its own copy of the frozen start.

The rows run in order, one per control step, with the instance's own thresholds. The replay stops at the first success
or failure: a success is the conditions above holding for the whole confirmation window, and the rows after it are not
run. If the rows end first, the trajectory scores 0. A success that the verifier's 2 s hold of the last targets after
the rows reaches is not credited either.

A missing file scores 0. So does an invalid one:
- not a readable `.npz` file;
- no `actions` array of shape (T, action dimension) with numeric, finite values and T at least 1;
- a `task` entry other than the task's family key;
- an `action_layout` entry other than the frozen instance's;
- more than 200,000 rows.

Before the replay the verifier checks the rebuilt scene against the task's runtime binding (its files and its initial
state); a mismatch is an infrastructure failure, not a score.

## Resource requirements
Caps per container.

| Container | CPUs | Memory | Processes | GPU memory | Disk |
|---|---|---|---|---|---|
| `main` (the agent's) | 7 | 23 GiB | 1024 | 4 GiB | 10 GiB |
| verifier | no cap | no cap | no cap | 4 GiB | no cap |

- GPU: any NVIDIA GPU, held by `main`.
- Recommended GPU: L40S 48GB / RTX 4090 24GB / L4 24GB (sm_86 or newer).

## Others
- Robot of this base: two I2RT YAM arms with the linear_4310 gripper (MuJoCo Menagerie `i2rt_yam`, MIT License), in
  place of the family's original robot. The puzzle, its goal and the success rule are unchanged. The two arms stand side
  by side on the table top, both facing the post. The post is in front of the arms and the goal square is beside the
  post. In the reference the left arm takes the ring from above and holds it at the post while the right arm picks up
  the bead at the end of the cord loop and drops it inside the ring next to the post. The right arm then goes back to
  its home pose, and the left arm lifts the ring up the post with the ring tilted, carries it over the top of the post
  and holds it inside the goal square.

## License
RoboARC ([mll-lab-nu/RoboARC](https://github.com/mll-lab-nu/RoboARC) @ `153eb8c`) is released under the MIT License
(Copyright (c) 2026 The RoboARC authors). The robot models are MuJoCo Menagerie's: ALOHA 2 (BSD-3-Clause, Trossen
Robotics), Franka Emika Panda (Apache License 2.0) and Robotiq 2F-85 (BSD-2-Clause, ROS-Industrial). The furniture part
meshes of the furniture-assembly scenes are CC BY 4.0 (Hugging Face dataset `MLL-Lab/embodied-first-exam-public`,
`ikea-mujoco/`). The simulator is MuJoCo 3.14.0 (Apache License 2.0). RGB images are rendered with Nyx (`gs-nyx`), used
in the images with its owners' permission; the studio lighting is a CC0 HDRI from Poly Haven. Puzzle designs modelled
after Hanayama's Huzzle Cast puzzles and the IKEA product names and designs are used with the owners' permission. No
non-commercial terms apply.
