# Tools for porting one RoboARC base to the YAM pair

Run inside the YAM image (`images/roboarc/yam`), tooling (`rcb_topogym.py`, `render_bridge.py`, `nyx_direct.py`) on
`PYTHONPATH`. Steps, in order:

| step | tool | what it gives |
| --- | --- | --- |
| 1 | `trace_reference.py` | the source reference replayed on its own robot: tool pose, gripper command, held part per control row (`<base>.npz`) |
| 2 | `../make_instance.py make-instance ... --simulator-overrides {"robot_id": "yam"}` | a YAM instance of the base at the default mount (only to load the scene) |
| 3 | `plan_mount.py` | where the arm pair stands (x, y, yaw), which arm works, which half turn of the hand: IK of the source tool path inside the joint limits, no robot geometry inside the fixed scene, bases off every object and goal region, scene in front of the pair, fixed cameras not blocked |
| 4 | `../make_instance.py` with `"robot_mount": [x, y, yaw]` | the instance to freeze |
| 5 | `retarget.py` | the YAM reference: the source tool path on one continuous IK branch, a collision-checked approach from home, gripper mapped by opening width, integral correction of the soft drives sag; reports success, tracking error, held rows |
| 6 | `frames.py` | camera frames along the reference, to look at |
| 7 | `measure.py` | the measured facts the task texts state (seconds per control step, fingertip reach) |
| 8 | `../port_task_dir.py` | both task directories |

`yamkin.py`: kinematics and kinematic collision checks on a private copy of the built scene model.

## Notes from the later bases

- `pick_mount.py <plan.json> <default-mount instance.json> auto|list|<index>`: picks the mount line to use. A placement
  family (a goal region on the table) keeps its goal 2 cm clear of the mount's footprint, which for the arm pair is the
  world-axis box around the yawed footprint rectangle: a mount that touches the goal makes `make-instance` fail or moves
  the goal. The script takes the first line that leaves the goal where the default-mount instance has it. Compare the
  object bounds of the two instances before the retarget.
- `QN_TOOL_ROT=<x|y|z>:<deg>` (environment, read by `yamkin.py`, so by `plan_mount.py` and `retarget.py` alike): the
  YAM hand takes the part turned by a constant angle about a tool axis (y = finger-closing axis) relative to the source
  hand, about the grasp point. For source paths whose hand direction the YAM cannot reach as it is (a horizontal hand
  low over the table: lock-picking uses `y:35`).
