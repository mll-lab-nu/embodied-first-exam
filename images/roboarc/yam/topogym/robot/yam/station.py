"""The YAMLab station of robot "yam": its table, the cabinet the two arm bases are bolted on, the gate that carries the
top camera, the arm base poses and the three cameras, as ONE rigid unit.

The station never changes. What an instance chooses is where the task's puzzle (fixture, parts, rope or cloth, goal
region: the task scene, which never moves in task coordinates) lies on the station's table and how it is turned. That
choice is the instance's mount (SimulatorConfig.robot_mount = x, y, yaw_deg of the station frame in task coordinates):
moving the station under a fixed puzzle is the same as placing the puzzle on the station's table.

Frames
  YAMLab world   the frame of YAMLab's hardware facts (config/profiles/env_configs/world_tabletop_yam_v1.yaml `station`)
  station frame  origin midway between the two arm bases, on the plane of the table top; axes as YAMLab's world (x
                 forward over the table, y to the left arm, z up). The frame of robots/i2rt_yam/yam_bimanual.xml and of
                 the scene's robot_mount.
  table frame    origin at the centre of the table top, axes as the station frame. `puzzle_pose` reports the task
                 origin in it (for checks only; never for a text an agent reads).
  task / world   the simulator's world; the task's table surface is z = robot_mount.pos[2].
"""
from __future__ import annotations

import math

import numpy as np


def _R(q_wxyz) -> np.ndarray:
    w, x, y, z = (float(v) for v in q_wxyz)
    n = math.sqrt(w * w + x * x + y * y + z * z)
    w, x, y, z = w / n, x / n, y / n, z / n
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def _plain(node):
    from omegaconf import OmegaConf
    return OmegaConf.to_container(node, resolve=True) if OmegaConf.is_config(node) else node


def origin(facts) -> np.ndarray:
    """The station frame's origin in YAMLab's world: midway between the arm bases, at the height of the table top."""
    left, right = (np.asarray(facts["arms"][side], dtype=float) for side in ("left", "right"))
    if abs(left[2] - right[2]) > 1e-12 or abs(left[0] - right[0]) > 1e-12 or abs(left[1] + right[1]) > 1e-12:
        raise ValueError("station: the two arm bases must be mirror images about the station's x axis")
    return np.array([left[0], 0.5 * (left[1] + right[1]), float(facts["table"]["top_z"])])


def arm_bases(facts) -> dict:
    """{side: base position} in the station frame (z = the base frame's height above the table top)."""
    facts = _plain(facts)
    o = origin(facts)
    return {side: np.asarray(facts["arms"][side], dtype=float) - o for side in ("left", "right")}


def table_rect(facts) -> tuple:
    """((x0, x1), (y0, y1)) of the table top in the station frame."""
    facts = _plain(facts)
    o, t = origin(facts), facts["table"]
    return ((float(t["x"][0] - o[0]), float(t["x"][1] - o[0])), (float(t["y"][0] - o[1]), float(t["y"][1] - o[1])))


def boxes(facts, floor_below_top: float) -> list:
    """[(name, centre, size, rgb)] in the station frame. `floor_below_top`: how far below the table top the floor is in
    this scene (the table and the cabinet are solid down to it, as RoboARC's own table is)."""
    facts = _plain(facts)
    o = origin(facts)
    t, c, g = facts["table"], facts["cabinet"], facts["gate"]
    floor = float(t["top_z"]) - float(floor_below_top)

    def box(name, x, y, z, rgb):
        lo, hi = np.array([x[0], y[0], z[0]], dtype=float), np.array([x[1], y[1], z[1]], dtype=float)
        if np.any(hi <= lo):
            raise ValueError(f"station: box {name} has no volume")
        return name, (0.5 * (lo + hi) - o), (hi - lo), [float(v) for v in rgb]

    out = [box("table", t["x"], t["y"], (floor, t["top_z"]), t["color"]),
           box("table_cabinet", c["x"], c["y"], (floor, c["top_z"]), c["color"])]
    lo, hi = (float(v) for v in g["post_y"])
    out.append(box("table_gate_left", g["x"], (lo, hi), g["post_z"], g["color"]))
    out.append(box("table_gate_right", g["x"], (-hi, -lo), g["post_z"], g["color"]))
    out.append(box("table_gate_bar", g["x"], g["bar_y"], g["bar_z"], g["color"]))
    return out


