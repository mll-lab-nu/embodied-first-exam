"""instance_gate.py <source instance.json> <YAM instance.json>: the YAM instance must be the source instance with another robot.
Allowed differences: simulator.robot_id / robot_mount, the action layout, the reset joint targets, the state hash, the source
identity, the robot entry of objects. Anything else (grasp assistance, task parameters, object poses, texts) is printed; exit 1."""
import json, sys
s, y = (json.load(open(p)) for p in sys.argv[1:3])
a, c = s["simulator"], y["simulator"]
bad = {k: (str(a.get(k))[:120], str(c.get(k))[:120]) for k in set(a) | set(c) if a.get(k) != c.get(k) and k not in ("robot_id", "robot_mount")}
top = sorted(k for k in set(s) | set(y) if s.get(k) != y.get(k) and k not in ("action_dim", "action_layout", "reset_joint_targets", "simulator", "state_sha", "topogym_source", "objects"))
objs = sorted(k for k in set(s["objects"]) | set(y["objects"]) if k != "robot" and s["objects"].get(k, {}).get("bounds") != y["objects"].get(k, {}).get("bounds"))
print("instance gate:", "ok" if not (bad or top or objs) else "DIFFERS", json.dumps(dict(simulator=bad, top_level=top, objects=objs))[:900])
sys.exit(1 if (bad or top or objs) else 0)
