#!/usr/bin/env python3
"""Write an IKEA base ported to the I2RT YAM arm pair (efe:ikea-mujoco-yam, images/ikea-mujoco/yam/) into its two
task directories, from the base's Panda task directories as templates.

usage (from the repository root; Python >= 3.11, standard library only; docker for the two image queries):
  python3 images/ikea-mujoco/yam/port_task_dir.py --task ikea365 --oracle <reference.npz> --facts <facts.json> \\
      [--in-place] [--image <ref>] [--sim-image <ref>] [--image-id sha256:...] [--info <info.json>] \\
      [--docker-args "<extra docker run args>"] [--repo <root>] [--allow-slew] [--placeholder] [--no-normalize]

Inputs
  --oracle     the reference: rcb_ikea.Session.save_trajectory() of the YAM scene (`ctrl` (N, 14) float64: per arm,
               left then right, joint1 .. joint6 and the gripper; `substeps` 4; `timestep` the scene's; `actuators`)
  --facts      what no file can tell (JSON; every key optional, a missing one leaves a TODO marker):
                 "sec_per_control_step"           wall clock of one control tick in the task's privileged image (s)
                 "sec_per_control_step_standard"  the same through the standard service (a 10 s hold, default cameras)
                 "mount_words"  one sentence: where the parts lie on the station's table as the arms see it (no numbers)
                 "arm_roles"    one sentence: which arm does what in the reference
  --image / --sim-image  FROM references of the task Dockerfiles (default: efe:ikea-mujoco-yam-<VERSION> and
               efe:ikea-mujoco-yam-sim-<sim/VERSION>; pass ref@sha256:... once the images are pushed)
  --image-id   `docker image inspect --format '{{.Id}}'` of --image (default: asked from docker)
  --info       stdout of `python /opt/tools/rcb_ikea.py info --task <task>` in --image with this repository's
               rcb_ikea.py at /opt/tools (default: run so through docker, network none)
  --in-place   port tasks/roboarc/roboarc-ikea-<task>-i00-{privileged,standard} themselves (as the RoboARC puzzle bases
               were ported: images/roboarc/yam/port_task_dir.py), instead of new directories
               roboarc-ikea-<task>-yam-i00-{privileged,standard} next to them
  --allow-slew a reference with rows over the joint-speed rule is written as the rows the clamp applies (the standard
               service would otherwise run more control steps than the privileged replay); replay it again after
  --placeholder dry runs only: accept a placeholder info / oracle / image id (the result is not a task)

What it writes
  both task dirs            from the Panda dirs; the task name, Dockerfiles (FROM the YAM images; the files image of
                            images/ikea-mujoco-files/FILES.json), runtime_binding.json (from --info, checked against
                            images/ikea-mujoco/yam/assets.json), solution/ (trajectory.npz; oracle_actions.npz = the same
                            rows, oracle_meta.json), task.toml, instruction.md, task_text.json (the robot's sentences)
  standard environment/sim  rig.json (the station's cameras: `top` static, `left_wrist` / `right_wrist` on the arms'
                            last links, 640 x 480, from scene.xml), compose RCB_LIVE_CAMERA=top, no /sim/rig.json copy
  tasks/roboarc/readme.toml the task entry (`others`: the robot of the task; `max_rows`)
  images/ikea-mujoco/yam/bindings.json  what the YAM image's scenes build to (as images/ikea-mujoco/bindings.json)
  README.md, DIGEST         scripts/task_conventions.py, at the end
A sentence the inputs cannot fill gets `[TODO yam-port <key>: ...]`; exit 3 while any is left or a check fails. It never
writes a coordinate, a table height or a base pose into a text.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROBOT_KEY = "i2rt-yam-bimanual"                                    # docs/TAXONOMY.md `robot`
ARMS = ("left", "right")
CAMS = {"top": "station_top", "left_wrist": "left_wrist", "right_wrist": "right_wrist"}   # rig name -> scene.xml camera
CAM_W, CAM_H = 640, 480                                            # the YAMLab station's cameras
ROBOT_SENTENCE = ("Two 6-DoF I2RT YAM arms with linear parallel-jaw grippers (MuJoCo Menagerie `i2rt_yam`), side by side and "
                  "facing the same way at a table")
LEFTOVER = re.compile(r"Panda|Franka|tendon|actuator\d|\b255\b|link0|cam_high|cam_low|cam_left_wrist|cam_right_wrist|"
                      r"\b848\b|ALOHA|7-DoF|7 joint")
SPEED_TOL = 1e-9                                                   # rcb_ikea.SPEED_TOL


def load_helpers(repo: Path):
    """The text helpers of the RoboARC YAM port (blocks / rewrap / Rewriter / TODO), not copied."""
    spec = importlib.util.spec_from_file_location("roboarc_yam_port", repo / "images/roboarc/yam/port_task_dir.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def num(v: float) -> str:
    return f"{float(v):g}"


# ----------------------------------------------------------------------------------------------- .npz without numpy
def read_npz(path: Path) -> dict:
    """member -> (descr, shape, value): value = list of floats / ints / strs (flat, C order) or a scalar."""
    out = {}
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if len(names) > 64:
            raise SystemExit(f"{path}: more than 64 members")
        for n in names:
            b = z.read(n)
            if not n.endswith(".npy") or b[:6] != b"\x93NUMPY":
                raise SystemExit(f"{path}: member {n} is not a .npy array")
            hl, off = (struct.unpack("<H", b[8:10])[0], 10) if b[6] == 1 else (struct.unpack("<I", b[8:12])[0], 12)
            head = ast.literal_eval(b[off:off + hl].decode("latin1"))
            descr, shape, data = head["descr"], tuple(head["shape"]), b[off + hl:]
            if head.get("fortran_order"):
                raise SystemExit(f"{path}: {n} is Fortran-ordered")
            count = math.prod(shape)
            if descr == "<f8":
                value = list(struct.unpack(f"<{count}d", data[:8 * count]))
            elif descr == "<i8":
                value = list(struct.unpack(f"<{count}q", data[:8 * count]))
            elif descr.startswith("<U"):
                w = 4 * int(descr[2:])
                value = [data[i * w:(i + 1) * w].decode("utf-32-le").rstrip("\x00") for i in range(count)]
            else:
                value = None
            out[n[:-4]] = (descr, shape, value[0] if (value is not None and shape == ()) else value)
    return out


# ----------------------------------------------------------------------------------------------- the scene's facts
class Scene:
    """What the texts and the rig need from the YAM scene.xml (never written into a text as a coordinate)."""

    def __init__(self, xml: Path):
        r = ET.parse(xml).getroot()
        self.act = [(a.get("name"), [float(x) for x in a.get("ctrlrange").split()], [float(x) for x in a.get("forcerange").split()])
                    for a in r.find("actuator")]
        key = [k for k in r.find("keyframe") if k.get("name") == "home"][0]
        self.ctrl0 = [float(x) for x in key.get("ctrl").split()]
        self.cams = {c.get("name"): c for c in r.iter("camera")}
        self.world_cams = {c.get("name") for c in r.find("worldbody").findall("camera")}
        self.names = [n for n, _, _ in self.act]
        g = [i for i, n in enumerate(self.names) if n == "left_gripper"][0]
        self.grip_force = self.act[g][2][1]
        self.grip_open = self.ctrl0[g]

    def rig(self, nyx: dict | None) -> dict:
        cams = {}
        for name, src in CAMS.items():
            c = self.cams[src]
            fovy = round(float(c.get("fovy")), 4)
            if src in self.world_cams:       # a world camera: a static mount at its pose (MuJoCo world frame, ikea_rig.py)
                w, x, y, z = (float(v) for v in c.get("quat").split())
                n = math.sqrt(w * w + x * x + y * y + z * z); w, x, y, z = w / n, x / n, y / n, z / n
                col_y = (2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x))
                col_z = (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y))
                pos = [float(v) for v in c.get("pos").split()]
                cams[name] = {"type": "static", "pos": [round(v, 6) for v in pos],
                              "lookat": [round(p - f, 6) for p, f in zip(pos, col_z)],       # a MuJoCo camera looks along -z
                              "up": [round(v, 6) for v in col_y], "fovy": fovy}
            else:                            # on a robot link: the model camera's own pose
                cams[name] = {"type": "link", "camera": src, "fovy": fovy}
        rig = {"note": "the YAMLab station's cameras, from the scene's model cameras (images/ikea-mujoco/yam/port_task_dir.py)",
               "width": CAM_W, "height": CAM_H, "cameras": cams}
        if nyx is not None:
            rig["nyx"] = nyx
        return rig


def speed_limits(repo: Path) -> dict:
    """rcb_ikea.JOINT_SPEED_LIMITS_RAD_S["yam"], read from the source (the module needs mujoco)."""
    src = (repo / "embodied_first_exam/benchmarks/roboarc/ikea/privileged/environment/rcb_ikea.py").read_text()
    m = re.search(r'"yam": \{f"joint\{i\}": v for i, v in zip\(range\(1, (\d+)\), \(([^)]*)\)\)\}', src)
    if not m:
        raise SystemExit("rcb_ikea.py: no `yam` entry in JOINT_SPEED_LIMITS_RAD_S (the YAM tooling commit is missing)")
    vals = [float(v) for v in m.group(2).split(",") if v.strip()]
    if re.search(r"^GRIPPER_SPEED_LIMITS: dict = \{\}", src, re.M) is None:
        raise SystemExit("rcb_ikea.py: GRIPPER_SPEED_LIMITS is not empty: the speed check here assumes unlimited grippers")
    return {f"joint{i}": v for i, v in zip(range(1, int(m.group(1))), vals)}


def speed_groups(lim: dict) -> list[tuple[int, int, float]]:
    out = []
    for i in range(1, len(lim) + 1):
        v = lim[f"joint{i}"]
        if out and out[-1][2] == v:
            out[-1] = (out[-1][0], i, v)
        else:
            out.append((i, i, v))
    return out


def check_rows(ctrl: list, n: int, nu: int, scene: Scene, lim: dict, tick: float) -> tuple[int, list]:
    """Rows over the joint-speed rule (Session.applied on the targets alone: clip, then each arm joint target within
    limit x tick + SPEED_TOL of the previous applied target) and the applied rows."""
    lo = [a[1][0] for a in scene.act]; hi = [a[1][1] for a in scene.act]
    step = [lim[nm.split("_", 1)[1]] * tick if nm.split("_", 1)[1] in lim else math.inf for nm in scene.names]
    prev, over, applied = list(scene.ctrl0), 0, []
    for r in range(n):
        row = ctrl[r * nu:(r + 1) * nu]
        t = [min(max(v, l), h) for v, l, h in zip(row, lo, hi)]
        out, slewed = list(t), False
        for j in range(nu):
            d = t[j] - prev[j]
            if abs(d) > step[j] + SPEED_TOL:
                out[j] = prev[j] + math.copysign(step[j], d); slewed = True
        over += slewed
        applied.append(out); prev = out
    return over, applied


def write_npz(path: Path, rows: list, nu: int, timestep: float, substeps: int, actuators: list) -> None:
    """The rcb_ikea trajectory layout (ctrl float64, substeps, timestep, actuators), written without numpy."""
    def npy(descr, shape, payload):
        head = repr({"descr": descr, "fortran_order": False, "shape": shape}).encode("latin1")
        pad = 64 - (10 + len(head) + 1) % 64
        head += b" " * pad + b"\n"
        return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(head)) + head + payload
    w = max(len(a) for a in actuators)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        z.writestr("ctrl.npy", npy("<f8", (len(rows), nu), b"".join(struct.pack(f"<{nu}d", *r) for r in rows)))
        z.writestr("substeps.npy", npy("<i8", (), struct.pack("<q", substeps)))
        z.writestr("timestep.npy", npy("<f8", (), struct.pack("<d", timestep)))
        z.writestr("actuators.npy", npy(f"<U{w}", (len(actuators),), b"".join(a.ljust(w, "\x00").encode("utf-32-le") for a in actuators)))


# ----------------------------------------------------------------------------------------------- texts
def text_rules(H, rw, mode: str, scene: Scene, lim: dict, tick: float, facts: dict) -> None:
    todo = H.todo
    nu = len(scene.names)
    rw.rule("robot sentence", r"Two 7-DoF Franka Panda arms, each with the MuJoCo Menagerie Panda hand \(two-finger, "
            r"tendon-coupled\), at a table", ROBOT_SENTENCE, code=False)
    layout = (f"`joint1`..`joint6` = joint position targets (rad), `gripper` = finger position target (m): one finger's "
              f"travel, 0 = closed (the pads touching) .. {num(scene.grip_open)} = open; one drive moves one finger, with "
              f"a force limit of {num(scene.grip_force)} N, and the other finger follows it.")
    rw.rule("action layout", r"`actuator1`\.\.`actuator7` = joint position targets \(rad; joint 7, the wrist, has no joint "
            r"limit in these scenes, unlike the real Panda\), `actuator8` = gripper command \(0 = closed, 255 = open\)\. "
            r"Commanded 0, the hand squeezes at its tendon force limit, about 70 N per finger, at any width\.",
            lambda m: layout, code=False)
    g = speed_groups(lim)
    speed = " and ".join(f"{num(v * tick)} rad{' per control STEP' if k == 0 else ''} on joints {a}-{b} (`joint{a}`..`joint{b}`: "
                         f"{num(v)} rad/s)" for k, (a, b, v) in enumerate(g))
    rw.rule("speed rule", r"at most [\d.]+ rad per control (tick|step) on joints 1-4 \(`actuator1`\.\.`actuator4`: [\d.]+ "
            r"rad/s\) and [\d.]+ rad on joints 5-7 \(`actuator5`\.\.`actuator7`: [\d.]+ rad/s\)\. These are the Franka "
            r"Panda's joint velocity limits",
            lambda m: "at most " + speed.replace("STEP", m.group(1)) + ". These are the I2RT YAM's joint speed limits", code=False)
    sec = facts.get("sec_per_control_step_standard" if mode == "standard" else "sec_per_control_step")
    if mode == "privileged":
        rw.rule("ctrl shape", r"`ctrl` \(N, \d+\) float64", f"`ctrl` (N, {nu}) float64", code=False)
        rw.rule("actuator count", r"# the \d+ actuator names", f"# the {nu} actuator names", code=True)
        rw.rule("row size", r"one row of \d+ actuator controls", f"one row of {nu} actuator controls", code=False)
        rw.rule("wall clock", r"One control tick takes about [\d.]+ ms of wall clock here",
                lambda m: "One control tick takes about " + (f"{sec * 1000:.1f} ms" if sec else
                                                              todo("sec_per_control_step", "wall clock of one tick, s")) + " of wall clock here",
                code=False)
        return
    rw.rule("row size", r"rows of \d+ values", f"rows of {nu} values", code=False)
    rw.rule("image shape", r"uint8 \(\d+, \d+, 3\)", f"uint8 ({CAM_H}, {CAM_W}, 3)", code=True)
    rw.rule("depth shape", r"float32 \(\d+, \d+\) z-depth", f"float32 ({CAM_H}, {CAM_W}) z-depth", code=True)
    rw.rule("submit camera", r'cameras=\["cam_high"\]', 'cameras=["top"]', code=True)
    rw.rule("video camera", r'res\.video\["cam_high"\]( *)', lambda m: 'res.video["top"]' + m.group(1) + " " * 5, code=True)
    if sec:
        wall = (f"One control step takes about {sec * 1000:.1f} ms of wall clock here (the simulation runs at about "
                f"{tick / sec:.2f}x real time), so a `submit` of the maximum 10 s chunk takes about {round(10 / tick * sec)} s.")
    else:
        wall = "One control step takes about " + todo("sec_per_control_step_standard", "through the service, s") + "."
    rw.rule("wall clock", r"One control step takes about [\d.]+ ms of wall clock here \(the simulation runs at about "
            r"[\d.]+x real time\), so a `submit` of the maximum 10 s chunk takes about \d+ s\.", lambda m: wall, code=False)
    fovy = round(float(scene.cams["station_top"].get("fovy")))
    rw.rule("cameras", r"^- \*\*Cameras\*\* \(ALOHA-style, .*?\(on each hand, looking at the fingers; they move, so use the "
            r"pose that comes with each frame\)\.",
            lambda m: (f"- **Cameras** (the YAMLab station's three, {CAM_W} x {CAM_H}, vertical field of view about {fovy} "
                       "deg): `top` (static; it is fixed above and behind the two arm bases and looks down and forward over "
                       "the whole table top: the far edge of the table is towards the top of its image, the arm bases are "
                       "at the bottom, the left arm is on the left), `left_wrist` and `right_wrist` (on each arm's last "
                       "link, above its gripper, looking along its fingers; they move, so use the pose that comes with "
                       "each frame)."), code=False)
    rw.rule("proprio joints", r"per arm the 7 joint positions", "per arm the 6 joint positions", code=False)
    rw.rule("frame origin", r"base link \(`left_link0`\)", "base link (`left_arm`)", code=False)


def port_text(H, path: Path, mode: str, scene, lim, tick, facts, report: list) -> None:
    rw = H.Rewriter(path.name)
    text_rules(H, rw, mode, scene, lim, tick, facts)
    new = rw.run(path.read_text())
    for k in rw.unmatched():
        report.append(f"CHECK {path}: rule `{k}` matched nothing: that sentence of the Panda text is not as expected")
    path.write_text(new)


def port_task_toml(path: Path, mode: str, scene_digest: str, report: list) -> None:
    s = path.read_text()
    reps = [(r"\(dual Franka Panda \+ Menagerie Panda hand, MuJoCo 3\.14\.0 CPU\)",
             "(two I2RT YAM arms with linear parallel-jaw grippers on the YAMLab station, MuJoCo 3.14.0 CPU)", 1),
            (r'(?m)^(keywords = \[.*?)"panda"', r'\1"yam"', 1),
            (r'(?m)^robot = "[^"]*"', f'robot = "{ROBOT_KEY}"', 1),
            (r"images/ikea-mujoco scene (\w+), digest [0-9a-f]{12}", rf"images/ikea-mujoco/yam scene \1, digest {scene_digest[:12]}", 1)]
    if mode == "standard":
        reps.append((r"RGB from four ALOHA-style cameras", "RGB from the YAMLab station's three cameras", 1))
    for pat, repl, want in reps:
        s, n = re.subn(pat, repl, s)
        if n != want:
            report.append(f"CHECK {path}: `{pat[:50]}` replaced {n} times (want {want})")
    path.write_text(s)


def port_task_text(path: Path, report: list) -> None:
    s = path.read_text()
    s, n = re.subn(r"with two 7-DoF Franka Panda arms, each with the MuJoCo Menagerie Panda hand \(two-finger, tendon-coupled\)",
                   "with two 6-DoF I2RT YAM arms with linear parallel-jaw grippers (MuJoCo Menagerie i2rt_yam), side by "
                   "side at the table", s)
    if n != 1:
        report.append(f"CHECK {path}: the robot sentence was not found")
    json.loads(s)
    path.write_text(s)


def port_readme_toml(H, path: Path, base: str, template_base: str, max_rows: str, facts: dict) -> None:
    s = path.read_text()
    words = [facts.get("mount_words") or H.todo("mount_words", "where the parts lie on the station's table, in words"),
             facts.get("arm_roles") or H.todo("arm_roles", "which arm does what in the reference")]
    text = ("- Robot of this task: two I2RT YAM arms with the linear_4310 gripper (MuJoCo Menagerie `i2rt_yam`, MIT "
            "License) on the YAMLab station, in place of the suite's original robot. The scene's parts, mechanism and "
            "success rule are unchanged. " + " ".join(w.strip() for w in words))
    block = (f'[tasks."{base}"]\nothers = """\n' + "\n".join(H.rewrap(text)) + '\n"""\n'
             f'vars = {{ max_rows = "{max_rows}" }}   # {base}-privileged/tests/test.sh --max-rows\n')
    entry = lambda name: re.compile(rf'(?ms)^\[tasks\."{re.escape(name)}"\]\n.*?(?=^\[|\Z)').search(s)  # noqa: E731
    m = entry(base)
    if m:                                   # the entry is there (in place, or a second run): replace it
        start, end = m.start(), m.end()
    else:                                   # a new entry right after the template's
        t = entry(template_base)
        start = end = t.end() if t else len(s)
    head, tail = s[:start].rstrip("\n"), s[end:].lstrip("\n")
    path.write_text(head + "\n\n" + block + ("\n" + tail if tail else ""))


# ----------------------------------------------------------------------------------------------- docker queries
def docker_out(args: list[str]) -> str:
    p = subprocess.run(["docker", *args], capture_output=True, text=True)
    if p.returncode:
        raise SystemExit(f"docker {' '.join(args[:3])} ...: {p.stderr.strip()[-400:]}")
    return p.stdout


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", default="ikea365")
    ap.add_argument("--oracle", required=True, type=Path)
    ap.add_argument("--facts", required=True, type=Path)
    ap.add_argument("--in-place", action="store_true")
    ap.add_argument("--image"); ap.add_argument("--sim-image"); ap.add_argument("--image-id")
    ap.add_argument("--info", type=Path)
    ap.add_argument("--docker-args", default="", help="extra `docker run` arguments for the info query (name, label, cpus)")
    ap.add_argument("--repo", type=Path, default=HERE.parents[2])
    ap.add_argument("--allow-slew", action="store_true")
    ap.add_argument("--placeholder", action="store_true")
    ap.add_argument("--no-normalize", action="store_true")
    a = ap.parse_args()
    repo, task = a.repo.resolve(), a.task
    yam = repo / "images/ikea-mujoco/yam"
    H = load_helpers(repo)
    report: list[str] = []
    image = a.image or f"ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-{(yam / 'VERSION').read_text().strip()}"
    sim_image = a.sim_image or f"ghcr.io/mll-lab-nu/efe:ikea-mujoco-yam-sim-{(yam / 'sim/VERSION').read_text().strip()}"
    image_ref = image.split("@")[0]
    template = f"roboarc-ikea-{task}-i00"
    base = template if a.in_place else f"roboarc-ikea-{task}-yam-i00"
    troot = repo / "tasks/roboarc"
    src = {m: troot / f"{template}-{m}" for m in ("privileged", "standard")}
    dirs = {m: troot / f"{base}-{m}" for m in ("privileged", "standard")}
    for d in src.values():
        if not (d / "task.toml").is_file():
            raise SystemExit(f"no template task directory {d}")
        if f'robot = "{ROBOT_KEY}"' in (d / "task.toml").read_text():
            raise SystemExit(f"{d} is already a YAM task: restore the Panda directory first (git checkout -- {d.relative_to(repo)})")

    # --- the YAM scene's pins and facts
    pins = json.loads((yam / "assets.json").read_text())
    if task not in pins["tasks"]:
        raise SystemExit(f"images/ikea-mujoco/yam/assets.json pins no scene {task} (install_scene.py pin)")
    pin = pins["tasks"][task]
    scene = Scene(yam / "scenes" / task / "scene.xml")
    if sha((yam / "scenes" / task / "scene.xml").read_bytes()) != pin["files"]["scene.xml"]:
        raise SystemExit(f"images/ikea-mujoco/yam/scenes/{task}/scene.xml is not the pinned one (install_scene.py pin)")
    lim = speed_limits(repo)
    sc = importlib.util.spec_from_file_location("ikea_stage", repo / "images/ikea-mujoco/stage_context.py")
    stage = importlib.util.module_from_spec(sc); sc.loader.exec_module(stage)
    report += [f"CHECK H.2 pointer in the scene: {p}" for p in stage.pointers(yam / "scenes" / task)]
    for f in ("scene.py", "layout.json"):
        for i, line in enumerate((yam / "scenes" / task / f).read_text().splitlines(), 1):
            if re.search(r"Panda|Franka|actuator\d|pedestal|0 closed \.\. 255", line):
                report.append(f"BLOCK images/ikea-mujoco/yam/scenes/{task}/{f}:{i} (agent-readable) still describes the "
                              f"source robot: {line.strip()[:90]}")

    # --- the image: id and what its scene builds to
    files_pin = json.loads((repo / "images/ikea-mujoco-files/FILES.json").read_text())
    for rel in ("privileged/environment/rcb_ikea.py", "sim/server.py"):
        here = sha((repo / "embodied_first_exam/benchmarks/roboarc/ikea" / rel).read_bytes())
        if files_pin["files"].get(rel) != here:
            report.append(f"BLOCK images/ikea-mujoco-files/FILES.json pins a {rel} other than the repository's (the YAM "
                          f"tooling): the files image is not rebuilt yet ({files_pin['image'].split('@')[0]})")
    image_id = a.image_id or docker_out(["image", "inspect", "--format", "{{.Id}}", image]).strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise SystemExit(f"image id {image_id!r}: sha256:<64 hex>")
    if a.info:
        info = json.loads(a.info.read_text().strip().splitlines()[-1])
    else:
        tool = repo / "embodied_first_exam/benchmarks/roboarc/ikea/privileged/environment/rcb_ikea.py"
        info = json.loads(docker_out(["run", "--rm", "--network", "none", *a.docker_args.split(),
                                      "-v", f"{tool}:/opt/tools/rcb_ikea.py:ro", "-e", "PYTHONPATH=/opt/tools", image,
                                      "python", "/opt/tools/rcb_ikea.py", "info", "--task", task]).strip().splitlines()[-1])
    base_rt = json.loads((repo / "images/ikea-mujoco/bindings.json").read_text())["runtime"]
    problems = []
    for ok, what in ((info.get("task") == task, f"info task {info.get('task')!r}"),
                     (info.get("actuators") == scene.names, f"info actuators {info.get('actuators')} are not scene.xml's"),
                     (info.get("nu") == len(scene.names), f"info nu {info.get('nu')}"),
                     (info.get("substeps") == 4, f"info substeps {info.get('substeps')}"),
                     (info.get("scene_files") == pin["files"], "info scene_files differ from images/ikea-mujoco/yam/assets.json"),
                     (info.get("scene_digest") == pin["digest"], "info scene_digest differs from assets.json"),
                     (info.get("runtime") == base_rt, f"info runtime {info.get('runtime')} is not the base image's {base_rt}"),
                     (bool(re.fullmatch(r"[0-9a-f]{64}", str(info.get("initial_state_sha256")))), "info initial_state_sha256")):
        if not ok:
            problems.append(what)
    if problems and not a.placeholder:
        raise SystemExit("the info is not of the pinned YAM scene:\n  " + "\n  ".join(problems))
    report += [f"PLACEHOLDER info: {p}" for p in problems]
    timestep, nu = float(info["timestep"]), len(scene.names)
    tick = timestep * 4

    # --- the reference
    z = read_npz(a.oracle)
    max_rows = int(re.search(r"--max-rows (\d+)", (src["privileged"] / "tests/test.sh").read_text()).group(1))
    descr, shape, ctrl = z.get("ctrl", (None, (), None))
    problems = []
    if descr != "<f8" or len(shape) != 2 or shape[1] != nu or not 1 <= shape[0] <= max_rows:
        problems.append(f"ctrl {descr} {shape}: need float64 (N, {nu}), 1 <= N <= {max_rows}")
    if z.get("substeps", (0, 0, None))[2] != 4:
        problems.append(f"substeps {z.get('substeps', (0, 0, None))[2]}")
    if z.get("timestep", (0, 0, None))[2] != timestep:
        problems.append(f"timestep {z.get('timestep', (0, 0, None))[2]} != the scene's {timestep}")
    if "actuators" in z and z["actuators"][2] != scene.names:
        problems.append("actuators are not the scene's")
    if ctrl is not None and not all(math.isfinite(v) for v in ctrl):
        problems.append("ctrl has non-finite values")
    if problems and not a.placeholder:
        raise SystemExit("the oracle is not a reference of this scene:\n  " + "\n  ".join(problems))
    report += [f"PLACEHOLDER oracle: {p}" for p in problems]
    n = shape[0] if len(shape) == 2 else 0
    over, applied = check_rows(ctrl, n, nu, scene, lim, tick) if not problems else (0, [])
    if over and not a.allow_slew:
        raise SystemExit(f"{over} of {n} rows are over the joint-speed rule: the standard service would run more control "
                         "steps than the privileged replay. Save the applied rows (or pass --allow-slew) and replay again.")
    if over:
        report.append(f"CHECK {over} rows were over the joint-speed rule: written as the applied rows; replay "
                      "solution/trajectory.npz twice again before shipping")

    # --- the task directories
    for m in ("privileged", "standard"):
        if not a.in_place:
            if dirs[m].exists():
                shutil.rmtree(dirs[m])
            shutil.copytree(src[m], dirs[m])
            for p in dirs[m].rglob("*"):
                if p.is_file() and p.suffix != ".npz":
                    t = p.read_text()
                    if template in t:
                        p.write_text(t.replace(template, base))
    # Dockerfiles: the YAM images, the files image FILES.json pins; the standard sim sidecar carries its own rig.json
    files_image = files_pin["image"]
    for d in dirs.values():
        for p in d.rglob("Dockerfile"):
            s = p.read_text()
            s = re.sub(r"(?m)^FROM ghcr\.io/mll-lab-nu/efe:ikea-mujoco-sim-[\w.\-]+(@sha256:[0-9a-f]{64})?$", f"FROM {sim_image}", s)
            s = re.sub(r"(?m)^FROM ghcr\.io/mll-lab-nu/efe:ikea-mujoco-\d[\w.\-]*(@sha256:[0-9a-f]{64})?$", f"FROM {image}", s)
            s = re.sub(r"ghcr\.io/mll-lab-nu/efe:ikea-mujoco-files-[\w.\-]+@sha256:[0-9a-f]{64}", files_image, s)
            if p.parent.name == "sim":
                s = s.replace("     /sim/rig.json \\\n", "")
            p.write_text(s)
    sim = dirs["standard"] / "environment/sim"
    default_rig = json.loads((repo / "embodied_first_exam/benchmarks/roboarc/ikea/sim/rig.json").read_text())
    (sim / "rig.json").write_text(json.dumps(scene.rig(default_rig.get("nyx")), indent=1) + "\n")
    compose = dirs["standard"] / "environment/docker-compose.yaml"
    s = compose.read_text()
    if "RCB_LIVE_CAMERA" not in s:
        s, k = re.subn(rf"(?m)^([ \t]+)RCB_TASK: {task}\n", r"\g<0>\1RCB_LIVE_CAMERA: top   # the live video's camera (the station's)\n", s)
        if k != 1:
            report.append(f"CHECK {compose}: RCB_TASK line not found, RCB_LIVE_CAMERA not set (the live video would be off)")
        compose.write_text(s)

    # runtime bindings (the privileged verifier's and the standard sidecar's copies are byte-identical)
    binding = {"actuators": info["actuators"], "image": {"id": image_id, "reference": image_ref},
               "initial_state_sha256": info["initial_state_sha256"], "nu": info["nu"], "runtime": info["runtime"],
               "scene_digest": info["scene_digest"], "scene_files": info["scene_files"], "schema_version": 1,
               "substeps": info["substeps"], "task": task, "timestep": timestep}
    text = json.dumps(binding, indent=1, sort_keys=True) + "\n"
    for p in (dirs["privileged"] / "tests/runtime_binding.json", sim / "runtime_binding.json"):
        p.write_text(text)
    yb = {"image": {"id": image_id, "reference": image_ref},
          "note": "per scene, what this image's scene builds to: python /opt/tools/rcb_ikea.py info --task <t> inside the "
                  "image (images/ikea-mujoco/yam/port_task_dir.py)",
          "runtime": info["runtime"], "tasks": {task: {k: info[k] for k in ("actuators", "initial_state_sha256", "nu", "timestep")}}}
    (yam / "bindings.json").write_text(json.dumps(yb, indent=1, sort_keys=True) + "\n")

    # the reference: privileged trajectory.npz; the standard oracle runs the same rows (each within the speed rule)
    priv, std = dirs["privileged"] / "solution/trajectory.npz", dirs["standard"] / "solution/oracle_actions.npz"
    if over:
        write_npz(priv, applied, nu, timestep, 4, scene.names)
    else:
        shutil.copyfile(a.oracle, priv)
    shutil.copyfile(priv, std)
    meta_p = dirs["standard"] / "solution/oracle_meta.json"
    meta = json.loads(meta_p.read_text())
    meta.update(rows="the privileged twin's solution/trajectory.npz, unchanged: every row is within the joint-speed rule",
                rows_out=n, steps_over_limit=0, source="the reference script of the YAM port (kept outside the repository)")
    meta_p.write_text(json.dumps(meta, indent=1) + "\n")
    solve = dirs["standard"] / "solution/solve.sh"
    solve.write_text(solve.read_text().replace("the privileged reference slowed down to the joint-speed rule",
                                               "the privileged reference, whose rows are within the joint-speed rule"))

    # texts
    for m, d in dirs.items():
        port_text(H, d / "instruction.md", m, scene, lim, tick, json.loads(a.facts.read_text()), report)
        port_task_toml(d / "task.toml", m, info["scene_digest"], report)
    port_task_text(sim / "task_text.json", report)
    facts = json.loads(a.facts.read_text())
    port_readme_toml(H, troot / "readme.toml", base, template, f"{max_rows:,}", facts)
    for d in dirs.values():
        for p in [d / "instruction.md", d / "task.toml", d / "environment/sim/task_text.json"]:
            if p.is_file():
                for i, line in enumerate(p.read_text().splitlines(), 1):
                    if LEFTOVER.search(line) and not line.startswith("allowed_hosts"):
                        report.append(f"CHECK {p.relative_to(repo)}:{i}: names the source robot or rig: {line.strip()[:100]}")

    if not a.no_normalize:
        p = subprocess.run([sys.executable, str(repo / "scripts/task_conventions.py"), *map(str, dirs.values())],
                           capture_output=True, text=True)
        if p.returncode:
            report.append("CHECK scripts/task_conventions.py failed: " + (p.stdout + p.stderr).strip()[-600:])
    todos = []
    for p in [*(d / f for d in dirs.values() for f in ("instruction.md", "task.toml", "README.md")), troot / "readme.toml"]:
        if p.is_file():
            todos += [f"{p.relative_to(repo)}: {t}" for t in sorted(set(H.TODO.findall(p.read_text())))]
    print(f"ported {base}: scene {task} digest {info['scene_digest'][:12]}, initial state {str(info['initial_state_sha256'])[:12]}, "
          f"reference ({n}, {nu}), image {image} ({image_id[:19]}), sim {sim_image}")
    for line in report:
        print(line.replace(str(repo) + "/", ""))
    for line in todos:
        print("TODO ", line)
    print("next: replay solution/trajectory.npz twice in the privileged task image (one hash, strict success), one live\n"
          "  standard episode with the oracle; then ci_checks/check-task.sh, check-instance-copies.sh, check-dockerfile.sh on\n"
          "  both dirs; python3 scripts/task_conventions.py --check <both>; ci_checks/check-tooling-identity.sh;\n"
          "  python3 ci_checks/check-readmes.py; python3 ci_checks/check-twins.py <both>; and by hand tasks/roboarc/README.md\n"
          "  (IKEA suite table) and docs/TAXONOMY.md (i2rt-yam-bimanual: the IKEA suite).")
    bad = todos or any(l.startswith(("PLACEHOLDER", "BLOCK")) for l in report)
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