def mount_pose(mount) -> tuple[np.ndarray, np.ndarray]:
    """(position, rotation matrix) of the station frame in the world, from the scene's robot_mount (pos, euler: yaw)."""
    euler = [float(v) for v in mount.euler]
    if abs(euler[0]) > 1e-12 or abs(euler[1]) > 1e-12:
        raise ValueError("station: the mount may only be turned about z")
    yaw = math.radians(euler[2])
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([float(v) for v in mount.pos]), np.array([[c, -s, 0.], [s, c, 0.], [0., 0., 1.]])


def fovy_deg(intrinsics, resolution) -> float:
    """Vertical field of view of the calibrated pinhole (fy, image height). The principal point and fx are not used: the
    simulator's cameras are centred pinholes with square pixels (cx, cy within 2.2 px of the centre, fx / fy within
    0.13 %)."""
    return math.degrees(2.0 * math.atan(0.5 * float(resolution[1]) / float(intrinsics["fy"])))


def camera_frame(quaternion_opengl):
    """(view direction, up) of an OpenGL camera (it looks along its -z, +y is up in the image) in the parent frame."""
    R = _R(quaternion_opengl)
    return -R[:, 2], R[:, 1]


def puzzle_pose(mount_xy_yaw, facts=None) -> dict:
    """Where the task origin lies on the station, from an instance's mount (x, y, yaw_deg of the station frame in task
    coordinates): {"station": [x, y, yaw_deg]} = the task frame seen from the station frame (yaw = the turn of the puzzle
    about z as the station sees it), and with the station's facts also {"table": [x, y, yaw_deg]} = the same seen from
    the table frame (origin at the centre of the table top)."""
    x, y, yaw = (float(v) for v in mount_xy_yaw)
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    px, py = -(c * x + s * y), -(-s * x + c * y)               # R(yaw)^T @ (task origin - mount)
    turn = (-yaw + 180.0) % 360.0 - 180.0
    out = dict(station=[px, py, turn])
    if facts is not None:
        (x0, x1), (y0, y1) = table_rect(facts)
        out["table"] = [px - 0.5 * (x0 + x1), py - 0.5 * (y0 + y1), turn]
    return out


def apply(scene) -> None:
    """Called by topogym.robot.yam.layout.apply after the mount is placed: write the resolved station into the scene
    configuration. `scene.env.world.station` (pos, quat of the station frame in the world; the solid boxes in the station
    frame) is what the MuJoCo scene builds its static body "table" from; the three cameras get their world pose (top) or
    their link pose (wrists) and their field of view. scene.env.world.table stays the task's nominal table: tasks read
    its height and their own layout bounds from it, the station does not."""
    from omegaconf import OmegaConf, open_dict
    env = scene.env
    facts = _plain(env.station)
    o = origin(facts)
    pos, R = mount_pose(env.robot_mount)
    surface = float(env.frames.table_surface.origin[2])
    if abs(pos[2] - surface) > 1e-9:
        raise ValueError("station: the mount plane must be the task's table surface")
    yaw = math.radians(float(env.robot_mount.euler[2]))
    solid = [dict(name=name, pos=[float(v) for v in centre], size=[float(v) for v in size], color=rgb)
             for name, centre, size, rgb in boxes(facts, surface)]
    (x0, x1), (y0, y1) = table_rect(facts)
    with open_dict(env.world):
        env.world.station = OmegaConf.create(dict(
            pos=[float(v) for v in pos], quat=[math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)],
            table_x=[x0, x1], table_y=[y0, y1],
            boxes=solid))
    cams = facts["cameras"]
    res = [int(v) for v in cams["intrinsic_resolution"]]
    for name in list(env.camera_rig.observation_cameras):
        fact, cam = cams[name], env.cameras[name]
        view, up = camera_frame(fact["quaternion_opengl"])
        p = np.asarray(fact["position"], dtype=float)
        with open_dict(cam):
            cam.res = res
            cam.fov = fovy_deg(fact["intrinsics"], res)
            if "link" in fact:           # on an arm link: the calibrated offset in that link's frame
                cam.attach.link = str(fact["link"])
                cam.attach.offset_pos = [float(v) for v in p]
                cam.attach.offset_lookat = [float(v) for v in p + view]
                cam.attach.offset_up = [float(v) for v in up]
                view, up, p = R @ view, R @ up, pos + R @ (p + np.array([0.3, 0.0, 0.4]))    # a pose before the first frame
            else:                        # fixed on the station
                p = pos + R @ (p - o)
                view, up = R @ view, R @ up
            cam.pos = [float(v) for v in p]
            cam.lookat = [float(v) for v in p + view]
            cam.up = [float(v) for v in up]
    top = env.cameras[list(env.camera_rig.observation_cameras)[0]]
    env.viewer.camera_pos = top.pos
    env.viewer.camera_lookat = top.lookat
    env.viewer.camera_fov = top.fov


