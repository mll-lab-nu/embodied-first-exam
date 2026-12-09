# DexHand

## Overview

Dexterous-hand manipulation in MuJoCo 3.4.0 (CPU physics, software rendering): thirty task families, each with one
frozen scene, in privileged and standard mode (60 task directories, `dexhand-<family>-i00-{privileged,standard}`).
Six essential families isolate finger control with the robot locked; the other twenty-four are household and assembly
scenes on the Gento Luna V3.0 wheeled two-arm robot (nine) or on the fixed Tianji Marvin dual-arm stand (fifteen).

| | |
|---|---|
| upstream | none: an original suite of this repository (the default hand model is MuJoCo Menagerie's Sharpa Wave) |
| simulator | MuJoCo 3.4.0, CPU, one thread |
| robots | `gento-luna-v3.0-sharpa-wave`: Gento Luna V3.0, a holonomic wheeled base with legs, waist, head and two 7-joint arms, a hand on each arm (fifteen families; one-hand families keep the left arm parked; the six essential families lock the robot) · `marvin-bimanual-sharpa-wave`: the Tianji Marvin fixed stand with two 7-joint arms and a hand on each wrist (one-hand families keep the other arm parked) |
| hands | Sharpa Wave (22 finger actuators, the default) or Wuji Hand 2.2 (20), selected per run |
| tasks | 30 families × 2 modes; the family table is under Tasks |
| image | `ghcr.io/mll-lab-nu/efe:dexhand-0.2.0` (Marvin families) and `ghcr.io/mll-lab-nu/efe:dexhand-0.3.0` (the same plus the Gento Luna V3.0 files; Luna families), both from `images/dexhand/` (`images/dexhand/README.md` builds them); no GPU needed |
| reference solutions | the fifteen Marvin families: a recorded physical Sharpa Wave episode (`oracle = "full"`; two also carry a Wuji Hand 2.2 episode, which the oracle uses when the run selects Wuji); twelve Luna families: a Sharpa Wave reference authored on Luna (`oracle = "full"`); `drying_rack_unfold`, `fan_guard_install` and `vacuum_bin_reseat`: none (`oracle = "none"`, the reason in each `task.toml`) |

There is no assisted grasp in any family: no welds, attachments, scripted object motion or applied forces. Objects move
only through contact and gravity, and only the robot's actuator targets act on the scene. The agent's time limit is
1 h in both modes.

Quick start:
```bash
harbor run -d embodied-first-exam@all -p tasks/dexhand -a <agent>
```
The images are public: Harbor pulls them.

| mode | the agent gets | resets | graded |
|---|---|---|---|
| privileged | the family's full MuJoCo model and state (`rcb_dexhand.Session`) | unlimited | its `trajectory.npz`, replayed once in a fresh process |
| standard | calibrated RGB and depth, the robot's own joints, efforts and link poses, robot-link forward kinematics; no object poses, no contact forces, no success signal | 20 | the last episode, as it ran (live; nothing replayed) |

## Upstream and license

DexHand has no upstream benchmark: the scenes, checkers, graders and the standard service are original to this
repository (MIT License). Third-party models and assets, all pinned and checked by sha256 when the image is built
(`images/dexhand/prepare_assets.py` against `asset-manifest.json`, `wuji-asset-manifest.json`,
`tianji-asset-manifest.json` and `luna-asset-manifest.json`):

| component | source (pinned) | license | image path |
|---|---|---|---|
| Sharpa Wave hand (`sharpa`, default) | MuJoCo Menagerie `sharpa_wave` @ `0059d4335f8156206f63a35662313385f7ad6d74` (from Sharpa Robotics `6eea427eb24189519f32b9f21674cd534d3f973c`) | Apache-2.0 | `/opt/dexhand/hand` |
| Wuji Hand 2.2 (`wuji`, model `hand2/hand2_2`) | `wuji-technology/wuji-description` @ `829c9aa27cb12c3a49d5b8d63c9869dd8f656702` | MIT | `/opt/dexhand/wuji_v2_2` |
| Tianji Marvin arms | meshes from DexForce `embodichain_data` (`TianjiMarvin.zip`), inertias from Genesis' `dual_arms_primitives.urdf`; rebuilt by `images/dexhand/tianji/tianji_model.py` (`images/dexhand/tianji/NOTICE.md`) | Apache-2.0 (meshes), MIT (inertias) | `/opt/dexhand/tianji` |
| Gento Luna V3.0 robot | Gento Robotics' official simulation model `Gento Luna_V3.0_M6SLite_615_D405GA_Gripper urdf.rar` (docs.gentorobotics.ai; `images/dexhand/luna/source-manifest.json`: archive and member sha256); the URDF and meshes byte-identical, the MJCF template, decimated and render-only meshes and one inertia fix derived by `images/dexhand/luna/luna_model.py` when the image is built; the repository holds no Luna file and no number of the robot | none stated in the package (`images/dexhand/luna/NOTICE.md`) | `/opt/dexhand/luna_v3` |

Object assets: the Joy-Con, pen, rotary-knob and walnut meshes are CC BY 4.0 (credits in each essential task's
`object_assets/*/CREDITS.txt`); the rubber boot (Poly Haven), the stockpot (Innerscene Harvest Pot) and Monet's *Water
Lilies* (1906, Art Institute of Chicago) are CC0 or public domain; page, cover and letter artwork is original (CC0,
`ORIGINAL_CONTENT_LICENSE.txt`); printed text uses the DejaVu fonts (Bitstream Vera license). All other geometry is
original. No non-commercial terms apply.

## Changes from upstream

There is no upstream to differ from. What the models leave out, so that the graders claim only the mechanical outcomes
they represent:

- The Gento Luna V3.0 chassis is a holonomic planar base (position servos on world x, y and heading; the wheels are
  rigid parts), not its four-wheel-steering drive; the robot's dynamics the URDF does not state (joint damping,
  armature, servo gains) follow Gento's V2.0 Luna MuJoCo model; the package's gripper is replaced by the task's hand on
  the official D405GA wrist bracket. The six essential families lock all 25 robot joints with native equality
  constraints.
