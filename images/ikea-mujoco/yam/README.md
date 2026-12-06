# ikea-mujoco-yam

`ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-<VERSION>` is the ikea-mujoco image (`efe:ikea-mujoco-0.3.0`, pinned by digest
in `Dockerfile`) with one scene replaced: in `/opt/ikea/scenes/ikea365/` the two Franka Panda arms are two I2RT YAM
arms (6 joints each, the linear_4310 parallel-jaw gripper) on the YAMLab station. The parts, the mechanism,
`success.py`, `task.json` and the scene's name are unchanged. Everything else is the base image. The tasks ported to the
YAM build `FROM` this image; every other IKEA task keeps `efe:ikea-mujoco-<images/ikea-mujoco/VERSION>`.

`sim/` is the standard tasks' sidecar, `efe:ikea-mujoco-yam-sim-<sim/VERSION>`: `efe:ikea-mujoco-sim-0.4.0` with the
same scene replacement.

| path | what |
|---|---|
| `make_scene.py` | writes a YAM scene from a base scene (below) |
| `scenes/<task>/` | the scene's code: `scene.xml` (generated), and `scene.py`, `task.json`, `layout.json`, `success.py`, the mechanism module, `ikea_runtime.py` of the base scene |
| `assets.json` | sha256 of every file of each replaced scene, meshes included; the base images; the meshes' upstream; the generator call |
| `install_scene.py` | `pin` (after make_scene.py: copy the code files here, write the pins) and `install` (the image builds) |
| `port_task_dir.py` | writes a ported base into its two task directories |

## The scene

`make_scene.py` reads the base scene (`/opt/ikea/scenes/<task>/` of the base image), removes the source robot, puts the
two YAM arms of `images/roboarc/yam/robots/i2rt_yam/` (MuJoCo Menagerie `i2rt_yam`, MIT) in, settles them at home and
writes the `home` keyframe. The bodies are named `left_...` / `right_...` (the IKEA success checks find the robot by
these prefixes); the actuators are `<arm>_joint1` .. `<arm>_joint6` and `<arm>_gripper`: 14 per row. The physics
options of the scene stay.

The station rule (as for the RoboARC bases on the YAM, `images/roboarc/yam/README.md`): the table, the two arm bases and
the three cameras (`top`, `left_wrist`, `right_wrist`, 640 x 480) are YAMLab's and never change. The bench of the scene
becomes the station's table top, at the bench's height. The only choice per scene is where the puzzle lies on that table
and how it is turned: one station pose (x, y, yaw) in the scene's frame, `--station`. The puzzle stays where it was in
the scene; the station is placed around it. The call for each scene is in `assets.json` (`generator`).

## Build (from the repository root)

```bash
# after a new scene: write it, then pin it (copies the code files to scenes/<task>/, the pins to assets.json)
python images/ikea-mujoco/yam/make_scene.py --src /opt/ikea/scenes/ikea365 --yam images/roboarc/yam/robots/i2rt_yam \
  --out <dir> --station 0.1 -0.20 90          # in efe:ikea-mujoco-0.3.0, with the repository mounted
python3 images/ikea-mujoco/yam/install_scene.py pin <dir> --task ikea365
# the two images
docker build -t ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-$(cat images/ikea-mujoco/yam/VERSION) images/ikea-mujoco/yam
docker build -f images/ikea-mujoco/yam/sim/Dockerfile \
  -t ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-sim-$(cat images/ikea-mujoco/yam/sim/VERSION) images/ikea-mujoco/yam
```

The build needs the two base images and network access to raw.githubusercontent.com (the YAM meshes, checked against
`assets.json`); with the meshes staged in `scenes/<task>/assets/yam/` (a copy of `images/roboarc/yam/robots/i2rt_yam/`
`assets/` and `LICENSE`, not committed) it needs no network. A changed scene: run `pin`, bump both `VERSION` files,
rebuild, and re-port the tasks (new runtime binding and `DIGEST`).
