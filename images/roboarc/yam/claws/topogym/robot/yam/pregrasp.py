"""Robot "yam" in the families whose hands start closed on the pieces (interlocked_claws, cast_keyhole_double_maze).

The original ALOHA form (the families' finalize_spec) puts the pieces in the robot mount's frame and the arms at the
family's ALOHA joints. On the YAMLab station the mount is the station's and the YAM is another arm, so:
- the pieces stay where the original ALOHA instance has them: the frame they are declared in is the ALOHA profile's own
  mount (tabletop_aloha, a constant), never the YAM station's mount (the station is placed under the puzzle);
- the YAM pair's start joints are the instance's own, SimulatorConfig.robot_home, frozen in instance.json and put into
  robot_control.home by topogym/robot/yam/layout.py (a grasp frame on each piece is a choice of the port, not of the
  family); both grippers are commanded closed, as in the original.
A tier whose pieces start on the table (both hands empty) keeps the YAM profile's home unless the instance names one.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation


def source_mount():
    """(position, euler_xyz_deg, riser height) of the original ALOHA mount, read from the packaged aloha profile."""
    from hydra import compose, initialize_config_dir
    from omegaconf import OmegaConf
    root = Path(__file__).resolve().parents[2] / "config" / "profiles"
    with initialize_config_dir(config_dir=str(root), version_base="1.3"):
        scene = OmegaConf.to_container(compose(config_name="tabletop_aloha"), resolve=True)
    mount = scene["env"]["robot_mount"]
    return (np.asarray(mount["pos"], dtype=float), np.asarray(mount["euler"], dtype=float),
            float(scene["robot_control"]["robot"].get("base_riser_height_m", 0.)))


def finalize_pregrasp(spec, scene_config, *, in_hands: bool, label: str):
    """The YAM form of a pregrasp family's finalize_spec (before the family's super().finalize_spec)."""
    home = scene_config.robot_control.home
    frozen = bool(home.get("frozen_in_instance", False))
    if in_hands and not frozen:
        raise ValueError("A start with the pieces in the YAM hands needs the start joints frozen in the instance "
                         "(SimulatorConfig.robot_home)")
    pos, euler, riser = source_mount()
    rotation = Rotation.from_euler("xyz", euler, degrees=True)
    offset = pos + rotation.apply([0., 0., riser - .02])
    entities = tuple(replace(e, position_m=tuple(offset + rotation.apply(e.position_m)),
        quaternion_wxyz=tuple((rotation * Rotation.from_quat(np.asarray(e.quaternion_wxyz)[[1, 2, 3, 0]])).as_quat()[[3, 0, 1, 2]]))
        for e in spec.entities)
    closed = float(scene_config.robot_control.gripper.closed_qpos)
    targets = {side: {"gripper_position_m": closed} for side in ("left", "right")}
    q = [[float(v) for v in home.left], [float(v) for v in home.right]]
    start = "start joints frozen in the instance" if frozen else "the YAM profile's home"
    return replace(spec, entities=entities, initial_robot_targets=targets, metadata={**spec.metadata,
        "initial_robot_qpos": q, "robot_geometry_modified": False, "initial_robot_targets": targets,
        "initial_grasp_model": "physical_finger_contact_no_weld",
        "initial_state": f"segment0 pregrasp; YAM pair, {start}; {label}"})
