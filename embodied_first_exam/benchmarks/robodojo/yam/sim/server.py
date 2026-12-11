"""The standard-mode sim service of the I2RT YAM twins (tasks/robodojo/robodojo-yam-*-standard): RoboDojo's standard
service (robodojo-files /sim/server.py, beside this file as /srv/robodojo_server.py, unchanged) on the YAM twins' tooling
(/srv/rcb_robodojo.py, embodied_first_exam/benchmarks/robodojo/yam/rcb_robodojo.py, over the shared rcb_robodojo_base.py).
The service, its HTTP surface, its journal and its verdict are the shared one's; the only difference is what /spec says
about the robot: `robot` and the kinematics model are the YAM's (the shared service names the ARX X5 there). The spec is
amended in place when the episode begins (rcb_limited.Episode.begin), before anything is served or journaled."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rcb_limited as L  # noqa: E402
import rcb_robodojo as M  # noqa: E402

KIN_MODEL = ("numpy models of both arms from the I2RT YAM's URDF (made from YAMLab's yam.usd) at their base poses (no physics, "
             "no simulated time)")
_begin = L.Episode.begin


def begin(self, *a, spec: dict, **kw):
    spec["robot"] = M.ROBOT_ID
    if isinstance(spec.get("kinematics"), dict):
        spec["kinematics"]["model"] = KIN_MODEL
    return _begin(self, *a, spec=spec, **kw)


L.Episode.begin = begin
import robodojo_server  # noqa: E402,F401  (the shared service: builds the scene and serves until the episode ends)
