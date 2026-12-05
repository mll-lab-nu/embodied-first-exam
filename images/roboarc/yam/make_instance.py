#!/usr/bin/env python3
"""Authoring entry for YAM instances: RoboARC's task tooling (rcb_topogym.py, unchanged) with two more build options.

usage (inside efe:roboarc-yam-<VERSION>, with rcb_topogym.py, render_bridge.py and nyx_direct.py on PYTHONPATH):
  python /opt/robotangle/yam/make_instance.py make-instance --task <family> --variation <variation> --scene-seed <n> \
      --gripper-space native --simulator-overrides <overrides.json> --out <dir>/instance.json

Every rcb_topogym.py command and argument works as in the tooling itself. The one difference: the JSON file given to
--simulator-overrides may also carry
  "robot_id": "yam"                        build the scene with the I2RT YAM arm pair instead of the family's robot
  "robot_mount": [x, y, yaw_deg]           where the arm pair stands in this instance (SimulatorConfig.robot_mount)
  "robot_home": [[8 values], [8 values]]  the pair's start joints (SimulatorConfig.robot_home), only in the claws image
                                           (images/roboarc/yam/claws: hands that start closed on the pieces)
Both are frozen in instance.json (`simulator`), which is all a session reads afterwards: a frozen YAM instance loads
with the unchanged tooling, so the tasks keep the pinned files image and its tooling hash.

The station (table, arm bases, cameras) is YAMLab's and fixed; `robot_mount` is the station frame in task coordinates,
that is, where the task's puzzle lies on the station's table and how it is turned. After make-instance this entry also
writes the same placement as seen from the table into instance.json, top level `yamlab_station` (for checks such as
port_tools/fit_check.py; it is not part of `simulator` and no text an agent reads may quote it).
"""
import json
import sys
from pathlib import Path

import rcb_topogym as tooling

ROBOT_KEYS = ("robot_id", "robot_mount", "robot_home")
_simulator_config = tooling.simulator_config


def simulator_config(task, eval_index=None, *, variation_id=None, seed=None, task_parameters=None, simulator_overrides=None):
    robot = {k: simulator_overrides[k] for k in ROBOT_KEYS if isinstance(simulator_overrides, dict) and k in simulator_overrides}
    if not robot:
        return _simulator_config(task, eval_index, variation_id=variation_id, seed=seed, task_parameters=task_parameters,
                                 simulator_overrides=simulator_overrides)
    rest = {k: v for k, v in simulator_overrides.items() if k not in ROBOT_KEYS}
    cfg = _simulator_config(task, eval_index, variation_id=variation_id, seed=seed, task_parameters=task_parameters,
                            simulator_overrides=rest)     # the tooling's own checks and family settings
    cfg.update(robot)
    from topogym.simulator.config import SimulatorConfig
    from topogym.utils.io import to_jsonable
    return to_jsonable(SimulatorConfig(**cfg))             # validated again with the robot


tooling.simulator_config = simulator_config


def station_record(simulator: dict) -> dict | None:
    """The puzzle's place on the YAMLab table for a YAM instance's `simulator` block (None for another robot)."""
    if simulator.get("robot_id") != "yam":
        return None
    from topogym.config.scene import load_scene_config
    from topogym.robot.yam import station
    from topogym.simulator.config import SimulatorConfig
    keep = ("task_id", "robot_id", "variation_id", "robot_mount", "compute_backend", "precision", "physics_dt_s",
            "solver_substeps", "physics_engine")
    env = load_scene_config(SimulatorConfig(**{k: simulator[k] for k in keep if k in simulator})).env
    mount = [float(env.robot_mount.pos[0]), float(env.robot_mount.pos[1]), float(env.robot_mount.euler[2])]
    pose = station.puzzle_pose(mount, env.station)
    (x0, x1), (y0, y1) = station.table_rect(env.station)
    r = lambda values: [round(float(v), 6) for v in values]
    return {
        "frames": "table frame: origin at the centre of the YAMLab table top, x away from the arm bases, y towards the "
                  "left arm, z up. station frame: the same axes, origin midway between the two arm bases on the plane "
                  "of the table top. Metres and degrees.",
        "puzzle_in_table_frame": r(pose["table"]),
        "puzzle_in_station_frame": r(pose["station"]),
        "table_top_in_station_frame": {"x": r((x0, x1)), "y": r((y0, y1))},
        "arm_base_height_above_table_top_m": round(float(station.arm_bases(env.station)["left"][2]), 6),
        "use": "checks only (port_tools/fit_check.py); never quoted in a text an agent reads",
    }


def record_station(argv) -> None:
    """After a successful make-instance: add `yamlab_station` to the instance file it wrote."""
    if "make-instance" not in argv or "--out" not in argv:
        return
    path = Path(argv[argv.index("--out") + 1])
    if not path.is_file():
        return
    inst = json.loads(path.read_text())
    record = station_record(inst.get("simulator") or {})
    if record is not None:
        inst["yamlab_station"] = record
        path.write_text(json.dumps(inst, indent=1))


if __name__ == "__main__":
    code = tooling.main()
    if not code:
        record_station(sys.argv[1:])
    sys.exit(code)
