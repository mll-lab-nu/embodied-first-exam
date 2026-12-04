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
- The arm pair's place on the table is part of each frozen instance (`simulator.robot_mount`).

New files: `robot/yam/` (description, mount layout), `config/profiles/tabletop_yam.yaml`,
`config/profiles/robot_control_configs/yam.yaml`, `config/profiles/env_configs/world_tabletop_yam_v1.yaml`,
`config/profiles/camera_configs/yam_observation.yaml`. Changed files, each only by an added `yam` case:
`robot/description.py`, `simulator/config.py`, `config/scene.py`, `world/mujoco/robot.py`, `world/mujoco/grasp.py`.
`world/mujoco/release.py`: the release contact check of the rope families takes capsule robot geoms (the YAM's link
covers) as convex cover meshes that contain them. Mesh, sphere and box geoms are read as before.
`world/initial_state.py`: the identity of a declared frozen start state (the cloth families) also takes robot `yam` (it
hashes `robots/i2rt_yam`). The ALOHA case is read as before.
The ALOHA and Panda code paths are the base image's.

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
