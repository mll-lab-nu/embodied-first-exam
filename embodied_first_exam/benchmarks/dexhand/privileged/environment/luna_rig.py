"""Gento Luna V3.0 rig for the DexHand families (runtime module; stdlib + numpy + mujoco only, like arm_rig.py).

``mount_luna`` replaces the floating six-axis wrist stage(s) of a family scene (``wrist_stage`` and, in two-hand
families, ``left_wrist_stage``) by Gento's official Luna V3.0 (M6S Lite 615 arms, D405GA wrist camera brackets) with
the family's own hand on BOTH flanges: Sharpa Wave by default, Wuji Hand 2.2 when the run selects it (the right hand is
the genuine right model; the left hand is the right Wave reflected in y, or Wuji's genuine left model, as arm_rig.py /
hands.replace_wave_hands do). Both arms and both hands are always present; a one-hand family drives the right arm.

The robot is an MJCF template that this module reads from the Luna asset folder (``derived/luna_template.xml`` in
``DEXHAND_LUNA_DIR``, default /opt/dexhand/luna_v3 in the dexhand image; luna-asset-manifest.json pins it with every
mesh). images/dexhand/luna/luna_model.py writes it when the image is built, from Gento's official URDF: official
kinematics, joint ranges, link masses / inertias (one fix: a centre of mass outside its link's mesh), official efforts
as force limits (per side as published), joint damping, frictionloss, armature and servo gains of Gento's V2.0 Luna
MuJoCo model, gravity compensation through the joint actuators (actuatorgravcomp: counted against the efforts), a
holonomic planar base (base_x / base_y / base_yaw; wheel joints fixed), legs, head, head / waist / wrist cameras. No
robot number is in this file. The package's gripper is not mounted: the official D405GA bracket body
``{side}_ee_mount`` carries the hand. Provenance and deviations: images/dexhand/luna/PROVENANCE.json; the package has
no licence statement (images/dexhand/luna/NOTICE.md).

Hand mount (both sides, both hands): the hand's flat mount face on the bracket's centring-boss end face, 18 mm from the
flange, turned so the D405GA camera sits behind the back of the hand (the camera-to-hand relation of Gento's V2.0 Luna +
Wuji Hand 2 model): the Wave root (``right_hand_C_MC`` / ``left_hand_C_MC``) at flange (0, 0, 0.018) turned by pi about
the flange axis (fingers along flange +z, palm normal flange -x); hands.replace_wave_hands then puts Wuji Hand 2.2 at
flange (0, 0, 0.018) with its mount turned Rz(+-pi/2) Ry(pi). The family's hand frame body (``wrist_stage`` ...) keeps
its name and children and hangs under the bracket at the fixed transform that leaves the hand where it was relative to
that frame, so every family lookup of ``wrist_stage`` and every hand-object relation is unchanged; only its joints and
actuators are gone.

Action row (one target per actuator, model order):
    [ base_x, base_y, base_yaw (3) | Leg_J1..J6 (6) | Head_J1 yaw, Head_J2 pitch (2) | left arm J1..J7 (7) |
      right arm J1..J7 (7) | left hand fingers | right hand fingers | scene actuators (none in DexHand) ]
    sharpa: 25 + 22 + 22 = 69          wuji: 25 + 20 + 20 = 65
Base columns are POSITION targets in the world frame (m, m, rad; the planar joints start at the world origin, so
base_x / base_y / base_yaw are the chassis centre's world x, y and heading): rows are absolute targets that the
standard service holds or interpolates, so the chassis is a stiff, force-capped position servo (kp 40000 N/m /
40000 N/m / 2400 N m/rad, force caps 600 N / 600 N / 300 N m) whose drive damping (1000 N s/m / 250 N m s/rad) bounds
its speed at the force cap to 0.6 m/s / 1.2 rad/s (servo kv 3000 / 3000 / 0). Every other column is a joint position
target (rad) within the joint's official range, its force bounded by the joint's official effort.

Gravity compensation: every Luna link and the D405GA bracket have gravcomp 1 and the Luna joints route it through their
actuators (counted against the official efforts). The hand's palm (the bodies welded to the hand's root) carries the
whole hand's weight as its compensation (gravcomp = hand mass / palm mass: Sharpa Wave 1.825, Wuji Hand 2.2 2.283), so
the arm holds the hand without sagging while the finger joints feel gravity exactly as on the floating stage (the
finger links are not compensated; the residual is the fingers' weight moment about the palm's centre of mass, held by
the arm's servos). ``hand_gravcomp``: "palm" (default), "full" (every hand body 1: gravity-free fingers) or "none".

Locked families (finger-only tests): ``lock_robot`` adds native joint equalities holding all 25 robot joints at the start
values; the runtime also refuses rows whose robot columns differ from the start targets (as the old locked wrist).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np

SIDES = ("left", "right")
ROBOT_IDS = {"sharpa": "gento-luna-v3.0-sharpa-wave", "wuji": "gento-luna-v3.0-wuji-hand-2.2"}
CONFIG_IDS = {"sharpa": "gento-luna-v3.0_m6slite-615_d405ga_sharpa-wave",
              "wuji": "gento-luna-v3.0_m6slite-615_d405ga_wuji-hand-2.2"}
BASE_JOINTS = ("base_x", "base_y", "base_yaw")
LEG_JOINTS = tuple(f"Leg_J{i}_Joint" for i in range(1, 7))
HEAD_JOINTS = ("Head_J1_joint", "Head_J2_Joint")              # official order: J1 yaw (+ left), J2 pitch (+ down)
ARM_JOINTS = {"left": tuple(f"Arm_L{i}_Joint" for i in range(1, 8)),
              "right": tuple(f"Arm_R{i}_Joint" for i in range(1, 8))}
ROBOT_JOINTS = BASE_JOINTS + LEG_JOINTS + HEAD_JOINTS + ARM_JOINTS["left"] + ARM_JOINTS["right"]
ROBOT_ACTUATORS = tuple(j + "_servo" for j in ROBOT_JOINTS)
N_ROBOT = len(ROBOT_JOINTS)                                   # 25
FLANGE_BODY = {"left": "flange_L", "right": "flange_R"}
BRACKET_BODY = {"left": "left_ee_mount", "right": "right_ee_mount"}   # official D405GA bracket (Arm_*8)
WRIST_LINK = {"left": "Arm_L7_Link", "right": "Arm_R7_Link"}
FOREARM_LINK = {"left": "Arm_L6_Link", "right": "Arm_R6_Link"}
WAVE_ROOT = {"left": "left_hand_C_MC", "right": "right_hand_C_MC"}
DEFAULT_MOUNTS = {"left": "left_hand_mount", "right": "right_hand_mount"}
HAND_FACE_Z = 0.018                       # hand mount face on the D405GA bracket boss end face
HAND_ROOT_QUAT = (0.0, 0.0, 0.0, 1.0)     # Wave root in the flange frame: Rz(pi) (camera behind the back of the hand)
BASE_Z = 0.015                            # official base origin (wheel contact) raised 1.5 cm above the floor
BASE_RANGE = ((-3.0, 3.0), (-3.0, 3.0), (-2 * math.pi, 2 * math.pi))
CAMERAS = {"head": "head_rgb", "head_eye_left": "head_eye_left", "head_eye_right": "head_eye_right",
           "waist": "waist_depth", "left_wrist": "left_wrist_cam", "right_wrist": "right_wrist_cam"}

# Leg postures (torso lean = -(J2 + J3 + J4)): tall / home / stand / mid keep the torso upright at decreasing heights,
# bend / low / crouch lean or fold it (the deep folds load the leg joints most).
LEGS = {"tall": (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        "home": (0.0, 0.3, -0.6, 0.3, 0.0, 0.0),
        "stand": (0.0, 0.5, -1.2, 0.7, 0.0, 0.0),
        "mid": (0.0, 1.1, -2.0, 0.9, 0.0, 0.0),
        "bend": (0.0, 0.3, -0.6, -0.5, 0.0, 0.0),
        "low": (0.0, 1.0, -0.2, -1.9, 0.0, 0.0),
        "crouch": (0.0, 0.1, -1.9, 0.9, 0.0, 0.0)}
MIRROR = (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0)              # right arm = MIRROR * left arm (mirror convention)
# Parked pose of an arm the family does not drive: upper arm down and slightly out, elbow bent, the hand hanging
# beside the hip, fingers down (searched on Luna + Sharpa / Wuji): clear of the rest of the robot in every LEGS
# posture, a small share of the official efforts (checked per family at its start).
PARK = {"left": (-0.565, 1.188, 1.943, -1.651, -2.492, -0.769, 0.231),
        "right": (0.565, 1.188, -1.943, -1.651, 2.492, -0.769, -0.231)}


class RigError(ValueError):
    """An asset, scene or argument of the Luna rig is invalid."""


def _local(name):
    """A module next to this file (hands.py) in the task's runtime directory."""
    if name in sys.modules:
        return sys.modules[name]
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError:
        path = Path(__file__).resolve().parent / f"{name}.py"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module


