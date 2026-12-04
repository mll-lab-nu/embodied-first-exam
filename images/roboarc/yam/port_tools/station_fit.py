"""Does the whole puzzle lie on the YAMLab station's table top? Pure numpy / json: no simulator is needed.

The station frame is the instance's mount frame (simulator.robot_mount = x, y, yaw_deg in task coordinates): origin midway
between the two arm bases, x forward over the table, y to the left arm. The table top's rectangle in that frame comes from
the instance's own record (`yamlab_station.table_top_in_station_frame`, written by ../make_instance.py); an instance made
before the station existed has no record and gets YAMLab's rectangle (TABLE below). Everything has to stay MARGIN inside:
every corner of every object's world box (rigid parts, fixtures, the goal region; a world box is never smaller than the
part, so the check errs on the safe side when the puzzle is turned), and every rope / cloth point.
"""
from __future__ import annotations

import json

import numpy as np

TABLE = {"x": [0.047, 0.749], "y": [-0.55, 0.55]}      # YAMLab configs/robot/yam.yaml: table corners minus the base line
MARGIN = 0.01


def table_of(instance: dict) -> tuple[dict, bool]:
    """(table rectangle in the station frame, True if the instance recorded it itself)."""
    record = (instance.get("yamlab_station") or {}).get("table_top_in_station_frame")
    return (record, True) if record else (TABLE, False)


def limits(table: dict, margin: float = MARGIN) -> np.ndarray:
    return np.array([[table["x"][0] + margin, table["y"][0] + margin], [table["x"][1] - margin, table["y"][1] - margin]])


def to_station(xy, mount) -> np.ndarray:
    x, y, yaw = (float(v) for v in mount)
    c, s = np.cos(np.deg2rad(yaw)), np.sin(np.deg2rad(yaw))
    d = np.asarray(xy, dtype=float).reshape(-1, 2) - np.array([x, y])
    return np.stack([c * d[:, 0] + s * d[:, 1], -s * d[:, 0] + c * d[:, 1]], axis=1)


def scene_points(objects: dict, soft_state: dict | None) -> dict:
    """{name: world xy points}: the four corners of every object's world box but the robot's, every rope / cloth point
    (a rope or cloth is checked by its points, which are exact, not by its box)."""
    points = {}
    soft = {name for name, value in (soft_state or {}).items() if isinstance(value, dict) and "position_m" in value}
    for name, obj in (objects or {}).items():
        if name == "robot" or name in soft or not isinstance(obj, dict) or "bounds" not in obj:
            continue
        (x0, y0, _), (x1, y1, _) = obj["bounds"]
        points[name] = np.array([[x0, y0], [x0, y1], [x1, y0], [x1, y1]], dtype=float)
    for name, soft in (soft_state or {}).items():
        if isinstance(soft, dict) and "position_m" in soft:
            points[f"{name} (points)"] = np.asarray(soft["position_m"], dtype=float).reshape(-1, 3)[:, :2]
    return points


def check(points: dict, mount, table: dict, margin: float = MARGIN) -> dict:
    """-> {fits, lo, hi (station frame, over everything), over: {name: metres past the allowed rectangle}}."""
    lim = limits(table, margin)
    if not points:
        raise ValueError("fit check: the scene has no object box and no soft point")
    lo, hi, over = np.full(2, np.inf), np.full(2, -np.inf), {}
    for name, xy in points.items():
        p = to_station(xy, mount)
        a, b = p.min(0), p.max(0)
        lo, hi = np.minimum(lo, a), np.maximum(hi, b)
        past = float(max((lim[0] - a).max(), (b - lim[1]).max()))
        if past > 1e-9:
            over[name] = round(past, 4)
    return dict(fits=not over, lo=[round(float(v), 4) for v in lo], hi=[round(float(v), 4) for v in hi], over=over)


def words(result: dict, table: dict, margin: float = MARGIN) -> str:
    lim = limits(table, margin)
    lo, hi = result["lo"], result["hi"]
    text = (f"forward {lo[0]:.3f} to {hi[0]:.3f} m (allowed {lim[0][0]:.3f} to {lim[1][0]:.3f}), "
            f"lateral {lo[1]:.3f} to {hi[1]:.3f} m (allowed {lim[0][1]:.3f} to {lim[1][1]:.3f})")
    if result["over"]:
        text += "; past the allowed rectangle: " + ", ".join(f"{k} by {v * 1000:.0f} mm" for k, v in sorted(result["over"].items()))
    return text


# The station's own outline in the station frame (cabinet behind the base line, table in front; YAMLab workstation.usd
# and yam.yaml) and the room it stands in (topogym/world/lab.py compact_lab_layout: inner walls at x = +-1.85 and
# y = +-1.65 m; storage and counter along the rear wall reach x = -1.27).
STATION_OUTLINE = {"x": [-0.55, 0.749], "y": [-0.65, 0.65]}
ROOM = {"x": [-1.27, 1.85], "y": [-1.65, 1.65]}


def station_in_room(mount, clearance: float = 0.02) -> dict:
    """Does the station (cabinet and table) stand inside the room, clear of its walls and its rear storage?"""
    x, y, yaw = (float(v) for v in mount)
    c, s = np.cos(np.deg2rad(yaw)), np.sin(np.deg2rad(yaw))
    corners = np.array([[x + c * px - s * py, y + s * px + c * py] for px in STATION_OUTLINE["x"] for py in STATION_OUTLINE["y"]])
    lo, hi = corners.min(0), corners.max(0)
    past = float(max(ROOM["x"][0] + clearance - lo[0], lo[0] * 0 + hi[0] - (ROOM["x"][1] - clearance),
                     ROOM["y"][0] + clearance - lo[1], hi[1] - (ROOM["y"][1] - clearance)))
    return dict(fits=past <= 1e-9, past_m=round(max(past, 0.0), 4),
                world_x=[round(float(lo[0]), 3), round(float(hi[0]), 3)], world_y=[round(float(lo[1]), 3), round(float(hi[1]), 3)])


def start_fit(instance: dict, margin: float = MARGIN) -> dict:
    """The start state of a YAM instance (its instance.json as a dict)."""
    sim = instance["simulator"]
    if sim.get("robot_id") != "yam" or sim.get("robot_mount") is None:
        raise ValueError("fit check: the instance has no YAM mount (simulator.robot_mount)")
    table, recorded = table_of(instance)
    result = check(scene_points(instance.get("objects"), instance.get("soft_state")), sim["robot_mount"], table, margin)
    room = station_in_room(sim["robot_mount"])
    result.update(table=table, table_recorded_in_instance=recorded, margin_m=margin, mount=list(sim["robot_mount"]),
                  words=words(result, table, margin), station_in_room=room["fits"], room=room)
    if not room["fits"]:
        result["words"] += f"; the station itself leaves the room or stands in its storage by {room['past_m'] * 1000:.0f} mm"
    return result


if __name__ == "__main__":
    import sys
    r = start_fit(json.load(open(sys.argv[1])))
    print(json.dumps(r))
    sys.exit(0 if r["fits"] and r["station_in_room"] else 1)
