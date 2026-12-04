"""instance_gate.py <source instance.json> <YAM instance.json>: the YAM instance must be the source instance with another robot,
and its whole puzzle must lie on the YAMLab station's table top.
Allowed differences: simulator.robot_id / robot_mount, the action layout, the reset joint targets, the state hash, the source
identity, the robot entry of objects, the station record (yamlab_station). Anything else (grasp assistance, task parameters,
object poses, texts) is printed; exit 1.
Table fit (station_fit.py, the start state): every object box and every rope / cloth point 1 cm inside the table top; exit 1
if not. Check the reference too, on every row: fit_check.py <YAM instance.json> --family F --traj T."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import station_fit
s, y = (json.load(open(p)) for p in sys.argv[1:3])
a, c = s["simulator"], y["simulator"]
bad = {k: (str(a.get(k))[:120], str(c.get(k))[:120]) for k in set(a) | set(c) if a.get(k) != c.get(k) and k not in ("robot_id", "robot_mount")}
top = sorted(k for k in set(s) | set(y) if s.get(k) != y.get(k) and k not in ("action_dim", "action_layout", "reset_joint_targets", "simulator", "state_sha", "topogym_source", "objects", "yamlab_station"))
objs = sorted(k for k in set(s["objects"]) | set(y["objects"]) if k != "robot" and s["objects"].get(k, {}).get("bounds") != y["objects"].get(k, {}).get("bounds"))
print("instance gate:", "ok" if not (bad or top or objs) else "DIFFERS", json.dumps(dict(simulator=bad, top_level=top, objects=objs))[:900])
fit = station_fit.start_fit(y)
print("table fit:", "ok" if fit["fits"] else "NOT ON THE TABLE", "-", fit["words"],
      "" if fit["table_recorded_in_instance"] else "(the instance has no yamlab_station record: YAMLab's rectangle assumed)")
sys.exit(1 if (bad or top or objs or not fit["fits"] or not fit["station_in_room"]) else 0)