hands = _local("hands")


# --------------------------------------------------------------------------------------------- assets
def luna_dir(folder=None) -> Path:
    """``folder``, else ``DEXHAND_LUNA_DIR``, else the image path, else a sibling of the Sharpa asset folder."""
    if folder:
        return Path(folder)
    if os.environ.get("DEXHAND_LUNA_DIR"):
        return Path(os.environ["DEXHAND_LUNA_DIR"])
    for candidate in (Path("/opt/dexhand/luna_v3"), hands.sharpa_dir().parent / "luna_v3"):
        if (candidate / "manifest.json").is_file():
            return candidate
    raise RigError("Gento Luna V3.0 assets not found (set DEXHAND_LUNA_DIR or use the eai-dexhand image)")


TEMPLATE = "derived/luna_template.xml"     # the robot's MJCF template in the Luna asset folder
_VERIFIED: set[str] = set()
_TEMPLATES: dict[str, str] = {}


def template_text(folder: Path) -> str:
    """The MJCF template (``<luna>``: default, asset, contact, actuator, the base_link body; mesh paths
    @LUNA@/<relative path>, base ranges @RANGE_<joint>@) of the Luna asset folder ``folder``."""
    key = str(Path(folder).resolve())
    if key not in _TEMPLATES:
        _TEMPLATES[key] = (Path(folder) / TEMPLATE).read_text()
    return _TEMPLATES[key]


