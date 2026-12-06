"""Put the I2RT YAM pair on the YAMLab station into one IKEA MuJoCo scene (lane M, development tool).

The IKEA scene keeps its own world frame: the parts, mechanisms, success.py and task.json stay as they are. What
changes: the source robot (Panda / ViperX trees, pedestals, robot tendons / equalities / excludes / actuators / default
classes / assets) is removed, the bench geom becomes the YAMLab table top (same name `bench`, same top height), the two
YAM arms stand at YAMLab's base poses, and the whole station (table, arm bases, cabinet and gate visuals) is placed by
one pose (x, y, yaw) of the station frame in the IKEA world: the puzzle lies where it lay, the station moves around it.

Station frame (as images/roboarc/yam/robots/i2rt_yam/yam_bimanual.xml): origin midway between the two arm bases, on the
table-top plane, x forward over the table, left base at +y. Names: YAM `left/...` -> `left_...` (the IKEA success
monitors find the robot by the body-name prefixes `left_` / `right_`).

usage: make_scene.py --src /opt/ikea/scenes/ikea365 --yam <repo>/images/roboarc/yam/robots/i2rt_yam --out DIR
                     --station X Y YAW_DEG [--settle 0.5]
"""
import argparse, copy, json, math, os, re, shutil, sys
import xml.etree.ElementTree as ET
import numpy as np

# YAMLab station (topogym/config/profiles/env_configs/world_tabletop_yam_v1.yaml `station`), in the station frame
BASE_Y, BASE_Z = 0.305, 0.0083                   # arm bases (YAMLab world (0.2525, +-0.305, 0.76), table top 0.7517)
TABLE_X = (0.2995 - 0.2525, 1.0015 - 0.2525)    # 0.047 .. 0.749 in front of the base line
TABLE_Y = (-0.55, 0.55)
CAB_X, CAB_Y, CAB_TOP = (-0.2975 - 0.2525, 0.2975 - 0.2525), (-0.65, 0.65), 0.75 - 0.7517
GATE = dict(x=(-0.015 - 0.2525, 0.015 - 0.2525), post_y=(0.56, 0.59), post_z=(0.75 - 0.7517, 1.65 - 0.7517),
            bar_y=(-0.59, 0.59), bar_z=(1.65 - 0.7517, 1.68 - 0.7517))
# drives: the roboarc YAM overlay's (topogym/config/profiles/robot_control_configs/yam.yaml)
KP = [80, 80, 80, 40, 10, 10]; KV = [5, 5, 5, 1.5, 1.5, 1.5]; FORCE = [28, 28, 28, 10, 10, 10]
FINGER = dict(kp=2000, kv=150, force=30)         # one drive, the joint equality moves the other finger: 15 N per finger
HOME = [0, 1.047, 1.047, 0, 0, 0]
FINGER_OPEN = 0.04695
# YAMLab cameras (yam.yaml): quaternion_opengl (w x y z) = MuJoCo's camera convention (looks along -z, +y up)
CAM_TOP = dict(pos=(0.08600512146949768 - 0.2525, -0.008999999612569809, 1.7043205499649048 - 0.7517),
               quat=(0.68301, 0.18301, -0.18301, -0.68301), fy=391.722351074219)
CAM_WRIST = dict(left=(-0.0004, 0.069638, 0.073063), right=(0.0, 0.069638, 0.072),
                 quat=(-0.003227, 0.002817, 0.975619, 0.219430), fy=390.162)
TCP_POS = (0., 0., 0.130); TCP_QUAT = (0.7071067811865476, 0., 0., 0.7071067811865476)   # overlay TCP (approach +z, close +y)


def qmul(a, b):
    w, x, y, z = a; W, X, Y, Z = b
    return np.array([w*W-x*X-y*Y-z*Z, w*X+x*W+y*Z-z*Y, w*Y-x*Z+y*W+z*X, w*Z+x*Y-y*X+z*W])


def fmt(v):
    return " ".join(repr(float(x)) for x in v)


