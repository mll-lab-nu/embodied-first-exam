# roboarc-yam

`ghcr.io/mll-lab-nu/efe:roboarc-yam-<VERSION>` is RoboARC's release image (`efe:roboarc-0.2.0`, pinned by digest in
`Dockerfile`) with one more robot in its simulator: `yam`, two I2RT YAM arms (6 joints each, the linear_4310
parallel-jaw gripper) standing side by side. The task bases ported to the YAM build `FROM` this image. Every other
RoboARC task keeps `efe:roboarc-<images/roboarc/VERSION>`.

| path | what |
|---|---|
| `topogym/` | the simulator source overlay: new and changed files at their paths under `/opt/topogym/topogym` |
| `OVERLAY.json` | the base source identity, the resulting one, and the sha256 of every overlay file and of every base file it replaces (`overlay.py pin`) |
| `overlay.py` | applies the overlay in the image build and writes `/opt/topogym/SOURCE.json`; refuses any other base |
| `robots/i2rt_yam/` | the robot model: MuJoCo Menagerie `i2rt_yam` (MIT, `LICENSE`, `source.json`) and the two-arm MJCF generated from it (`README.md` there) |
| `instances/` | the frozen YAM instance of every ported base (`instance.json`, `instance_assets/`) |
| `make_instance.py` | authoring: `rcb_topogym.py` with the build options `robot_id` and `robot_mount` |
| `port_task_dir.py` | writes a ported base into its two task directories (below) |

## The robot

- Arms `left` and `right`, joints `<arm>/joint1` .. `<arm>/joint6`, one gripper command per arm: 14 action entries.
- Gripper: one finger's travel, 0 (closed) to 0.04695 m (open); the other finger follows.
- Joint ranges, torque limits (28 N m on joints 1 to 3, 10 N m on joints 4 to 6) and speed limits are the I2RT YAM's,
  the same values as the YAM of `images/pandadyn/`.
- The station is YAMLab's and never changes: its table, the two arm base poses, and its three cameras (`top` on the
  gate above the bases, `left_wrist` and `right_wrist` on each arm's last link, 640 x 480). The hardware facts are
  copied from YAMLab into `topogym/config/profiles/env_configs/world_tabletop_yam_v1.yaml` (`station`).
- What a frozen instance chooses is where the task's puzzle lies on that table and how it is turned
  (`simulator.robot_mount`: the station frame in task coordinates; the task scene itself never moves). The instance
  also records the same placement as seen from the table (`yamlab_station`, written by `make_instance.py`).
  `port_tools/fit_check.py` says whether the whole puzzle stays on the table top.

New files: `robot/yam/` (description, mount layout, the station), `config/profiles/tabletop_yam.yaml`,
`config/profiles/robot_control_configs/yam.yaml`, `config/profiles/env_configs/world_tabletop_yam_v1.yaml`,
`config/profiles/camera_configs/yam_observation.yaml`. Changed files, each only by an added `yam` case:
`robot/description.py`, `simulator/config.py`, `config/scene.py`, `world/mujoco/robot.py`, `world/mujoco/grasp.py`.
`world/mujoco/release.py`: the release contact check of the rope families takes capsule robot geoms (the YAM's link
covers) as convex cover meshes that contain them. Mesh, sphere and box geoms are read as before.
`world/initial_state.py`: the identity of a declared frozen start state (the cloth families) also takes robot `yam` (it
hashes `robots/i2rt_yam`). The ALOHA case is read as before.
`world/mujoco/scene.py`: for robot `yam` the static body `table` is the station (table top, the cabinet under the arm
bases, the camera gate) at the instance's mount. `world/mujoco/world.py`: for robot `yam` the box the renderer draws as
"the table" is put out of sight, because the table that is seen is the station's (visual boxes in the robot's MJCF).
The ALOHA and Panda code paths are the base image's.

## The station

The station is the YAMLab workstation and never changes between tasks:

- Two arms side by side, 0.61 m apart, both reaching the same way over the table. Their base frames are 8.3 mm above the
  table top (the base housings stand on the block behind the table, whose top is 1.7 mm below the table top).
- The table top is 0.702 m deep (from 4.7 cm in front of the base line) and 1.10 m wide, centred on the arm pair.
- Three cameras, 640 x 480, pinhole with the calibrated vertical field of view (about 63 degrees):
  `top`, fixed on the gate above and behind the arm bases, looking down and forward over the whole table;
  `left_wrist` and `right_wrist`, on each arm's last link, looking along the fingers.
- The numbers come from YAMLab (`configs/robot/yam.yaml`, `workstation.usd`) and live in
  `topogym/config/profiles/env_configs/world_tabletop_yam_v1.yaml` (`station`).

Fit rule: the whole puzzle (every rigid part's box, the goal region, every rope and cloth point) lies on the table top,
1 cm inside its edge, at the start, on every row of the reference and at the end (`port_tools/fit_check.py`).

## Ported bases

All on the station, each with a frozen instance in `instances/`:

| family | bases |
|---|---|
| `blanket_flatten` | 01, 04, 07 |
| `buzz_wire_3d` | 01 |
| `cast_coil` | 01, 02, 03, 04, 05 |
| `cast_keyhole` | 01 (task directories `roboarc-cast-keyhole-01-yam-i01-*`; `roboarc-cast-keyhole-01-i01-*` stay on ALOHA 2) |
| `fiber_bundling` | 01, 02, 03, 04, 08 |
| `hedgehog_in_cage` | 01, 02, 03, 04, 05, 08; 06 (claws image, `claws/`) |
| `horseshoe_ring` | 01, 02, 03, 05 |
| `interlocked_claws` | 01, 02, 03 (claws image, `claws/`) |
| `knot_untying` | 01, 02, 03, 04, 05 |
| `lock_picking` | 01, 02 |
| `orbits` | 01 |
| `slotted_post_ring` | 01, 02 |

## Build and check (from the repository root)

```bash
docker build -f images/roboarc/yam/Dockerfile -t ghcr.io/mll-lab-nu/efe:roboarc-yam-$(cat images/roboarc/yam/VERSION) images/roboarc/yam
docker run --rm ghcr.io/mll-lab-nu/efe:roboarc-yam-$(cat images/roboarc/yam/VERSION) python -c 'import json; from topogym.simulator.frozen_binding import installed_runtime; print(json.dumps(installed_runtime()["source"]))'
python3 images/roboarc/yam/overlay.py show images/roboarc/yam     # "result" is what the line above must print
```

The build needs only the base image and this directory. It fails if the base image's simulator source is not the one
`OVERLAY.json` names.

## Port a task base

1. Make the instance in this image (tooling files from `embodied_first_exam/benchmarks/roboarc/` on `PYTHONPATH`):
   `python /opt/robotangle/yam/make_instance.py make-instance --task <family> --variation <variation> --scene-seed <n>
   --gripper-space native --simulator-overrides <json: {"robot_id": "yam", "robot_mount": [x, y, yaw_deg]}> --out <dir>/instance.json`
2. Record the reference trajectory on that instance, and take `rcb_topogym.py describe` of it.
3. `python3 images/roboarc/yam/port_task_dir.py --base <base> --instance <dir> --trajectory <trajectory.npz>
   --describe <describe.json> --facts <facts.json>` (see its `--help`), then rebuild the image with the new instance
   and run the checks the script prints.

The task tooling (`rcb_topogym.py`, the files image) is unchanged: a frozen YAM instance names its robot itself.