- The cube layer is a one-face hinge abstraction, not a six-face puzzle; the pen and the Joy-Con are size-adapted
  rigid meshes; the walnut scans collide as convex hulls; cheese and lettuce are hinged strips; the paper is a reduced
  elastic-plastic shell with uncalibrated material; debris pieces are rigid.
- Coffee, batter, air and the liquid in a glass are not simulated: checker quantities stand for them (whisk-head
  revolutions, a stroke count, glass tilt). Threads, staples and latch springs are reduced to contact geometry or
  passive joints, and static props stand in for parts a task does not move.
- The Wuji Hand 2.2 is mounted in the Sharpa Wave's place (`hands.replace_wave_hands`): the manufacturer's MJCF inside
  a fixed wrapper with the same name and pose, rotated so that fingers, palm normal and thumb side align. Everything
  above the mount (the robot's arms, objects, physics options) is unchanged. In the essential families the Wuji
  collision geoms are renamed to the predicate's finger and palm roles (meshes and contact parameters unchanged), so
  per-finger contact counts mean the same for both hands. Each family declares a Wuji start pose of the fingers (or
  neutral fingers); `essential_two_object` also places both walnuts in the Wuji grasp, and `sweep_dustpan` closes the
  Wuji fingers on the frozen tool shafts. Predicates and failure rules are the same for both hands.

## Interface

World frame in every family: metres, z up. Each instruction states the frozen static layout of its scene in world
coordinates (the robot's start of the Luna families, table heights and edges, supports, targets, work boxes)
and every threshold of its success and failure rules; never an object's state beyond what the frozen instance fixes.

**Rows.** One row holds one target per actuator, in `Session.actuator_names` order (privileged) or
`spec()["action_types"]["joint_position"]["layout"]` order (standard):
- Luna families: the 25 robot targets (`base_x, base_y` in m and `base_yaw` in rad, the chassis centre's world pose;
  `Leg_J1_Joint .. Leg_J6_Joint`; `Head_J1_joint, Head_J2_Joint`; left arm `Arm_L1_Joint .. Arm_L7_Joint`; right arm
  `Arm_R1_Joint .. Arm_R7_Joint`), then the left and the right hand's finger targets: 69 (Sharpa Wave, 22 + 22) or
  65 (Wuji Hand 2.2, 20 + 20);
- dual-arm families: the 14 arm joint targets (left J1-J7, right J1-J7), then the left and the right hand's finger
  targets: 58 (Sharpa Wave) or 54 (Wuji).
Finger targets are radians within `model.actuator_ctrlrange`. Most families step 50 Hz controls; `sweep_dustpan`
(one 0.5 ms physics step per row) and `pot_shelf_transfer` (one 2 ms step per row) take one row per physics step.

**Hand selection.** Privileged: `Session(task, hand="wuji")`, else the environment variable `DEXHAND_HAND`, else
`sharpa`; an unknown id is an error. Standard: `DEXHAND_HAND` on the `sim` service, read once at start (the compose file
passes `DEXHAND_HAND: ${DEXHAND_HAND:-sharpa}`); `spec()["hand"]` names it and the agent cannot switch it.

**Privileged.** `from rcb_dexhand import Session` (the family's `runtime.py`, in `/opt/tools`): the full MuJoCo model
and state, exact resets, snapshots where the family offers them, renders and `replay`. The deliverable is
`/app/output/trajectory.npz` (`actions` `(T, width)`, `hand`, optionally `task` and `actuator_names`, written by
`s.save_trajectory`; at most 64 MB, so it is saved compressed) and the script that made it, `/app/output/gen.py`.

**Standard** (`eai-standard/3.0`). The agent gets the shared client (`/opt/tools/rcb_client.py`) and the same service
as MCP tools, and no simulator code. The control rate is the family's (`spec()["control_hz"]`). DexHand's service adds
the optional reset capability: `POST /reset` (MCP tool `reset`; the client has no `reset()` call) starts a new episode
from the frozen start, up to 20 times (`RCB_RESET_BUDGET`). Twenty, because an essential family starts with the object
already in the hand and every family ends an episode at its first failure, so with one episode the first slip would
decide the trial. The essential scenes add two cameras mounted on the locked hand body, `inhand_top` and
`inhand_side` (about 0.2 m from the grasp, `fovy` 45, 640 × 480), because their predicates turn on in-hand angles that
the overview camera resolves poorly; the service returns `overview` and `inhand_top` by default. Cameras do not change
the physics.

### Gento Luna V3.0 (fifteen families)

**Body.** Gento's official Luna V3.0 (M6S Lite 615 arms, D405GA wrist camera brackets) with the task's hand on both
arms: the right hand is the genuine right model, the left the right Sharpa Wave reflected in y (or Wuji's genuine left
model). The hand's mount face sits on the bracket's centring boss, 18 mm from the flange, turned so the D405 wrist
camera is behind the back of the hand. Every joint is position actuated under its official effort limit; the robot's
links and brackets have gravity compensation through the joint actuators, and each hand's palm carries the whole hand's
weight, so the fingers feel gravity as before. `luna_rig.py`
(`embodied_first_exam/benchmarks/dexhand/privileged/environment/`) builds the robot from the MJCF template that the
image's Luna folder holds (`/opt/dexhand/luna_v3/derived/luna_template.xml`, written from the official URDF when the
image is built).

**Rows.** 25 robot targets, then the left and the right hand's finger targets (69 / 65, Interface). The base columns are
absolute position targets in the world frame (x, y in m, heading in rad) for a force-capped holonomic servo (600 N /
600 N / 300 N m, at most about 0.6 m/s and 1.2 rad/s at the cap).

**Hands and the checks.** The family's hand frame body (`wrist_stage`; two-hand families also `left_wrist_stage`, or
`r_wrist_stage` / `l_wrist_stage`) keeps its name and children and hangs under the bracket, so every check still finds
"the hand" where it was; it has no targets of its own and is the standard service's tcp. In one-hand families the
right hand works and the left arm stays parked beside the body; the robot's other links and the parked hand are other
bodies of the scene (each task's text says how its checks count them), and the parked left arm or hand touching a task
object ends the episode with failure (`left_arm_contact`).

**Mobility and start.** In the nine non-essential families the base, legs, head and both arms move. Each family starts
with its hand frame at exactly the old wrist-stage start pose (hand-object relations at t = 0 unchanged) and the robot
at a base pose, leg posture and arm configuration chosen to clear the scene by at least 10 mm, keep every joint 3 %
inside its range and every static load at most 70 % of its effort, and hold a 5 s zero-motion start within 1 mm / 0.5
deg; each instruction describes the start posture in words. The essential families lock all 25 robot joints at the start
(native joint equalities; a row that changes them is refused), so only the fingers move.

**Scene offsets.** Where the old hand start was too low for any Luna posture, the whole scene is translated rigidly in
z (objects never move relative to each other; tables get legs to a floor at z = 0, the robot stands on that floor):
the six essential families by +0.75 m, `assemble_hamburger` and `paper_half_fold` by +0.45 m
(`luna_scene_offset` in each instance). Every world number in their texts is in the translated frame.

## Grading

Every family's verdict comes from its own trusted runtime and checker, from simulator state only: ordered stages, a
final hold over consecutive samples, and failure rules that end the episode at once and permanently (a dropped,
knocked or slipped object, an object out of its work box, a bound exceeded, unstable physics). There is no partial
credit. Each task README's Success criteria give the exact conditions, thresholds and rates of its family.

**Privileged: one replay.** The separate verifier (no network) runs `tests/grade.py`: one fresh-process replay of the
archive through the family's `replay.py`, open-loop, with the hand the archive names; reward 1 iff it ends in success.
The replay stops at the first success or failure. A missing file is `missing_trajectory`; a file over 64 MB, a row
width that does not match the hand, an unknown hand label, a `task` or `actuator_names` mismatch, non-finite values,
too many rows, a target outside its actuator's range or, in the essential families, a row that changes the locked robot
targets beyond float32 rounding is `bad_trajectory`; both score 0. Rows are never padded, truncated or converted between
hands. `tests/checked_replay.py` checks every scene the replay builds against the frozen start recorded in
`instance.json` (`start_state_sha`, per hand); a scene that starts elsewhere is `instance_mismatch`, an infrastructure
error, and no row is replayed.

**Standard: the live episode.** The `sim` service judges the episode it ran (the last one after resets) with the same
runtime and checker; nothing is replayed. A success is never shown and never ends the episode: the family runtime
latches it, and the service restores the verdict state so physics and the checks go on, and judges the state the
episode ends in. Earlier stages count as they happened. A failure ends the episode as a 0, also after a success. The
families with an episode budget (all but the six essential ones; the table below) end the episode there. Targets
are clipped to the published ranges. At the start of every fresh episode and after every `POST /reset` the service
checks the frozen instance's files against `grading.json` (`instance_sha256`) and the built state against
`start_state_sha`; a mismatch is an infrastructure error. In the essential families a request with a row that moves
the locked robot is refused (HTTP 400) at that row.

## Tasks

Thirty families, one frozen instance each (`i00`), in both modes. Row widths are Sharpa Wave / Wuji Hand 2.2. The
budget is the episode budget in rows (control steps, or physics steps for the two one-row-per-step families); the
privileged archive may hold at most "row limit" rows.

| Family | Robot | Row width | Control | Budget | Row limit |
|---|---|---|---|---|---|
| `essential_cube_layer` | Gento Luna V3.0, locked; one hand works | 69 / 65 | 50 Hz, 10 x 2 ms | none | 50,000 |
| `essential_held_joystick` | Gento Luna V3.0, locked; one hand works | 69 / 65 | 50 Hz, 10 x 2 ms | none | 50,000 |
| `essential_pen_regrasp` | Gento Luna V3.0, locked; one hand works | 69 / 65 | 50 Hz, 10 x 2 ms | none | 50,000 |
| `essential_two_object` | Gento Luna V3.0, locked; one hand works | 69 / 65 | 50 Hz, 10 x 2 ms | none | 50,000 |
| `essential_rotary_gait` | Gento Luna V3.0, locked; one hand works | 69 / 65 | 50 Hz, 10 x 2 ms | none | 50,000 |
| `essential_cube_reorient` | Gento Luna V3.0, locked; one hand works | 69 / 65 | 50 Hz, 10 x 2 ms | none | 50,000 |
| `assemble_hamburger` | Gento Luna V3.0, the right hand works (left arm parked) | 69 / 65 | 50 Hz, 10 x 2 ms | 7,500 (150 s) | 7,500 |
| `paper_half_fold` | Gento Luna V3.0, the right hand works (left arm parked) | 69 / 65 | 50 Hz, 40 x 0.5 ms | 1,500 (30 s) | 1,500 |
| `sweep_dustpan` | two Tianji Marvin 7-DoF arms, a hand on each | 58 / 54 | 2000 Hz, one 0.5 ms step | 160,000 (80 s) | 160,000 |
| `pot_shelf_transfer` | two Tianji Marvin 7-DoF arms, a hand on each | 58 / 54 | 500 Hz, one 2 ms step | 30,000 (60 s) | 30,000 |
| `remote_battery_swap` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 6,000 (120 s) | 6,000 |
| `coffee_stir` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `jar_lid_open` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `grinder_crank` | two Tianji Marvin 7-DoF arms, a hand on each | 58 / 54 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `pancake_serve` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 20 x 1 ms | 3,000 (60 s) | 3,000 |
| `vacuum_bin_reseat` | Gento Luna V3.0, both hands work | 69 / 65 | 50 Hz, 20 x 1 ms | 3,000 (60 s) | 3,000 |
| `drying_rack_unfold` | Gento Luna V3.0, the right hand works (left arm parked) | 69 / 65 | 50 Hz, 10 x 2 ms | 6,000 (120 s) | 6,000 |
| `picture_hang` | two Tianji Marvin 7-DoF arms, a hand on each | 58 / 54 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `usb_plug_insert` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `fan_guard_install` | Gento Luna V3.0, the right hand works (left arm parked) | 69 / 65 | 50 Hz, 10 x 2 ms | 6,000 (120 s) | 6,000 |
| `stool_brace_insert` | Gento Luna V3.0, the right hand works (left arm parked) | 69 / 65 | 50 Hz, 10 x 2 ms | 6,000 (120 s) | 6,000 |
| `ram_module_install` | Gento Luna V3.0, the right hand works (left arm parked) | 69 / 65 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `boot_sole_brush` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `paper_staple` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 6,000 (120 s) | 6,000 |
| `binder_page_load` | Gento Luna V3.0, the right hand works (left arm parked) | 69 / 65 | 50 Hz, 10 x 2 ms | 6,000 (120 s) | 6,000 |
| `envelope_letter_insert` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 6,000 (120 s) | 6,000 |
| `book_page_turn` | two Tianji Marvin 7-DoF arms, a hand on each | 58 / 54 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `tray_glass_carry` | Gento Luna V3.0, both hands work | 69 / 65 | 50 Hz, 10 x 2 ms | 3,000 (60 s) | 3,000 |
| `batter_whisk` | two Tianji Marvin 7-DoF arms, a hand on each | 58 / 54 | 50 Hz, 10 x 2 ms | 4,000 (80 s) | 4,000 |
| `bicycle_pump_stroke` | one Tianji Marvin 7-DoF arm and hand (the other arm parked) | 58 / 54 | 50 Hz, 10 x 2 ms | 5,000 (100 s) | 5,000 |

Families with a Wuji Hand 2.2 reference solution (`solution/wuji/`, picked by `solve.sh` when the run selects Wuji):
`pot_shelf_transfer` and `jar_lid_open`. The other Marvin families' oracles hand in the Sharpa Wave rows; twelve Luna
families' oracles hand in Sharpa Wave rows authored on Luna, and `drying_rack_unfold`, `fan_guard_install` and
`vacuum_bin_reseat` have none.

The task directories are the deliverable; the tooling that built them is kept outside this repository. Every task
carries the same copies (`ci_checks/check-tooling-identity.sh`) of `rcb_dexhand.py`, `hands.py`, the graders and the
standard service; the Luna families also take `luna_rig.py` (the robot rig). Each family's scene, checker, frozen
`instance.json` / `task.json` / `catalog.json` and assets are in its own task directories.

```bash
python3 images/dexhand/prepare_assets.py                       # the pinned hand and arm assets (image build only)
python3 scripts/task_conventions.py --check tasks/dexhand/*
```