def template_meshes(folder: Path):
    for mesh in ET.fromstring(template_text(folder)).find("asset").iter("mesh"):
        yield mesh.get("file").removeprefix("@LUNA@/")


def verify_luna(folder: Path) -> None:
    """Check the template and every mesh it loads against the pinned Luna manifest (sha256 + size)."""
    key = str(folder.resolve())
    if key in _VERIFIED:
        return
    manifest = json.loads((folder / "manifest.json").read_text())["files"]

    def check(relative):
        expected = manifest.get(relative)
        path = folder / relative
        if expected is None or not path.is_file():
            raise RigError(f"Luna asset missing or unpinned: {relative}")
        data = path.read_bytes()
        if len(data) != expected["bytes"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise RigError(f"Luna asset integrity failure: {relative}")

    check(TEMPLATE)                         # first: the template names the meshes
    for relative in sorted(set(template_meshes(folder))):
        check(relative)
    _VERIFIED.add(key)


# --------------------------------------------------------------------------------------------- small helpers
def _numbers(text):
    return np.array([float(x) for x in text.split()])


def _text(values):
    return " ".join(f"{float(x):.17g}" for x in values)


def _section(root, tag):
    found = root.find(tag)
    return found if found is not None else ET.SubElement(root, tag)


def _find_body(root, name):
    for parent in root.iter():
        for child in parent.findall("body"):
            if child.get("name") == name:
                return parent, child
    return None, None


def quat_mul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array([w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                     w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2])


def quat_conj(q):
    return np.array([q[0], -q[1], -q[2], -q[3]])


def quat_rot(q, v):
    return quat_mul(quat_mul(q, [0.0, *v]), quat_conj(q))[1:]


def _frame(element):
    """(pos, unit quat) of an MJCF body element (pos / quat attributes only; euler / axisangle are refused)."""
    if any(k in element.attrib for k in ("euler", "axisangle", "xyaxes", "zaxis")):
        raise RigError(f"body {element.get('name')!r}: only pos / quat frames are supported")
    pos = _numbers(element.get("pos", "0 0 0"))
    quat = _numbers(element.get("quat", "1 0 0 0"))
    return pos, quat / np.linalg.norm(quat)


def _side_of(joint):
    """Hand side of a finger joint name (Wave ``left_``/``right_``, pot-style ``l_hand_``/``r_hand_``, Wuji)."""
    if joint.startswith(("left_", "l_hand_", "l_wuji_")):
        return "left"
    if joint.startswith(("right_", "r_hand_", "r_wuji_")):
        return "right"
    return None


# --------------------------------------------------------------------------------------------- left hand
def _reflect(element):
    """Mirror local frames in y (S = diag(1, -1, 1)): positions S p, rotations S R S, hinge axes det(S) S a."""
    for item in element.iter():
        if "pos" in item.attrib:
            item.set("pos", _text(_numbers(item.attrib["pos"]) * (1, -1, 1)))
        if "quat" in item.attrib:
            item.set("quat", _text(_numbers(item.attrib["quat"]) * (1, -1, 1, -1)))
        if "axis" in item.attrib:
            item.set("axis", _text(_numbers(item.attrib["axis"]) * (-1, 1, -1)))
        if "fromto" in item.attrib:
            item.set("fromto", _text(_numbers(item.attrib["fromto"]) * (1, -1, 1, 1, -1, 1)))
        if "fullinertia" in item.attrib:
            item.set("fullinertia", _text(_numbers(item.attrib["fullinertia"]) * (1, 1, 1, -1, 1, -1)))
        if "xyaxes" in item.attrib:
            raise RigError("The Wave asset is expected to use quaternion frames")


def mirrored_left_wave(root, folder=None):
    """The left Sharpa Wave: the right Wave of ``root`` (with the family's tweaks: fingertip friction, finger bias)
    reflected in y, every hand name ``right_x`` / ``x`` -> ``left_x`` (arm_rig.mirrored_left_wave, same convention).
    Returns (body, meshes, excludes, actuators), all new elements."""
    folder = Path(folder or hands.sharpa_dir())
    fresh = ET.parse(folder / "right_hand.xml").getroot()
    names = {item.attrib["name"] for item in fresh.iter() if "name" in item.attrib and item.tag != "material"}
    mapping = {name: "left_" + name.removeprefix("right_") for name in names}
    source = root if _find_body(root, WAVE_ROOT["right"])[1] is not None and root.find(
        "actuator/general[@joint='right_thumb_CMC_FE']") is not None else fresh
    compiler = source.find("compiler")
    meshdir = Path(compiler.get("meshdir", "") if compiler is not None else "")
    if not meshdir.is_absolute():
        meshdir = (folder / meshdir).resolve()
    body = copy.deepcopy(_find_body(source, WAVE_ROOT["right"])[1])
    for item in body.iter():                          # names a family added to its Wave (e.g. extra collision geoms)
        for attr in ("name", "mesh"):
            name = item.get(attr)
            if name and name.startswith("right_") and name not in mapping:
                mapping[name] = "left_" + name.removeprefix("right_")
    for camera in list(body.iter("camera")):       # family cameras on the right hand stay with the right hand
        for parent in body.iter():
            if camera in list(parent):
                parent.remove(camera)
    meshes = [copy.deepcopy(m) for m in source.find("asset").findall("mesh") if m.get("name") in mapping]
    excludes = [copy.deepcopy(e) for e in source.find("contact")
                if e.get("body1") in mapping and e.get("body2") in mapping]
    actuators = [copy.deepcopy(a) for a in source.find("actuator") if a.get("joint") in mapping]
    refs = {"name", "mesh", "joint", "body1", "body2", "geom1", "geom2", "site"}
    for item in [body, *meshes, *excludes, *actuators]:
        for sub in item.iter():
            for attr in refs & sub.attrib.keys():
                if sub.attrib[attr] in mapping:
                    sub.set(attr, mapping[sub.attrib[attr]])
    for mesh in meshes:
        mesh.set("file", str(meshdir / mesh.get("file")))
        mesh.set("scale", _text(_numbers(mesh.get("scale", "1 1 1")) * (1, -1, 1)))
    _reflect(body)
    return body, meshes, excludes, actuators


# --------------------------------------------------------------------------------------------- composition
def _template(folder: Path, base_range):
    text = template_text(folder).replace("@LUNA@", str(folder))
    for name, (lo, hi) in zip(BASE_JOINTS, base_range):
        text = text.replace(f"@RANGE_{name}@", f"{lo!r} {hi!r}")
    return ET.fromstring(text)


def _stage_parts(root, stage):
    """Remove a floating stage's joints, inertial and actuators (and equalities naming its joints) in place; return
    (stage element, removed joint names)."""
    parent, body = _find_body(root, stage)
    if body is None:
        raise RigError(f"the scene has no wrist stage body {stage!r}")
    joints = [j for j in body if j.tag in ("joint", "freejoint")]
    names = {j.get("name") for j in joints}
    for j in joints:
        body.remove(j)
    for inertial in body.findall("inertial"):
        body.remove(inertial)
    actuator = root.find("actuator")
    if actuator is not None:
        for act in list(actuator):
            if act.get("joint") in names:
                actuator.remove(act)
    equality = root.find("equality")
    if equality is not None:
        for eq in list(equality):
            if eq.get("joint1") in names or eq.get("joint2") in names:
                equality.remove(eq)
        if not len(equality):
            root.remove(equality)
    parent.remove(body)
    return body, names


def _hand_root_child(stage_body, side):
    roots = [b for b in stage_body.findall("body")]
    named = [b for b in roots if b.get("name") in (WAVE_ROOT[side], "r_hand_palm" if side == "right" else "l_hand_palm")]
    if len(named) != 1:
        raise RigError(f"{stage_body.get('name')}: expected one hand root body {WAVE_ROOT[side]} under the stage")
    return named[0]


def stage_in_bracket(hand_pos, hand_quat):
    """Pose of the family's hand frame body in the bracket frame such that the hand root sits at the Luna hand mount:
    T_stage = T_mount * inv(T_hand_in_stage)."""
    qm = np.asarray(HAND_ROOT_QUAT, float)
    pm = np.array([0.0, 0.0, HAND_FACE_Z])
    qh = np.asarray(hand_quat, float) / np.linalg.norm(hand_quat)
    qs = quat_mul(qm, quat_conj(qh))
    ps = pm - quat_rot(qs, hand_pos)
    return ps, qs / np.linalg.norm(qs)


def mount_luna(root, hand="sharpa", stages=None, *, floor_z=None, base_range=BASE_RANGE, hand_gravcomp="palm",
               sharpa_folder=None, luna_folder=None, wuji_folder=None, left_mount_name=None):
    """Mount Luna V3.0 + both hands into the family's MJCF tree ``root`` (in place); return a record.

    ``root``: the family scene as its builder made it (the hand(s) on floating wrist stage(s), every family tweak
    applied, Wuji already swapped in when ``hand == "wuji"``). ``stages``: {side: stage body name} of the floating
    stages to replace, default {"right": "wrist_stage"} plus {"left": "left_wrist_stage"} when that body exists. The
    stage bodies keep their names and children (hand, cameras, sites) and hang under the D405GA brackets; their joints,
    inertials and actuators are removed. A side without a stage gets the other hand model: the mirrored left Wave (or
    Wuji's genuine left hand) in a body ``left_mount_name`` (default ``left_hand_mount``), parked by the start targets.
    ``floor_z``: height of the floor the wheels stand on (default: the scene's plane geom ``floor``, else 0); the
    chassis origin is 1.5 cm above it.
    """
    hand = hands.canonical(hand)
    folder = luna_dir(luna_folder).resolve()
    verify_luna(folder)
    if stages is None:
        stages = {"right": "wrist_stage"}
        if _find_body(root, "left_wrist_stage")[1] is not None:
            stages["left"] = "left_wrist_stage"
    if "right" not in stages:
        raise RigError("the right hand's stage is required")
    sharpa_folder = Path(sharpa_folder or hands.sharpa_dir())
    world, asset = root.find("worldbody"), _section(root, "asset")
    actuator, contact, default = _section(root, "actuator"), _section(root, "contact"), _section(root, "default")
    for name in ("base_link", *FLANGE_BODY.values(), *BRACKET_BODY.values()):
        if _find_body(root, name)[1] is not None:
            raise RigError(f"scene already has a body named {name!r}")
    # the left hand when the family has none: built while the right Wave (with its tweaks) is still in the tree
    extra_left = None
    if "left" not in stages:
        if hand == "sharpa":
            body, meshes, excludes, finger_acts = mirrored_left_wave(root, sharpa_folder)
            asset.extend(meshes)
            contact.extend(excludes)
            actuator.extend(finger_acts)
            extra_left = body
        else:
            extra_left = ET.Element("body", name=WAVE_ROOT["left"])
            hands.merge_wuji(root, extra_left, "l", quat=hands.WUJI_MOUNT_QUAT["l"], folder=wuji_folder)
    # detach the stages
    detached, removed_joints = {}, set()
    for side, name in stages.items():
        body, names = _stage_parts(root, name)
        detached[side] = body
        removed_joints |= names
    # the robot
    template = _template(folder, base_range)
    for item in template.find("default"):
        default.append(item)
    asset.extend(list(template.find("asset")))
    base = template.find("body")
    if floor_z is None:
        floor = next((g for g in world.findall("geom") if g.get("name") == "floor" and g.get("type") == "plane"), None)
        floor_z = float(_numbers(floor.get("pos", "0 0 0"))[2]) if floor is not None else 0.0
    base.set("pos", _text([0.0, 0.0, float(floor_z) + BASE_Z]))
    world.append(base)
    contact.extend(list(template.find("contact")))
    robot_acts = list(template.find("actuator"))
    mounts = {}
    for side in SIDES:
        _, bracket = _find_body(base, BRACKET_BODY[side])
        if side in detached:
            stage = detached[side]
            hroot = _hand_root_child(stage, side)
            hpos, hquat = _frame(hroot)
            ps, qs = stage_in_bracket(hpos, hquat)
            stage.set("pos", _text(ps))
            stage.set("quat", _text(qs))
            bracket.append(stage)
            mounts[side] = stage.get("name")
            hand_root = hroot.get("name")
        else:
            name = left_mount_name or DEFAULT_MOUNTS[side]
            mount = ET.SubElement(bracket, "body", name=name, pos=_text([0, 0, HAND_FACE_Z]),
                                  quat=_text(HAND_ROOT_QUAT))
            extra_left.set("pos", "0 0 0")
            extra_left.set("quat", "1 0 0 0")
            mount.append(extra_left)
            mounts[side] = name
            hand_root = extra_left.get("name")
        _gravcomp(bracket, hand_gravcomp, hand, sharpa_folder, wuji_folder)
        for link in (WRIST_LINK[side], FOREARM_LINK[side]):
            ET.SubElement(contact, "exclude", body1=link, body2=hand_root)
    # actuators: robot servos, left fingers, right fingers, anything else
    current = [a for a in actuator if a.get("joint") not in removed_joints]
    for item in list(actuator):
        actuator.remove(item)

    def side_of(item):
        return _side_of(item.get("joint", ""))

    ordered = (robot_acts + [a for a in current if side_of(a) == "left"] + [a for a in current if side_of(a) == "right"]
               + [a for a in current if side_of(a) is None])
    actuator.extend(ordered)
    for keyframes in root.findall("keyframe"):
        root.remove(keyframes)
    return {
        "robot": ROBOT_IDS[hand],
        "config_id": CONFIG_IDS[hand],
        "hand": hand,
        "mounts": mounts,
        "stages": dict(stages),
        "hand_gravcomp": str(hand_gravcomp),
        "floor_z": float(floor_z),
        "luna_dir": str(folder),
    }


_HAND_RATIO: dict[str, float] = {}


def hand_weight_ratio(hand, sharpa_folder=None, wuji_folder=None) -> float:
    """Whole-hand mass / palm mass (bodies welded to the hand's root) of the vendor model (cached per hand)."""
    import mujoco

    if hand not in _HAND_RATIO:
        if hand == "sharpa":
            path, root = Path(sharpa_folder or hands.sharpa_dir()) / "right_hand.xml", WAVE_ROOT["right"]
        else:
            path, root = Path(wuji_folder or hands.wuji_dir()) / "mjcf/right.xml", None
        model = mujoco.MjModel.from_xml_path(str(path))
        r = model.body(root).id if root else 1
        palm = sum(model.body_mass[b] for b in range(model.nbody) if model.body_weldid[b] == model.body_weldid[r])
        _HAND_RATIO[hand] = float(model.body_subtreemass[r] / palm)
    return _HAND_RATIO[hand]


def _gravcomp(bracket, mode, hand, sharpa_folder, wuji_folder):
    if mode is True or mode == "full":
        for b in bracket.iter("body"):
            b.set("gravcomp", "1")
        return
    if mode in (False, None, "none"):
        bracket.set("gravcomp", "1")
        return
    if mode != "palm":
        raise RigError(f"hand_gravcomp must be 'palm', 'full' or 'none', got {mode!r}")
    ratio = hand_weight_ratio(hand, sharpa_folder, wuji_folder)

    def welded(body, out):
        out.append(body)
        for child in body.findall("body"):
            if child.find("joint") is None and child.find("freejoint") is None:
                welded(child, out)
        return out

    bracket.set("gravcomp", "1")
    frame = next(iter(bracket.findall("body")))
    for b in welded(frame, []):
        if b.find("inertial") is not None or any(g.get("mass") or g.get("density") not in (None, "0")
                                                 for g in b.findall("geom")) or b is not frame:
            b.set("gravcomp", f"{ratio!r}")


def lock_robot(root, values, solref=(0.002, 1.0), solimp=(0.9999, 0.9999, 0.0001)):
    """Native joint equalities holding every robot joint at ``values`` (25, ROBOT_JOINTS order): the locked families'
    robot lock (the old wrist lock's solref / solimp)."""
    values = np.asarray(values, float)
    if values.shape != (N_ROBOT,):
        raise RigError(f"lock needs {N_ROBOT} robot joint values")
    equality = _section(root, "equality")
    for name, value in zip(ROBOT_JOINTS, values):
        ET.SubElement(equality, "joint", name="lock_" + name, joint1=name, polycoef=_text([value, 0, 0, 0, 0]),
                      solref=_text(solref), solimp=_text(solimp))


# --------------------------------------------------------------------------------------------- model helpers
def layout(model) -> dict:
    """Column slices of an action row for a compiled rig model."""
    names = [model.actuator(i).name for i in range(model.nu)]
    if tuple(names[:N_ROBOT]) != ROBOT_ACTUATORS:
        raise RigError("the first 25 actuators are not the Luna servos (base, legs, head, left arm, right arm)")
    joints = [model.joint(int(model.actuator_trnid[i, 0])).name for i in range(model.nu)]
    sides = [_side_of(j) for j in joints[N_ROBOT:]]
    n_left, n_right = sides.count("left"), sides.count("right")
    if sides[:n_left] != ["left"] * n_left or sides[n_left:n_left + n_right] != ["right"] * n_right:
        raise RigError("finger actuators are not ordered left hand, then right hand")
    k = N_ROBOT
    return {
        "base": slice(0, 3), "legs": slice(3, 9), "head": slice(9, 11),
        "arm": {"left": slice(11, 18), "right": slice(18, 25)},
        "robot": slice(0, N_ROBOT),
        "fingers": {"left": slice(k, k + n_left), "right": slice(k + n_left, k + n_left + n_right)},
        "other": slice(k + n_left + n_right, model.nu),
        "dim": model.nu,
        "names": names,
    }


def robot_row(base, legs, head, arms) -> np.ndarray:
    """The 25 robot targets: base (x, y, yaw), legs (6), head (2), arms {side: 7}."""
    return np.concatenate([np.asarray(base, float), np.asarray(legs, float), np.asarray(head, float),
                           np.asarray(arms["left"], float), np.asarray(arms["right"], float)])


def qpos_index(model, joints=ROBOT_JOINTS):
    return np.array([model.jnt_qposadr[model.joint(j).id] for j in joints])


def dof_index(model, joints=ROBOT_JOINTS):
    return np.array([model.jnt_dofadr[model.joint(j).id] for j in joints])


def _subtree(model, root_id):
    out = set()
    for b in range(model.nbody):
        x = b
        while x > 0 and x != root_id:
            x = int(model.body_parentid[x])
        if x == root_id:
            out.add(b)
    return out


def hand_body_ids(model, side) -> set:
    """Body ids of the hand on ``side``: the bodies under the D405GA bracket except the bracket itself."""
    bracket = model.body(BRACKET_BODY[side]).id
    return _subtree(model, bracket) - {bracket}


def robot_body_ids(model) -> set:
    """Body ids of Luna (chassis, legs, torso, head, arms, flanges, brackets): not the hands."""
    base = model.body("base_link").id
    hands_ = hand_body_ids(model, "left") | hand_body_ids(model, "right")
    return _subtree(model, base) - hands_


def mount_names(model):
    """{side: the hand frame body under each bracket}."""
    out = {}
    for side in SIDES:
        bracket = model.body(BRACKET_BODY[side]).id
        children = [b for b in range(model.nbody) if int(model.body_parentid[b]) == bracket]
        if len(children) != 1:
            raise RigError(f"{BRACKET_BODY[side]} must carry exactly one hand frame body")
        out[side] = model.body(children[0]).name
    return out

