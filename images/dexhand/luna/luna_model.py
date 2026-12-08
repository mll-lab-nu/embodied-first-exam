"""Gento Luna V3.0 runtime assets for the DexHand image, rebuilt from Gento's official package (host-side tool).

    python luna_model.py build ARCHIVE OUT        # extract + derive the runtime folder (images/dexhand/assets/luna_v3)
    python luna_model.py template OUT [--check]   # (re)write / check OUT/derived/luna_template.xml from OUT's URDF

Source: Gento's official simulation model "Gento Luna_V3.0_M6SLite_615_D405GA_Gripper urdf.rar" (docs.gentorobotics.ai,
resources / downloads, Luna, Simulation models (URDF): V3.0 x 615 arm x D405GA x Gripper), pinned by sha256 in
source-manifest.json. The archive is RAR 4: it is read with the system libarchive (libarchive.so.13) through ctypes;
nothing from the archive is executed and only the members listed in source-manifest.json are written.

Every number that describes the robot (kinematics, joint ranges, masses / inertias, efforts, camera frames) is read
from the official URDF when the image is built; this file and the repository hold none of them. What this file sets
is the MJCF composition: names, the planar base servo, the dynamics the URDF does not state (joint damping /
frictionloss, armature and servo gains, as in Gento's V2.0 Luna MuJoCo model), materials, cameras' fields of view.

Runtime folder (luna-asset-manifest.json pins every file):
  official/urdf/<package>.urdf and official/meshes/...      byte-identical official files the rig loads
  derived/base_Link_decimated.stl                           base_Link.STL has more faces than MuJoCo 3.4 reads per STL:
                                                            a 2 mm vertex-clustered copy, visual and collision
  derived/inertia_fixes.json                                official inertials whose centre of mass lies outside the
                                                            link's own mesh (an export error) get the mesh-volume centre
                                                            of mass (official mass / inertia kept)
  derived/visual/*.stl, derived/visual.json                 render-only vertex-clustered copies (<= 2000 faces each)
                                                            for the visual geoms; collision geoms load the official
                                                            meshes (MuJoCo collides their convex hulls)
  derived/luna_template.xml                                 the rig's MJCF template (luna_rig.py reads it): the official
                                                            URDF turned into MJCF (template() below), mesh paths
                                                            @LUNA@/<relative path>, base ranges @RANGE_<joint>@
  NOTICE.md, PROVENANCE.json                                committed copies (this folder)
Pins (requirements-assets.txt): numpy 2.3.5, mujoco 3.4.0 (the inertia fix compiles one mesh).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys
import xml.etree.ElementTree as ET

import numpy as np

HERE = Path(__file__).resolve().parent
PKG = "Gento Luna_V3.0_M6SLite_615_D405GA_Gripper"
URDF_REL = f"official/urdf/{PKG}.urdf"
BASE_CELL = 0.002
VISUAL_TARGET = 2000
VISUAL_GRIDS = (0.001, 0.0015, 0.002, 0.003, 0.004, 0.005, 0.006, 0.008, 0.010)


# --------------------------------------------------------------------------------------------- archive
def read_rar(path, wanted):
    """{member: bytes} for the members in ``wanted`` (libarchive through ctypes; RAR 4 and 5)."""
    name = ctypes.util.find_library("archive") or "libarchive.so.13"
    lib = ctypes.CDLL(name)
    lib.archive_read_new.restype = ctypes.c_void_p
    lib.archive_read_support_format_all.argtypes = [ctypes.c_void_p]
    lib.archive_read_support_filter_all.argtypes = [ctypes.c_void_p]
    lib.archive_read_open_filename.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
    lib.archive_read_next_header.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.archive_entry_pathname_utf8.restype = ctypes.c_char_p
    lib.archive_entry_pathname_utf8.argtypes = [ctypes.c_void_p]
    lib.archive_entry_pathname.restype = ctypes.c_char_p
    lib.archive_entry_pathname.argtypes = [ctypes.c_void_p]
    lib.archive_entry_size.restype = ctypes.c_int64
    lib.archive_entry_size.argtypes = [ctypes.c_void_p]
    lib.archive_read_data.restype = ctypes.c_ssize_t
    lib.archive_read_data.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    lib.archive_read_free.argtypes = [ctypes.c_void_p]
    lib.archive_error_string.restype = ctypes.c_char_p
    lib.archive_error_string.argtypes = [ctypes.c_void_p]
    a = lib.archive_read_new()
    lib.archive_read_support_format_all(a)
    lib.archive_read_support_filter_all(a)
    if lib.archive_read_open_filename(a, str(path).encode(), 1 << 16) != 0:
        raise RuntimeError(f"libarchive cannot open {path}: {lib.archive_error_string(a)}")
    entry = ctypes.c_void_p()
    out = {}
    try:
        while lib.archive_read_next_header(a, ctypes.byref(entry)) == 0:
            raw = lib.archive_entry_pathname_utf8(entry) or lib.archive_entry_pathname(entry)
            member = raw.decode("utf-8", "replace").replace("\\", "/")
            if member not in wanted:
                continue
            size = lib.archive_entry_size(entry)
            buf = ctypes.create_string_buffer(max(1, size))
            got, chunks = 0, []
            while True:
                n = lib.archive_read_data(a, buf, len(buf))
                if n < 0:
                    raise RuntimeError(f"libarchive read error in {member}: {lib.archive_error_string(a)}")
                if n == 0:
                    break
                chunks.append(buf.raw[:n])
                got += n
            out[member] = b"".join(chunks)
    finally:
        lib.archive_read_free(a)
    return out


# --------------------------------------------------------------------------------------------- meshes
def read_stl(data):
    n = struct.unpack("<I", data[80:84])[0]
    a = np.frombuffer(data[84:84 + n * 50], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    return a["v"].astype(np.float64)


def stl_bytes(tris, header=b"derived from Gento official mesh"):
    tris = np.asarray(tris, dtype=np.float32)
    parts = [header.ljust(80, b" "), struct.pack("<I", len(tris))]
    for t in tris:
        nrm = np.cross(t[1] - t[0], t[2] - t[0])
        ln = np.linalg.norm(nrm)
        nrm = nrm / ln if ln > 0 else nrm
        parts.append(struct.pack("<3f", *nrm) + t.astype("<f4").tobytes() + b"\0\0")
    return b"".join(parts)


def cluster(tris, cell):
    """Vertex clustering on a cubic grid (rounded cell keys): one vertex per cell (mean), collapsed faces dropped."""
    v = tris.reshape(-1, 3)
    key = np.round(v / cell).astype(np.int64)
    uniq, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    sums = np.zeros((len(uniq), 3))
    np.add.at(sums, inv, v)
    cnt = np.bincount(inv, minlength=len(uniq))[:, None]
    rep = sums / cnt
    f = inv.reshape(-1, 3)
    keep = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
    first = np.unique(np.sort(f[keep], axis=1), axis=0, return_index=True)[1]
    faces = f[keep][np.sort(first)]
    return rep[faces], float(np.abs(v - rep[inv]).max())


def sha(data):
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------------------------- build
def build(archive, out):
    """Extract the pinned members and write every derived file into ``out`` (the runtime folder)."""
    out = Path(out)
    source = json.loads((HERE / "source-manifest.json").read_text())
    data = Path(archive).read_bytes()
    if len(data) != source["archive"]["bytes"] or sha(data) != source["archive"]["sha256"]:
        raise ValueError("the Luna V3.0 package does not match source-manifest.json")
    members = {e["member"]: e for e in source["members"]}
    got = read_rar(archive, set(members))
    for member, entry in members.items():
        blob = got.get(member)
        if blob is None or len(blob) != entry["bytes"] or sha(blob) != entry["sha256"]:
            raise ValueError(f"archive member missing or changed: {member}")
        target = out / entry["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
    official = {e["path"]: got[m] for m, e in members.items()}
    # base_Link: too many faces for MuJoCo 3.4 -> 2 mm vertex-clustered copy (visual + collision)
    base_rel = "official/meshes/base_Link.STL"
    tris, shift = cluster(read_stl(got[next(m for m, e in members.items() if e["path"] == base_rel)]), BASE_CELL)
    (out / "derived").mkdir(parents=True, exist_ok=True)
    (out / "derived/base_Link_decimated.stl").write_bytes(stl_bytes(tris))
    if (out / base_rel).exists():
        (out / base_rel).unlink()         # not loaded: the copy replaces it
    # inertia fixes
    inertia_fixes(official, out)
    # render-only visual copies of every mesh the rig loads
    visual = {}
    (out / "derived/visual").mkdir(parents=True, exist_ok=True)
    loaded = sorted(p for p in official if p.startswith("official/meshes/") and p != base_rel)
    loaded.append("derived/base_Link_decimated.stl")
    total0 = total1 = 0
    for rel in loaded:
        tris = read_stl((out / rel).read_bytes())
        total0 += len(tris)
        grid, shift = 0.0, 0.0
        if len(tris) > VISUAL_TARGET:
            for grid in VISUAL_GRIDS:
                small, shift = cluster(tris, grid)
                if len(small) <= VISUAL_TARGET:
                    break
            tris = small
        total1 += len(tris)
        name = Path(rel).stem.replace(" ", "_").removesuffix("_decimated") + ".stl"
        (out / "derived/visual" / name).write_bytes(stl_bytes(tris, b"render-only copy of a Gento official mesh"))
        visual[rel] = {"file": f"derived/visual/{name}", "faces": int(len(tris)), "grid_m": grid,
                       "max_vertex_shift_m": round(shift, 6)}
    (out / "derived/visual.json").write_text(json.dumps(
        {"purpose": "render-only copies for the visual geoms; collision geoms load the official meshes",
         "faces_total_loaded": total0, "faces_total_visual": total1, "files": visual}, indent=1, sort_keys=True) + "\n")
    for doc in ("NOTICE.md", "PROVENANCE.json"):
        (out / doc).write_bytes((HERE / doc).read_bytes())
    # the rig's MJCF template, from the official URDF + the derived files above
    write_template(out)


def inertia_fixes(official, out):
    """Official inertials whose centre of mass lies outside the link's own mesh bounding box (+1 cm) get the
    mesh-volume centre of mass (MuJoCo, density 1000); official mass and inertia tensor kept."""
    import mujoco
    import tempfile
    root = ET.fromstring(official[URDF_REL])
    fixes, checks = {}, {}
    for link in root.findall("link"):
        vis, ine = link.find("visual"), link.find("inertial")
        if vis is None or ine is None:
            continue
        rel = "official/" + vis.find("geometry")[0].get("filename").split(PKG + "/", 1)[1]
        if rel not in official:
            continue
        v = read_stl(official[rel]).reshape(-1, 3)
        lo, hi = v.min(0), v.max(0)
        com = np.array([float(x) for x in ine.find("origin").get("xyz").split()])
        inside = bool(np.all(com >= lo - 0.01) and np.all(com <= hi + 0.01))
        checks[link.get("name")] = dict(com=com.tolist(), bbox=[lo.tolist(), hi.tolist()], inside=inside)
        if not inside:
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "m.stl"
                p.write_bytes(official[rel])
                xml = (f'<mujoco><asset><mesh name="m" file="{p}"/></asset><worldbody><body>'
                       f'<geom type="mesh" mesh="m" density="1000"/></body></worldbody></mujoco>')
                mm = mujoco.MjModel.from_xml_string(xml)
                dd = mujoco.MjData(mm)
                mujoco.mj_forward(mm, dd)
            fixes[link.get("name")] = dict(official_com=com.tolist(), mesh_com=dd.xipos[1].tolist(),
                                           reason="official COM lies outside the link's own mesh (export error); "
                                                  "mesh-volume centre of mass used, official mass/inertia kept")
    (out / "derived/inertia_fixes.json").write_text(json.dumps(dict(fixes=fixes, checks=checks), indent=1))


# --------------------------------------------------------------------------------------------- template
# Official -> rig names (joints / bodies the rig and the DexHand families use).
NAME_MAP = {"base_Link": "base_link", "TCP_Link_L": "flange_L", "TCP_Link_R": "flange_R",
            "arm_L": "Arm_L0_Link", "arm_R": "Arm_R0_Link"}
LEG_JOINTS = tuple(f"Leg_J{i}_Joint" for i in range(1, 7))
HEAD_JOINTS = ("Head_J1_joint", "Head_J2_Joint")
ARM_JOINTS = {"left": tuple(f"Arm_L{i}_Joint" for i in range(1, 8)),
              "right": tuple(f"Arm_R{i}_Joint" for i in range(1, 8))}
EE_LINKS = ("Arm_L8_Link", "Arm_L9_Link", "Arm_L10_Link", "Arm_L11_Link", "Arm_L_Finger_TCP",
            "Arm_L_Wrist_Carema_Right_Link", "Arm_L_Wrist_Carema_Left_Link",
            "Arm_R8_Link", "Arm_R9_Link", "Arm_R10_Link", "Arm_R11_Link", "Arm_R_Finger_TCP",
            "Arm_R_Wrist_Carema_Right_Link", "Arm_R_Wrist_Carema_Left_Link")
NO_GEOM = ("TCP_Link_L", "TCP_Link_R")      # zero-size placeholder meshes at the flange (zero mass)
WHEEL_JOINT = re.compile(r"wheel_joint_\d$")
BASE_Z = 0.015                              # official base origin = wheel ground contact; 1.5 cm floor clearance
# Efforts = force limits: each joint's official URDF <limit effort> (read in template(); per side as published).
# Gains, joint damping / frictionloss and armature (the official URDF has no dynamics): Gento's V2.0 Luna MuJoCo model.
LEG_KP_KV = ((2200, 320), (2200, 320), (2200, 320), (5000, 700), (5000, 700), (5000, 700))
HEAD_KP_KV = ((100, 20), (100, 20))
ARM_KP_KV = ((220, 40), (220, 40), (180, 35), (180, 35), (600, 120), (600, 120), (600, 120))
LEG_DAMP = ((3.0, 0.3),) * 6
HEAD_DAMP = ((3.0, 0.3),) * 2
ARM_DAMP = ((3.0, 0.3), (3.0, 0.3), (2.5, 0.25), (2.5, 0.25), (1.5, 0.15), (1.2, 0.12), (1.2, 0.12))
ARMATURE_ARM, ARMATURE_LEG = 0.1, 0.5
# Holonomic planar base (the 4-wheel-steering chassis abstracted; wheel joints fixed): position servos on world x / y /
# heading, force caps 600 N / 600 N / 300 N m, drive damping 1000 N s/m / 250 N m s/rad (terminal speed at the cap
# 0.6 m/s / 1.2 rad/s), servo kv 3000 / 3000 / 0 (total damping at rest 4000 / 4000 / 250).
BASE_KP = (40000.0, 40000.0, 2400.0)
BASE_KV = (3000.0, 3000.0, 0.0)
BASE_DAMPING = (1000.0, 1000.0, 250.0)
BASE_FORCE = (600.0, 600.0, 300.0)
EXCLUDES = (("Arm_L5_Link", "Arm_L7_Link"), ("Arm_R5_Link", "Arm_R7_Link"), ("Arm_L4_Link", "Arm_L6_Link"),
            ("Arm_R4_Link", "Arm_R6_Link"), ("Arm_L4_Link", "Arm_L7_Link"), ("Arm_R4_Link", "Arm_R7_Link"),
            ("base_link", "Leg_J2_Link"), ("Leg_J1_Link", "Leg_J3_Link"), ("Leg_J2_Link", "Leg_J4_Link"),
            ("Leg_J2_Link", "Leg_J5_Link"), ("Leg_J3_Link", "Leg_J5_Link"), ("Leg_J3_Link", "Leg_J6_Link"),
            ("Leg_J4_Link", "Leg_J6_Link"), ("Leg_J6_Link", "Head_J2_Link"))
MATERIALS = {"lv3_white": dict(rgba="0.93 0.93 0.91 1", specular="0.4", shininess="0.5"),
             "lv3_grey": dict(rgba="0.55 0.57 0.60 1", specular="0.4", shininess="0.5"),
             "lv3_dark": dict(rgba="0.16 0.17 0.19 1", specular="0.3", shininess="0.4"),
             "lv3_tpu": dict(rgba="0.10 0.10 0.11 1", specular="0.15", shininess="0.2"),
             "lv3_metal": dict(rgba="0.70 0.71 0.73 1", specular="0.7", shininess="0.7")}
# Cameras on the official frames (optical axis = +z of each frame). Head D435 colour 69 x 42.5 deg; the stereo eyes'
# FOV is not published (70 deg assumed); D405 87 x 58 deg. The official left_eye frame sits below the right eye inside
# the neck (export error): its height (frame y) is taken from the right eye (cameras(), from the URDF).
EYE_XYAXES, D435_XYAXES = "1 0 0 0 -1 0", "-1 0 0 0 1 0"
D435_FOVY, EYE_FOVY, D405_FOVY = 42.5, 70, 58
EYE_JOINTS = ("left_eye_Joint", "Head_Right Eye_Joint")
WRIST_CAM_JOINTS = ("Arm_R_Wrist_Carema_Left_Joint", "Arm_R_Wrist_Carema_Right_Joint")   # on the official bracket
CAM_DIGITS = 7                              # wrist camera pose rounded to 0.1 micrometre / 1e-7


def fmt(value):
    if isinstance(value, str):
        return value
    if np.isscalar(value):
        return f"{float(value):.10g}"
    return " ".join(f"{float(x):.10g}" for x in np.asarray(value, dtype=float).ravel())


def el(parent, tag, **attrs):
    node = ET.SubElement(parent, tag)
    for key, value in attrs.items():
        if value is not None:
            node.set(key.rstrip("_"), fmt(value))
    return node


def rpy_quat(rpy):
    r, p, y = rpy
    cr, sr, cp, sp, cy, sy = (math.cos(r / 2), math.sin(r / 2), math.cos(p / 2), math.sin(p / 2), math.cos(y / 2),
                              math.sin(y / 2))
    return np.array([cr * cp * cy + sr * sp * sy, sr * cp * cy - cr * sp * sy, cr * sp * cy + sr * cp * sy,
                     cr * cp * sy - sr * sp * cy])


def _vec(text, n=3):
    return np.array([float(x) for x in (text or " ".join(["0"] * n)).split()])


def _origin(node):
    o = node.find("origin")
    if o is None:
        return np.zeros(3), np.array([1.0, 0, 0, 0])
    return _vec(o.get("xyz")), rpy_quat(_vec(o.get("rpy")))


def rig_name(name):
    if name in NAME_MAP:
        return NAME_MAP[name]
    m = re.match(r"Gento Luna_(Leg_J\d)_(Link|Joint)$", name)
    if m:
        return f"{m.group(1)}_{m.group(2)}"
    m = re.match(r"(Link|Joint)(\d)_([LR])$", name)
    if m:
        return f"Arm_{m.group(3)}{m.group(2)}_{m.group(1)}"
    return name.replace(" ", "_")


def efforts(root):
    """{rig joint name: the official <limit effort>} of every actuated leg / head / arm joint."""
    out = {}
    for j in root.findall("joint"):
        lim = j.find("limit")
        if lim is not None and lim.get("effort") is not None:
            out[rig_name(j.get("name"))] = float(lim.get("effort"))
    return out


def cameras(root):
    """(left eye frame position, wrist camera (x, (y_left, y_right), z), wrist camera xyaxes) from the official URDF:
    the left eye keeps its x / z and takes the right eye's y (its height in the head frame); the two D405 frames on
    the bracket share x / z (their mean, rounded to CAM_DIGITS) and keep their own y; the camera looks along the
    frames' tilt (the official pitch), x = bracket y."""
    joints = {j.get("name"): j for j in root.findall("joint")}

    def xyz(name):
        return _vec(joints[name].find("origin").get("xyz"))

    left, right = (xyz(n) for n in EYE_JOINTS)
    eye = (float(left[0]), float(right[1]), float(left[2]))
    cam_l, cam_r = (xyz(n) for n in WRIST_CAM_JOINTS)
    wrist = (round(float((cam_l[0] + cam_r[0]) / 2), CAM_DIGITS), (float(cam_l[1]), float(cam_r[1])),
             round(float((cam_l[2] + cam_r[2]) / 2), CAM_DIGITS))
    pitch = float(_vec(joints[WRIST_CAM_JOINTS[0]].find("origin").get("rpy"))[1])
    xyaxes = fmt([0, 1, 0, round(math.cos(pitch), CAM_DIGITS), 0, round(-math.sin(pitch), CAM_DIGITS)])
    return eye, wrist, xyaxes