- `retarget.py --lock-object <entity>`: for parts whose far end has to meet a fixture (a key, a cable end). The YAM's
  fingers move a part a little while they close (measured: a key by 8 mm). Once the hand holds the part, the rest of
  the path is solved again from the measured pose of the grasped link in the hand, so that the part, not the hand,
  follows the source part's path. `--lock-ki 0.05` adds an integral correction of the part's own pose error.
  `--slow 2` runs every source row over two control steps (the soft drives lag at the source's speed).
  `--lock-finish <mm>,<rows>,0` carries the part that far further along its last direction of travel, lets go and
  lifts the open hand off the way the source hand came down (a key that has to rest in its bores without a hand
  pressing on it). The run prints `LOCK`, `HOLD_END` (why a hold ended), `FINISH` and `METRICS` (the task's own result).
- `standard_probe.py`: a client script for one live standard episode that is not graded: spec, cameras with depth,
  proprio, FK / IK round trip, `ee_pose` rows of both arms, the joint step limit, the gripper, and the wall clock of a
  10 s hold and a 10 s submit (the `sec_per_control_step_standard` fact of `port_task_dir.py`).
- `retarget.py` here is the version that made the references from hedgehog-in-cage-01 on (the new options are off by
  default). The reference of hedgehog-in-cage-02 was made with the first version (git history of this file), which
  mapped only the Panda gripper command.
- `instance_gate.py <source instance.json> <YAM instance.json>`: run it on every YAM instance before the retarget and
  before the port. The YAM instance has to be the source instance with another robot: the same simulator fields (but
  `robot_id`, `robot_mount`), parameters, texts and object bounds. Known case: the released instances of
  fiber-bundling 03, 04 and 06 to 10 carry assisted grasping as an explicit override, which `make-instance` alone does
  not give for those tiers. Pass the source instance's `simulator.grasp_assist` in `--simulator-overrides` next to
  `robot_id` and `robot_mount`.

`make_birth.py`: rope bases only. A new scene build needs the rope birth vertices (`SimulatorConfig.mujoco_birth`).
The release image keeps only the birth manifest of some rope bases, so the tool rebuilds the birth archive from the released
instance start state (`instance.json` `soft_state`, equal to the birth within 5e-13 m where both exist). Pass the released
instance `task_parameters` and `grasp_assist` to make-instance as well, so the scene and the grasp regions stay the task ones.

`make_instance_frozen.py`: rope bases only, in place of `../make_instance.py`. The rope volume mesh (tetgen) depends on
the CPU instruction-set class, so a released rope instance carries its mesh (`instance_assets/frozen_assets`). This
entry installs the released mesh before the build and copies it next to the new instance: the YAM instance then builds
the same rope on every CPU. It also runs any other tooling command (`replay`, `describe`) on an unbound rope instance.

## The YAMLab station (table fit)

The station (table, arm bases, cameras) is fixed; an instance only chooses where the puzzle lies on the table and how it
is turned (`simulator.robot_mount`). The whole puzzle has to stay on the table top, 1 cm inside its edge.

- `station_fit.py`: the arithmetic (numpy only). The table rectangle comes from the instance's `yamlab_station` record.
- `fit_check.py <YAM instance.json>`: the start state, from the file alone. With `--family F --traj T` it replays the
  reference in the simulator image and checks every row and the end state (`--every N` to thin the rows). Exit 1 and the
  names of what leaves the table, by how much and from which row.
- `instance_gate.py` runs the start check on every YAM instance. Run `fit_check.py` with the reference before the port.
- `yamkin.py` moves the table with the arm pair when a tool tries another mount (`Kin.set_mount`).

## Shipping a base on the station (every lane the same way)

For a new base, or for a base that was ported before the station existed and keeps its placement:

1. Make the instance in the station image with the mount of the base (`../make_instance.py`, rope and cloth:
   `make_instance_frozen.py`). Both write the `yamlab_station` record.
2. `python instance_gate.py <released instance.json> <YAM instance.json>`: same puzzle, and the start state on the table.
3. Replay the reference twice in fresh processes (`rcb_topogym.py replay ... --strict`; rope and cloth through
   `make_instance_frozen.py <instance dir> replay ...`): success both times, one final state hash.
4. `python fit_check.py <YAM instance.json> --family <family> --traj <trajectory.npz> --every 5 --out fit.json`:
   exit 0 means the whole puzzle stays on the table top on every checked row and at the end. A base that leaves the
   table gets another placement (`plan_mount.py` only offers placements that fit at the start) and a new reference.
5. A reference recorded before the station names the old instance state: write it again with the new instance's
   `state_sha` as `instance_sha` (same rows), then run `../port_task_dir.py`. It writes the three station cameras
   into the texts and reports any other camera name that is left; rewrite such a sentence by hand for `top`.
6. Rebuild the image with the instance, grade the task twice as its `tests/` do, run the repository checks, look at
   the frames of all three cameras (the top view must show the puzzle and the goal).

Regression of every ported base after an overlay change: re-make each instance with its own mount in the new image,
replay its committed reference, and compare success and hashes with the recorded ones; then steps 2 and 4 on each.

## Collision check, approach and part paths (single-arm bases that need some search)

- `yamkin.Kin.collisions(q, fingers={arm: one finger travel in m})` poses the gripper at its real opening and also reports two
  links of one arm that touch. `plan_mount.py` and `retarget.py` pass the source opening width of each row. Before this, a
  wide-open finger was reported inside a fixture on rows where the hand is closed on a part, and a folded arm (link 3 on link 5)
  passed the plan and then stalled in the simulator.
- `plan_approach.py`: walks the source hand path backwards from a held row and prints, per row, reach, joint margin and
  collisions, then scores the approaches from home for each possible first row. Use it to choose `retarget.py --lead`: start on
  the part of the source approach that the YAM follows cleanly (hedgehog-in-cage-03: `--lead 180`).
- `trace_parts.py`: replays the source reference on its own robot and records every movable body per row.
  `retarget.py --lock-object E --src-obj <that file>` then follows the source part path as recorded, for parts that have
  moved before the source grasp.
- A grasp turned about an axis that is not a tool axis: `QN_TOOL_ROT=y:-30,x:35,y:30` turns the hand 35 degrees about the axis
  that lies 30 degrees from tool x in the x-approach plane (fiber-bundling-02: the cable axis, so the hand rolls about the cable).
- A turn about the approach axis (`z:..`) only offsets joint 6: reach does not change.
- Run `fit_check.py --traj` on the development reference before the port: a part that is pushed out (strands through a ring)
  can leave the table top during the episode although the start fits.

## Rope and cloth bases on the station (lane soft)

- `frames.py`, `measure.py`, `plan_mount.py`, `retarget.py` install the frozen volume mesh of a rope instance before they load it (as a bound load does).
- `retarget.py --park-home D`: an arm that waits at its own home pose in the source starts its path where its tool has left the row-0 position by D m
  (knot-untying-03: one arm waits at the ALOHA home pose, then comes down fast). `--lat-warp a:b:dy[:c:d:arm[:only]]`: moves the tool paths along the
  station left axis from source row a to b (kept for the knot-untying-04 tries; not used by a shipped reference).
- `trace_tail.py`: completes a partial source trace (the tracer stops at the 30 min step limit) by forward kinematics of the commanded joints.
- `rowscan.py`: replays a rope reference and records per row the rope box and end points in the pair frame, the tool points, the finger openings and the
  task metrics (planar_clear, on_table, quiet): where a rope leaves the table and when a knot is open.
- `trace_edit.py --stop K:B --arms A [--back A:R0:R1]`: ends the motion of one source arm early (holds the row-K pose until row B, then carries on from
  there, fading back to its own path over rows R0..R1). knot-untying-04: the right hand stops pulling before the rope end reaches the station table edge,
  while the left hand, with free table on its side, pulls on as in the source.

## One source arm on both YAM arms; per-hold grasp turns (hedgehog-in-cage-08)

- `QN_TOOL_ROT_SEG="0=x:30,y:15,z:270;699=x:30,y:15,z:270;700=z:330,y:30,x:-8"` (yamkin): grasp-turn keyframes by source row,
  interpolated between keyframes, so each hold gets its own turn. Keep one turn across a whole hold; change it only while the hand
  is empty.
- A spike or rod held between the pads must stay in the pad plane: the turn's out-of-plane angle is
  `asin(M[2,1])` (M = the turn matrix). For the turn order `x,y,z` with `z:270` that is the `y` part, for `z:0` the `x` part. Use the
  order `z:..,y:..,x:..` (turn about the spike, then tilt about the closing axis, then a small x) to search in-plane hands. At 13 degrees
  out of plane the hedgehog-08 spike held only after moving the pads 3 mm / 2 mm (`--tool-shift-arm right:-0.003,0.002`).
- `retarget_windows.py`: `retarget.py` plus `--assign "arm:right@0:700,arm:left@700:2962"`. One source arm is split between the
  two YAM arms between two holds. Outside its window an arm stays at home, ramps to its first pose (`--win-ramp`), and at the end
  backs off along its own approach axis before it ramps home (`--win-retreat`). Use it when no single arm reaches every hold at a
  mount that keeps the goal square. Also adds `--lock-object` per window (`--lock-arms`, `--lock-tail`), and
  `--final-pick arm:row` with `QN_FP_DROP / QN_FP_IN / QN_FP_Z`. That is a scripted finish: carry the held part on and let it
  fall, pick it by a spike where it lies, and carry it over the goal centre. Use it where the source lets the part fall and
  the YAM run cannot reproduce the fall.
- After a hand-over between arms (a release in the fixture, a regrasp by the other arm), the part does not settle exactly as in
  the source (hedgehog-08: 5 mm / 10 degrees). Lock the next hold to the source part path (`--lock-object` with `--src-obj` from
  `trace_parts.py`), or the part catches the fixture and the hold slips.
