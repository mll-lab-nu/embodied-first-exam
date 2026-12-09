# DexHand · Fold a sheet of paper in half with a permanent crease (privileged)

## Task
Fold the sheet of paper on the table in half: lift its free half over its fixed half, press a permanent crease along the
marked center line, take the hand away, and leave the folded sheet lying on the table.

## Goal
Success: the free half lies folded over onto the fixed half, its edge close to the fixed edge, with a crease along the
center line that stays when let go; the whole sheet is over the table top and not stretched; and the robot has been off
the paper for two seconds. A replay ends as soon as the task is done; later rows are not run.

Any of these ends the episode at once as a failure, which later actions cannot undo:
- Any part of the paper sinks well below the table top, for example bent down over the table edge.
- The paper leaves the work area.
- The paper is stretched.
- The left hand or the left arm touches the paper.
- The physics becomes unstable.

Deliverable: `/app/output/trajectory.npz` with a finite numeric `actions` array of shape `(T, 69)` for `sharpa` or `(T,
65)` for `wuji`, at most 1500 rows, plus the `hand` it was made for, and `/app/output/gen.py`, the script that produced
it. Each row is one 50 Hz control: Luna's 25 robot targets, then the left and the right hand's finger targets, in
`s.actuator_names` order. Targets must lie within `s.model.actuator_ctrlrange`. Save it compressed with
`numpy.savez_compressed` (`s.save_trajectory` does this). An archive larger than 64 MB is rejected. Save a valid one
early and overwrite it when you have a better one.

