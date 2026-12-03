#!/usr/bin/env python3
"""Authoring entry for YAM instances: RoboARC's task tooling (rcb_topogym.py, unchanged) with two more build options.

usage (inside efe:roboarc-yam-<VERSION>, with rcb_topogym.py, render_bridge.py and nyx_direct.py on PYTHONPATH):
  python /opt/robotangle/yam/make_instance.py make-instance --task <family> --variation <variation> --scene-seed <n> \
      --gripper-space native --simulator-overrides <overrides.json> --out <dir>/instance.json

Every rcb_topogym.py command and argument works as in the tooling itself. The one difference: the JSON file given to
--simulator-overrides may also carry
  "robot_id": "yam"                        build the scene with the I2RT YAM arm pair instead of the family's robot
  "robot_mount": [x, y, yaw_deg]           where the arm pair stands in this instance (SimulatorConfig.robot_mount)
Both are frozen in instance.json (`simulator`), which is all a session reads afterwards: a frozen YAM instance loads
with the unchanged tooling, so the tasks keep the pinned files image and its tooling hash.
"""
import sys

import rcb_topogym as tooling

ROBOT_KEYS = ("robot_id", "robot_mount")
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

if __name__ == "__main__":
    sys.exit(tooling.main())
