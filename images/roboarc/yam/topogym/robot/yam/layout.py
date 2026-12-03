"""Where the YAM arm pair stands, per task: the task scene never moves, the robot mount does.

MOUNTS maps (task_id, variation_id), or a task_id for every variation of a family, to (x, y, yaw_deg): the mount frame's
origin on the table top in world / task coordinates (the task origin is (0, 0)) and its yaw about +z. The mount frame
is the frame of robots/i2rt_yam/yam_bimanual.xml: origin midway between the two bases on the mounting plane, both arms
reaching along its +x, the left base at +y. A variation entry wins over its family's entry; no entry: the default mount
of config/profiles/env_configs/world_tabletop_yam_v1.yaml (x -0.40, y 0, yaw 0). An instance that carries its own mount
(SimulatorConfig.robot_mount, frozen in instance.json) uses that one instead of this table.
"""
from __future__ import annotations

import math
from pathlib import Path

MOUNTS: dict = {}

# The MJCF both arms come from, relative to the robot asset root (TOPOGYM_ASSET_ROOT or SimulatorConfig.asset_root).
ASSET = "robots/i2rt_yam/yam_bimanual.xml"


def mount_for(task_id: str, variation_id: str):
    """(x, y, yaw_deg) of this task's mount, or None for the default."""
    found = MOUNTS.get((task_id, variation_id), MOUNTS.get(task_id))
    if found is None:
        return None
    x, y, yaw = (float(v) for v in found)
    if not all(math.isfinite(v) for v in (x, y, yaw)):
        raise ValueError(f"yam mount of {task_id} / {variation_id} must be finite (x, y, yaw_deg)")
    return x, y, yaw


def yawed_footprint(footprint_min, footprint_max, yaw_deg: float):
    """The world-axis-aligned box around the mount-frame footprint rectangle turned by yaw_deg, relative to the mount
    position: what the scene's footprint users read (topogym.world.tabletop and topogym.tasks.placement add
    footprint_min / footprint_max to robot_mount.pos without turning them)."""
    c, s = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    corners = [(c * x - s * y, s * x + c * y) for x in (footprint_min[0], footprint_max[0])
               for y in (footprint_min[1], footprint_max[1])]
    return ([min(p[0] for p in corners), min(p[1] for p in corners)],
            [max(p[0] for p in corners), max(p[1] for p in corners)])


def apply(scene, config) -> None:
    """Called by topogym.config.scene.load_scene_config for robot "yam": name the assembled MJCF and place the mount."""
    from omegaconf import open_dict
    from topogym.assets.robot import asset_root
    robot = scene.robot_control.robot
    path = Path(asset_root(robot.get("asset_root"))) / str(robot.asset)
    if not path.is_file():
        raise FileNotFoundError(f"YAM robot asset missing: {path}")
    with open_dict(robot):
        # topogym.assets.robot.robot_asset returns this path as it is (the file is complete: nothing is assembled).
        robot.frozen_asset = str(path)
    _fixed_cameras_of_the_family(scene, config)
    found = getattr(config, "robot_mount", None)       # the instance's own mount wins over the table
    if found is None:
        found = mount_for(str(config.task_id), str(config.variation_id))
    if found is not None:
        x, y, yaw = found
        mount = scene.env.robot_mount
        low, high = yawed_footprint(list(mount.footprint_min), list(mount.footprint_max), yaw)
        mount.pos = [x, y, float(mount.pos[2])]
        mount.euler = [0.0, 0.0, yaw]
        mount.footprint_min, mount.footprint_max = low, high


def _fixed_cameras_of_the_family(scene, config) -> None:
    """The fixed cameras stay the task family's own: a family built for the Panda keeps the Panda rig's fixed views
    (agentview, front_oblique, with the family's camera profile if it has one), which frame its scene and goal; a family
    built for the ALOHA keeps cam_high / cam_low (this rig's default). The two wrist cameras are the YAM's in both."""
    from omegaconf import OmegaConf, open_dict
    from topogym.config.registry import task_registration
    if task_registration(config.task_id).default_robot != "panda_robotiq":
        return
    from topogym.config.scene import _TASK_CAMERA_PROFILES
    root = Path(__file__).resolve().parents[2] / "config" / "profiles" / "camera_configs"
    panda = OmegaConf.load(root / "panda_robotiq_observation.yaml")
    profile = _TASK_CAMERA_PROFILES.get(config.task_id)
    if profile is not None:
        panda = OmegaConf.merge(panda, OmegaConf.load(root / f"{profile}.yaml"))
    fixed = [name for name in panda.camera_rig.observation_cameras
             if not bool(OmegaConf.select(panda.cameras[name], "attach.enabled", default=False))]
    wrists = [name for name in scene.env.camera_rig.observation_cameras
              if bool(OmegaConf.select(scene.env.cameras[name], "attach.enabled", default=False))]
    with open_dict(scene.env):
        for name in fixed:
            scene.env.cameras[name] = panda.cameras[name]
        scene.env.camera_rig.observation_cameras = fixed + wrists
        scene.env.camera_rig.preview_cameras = fixed + wrists
        primary = scene.env.cameras[fixed[0]]
        scene.env.viewer.camera_pos = primary.pos
        scene.env.viewer.camera_lookat = primary.lookat
        scene.env.viewer.camera_fov = primary.fov