def world_view(env_cfg) -> None:
    """Called by MujocoWorld.from_tabletop on the world's own copy of the scene configuration. The task tooling's
    renderer draws `world.table` as an axis-aligned box and cannot turn it. For robot "yam" the table that is seen is
    the station's (visual boxes in the robot's MJCF, turned with the mount) and the one that is touched is the static
    body "table" built from `world.station`; so the box the renderer draws is made a small block inside the station
    table's solid volume, where no camera sees it, and its rim is switched off."""
    from omegaconf import open_dict
    station = env_cfg.world.get("station")
    if station is None:
        return
    pos, quat = [float(v) for v in station.pos], [float(v) for v in station.quat]
    yaw = 2.0 * math.atan2(quat[3], quat[0])
    c, s = math.cos(yaw), math.sin(yaw)
    cx, cy = 0.5 * (station.table_x[0] + station.table_x[1]), 0.5 * (station.table_y[0] + station.table_y[1])
    with open_dict(env_cfg.world.table):
        env_cfg.world.table.pos = [pos[0] + c * cx - s * cy, pos[1] + s * cx + c * cy, pos[2] - 0.30]
        env_cfg.world.table.size = [0.05, 0.05, 0.05]
        env_cfg.world.table.frame = dict(enabled=False)


def check_asset(robot_xml=None) -> dict:
    """The robot's MJCF against the station's facts (run in the image build): the two arm base frames stand where the
    facts put them, and the visual boxes of its body "station" are the boxes the MuJoCo scene builds as the static body
    "table". Raises on any difference above 1e-9 m."""
    from pathlib import Path
    import mujoco
    from omegaconf import OmegaConf
    profiles = Path(__file__).resolve().parents[2] / "config" / "profiles"
    facts = _plain(OmegaConf.load(profiles / "env_configs" / "world_tabletop_yam_v1.yaml").station)
    surface = float(OmegaConf.load(profiles / "env_configs" / "world_tabletop_v1.yaml").frames.table_surface.origin[2])
    if robot_xml is None:
        from topogym.assets.robot import asset_root
        from topogym.robot.yam.layout import ASSET
        robot_xml = Path(asset_root(None)) / ASSET
    m = mujoco.MjModel.from_xml_path(str(robot_xml))
    worst = 0.0
    for side, want in arm_bases(facts).items():
        b = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, f"{side}/arm")
        worst = max(worst, float(np.abs(m.body_pos[b] - want).max()), float(np.abs(m.body_quat[b] - [1, 0, 0, 0]).max()))
    for name, centre, size, _ in boxes(facts, surface):
        g = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"station/{name}")
        if g < 0 or m.geom_contype[g] or m.geom_conaffinity[g]:
            raise ValueError(f"station: the robot MJCF has no visual box station/{name}")
        worst = max(worst, float(np.abs(m.geom_pos[g] - centre).max()), float(np.abs(2 * m.geom_size[g] - size).max()))
    if worst > 1e-9:
        raise ValueError(f"station: the robot MJCF differs from the station's facts by {worst:.3g} m; run make_bimanual.py")
    return dict(robot_xml=str(robot_xml), largest_difference_m=worst, table_top_above_floor_m=surface,
                base_above_table_top_m=float(arm_bases(facts)["left"][2]))
