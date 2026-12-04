#!/usr/bin/env python3
"""Generate yam_bimanual.xml from MuJoCo Menagerie's i2rt_yam/yam_linear_4310.xml (unchanged upstream file).

    python make_bimanual.py            # write yam_bimanual.xml next to this script
    python make_bimanual.py --check    # also compile both files with mujoco and compare every body / geom / site pose

What changes relative to the upstream single arm (nothing else does):
  * every <frame> is dissolved: its pose is composed (float64) into the pos / quat of the elements it wraps, so the
    finger and pad bodies are direct children of link_6 / the finger body (TopoGym's SceneBuilder.add_robot walks only
    direct child <body> elements);
  * two copies of the arm, element names prefixed "left/" and "right/" (bodies, joints, named geoms, sites, cameras,
    contact excludes, the finger joint equality). Default classes, materials and meshes are shared;
  * the two bases stand as on the YAMLab station (STATION below, read from the simulator overlay's
    config/profiles/env_configs/world_tabletop_yam_v1.yaml `station`): y = +BASE_Y (left) and y = -BASE_Y (right), yaw
    BASE_YAW_DEG, so that at the home-like pose q = (0, 1.047, 1.047, 0, 0, 0) each hand is at +x of its own base. The
    frame of this file is the station frame: origin midway between the bases, z = 0 the plane of the station's table
    top. The base frames are BASE_Z above that plane (YAMLab: base frame z 0.76, table top z 0.7517). The Menagerie base
    origin is HOUSING_Z above the underside of the base housing (its visual mesh reaches z = -0.010), so the housings
    stand on the station's cabinet, whose top is 1.7 mm below the table top;
  * a body "station" with the station's visual boxes (no collision, no mass): the table, the cabinet under the bases
    and the camera gate, the same boxes the MuJoCo scene builds as the static body "table" (topogym/robot/yam/station.py
    boxes). They are drawn with the robot because the renderer places the robot at the mount, turn included;
  * no <actuator>, <keyframe>, <option>, <visual>: TopoGym's scene builder makes one PD actuator per controlled joint
    from the robot description and sets the solver options itself.
Numbers are written with 17 significant digits; the output is a pure function of the input file (same bytes every run).
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "yam_linear_4310.xml"
TARGET = HERE / "yam_bimanual.xml"
STATION_YAML = HERE.parents[1] / "topogym/config/profiles/env_configs/world_tabletop_yam_v1.yaml"
HOUSING_Z = 0.010       # Menagerie base origin above the underside of the base housing (m)
BASE_YAW_DEG = 0.0      # the Menagerie arm already reaches along +x of its base frame (checked by --check)
# The floor below the task's table surface in RoboARC's scene (config/profiles/env_configs/world_tabletop_v1.yaml
# frames.table_surface.origin z): the station's table and cabinet are drawn solid down to it.
FLOOR_BELOW_TABLE_TOP = 0.9196429


def station():
    """The YAMLab station in the station frame, from the overlay's scene configuration: (BASE_Y, BASE_Z, boxes), boxes =
    [(name, centre, size, rgb)] of table, cabinet and gate, the arithmetic of topogym/robot/yam/station.py boxes()."""
    import yaml
    facts = yaml.safe_load(STATION_YAML.read_text())["station"]
    left, right = (np.array(facts["arms"][s], dtype=float) for s in ("left", "right"))
    assert left[0] == right[0] and left[2] == right[2] and left[1] == -right[1], "bases are not mirror images"
    t, c, g = facts["table"], facts["cabinet"], facts["gate"]
    o = np.array([left[0], 0.0, float(t["top_z"])])
    floor = float(t["top_z"]) - FLOOR_BELOW_TABLE_TOP

    def box(name, x, y, z, rgb):
        lo, hi = np.array([x[0], y[0], z[0]], dtype=float), np.array([x[1], y[1], z[1]], dtype=float)
        return name, 0.5 * (lo + hi) - o, hi - lo, [float(v) for v in rgb]

    lo, hi = (float(v) for v in g["post_y"])
    boxes = [box("table", t["x"], t["y"], (floor, t["top_z"]), t["color"]),
             box("table_cabinet", c["x"], c["y"], (floor, c["top_z"]), c["color"]),
             box("table_gate_left", g["x"], (lo, hi), g["post_z"], g["color"]),
             box("table_gate_right", g["x"], (-hi, -lo), g["post_z"], g["color"]),
             box("table_gate_bar", g["x"], g["bar_y"], g["bar_z"], g["color"])]
    return float(left[1]), float(left[2] - o[2]), boxes, float(c["top_z"]) - o[2]


BASE_Y, BASE_Z, STATION_BOXES, CABINET_TOP_Z = station()
SIDES = (("left", +BASE_Y), ("right", -BASE_Y))
NAMED = ("body", "joint", "geom", "site", "camera")


def fmt(values) -> str:
    return " ".join(format(float(v), ".17g") for v in values)


def quat(node) -> np.ndarray:
    q = np.array([float(v) for v in node.get("quat", "1 0 0 0").split()])
    return q / np.linalg.norm(q)


def pos(node) -> np.ndarray:
    return np.array([float(v) for v in node.get("pos", "0 0 0").split()])


def qmul(a, b) -> np.ndarray:
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array([w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                     w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2])


def qrot(q, v) -> np.ndarray:
    w, x, y, z = q
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                  [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                  [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])
    return R @ v


def dissolve_frames(body) -> None:
    """Replace every <frame> under `body` (recursively) by its children, with the frame pose composed into theirs."""
    def expand(children, fp, fq):
        out = []
        for node in children:
            if node.tag == "frame":
                for bad in ("euler", "axisangle", "xyaxes", "zaxis", "childclass"):
                    if node.get(bad) is not None:
                        raise ValueError(f"frame attribute {bad} is not handled")
                out += expand(list(node), fp + qrot(fq, pos(node)), qmul(fq, quat(node)))
                continue
            if node.tag in ("geom", "body", "site", "camera") and (np.any(fp) or not np.allclose(fq, [1, 0, 0, 0])):
                for bad in ("euler", "axisangle", "xyaxes", "zaxis", "fromto"):
                    if node.get(bad) is not None:
                        raise ValueError(f"{node.tag} attribute {bad} inside a frame is not handled")
                node.set("pos", fmt(fp + qrot(fq, pos(node))))
                node.set("quat", fmt(qmul(fq, quat(node))))
            elif node.tag in ("inertial", "joint") and (np.any(fp) or not np.allclose(fq, [1, 0, 0, 0])):
                raise ValueError(f"{node.tag} inside a frame is not handled")
            if node.tag == "body":
                dissolve_frames(node)
            out.append(node)
        return out

    children = expand(list(body), np.zeros(3), np.array([1., 0., 0., 0.]))
    for node in list(body):
        body.remove(node)
    body.extend(children)


def prefixed(tree, side: str):
    tree = copy.deepcopy(tree)
    for node in tree.iter():
        if node.tag in NAMED and node.get("name") is not None:
            node.set("name", f"{side}/{node.get('name')}")
        for key in ("body1", "body2", "joint1", "joint2"):
            if node.tag in ("exclude", "joint") and node.get(key) is not None:
                node.set(key, f"{side}/{node.get(key)}")
    return tree


def pad_edges_into_pads(arm) -> None:
    """Each finger's two pad_edge boxes (the bevelled ends of its gripping face, coplanar with the pad box) move from
    the finger body into its pad body, pose unchanged. The gripping face is then one body: TopoGym's assisted grasp
    asks for a contact of both pad bodies with the same part, and a thin part pinched slightly askew touches the two
    edge boxes only."""
    for finger in ("left_finger", "right_finger"):
        body = next(b for b in arm.iter("body") if b.get("name") == finger)
        pad = next(b for b in body.findall("body") if b.get("name") == finger.replace("finger", "pad"))
        pp, pq = pos(pad), quat(pad)
        inv = pq * np.array([1., -1., -1., -1.])
        for geom in [g for g in body.findall("geom") if (g.get("name") or "").startswith(finger.replace("finger", "pad_edge"))]:
            body.remove(geom)
            geom.set("pos", fmt(qrot(inv, pos(geom) - pp)))
            geom.set("quat", fmt(qmul(inv, quat(geom))))
            geom.set("mass", "0")      # the pad body keeps the mass and inertia it had (the finger has its own <inertial>)
            pad.append(geom)
        if len(pad.findall("geom")) != 3:
            raise AssertionError(f"{finger}: expected the pad box and two edge boxes in the pad body")


def build(move_pad_edges: bool = True) -> str:
    src = ET.parse(SOURCE).getroot()
    arm = src.find("worldbody/body")
    if len(src.findall("worldbody/body")) != 1 or len(list(src.find("worldbody"))) != 1:
        raise ValueError("expected one root body in the source worldbody")
    dissolve_frames(arm)
    if arm.find(".//frame") is not None:
        raise AssertionError("a frame survived")
    if move_pad_edges:
        pad_edges_into_pads(arm)
    root = ET.Element("mujoco", model="yam_bimanual")
    root.append(ET.Comment(" Generated by make_bimanual.py from yam_linear_4310.xml (MuJoCo Menagerie i2rt_yam, MIT). Do not edit. "))
    ET.SubElement(root, "compiler", angle="radian", meshdir="assets")
    root.append(copy.deepcopy(src.find("default")))
    asset = copy.deepcopy(src.find("asset"))
    for mesh in asset.findall("mesh"):
        mesh.set("name", Path(mesh.get("file")).stem)     # MuJoCo's own default name, written out
    root.append(asset)
    world = ET.SubElement(root, "worldbody")
    seen = ET.SubElement(world, "body", name="station")
    for name, centre, size, rgb in STATION_BOXES:
        ET.SubElement(seen, "geom", name=f"station/{name}", type="box", pos=fmt(centre), size=fmt(size / 2),
                      rgba=fmt([*rgb, 1.0]), contype="0", conaffinity="0", density="0", group="2")
    contact = ET.SubElement(root, "contact")
    equality = ET.SubElement(root, "equality")
    yaw = np.deg2rad(BASE_YAW_DEG)
    for side, y in SIDES:
        base = prefixed(arm, side)
        base.set("pos", fmt([0., y, BASE_Z]))
        base.set("quat", fmt([np.cos(yaw / 2), 0., 0., np.sin(yaw / 2)]))
        world.append(base)
        contact.extend(list(prefixed(src.find("contact"), side)))
        equality.extend(list(prefixed(src.find("equality"), side)))
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def check(text: str) -> None:
    """Both arms of the generated file against the upstream file, compiled by MuJoCo, at 25 random joint vectors."""
    import mujoco
    a = mujoco.MjModel.from_xml_path(str(SOURCE))
    b = mujoco.MjModel.from_xml_string(text, {**{f"assets/{p.name}": p.read_bytes() for p in (HERE / "assets").glob("*.stl")},
                                              **{f"assets/linear_4310/{p.name}": p.read_bytes()
                                                 for p in (HERE / "assets/linear_4310").glob("*.stl")}})
    da, db = mujoco.MjData(a), mujoco.MjData(b)
    ns = len(STATION_BOXES)      # the station body and its visual boxes
    assert b.nq == 2 * a.nq and b.nbody == 2 * (a.nbody - 1) + 2 and b.ngeom == 2 * a.ngeom + ns, (b.nq, b.nbody, b.ngeom)
    sb = mujoco.mj_name2id(b, mujoco.mjtObj.mjOBJ_BODY, "station")
    assert all(b.geom_bodyid[g] == sb and b.geom_contype[g] == 0 and b.geom_conaffinity[g] == 0 for g in range(ns))
    assert b.body_mass[sb] == 0 and b.body_weldid[sb] == 0
    rng = np.random.default_rng(0)
    worst = dict(body_pos=0., body_rot=0., geom_pos=0., geom_rot=0., site_pos=0.)
    obj = mujoco.mjtObj
    yaw = np.deg2rad(BASE_YAW_DEG)
    Rz = np.array([[np.cos(yaw), -np.sin(yaw), 0], [np.sin(yaw), np.cos(yaw), 0], [0, 0, 1]])
    for trial in range(25):
        q = a.jnt_range[:, 0] + rng.random(a.njnt) * (a.jnt_range[:, 1] - a.jnt_range[:, 0])
        if trial == 0:
            q = np.array([0, 1.047, 1.047, 0, 0, 0, 0, 0.])
        da.qpos[:] = q
        mujoco.mj_forward(a, da)
        for k, (side, y) in enumerate(SIDES):
            db.qpos[:] = 0
            for j in range(a.njnt):
                name = mujoco.mj_id2name(a, obj.mjOBJ_JOINT, j)
                db.qpos[b.jnt_qposadr[mujoco.mj_name2id(b, obj.mjOBJ_JOINT, f"{side}/{name}")]] = q[a.jnt_qposadr[j]]
            mujoco.mj_forward(b, db)
            off = np.array([0., y, BASE_Z])
            for i in range(1, a.nbody):
                j = mujoco.mj_name2id(b, obj.mjOBJ_BODY, f"{side}/{mujoco.mj_id2name(a, obj.mjOBJ_BODY, i)}")
                worst["body_pos"] = max(worst["body_pos"], np.abs(Rz @ da.xpos[i] + off - db.xpos[j]).max())
                worst["body_rot"] = max(worst["body_rot"], np.abs(Rz @ da.xmat[i].reshape(3, 3) - db.xmat[j].reshape(3, 3)).max())
                assert abs(a.body_mass[i] - b.body_mass[j]) < 1e-15
            ga = [g for g in range(a.ngeom)]
            gb = [g for g in range(b.ngeom) if mujoco.mj_id2name(b, obj.mjOBJ_BODY, b.geom_bodyid[g]).startswith(side + "/")]
            assert len(ga) == len(gb)
            for g, h in zip(ga, gb):       # same order: the frames are dissolved in place
                assert a.geom_type[g] == b.geom_type[h] and np.array_equal(a.geom_size[g], b.geom_size[h])
                assert a.geom_contype[g] == b.geom_contype[h] and a.geom_condim[g] == b.geom_condim[h]
                worst["geom_pos"] = max(worst["geom_pos"], np.abs(Rz @ da.geom_xpos[g] + off - db.geom_xpos[h]).max())
                worst["geom_rot"] = max(worst["geom_rot"], np.abs(Rz @ da.geom_xmat[g].reshape(3, 3) - db.geom_xmat[h].reshape(3, 3)).max())
            for s in range(a.nsite):
                t = mujoco.mj_name2id(b, obj.mjOBJ_SITE, f"{side}/{mujoco.mj_id2name(a, obj.mjOBJ_SITE, s)}")
                worst["site_pos"] = max(worst["site_pos"], np.abs(Rz @ da.site_xpos[s] + off - db.site_xpos[t]).max())
            if trial == 0:
                g0 = gb[0]; mid = b.geom_dataid[g0]; v = b.mesh_vert[b.mesh_vertadr[mid]:b.mesh_vertadr[mid] + b.mesh_vertnum[mid]]
                low = (v @ db.geom_xmat[g0].reshape(3, 3).T + db.geom_xpos[g0])[:, 2].min()
                print(f"{side}: underside of the base housing at z = {low:.6f} (table top 0, cabinet top {CABINET_TOP_Z:.6f})")
                assert abs(low - CABINET_TOP_Z) < 1e-4 and abs(BASE_Z - HOUSING_Z - CABINET_TOP_Z) < 1e-9
                hand = db.xpos[mujoco.mj_name2id(b, obj.mjOBJ_BODY, f"{side}/link_6")] - off
                print(f"{side}: link_6 relative to its base at q=(0,1.047,1.047,0,0,0): {np.round(hand, 5).tolist()}")
                assert hand[0] > 0.1 and abs(hand[1]) < 0.02, "the hand is not at +x of its base"
    print("max differences vs upstream (m / matrix entries):", {k: float(f"{v:.3g}") for k, v in worst.items()})
    assert max(worst.values()) < 1e-12
    assert b.neq == 2 and b.nexclude == 2 * a.nexclude
    assert np.allclose(np.tile(a.dof_armature, 2), b.dof_armature) and np.allclose(np.tile(a.jnt_range, (2, 1)), b.jnt_range)
    print("check passed: nq", b.nq, "bodies", b.nbody, "geoms", b.ngeom, "excludes", b.nexclude, "equalities", b.neq)


def check_moved(plain: str, moved: str) -> None:
    """The file with the pad edges in the pad bodies against the one without: same bodies, same named geoms at the same
    world poses with the same sizes and collision settings, at 25 joint vectors; only the edge boxes changed body."""
    import mujoco
    here = Path(__file__).parent
    tmp_a, tmp_b = here / "_check_plain.xml", here / "_check_moved.xml"
    try:
        tmp_a.write_text(plain); tmp_b.write_text(moved)
        a, b = mujoco.MjModel.from_xml_path(str(tmp_a)), mujoco.MjModel.from_xml_path(str(tmp_b))
    finally:
        tmp_a.unlink(missing_ok=True); tmp_b.unlink(missing_ok=True)
    assert (a.nq, a.nbody, a.ngeom, a.neq) == (b.nq, b.nbody, b.ngeom, b.neq)
    assert np.array_equal(a.body_mass, b.body_mass) and np.array_equal(a.body_inertia, b.body_inertia)
    da, db = mujoco.MjData(a), mujoco.MjData(b)
    name = lambda m, g: mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g)
    ia = {name(a, g): g for g in range(a.ngeom) if name(a, g)}; ib = {name(b, g): g for g in range(b.ngeom) if name(b, g)}
    assert set(ia) == set(ib)
    rng = np.random.default_rng(0); worst = 0.; moved_geoms = []
    for k in range(25):
        q = rng.uniform(a.jnt_range[:, 0], a.jnt_range[:, 1])
        da.qpos[:] = q; db.qpos[:] = q; mujoco.mj_forward(a, da); mujoco.mj_forward(b, db)
        for n, g in ia.items():
            h = ib[n]
            assert a.geom_type[g] == b.geom_type[h] and np.array_equal(a.geom_size[g], b.geom_size[h])
            assert (a.geom_contype[g], a.geom_conaffinity[g], a.geom_condim[g], a.geom_priority[g]) == \
                (b.geom_contype[h], b.geom_conaffinity[h], b.geom_condim[h], b.geom_priority[h])
            worst = max(worst, np.abs(da.geom_xpos[g] - db.geom_xpos[h]).max(), np.abs(da.geom_xmat[g] - db.geom_xmat[h]).max())
            if k == 0 and mujoco.mj_id2name(a, mujoco.mjtObj.mjOBJ_BODY, a.geom_bodyid[g]) != mujoco.mj_id2name(b, mujoco.mjtObj.mjOBJ_BODY, b.geom_bodyid[h]):
                moved_geoms.append(n)
    assert worst < 1e-12, worst
    assert len(moved_geoms) == 8 and all("pad_edge" in n for n in moved_geoms), moved_geoms
    print("pad edges check passed: 8 edge boxes changed body, largest pose difference", worst)


if __name__ == "__main__":
    text = build()
    TARGET.write_text(text)
    print(f"wrote {TARGET} ({len(text)} bytes)")
    if "--check" in sys.argv[1:]:
        plain = build(move_pad_edges=False)
        check(plain)                 # the upstream arm against the two prefixed copies, before the edges move
        check_moved(plain, text)