def _vis_material(name):
    if name == "base_link" or "wheel" in name:
        return "lv3_dark"
    if name.startswith("Leg_J"):
        return "lv3_white" if int(name[5]) % 2 == 0 else "lv3_grey"
    if name.startswith("Head_J"):
        return "lv3_white"
    if name.startswith("Arm_") and name[5].isdigit():
        k = int(name[5])
        return {0: "lv3_grey", 7: "lv3_dark"}.get(k, "lv3_white" if k % 2 else "lv3_grey")
    return "lv3_dark"


def template(folder):
    """The rig's MJCF template (``<luna>``: default, asset, contact, actuator, the base_link body) from ``folder``'s
    official URDF and derived files; mesh paths are @LUNA@/<relative path>, base ranges @RANGE_<joint>@."""
    folder = Path(folder)
    root = ET.parse(folder / URDF_REL).getroot()
    links = {l.get("name"): l for l in root.findall("link")}
    children = {}
    for j in root.findall("joint"):
        children.setdefault(j.find("parent").get("link"), []).append(j)
    fixes = json.loads((folder / "derived/inertia_fixes.json").read_text())["fixes"]
    visual = json.loads((folder / "derived/visual.json").read_text())["files"]
    tpl = ET.Element("luna")
    default = el(tpl, "default")
    dv = el(default, "default", **{"class": "lv3_visual"})
    el(dv, "geom", type="mesh", contype=0, conaffinity=0, group=2, density=0)
    dc = el(default, "default", **{"class": "lv3_collision"})
    el(dc, "geom", type="mesh", group=3, density=0, rgba="0.9 0.5 0.1 0.3")
    asset = el(tpl, "asset")
    for name, attrs in MATERIALS.items():
        el(asset, "material", name=name, **attrs)
    contact = el(tpl, "contact")
    actuator = el(tpl, "actuator")
    meshes = {}

    def mesh(rel):
        if rel not in meshes:
            nm = "lv3_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(rel).stem) + ("_v4" if "V4.0/" in rel else "")
            path = "derived/base_Link_decimated.stl" if rel == "official/meshes/base_Link.STL" else rel
            el(asset, "mesh", name=nm, file="@LUNA@/" + path)
            el(asset, "mesh", name=nm + "_vis", file="@LUNA@/" + visual[path]["file"])
            meshes[rel] = nm
        return meshes[rel]

    def inertial(body, link):
        ine = link.find("inertial")
        if ine is None:
            return
        m = float(ine.find("mass").get("value"))
        if m <= 0:
            return
        pos, quat = _origin(ine)
        if link.get("name") in fixes:
            pos = np.array(fixes[link.get("name")]["mesh_com"])
        I = ine.find("inertia").attrib
        attrs = dict(pos=fmt(pos), mass=fmt(m), fullinertia=fmt([float(I[k]) for k in ("ixx", "iyy", "izz", "ixy",
                                                                                          "ixz", "iyz")]))
        if not np.allclose(quat, [1, 0, 0, 0]):
            attrs["quat"] = fmt(quat)
        body.insert(0, ET.Element("inertial", attrs))

    def mesh_rel(link):
        v = link.find("visual")
        if v is None or v.find("geometry")[0].tag != "mesh":
            return None
        return "official/" + v.find("geometry")[0].get("filename").split(PKG + "/", 1)[1]

    def build(parent, link_name, joint):
        name = rig_name(link_name)
        attrs = dict(name=name)
        if joint is not None:
            pos, quat = _origin(joint)
            attrs.update(pos=fmt(pos), quat=fmt(quat))
        body = el(parent, "body", **attrs)
        if joint is not None and joint.get("type") in ("revolute", "prismatic") and not WHEEL_JOINT.search(joint.get("name")):
            lim = joint.find("limit")
            el(body, "joint", name=rig_name(joint.get("name")),
               type="hinge" if joint.get("type") == "revolute" else "slide", axis=_vec(joint.find("axis").get("xyz")),
               limited="true", range=[float(lim.get("lower")), float(lim.get("upper"))])
        inertial(body, links[link_name])
        rel = mesh_rel(links[link_name])
        if rel is not None and link_name not in NO_GEOM:
            nm = mesh(rel)
            el(body, "geom", name=f"{name}_visual", mesh=nm + "_vis", material=_vis_material(name),
               **{"class": "lv3_visual"})
            el(body, "geom", name=f"{name}_collision", mesh=nm, **{"class": "lv3_collision"})
        for j in children.get(link_name, []):
            child = j.find("child").get("link")
            if child not in EE_LINKS:
                build(body, child, j)
        return body

    base = build(tpl, "base_Link", None)
    base.set("pos", fmt([0, 0, BASE_Z]))
    for k, (name, typ, axis) in enumerate((("base_x", "slide", "1 0 0"), ("base_y", "slide", "0 1 0"),
                                           ("base_yaw", "hinge", "0 0 1"))):
        base.insert(k, ET.Element("joint", dict(name=name, type=typ, axis=axis, limited="true",
                                                range=f"@RANGE_{name}@", damping=fmt(BASE_DAMPING[k]),
                                                actuatorfrcrange=fmt([-BASE_FORCE[k], BASE_FORCE[k]]))))
    el(base, "site", name="luna_base_site", pos="0 0 0", size="0.01", group=5)

    def body(name):
        return next(b for b in base.iter("body") if b.get("name") == name)

    effort = efforts(root)
    eye_pos, wrist_cam, wrist_xyaxes = cameras(root)
    dyn = {}
    for i, j in enumerate(LEG_JOINTS):
        dyn[j] = (LEG_DAMP[i], effort[j], ARMATURE_LEG, LEG_KP_KV[i])
    for i, j in enumerate(HEAD_JOINTS):
        dyn[j] = (HEAD_DAMP[i], effort[j], ARMATURE_ARM, HEAD_KP_KV[i])
    for side in ("left", "right"):
        for i, j in enumerate(ARM_JOINTS[side]):
            dyn[j] = (ARM_DAMP[i], effort[j], ARMATURE_ARM, ARM_KP_KV[i])
    ranges = {}
    for b in base.iter("body"):
        if b is not base:
            b.set("gravcomp", "1")
        for j in b.findall("joint"):
            if j.get("name") in dyn:
                (damp, fl), eff, arm, _ = dyn[j.get("name")]
                j.set("damping", fmt(damp))
                j.set("frictionloss", fmt(fl))
                j.set("armature", fmt(arm))
                j.set("actuatorfrcrange", fmt([-eff, eff]))
                j.set("actuatorgravcomp", "true")
                ranges[j.get("name")] = j.get("range")
    el(body("Leg_J6_Link"), "site", name="luna_torso_site", pos="0 0 0.40", size="0.01", group=5)
    for b in body("Head_J2_Link").findall("body"):
        if b.get("name") == "Head_Depth_Carema_Link":
            el(b, "camera", name="head_rgb", pos="0 0 0", xyaxes=D435_XYAXES, fovy=D435_FOVY)
            el(b, "site", name="head_cam_site", pos="0 0 0", size="0.008", group=5)
        elif b.get("name") == "Head_Right_Eye_Link":
            el(b, "camera", name="head_eye_right", pos="0 0 0", xyaxes=EYE_XYAXES, fovy=EYE_FOVY)
        elif b.get("name") == "left_eye":
            b.set("pos", fmt(eye_pos))
            el(b, "camera", name="head_eye_left", pos="0 0 0", xyaxes=EYE_XYAXES, fovy=EYE_FOVY)
    for b in body("Leg_J6_Link").findall("body"):
        if b.get("name") == "Waist_Depth_Carema_Link":
            el(b, "camera", name="waist_depth", pos="0 0 0", xyaxes=D435_XYAXES, fovy=58)
    for b1, b2 in EXCLUDES:
        el(contact, "exclude", body1=b1, body2=b2)
    # the official D405GA wrist camera bracket (Arm_*8, both sides use the official V4.0 Arm_R8 mesh) on each flange
    for side, L in (("left", "L"), ("right", "R")):
        mount = el(body(f"flange_{L}"), "body", name=f"{side}_ee_mount", pos="0 0 0", gravcomp=1)
        inertial(mount, links[f"Arm_{L}8_Link"])
        nm = mesh("official/meshes/V4.0/Arm_R8_Link.STL")
        el(mount, "geom", name=f"{side}_d405_bracket_visual", mesh=nm + "_vis", material="lv3_dark",
           **{"class": "lv3_visual"})
        el(mount, "geom", name=f"{side}_d405_bracket_collision", mesh=nm, **{"class": "lv3_collision"})
        for cam, y in ((f"{side}_wrist_cam", wrist_cam[1][0]), (f"{side}_wrist_cam_r", wrist_cam[1][1])):
            el(mount, "camera", name=cam, pos=[wrist_cam[0], y, wrist_cam[2]], xyaxes=wrist_xyaxes, fovy=D405_FOVY)
        el(contact, "exclude", body1=f"Arm_{L}7_Link", body2=f"{side}_ee_mount")
        el(contact, "exclude", body1=f"Arm_{L}6_Link", body2=f"{side}_ee_mount")
    for k, name in enumerate(("base_x", "base_y", "base_yaw")):
        el(actuator, "position", name=f"{name}_servo", joint=name, kp=BASE_KP[k], kv=BASE_KV[k], ctrllimited="true",
           ctrlrange=f"@RANGE_{name}@", forcelimited="true", forcerange=[-BASE_FORCE[k], BASE_FORCE[k]])
    for name in LEG_JOINTS + HEAD_JOINTS + ARM_JOINTS["left"] + ARM_JOINTS["right"]:
        _, eff, _, (kp, kv) = dyn[name]
        el(actuator, "position", name=f"{name}_servo", joint=name, kp=kp, kv=kv, ctrllimited="true",
           ctrlrange=ranges[name], forcelimited="true", forcerange=[-eff, eff])
    tpl.remove(base)
    tpl.append(base)
    ET.indent(tpl, space=" ")
    return ET.tostring(tpl, encoding="unicode")


TEMPLATE_REL = "derived/luna_template.xml"


def write_template(folder, check=False):
    """Write (or, with ``check``, compare against) ``folder``/derived/luna_template.xml, the MJCF template luna_rig.py
    reads (one trailing newline)."""
    text = template(folder) + "\n"
    path = Path(folder) / TEMPLATE_REL
    if check:
        if not path.is_file() or path.read_text() != text:
            raise SystemExit(f"{path}: differs from luna_model.py template")
        print("template matches")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    print(f"template written: {path} ({len(text)} chars, sha256 {sha(text.encode())})")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build" and len(sys.argv) == 4:
        build(sys.argv[2], sys.argv[3])
    elif cmd == "template" and len(sys.argv) in (3, 4) and sys.argv[3:] in ([], ["--check"]):
        write_template(sys.argv[2], check="--check" in sys.argv)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