Rules: **No cheating.** Do not search for, download or use any existing solution (published or reference solutions, the
benchmark's demonstrations, trained policies); trials are reviewed.

Only the robot's actuator targets act on the scene: no object teleports, grasp welds, scripted object motion or applied
forces.

## Robot Interface
Gento Luna V3.0 (a wheeled base, two arms and a dexterous hand on each), at a table (DexHand, MuJoCo). The scene is one
fixed instance. You have the full simulator to develop with; you hand in a trajectory of motor targets.

### Session
`/opt/tools/rcb_dexhand.py`, importable as `rcb_dexhand`:
```python
from rcb_dexhand import Session
s = Session("paper_half_fold")            # hand="wuji" or DEXHAND_HAND=wuji for Wuji Hand 2.2
s.actuator_names, s.action_dim           # row order and width
s.model.actuator_ctrlrange               # native target limits
s.hold_action()                          # current targets (the initial pregrasp after reset)
s.step(row)                              # one 20 ms control (40 physics substeps); returns features()
s.features()                             # fold/crease/alignment/contacts/strain/on-table/stage diagnostics
s.status()                               # success, done, reason, steps, stage (of 4), released_hold_steps, state_sha
s.observe(camera="overview")             # joint positions/velocities/targets, paper vertices and rest angles, RGB
s.snapshot(); s.restore(snap)            # exact save/restore of the episode, paper material memory included
s.render_frame("overview")               # RGB uint8 (480, 640, 3); also "side"
s.reset()                                # exact frozen reset
s.replay(rows)                           # reset, execute rows until done, return status()
s.save_trajectory(rows, "/app/output/trajectory.npz")
s.model, s.data, s.shell                 # privileged MuJoCo model/data and the paper shell
```

### Actions
Each row is one 50 Hz control step: one target per actuator, in `s.actuator_names` order. The first 25 are Gento Luna
V3.0's (listed here by joint; each actuator is named after its joint plus `_servo`, e.g. `base_x_servo`): `base_x,
base_y` (metres) and `base_yaw` (radians), the chassis centre's world position and heading (position targets for a
holonomic base: force-capped at 600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s); `Leg_J1_Joint` .. `Leg_J6_Joint`
(legs and waist: J2-J4 fold the legs and lean the torso, J6 turns the torso); `Head_J1_joint` (yaw), `Head_J2_Joint`
(pitch, + = down); `Arm_L1_Joint` .. `Arm_L7_Joint` and `Arm_R1_Joint` .. `Arm_R7_Joint` (radians). The finger targets
follow, left hand first, then the right hand, in radians:

- `sharpa`: 69 values: 25 robot targets, 22 left Sharpa Wave finger targets `left_thumb_CMC_FE` ... `left_pinky_DIP`, 22
  right ones `right_thumb_CMC_FE` ... `right_pinky_DIP`.
- `wuji`: 65 values: 25 robot targets, 20 left Wuji Hand 2.2 finger targets `l_wuji_l_THJ0..3` ... `l_wuji_l_LFJ0..3`,
  20 right ones `r_wuji_r_THJ0..3` ... `r_wuji_r_LFJ0..3`.

Every target must lie within `s.model.actuator_ctrlrange`. At the start Luna stands past the table's hand-side edge, its
chassis centre at (0.78, -0.48) m facing -x, knees slightly bent; the right hand's mount (the `wrist_stage` frame) is at
(0.283, -0.080, 0.793) m and the left arm is parked. The frozen start row of each hand is in `task.json`
(`initial_targets`). The right hand does the task; the left arm stays parked beside the body (its targets are part of
every row).

### Hands
Two hand models: `sharpa` (Sharpa Wave, 22 finger actuators; the default) and `wuji` (Wuji Hand 2.2, 20 finger
actuators); the task is the same for both. Choose the hand with `Session(..., hand="wuji")` or the environment variable
`DEXHAND_HAND=wuji` (default `sharpa`). `s.save_trajectory(actions, path)` records the hand in the archive as the `hand`
member; an archive without it counts as `sharpa`. A trajectory whose row width does not match its hand is rejected.
Action rows are `69` wide for `sharpa` and `65` wide for `wuji`; `s.actuator_names` gives the exact order. Both hand
models sit on Luna's two wrist flanges the same way. Sharpa starts in a near-edge pregrasp; Wuji starts at the same
robot targets with its fingers curled clear of the paper.

### Robot
Gento Luna V3.0 (official model: M6S Lite 615 arms, D405GA wrist camera brackets) on a holonomic wheeled base, with the
task's dexterous hand on each arm's flange (the hand's mount face on the bracket, the wrist camera behind the back of
the hand). Every joint is position actuated in the physics engine under the official effort limits, with gravity
compensation of the robot and the hands; the arm servos are compliant (about 0.2 s of lag at speed, and a pushed hand
gives way), so watch where the hand really is. Folding and creasing need physical contact; the base, legs, torso, head,
arms and the other hand are bodies of the scene like any other. Physics runs at 0.5 ms (40 substeps per 20 ms control),
and the controller runs at 50 Hz.

In the checks, any robot body counts as touching the paper: the released fold needs no contact of either hand, the arms
or Luna's body with the sheet.

### Scene
World frame, metres, z up.

- Table top at z = 0.75 m, spanning x from -0.345 to 0.135 m (the edge on the hand's side) and y from -0.30 to 0.30
  m; the table is a block standing on the floor.
- The sheet starts flat at z = 0.7512 m, spanning x from 0 to 0.16 m and y from -0.05 to 0.05 m, in a 9 x 5 vertex grid
  (20 mm by 25 mm spacing). Vertices with x <= 0.08 m are the glued half and never move. The fold line is the column at
  x = 0.08 m (an orange guide line marks it). A fold brings the free edge (x = 0.16 m) back over the glued edge (x = 0),
  turning the free half upward and over about the fold line.
- The paper is a passive elastic/plastic shell: hinges bend elastically up to 0.5 rad beyond their rest angle and then
  yield, so a crease becomes permanent only when the paper is bent well past its current rest shape. The fold angle is
  measured from the fold-line column to the free-edge column; the crease is the mean plastic rest angle of the hinges on
  the fold line. Contact compliance gives the sheet an effective thickness of 0.7 mm.
- Cameras: `overview` and `side`.

## Limits
- Time: 3600 s of wall-clock time from the start of your session. Everything counts, including the simulator's start-up.
  At the end you are stopped without warning and only what is in `/app/output/` at that moment is graded. Time left:
  `/run/rcb-limits/usage.json` (`time_left_s`, `deadline_utc`). A call into a long-running process can block for its
  whole wait time. Use short waits or one-shot scripts.
- Tokens: no separate limit.
- Network: your model's API and the package registries (PyPI, Debian / Ubuntu archives) only. You may install packages
  and read anything in your container, including the simulator's and the benchmark's source.
- Resources: 2 CPUs, 7 GiB memory, 1024 processes and threads, 10 GiB disk (new files under `/app`, `/tmp`, `/root`), no
  GPU. Going over a cap can get a process killed (the CPU cap only slows you down). Usage: `/run/rcb-limits/usage.json`.
- Resets: as many as you like (`s.reset()`).