def robot_roots(root):
    """Top-level bodies that carry a joint of an actuator (the source robot)."""
    act_joints = {a.get("joint") for a in root.find("actuator")} - {None}
    tendons = {a.get("tendon") for a in root.find("actuator")} - {None}
    for t in (root.find("tendon") if root.find("tendon") is not None else []):
        if t.get("name") in tendons:
            act_joints |= {j.get("joint") for j in t}
    wb = root.find("worldbody"); out = []
    for b in wb.findall("body"):
        if any(j.get("name") in act_joints for j in b.iter("joint")):
            out.append(b)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True); ap.add_argument("--yam", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--station", nargs=3, type=float, required=True, metavar=("X", "Y", "YAW_DEG"))
    ap.add_argument("--settle", type=float, default=0.5)
    a = ap.parse_args()
    sx, sy, syaw = a.station
    c, s = math.cos(math.radians(syaw)), math.sin(math.radians(syaw))
    tree = ET.parse(os.path.join(a.src, "scene.xml")); root = tree.getroot()
    wb = root.find("worldbody")
    bench = [g for g in wb.findall("geom") if g.get("name") == "bench"][0]
    bpos = [float(x) for x in bench.get("pos").split()]; bsize = [float(x) for x in bench.get("size").split()]
    top = bpos[2] + bsize[2]

    def W(p):   # station frame -> IKEA world
        return np.array([sx + c * p[0] - s * p[1], sy + s * p[0] + c * p[1], top + p[2]])
    qyaw = np.array([math.cos(math.radians(syaw) / 2), 0, 0, math.sin(math.radians(syaw) / 2)])

    # ---- remove the source robot
    roots = robot_roots(root)
    robot_names = set()
    for b in roots:
        for e in b.iter():
            if e.get("name"): robot_names.add(e.get("name"))
        wb.remove(b)
    for g in list(wb.findall("geom")):
        if re.search(r"pedestal", g.get("name") or ""):
            wb.remove(g)
    used_classes = set()
    for b in roots:
        for e in b.iter():
            if e.get("class"): used_classes.add(e.get("class"))
            if e.get("childclass"): used_classes.add(e.get("childclass"))
    act = root.find("actuator")
    for x in list(act): act.remove(x)
    ten = root.find("tendon")
    if ten is not None: root.remove(ten)
    eq = root.find("equality")
    for x in list(eq):
        if x.get("joint1") in robot_names or x.get("body1") in robot_names or x.get("body2") in robot_names:
            eq.remove(x)
    con = root.find("contact")
    if con is not None:
        for x in list(con):
            if x.get("body1") in robot_names or x.get("body2") in robot_names: con.remove(x)
    kf = root.find("keyframe"); old_key = kf.find("key"); root.remove(kf)
    # robot default classes: the top-level default classes the robot used (and their subtrees)
    dflt = root.find("default")
    for d in list(dflt.findall("default")):
        names = {d.get("class")} | {x.get("class") for x in d.iter("default")}
        if names & used_classes and "part" not in names:
            dflt.remove(d)
    # robot assets: meshes / materials / textures no longer referenced
    asset = root.find("asset")
    text_refs = set()
    for e in root.iter():
        if e.tag in ("geom", "material", "skin"):
            for k in ("mesh", "material", "texture"):
                if e.get(k): text_refs.add(e.get(k))
    for x in list(asset):
        if x.tag in ("mesh", "material") and x.get("name") not in text_refs and x.get("class") is not None:
            asset.remove(x)
        elif x.tag == "mesh" and x.get("name") not in text_refs and x.get("file") and not x.get("file").startswith("parts/"):
            asset.remove(x)
        elif x.tag == "material" and x.get("name") not in text_refs and re.search(r"panda|aloha|vx|pedestal", x.get("name") or ""):
            asset.remove(x)

    # ---- the YAM pair (renamed, transformed)
    ytree = ET.parse(os.path.join(a.yam, "yam_bimanual.xml")); yr = ytree.getroot()
    ren = lambda n: re.sub(r"^(left|right)/", r"\1_", n)
    cls = lambda n: n if n.startswith("yam") else "yam_" + n
    ydef = yr.find("default").find("default")          # class yam
    for d in ydef.iter("default"):
        d.set("class", cls(d.get("class")))
    for e in ydef.iter():
        if e.tag == "geom" and e.get("material"): e.set("material", "yam_" + e.get("material"))
    dflt.append(ydef)
    for x in yr.find("asset"):
        x = copy.deepcopy(x); x.set("name", "yam_" + x.get("name"))
        if x.get("file"): x.set("file", "yam/" + x.get("file"))
        asset.append(x)
    ybodies = [b for b in yr.find("worldbody").findall("body") if b.get("name") != "station"]
    first_part = None
    for i, e in enumerate(list(wb)):
        if e.tag == "body":
            first_part = i; break
    ins = first_part if first_part is not None else len(wb)
    # station: table = bench (collision, same name), cabinet + gate visuals
    tx, ty = TABLE_X, TABLE_Y
    bench.set("pos", fmt(W(((tx[0] + tx[1]) / 2, (ty[0] + ty[1]) / 2, -top / 2))))
    bench.set("size", fmt(((tx[1] - tx[0]) / 2, (ty[1] - ty[0]) / 2, top / 2)))
    bench.set("quat", fmt(qyaw))
    vis = []
    def box(name, xr, yr_, zr, rgba):
        g = ET.Element("geom", dict(name=name, type="box", pos=fmt(W(((xr[0]+xr[1])/2, (yr_[0]+yr_[1])/2, (zr[0]+zr[1])/2))),
                                    size=fmt(((xr[1]-xr[0])/2, (yr_[1]-yr_[0])/2, (zr[1]-zr[0])/2)), quat=fmt(qyaw),
                                    rgba=rgba, contype="0", conaffinity="0", group="2", density="0"))
        vis.append(g)
    box("station_cabinet", CAB_X, CAB_Y, (-top, CAB_TOP), "0.30 0.31 0.33 1")
    box("station_gate_left", GATE["x"], GATE["post_y"], GATE["post_z"], "0.72 0.73 0.75 1")
    box("station_gate_right", GATE["x"], (-GATE["post_y"][1], -GATE["post_y"][0]), GATE["post_z"], "0.72 0.73 0.75 1")
    box("station_gate_bar", GATE["x"], GATE["bar_y"], GATE["bar_z"], "0.72 0.73 0.75 1")
    for g in vis:
        wb.insert(ins, g); ins += 1
    for b in ybodies:
        b = copy.deepcopy(b)
        p = [float(x) for x in b.get("pos").split()]
        b.set("pos", fmt(W(p))); b.set("quat", fmt(qmul(qyaw, [float(x) for x in b.get("quat").split()])))
        b.set("childclass", "yam")
        for e in b.iter():
            if e.get("name"): e.set("name", ren(e.get("name")))
            if e.get("class"): e.set("class", cls(e.get("class")))
            if e.get("mesh"): e.set("mesh", "yam_" + e.get("mesh"))
            if e.get("material"): e.set("material", "yam_" + e.get("material"))
            if e.tag == "body" and e.get("name", "").endswith("link_6"):
                side = e.get("name").split("_")[0]
                e.append(ET.Element("camera", dict(name=f"{side}_wrist", pos=fmt(CAM_WRIST[side]), quat=fmt(CAM_WRIST["quat"]),
                                                   fovy=repr(math.degrees(2 * math.atan(240 / CAM_WRIST["fy"]))))))
                e.append(ET.Element("site", dict(name=f"{side}_tcp", pos=fmt(TCP_POS), quat=fmt(TCP_QUAT), size="0.004",
                                                 rgba="1 0 0 1", group="4")))
        for cam in list(b.iter("camera")):
            if cam.get("name").endswith("wrist_cam"):
                for par in b.iter():
                    if cam in list(par): par.remove(cam)
        wb.insert(ins, b); ins += 1
    wb.append(ET.Element("camera", dict(name="station_top", pos=fmt(W(CAM_TOP["pos"])), quat=fmt(qmul(qyaw, CAM_TOP["quat"])),
                                         fovy=repr(math.degrees(2 * math.atan(240 / CAM_TOP["fy"]))))))
    if con is None:
        con = ET.SubElement(root, "contact")
    for x in yr.find("contact"):
        x = copy.deepcopy(x); x.set("body1", ren(x.get("body1"))); x.set("body2", ren(x.get("body2"))); con.append(x)
    for x in yr.find("equality"):
        x = copy.deepcopy(x); x.set("joint1", ren(x.get("joint1"))); x.set("joint2", ren(x.get("joint2")))
        x.set("name", ren(x.get("joint1")).replace("_left_finger", "_finger_coupling")); eq.insert(0, x)
    ranges = {}
    for j in yr.iter("joint"):
        if j.get("range") and j.get("name"): ranges[ren(j.get("name"))] = j.get("range")
    for side in ("left", "right"):
        for k in range(6):
            jn = f"{side}_joint{k+1}"
            act.append(ET.Element("position", dict(name=jn, joint=jn, kp=str(KP[k]), kv=str(KV[k]),
                                                   forcerange=f"{-FORCE[k]} {FORCE[k]}", ctrlrange=ranges[jn])))
        act.append(ET.Element("position", dict(name=f"{side}_gripper", joint=f"{side}_left_finger", kp=str(FINGER["kp"]),
                                               kv=str(FINGER["kv"]), forcerange=f"{-FINGER['force']} {FINGER['force']}",
                                               ctrlrange="-0.005 0.0475")))
    # keyframe: arms at home (fingers open), parts as in the source keyframe
    import mujoco
    nq_src_robot = None
    os.makedirs(a.out, exist_ok=True)
    for f in os.listdir(a.src):
        if f in ("scene.xml", "assets"): continue
        p = os.path.join(a.src, f)
        if os.path.isfile(p): shutil.copy2(p, os.path.join(a.out, f))
    os.makedirs(os.path.join(a.out, "assets"), exist_ok=True)
    if os.path.exists(os.path.join(a.out, "assets", "parts")): shutil.rmtree(os.path.join(a.out, "assets", "parts"))
    shutil.copytree(os.path.join(a.src, "assets", "parts"), os.path.join(a.out, "assets", "parts"))
    if os.path.exists(os.path.join(a.out, "assets", "yam")): shutil.rmtree(os.path.join(a.out, "assets", "yam"))
    shutil.copytree(os.path.join(a.yam, "assets"), os.path.join(a.out, "assets", "yam"))
    shutil.copy2(os.path.join(a.yam, "LICENSE"), os.path.join(a.out, "assets", "yam", "LICENSE"))
    # source robot qpos count: free joints of the parts are the last 7*nfree entries of the old key
    old_q = [float(x) for x in old_key.get("qpos").split()]
    nfree = sum(1 for e in wb.iter("freejoint")) + sum(1 for e in wb.iter("joint") if e.get("type") == "free")
    # parts' non-free joints (e.g. svallet's jaw slide) keep their values: take the source key minus the robot's qpos
    ET.indent(tree, space="  ")
    tmp = os.path.join(a.out, "scene.xml"); tree.write(tmp)
    m = mujoco.MjModel.from_xml_path(tmp)
    robot_q = 16
    part_q = old_q[len(old_q) - (m.nq - robot_q):]
    q0 = HOME + [FINGER_OPEN, FINGER_OPEN] + HOME + [FINGER_OPEN, FINGER_OPEN] + part_q
    ctrl0 = HOME + [FINGER_OPEN] + HOME + [FINGER_OPEN]
    d = mujoco.MjData(m); d.qpos[:] = q0; d.ctrl[:] = ctrl0
    mujoco.mj_forward(m, d)
    nset = int(round(a.settle / m.opt.timestep))
    for _ in range(nset):
        mujoco.mj_step(m, d)
    qs = d.qpos.copy(); qs[16:] = part_q           # parts keep the source keyframe values (they rest on the same plane)
    key = ET.SubElement(root, "keyframe")
    ET.SubElement(key, "key", dict(name="home", qpos=fmt(qs), ctrl=fmt(ctrl0)))
    ET.indent(tree, space="  ")
    tree.write(tmp)
    m = mujoco.MjModel.from_xml_path(tmp)
    # agent-readable texts: the scene docstring and layout.json name the robot and its base poses
    sp = os.path.join(a.out, "scene.py")
    if os.path.isfile(sp):
        txt = open(sp).read()
        txt = re.sub(r"with two (Franka Panda|ViperX)[^\n]*arms\.", "with two I2RT YAM arms on the YAMLab station.", txt, count=1)
        txt = re.sub(r"( *S\.data\.ctrl\[\.\.\.\] = \.\.\. *# )arms: [^\n]*\n *#[^\n]*\n",
                     lambda mm: mm.group(1) + "arms: left_joint1..6 (joint position targets, rad),\n"
                     + " " * (len(mm.group(1)) - 2) + "#       left_gripper (one finger\x27s opening, 0 closed .. 0.0475 m open), same for right_\n",
                     txt, count=1)
        open(sp, "w").write(txt)
    lp = os.path.join(a.out, "layout.json")
    if os.path.isfile(lp):
        lay = json.load(open(lp))
        lay["arms"] = {side: dict(robot="i2rt_yam", name_prefix=side + "_") for side in ("left", "right")}
        lay["station"] = "YAMLab station: table, both arm bases and the cameras are fixed; scene.xml has the poses"
        json.dump(lay, open(lp, "w"), indent=1)
    print(json.dumps(dict(out=a.out, nq=m.nq, nu=m.nu, nbody=m.nbody, station=a.station, bench_top=top,
                          arm_settle_dq=float(np.abs(d.qpos[:16] - np.array(q0[:16])).max()),
                          parts_settle_dpos=float(np.abs(d.qpos[16:] - np.array(part_q)).max()))))


if __name__ == "__main__":
    main()
