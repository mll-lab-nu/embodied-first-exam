"""PandaDyn's adapter in a `-realtime-sim` task's sim service: the shared adapter (pandadyn-files /sim/server.py, copied
to /srv/pandadyn_server.py, unchanged) with the practice copy's record of what it perturbs.

The practice copy (rcb_practice.PracticeSim) and the live realtime service both build this adapter. Everything is the
shared adapter's, except:
- perturb(seed): the shared adapter's, plus `categories` in its record: what differs from the live scene, "position"
  and "heading" when a start pose moved, "mass" and "friction" when the dynamics were scaled (as RoboARC's realtime
  adapter records them); None when nothing changed;
- spec(): the practice copy's adds practice.perturbs (those categories); perturb() never runs on the live scene, so
  the live spec is the shared adapter's.
The standard, privileged and realtime tasks run the shared adapter itself.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandadyn_server as base  # noqa: E402


class PandaDyn(base.PandaDyn):
    practice_perturbs = None

    def perturb(self, seed: int) -> dict | None:
        out = super().perturb(seed)
        cats = []
        if out is not None:
            cats = (["heading", "position"] if out.get("poses") else []) + (["friction", "mass"]
                                                                           if out.get("dynamics") else [])
        self.practice_perturbs = sorted(cats) or None
        if not cats:
            return None
        out["categories"] = self.practice_perturbs
        return out

    def spec(self) -> dict:
        out = super().spec()
        if self.practice_perturbs:
            out["practice"] = {"perturbs": list(self.practice_perturbs)}
        return out


def build() -> PandaDyn:
    obj = base.build()
    obj.__class__ = PandaDyn                     # the shared build() (its instance and texts), this class
    return obj


if __name__ == "__main__":
    base.main(build)
