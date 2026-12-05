#!/usr/bin/env python3
"""Write one RoboARC task base, ported to the I2RT YAM arm pair, into its two task directories.

usage (from the repository root; Python >= 3.11, standard library only):
  python3 images/roboarc/yam/port_task_dir.py --base <base, e.g. hedgehog-in-cage-02-i01> \\
      --instance <dir with the YAM instance.json and instance_assets/> --trajectory <YAM reference trajectory.npz> \\
      --describe <describe.json> --facts <facts.json> --image-id <sha256:...> [--image-reference <ref>] \\
      [--image <FROM reference of the task Dockerfiles>] [--repo <root>] [--placeholder-trajectory] [--no-normalize]

Inputs
  --instance     made in the YAM image with /opt/robotangle/yam/make_instance.py (images/roboarc/yam/README.md)
  --trajectory   the reference recorded on that instance (rcb_topogym.Session.save_trajectory)
  --describe     stdout of `python rcb_topogym.py describe --task <family> --instance <instance.json>` in the YAM image
                 (one JSON line): the robot, cameras, gripper and grasp facts the texts state, and the installed runtime
  --facts        what no file can tell (JSON; every key optional, a missing one leaves a TODO marker in the texts):
                   "sec_per_control_step"  wall clock of one control step in the task's own containers (s), privileged
                   "sec_per_control_step_standard"  the same through the standard service: the wall clock of a 10 s hold
                                           with the default cameras and video, per control step (s)
                   "fingertip_reach_mm"    how far the fingertips reach beyond the tool frame along the approach axis
                   "proprio_names"         length of the standard service's proprio layout (spec["proprio_groups"])
                   "arm_roles"             one sentence: which arm does what in the reference
                   "mount_words"           one sentence: where the puzzle lies on the station's table as the arms see it,
                                           in words (never coordinates)
                   "robot_sentence"        replaces "Two 6-DoF I2RT YAM arms with linear parallel-jaw grippers on fixed bases"
  --image-id     `docker image inspect --format '{{.Id}}'` of the YAM image the instance and reference were made in;
                 --image-reference names it in the binding (default: the --image reference)

What it writes, for tasks/roboarc/roboarc-<base>-privileged and -standard
  images/roboarc/yam/instances/<base>/     the instance (the image build puts it in the image's instance store)
  runtime_binding.json (every copy)        instance and asset hashes, creation source, the YAM image's runtime; the
                                           tooling hashes stay (the files image is unchanged)
  Dockerfiles                              FROM the YAM image
  solution/                                trajectory.npz (privileged), oracle_qpos.npy (standard: the same rows)
  task.toml                                robot, description, keywords
  instruction.md                           the robot-dependent sentences, from --describe and --facts; the cameras are
                                           the YAMLab station's three (`top`, `left_wrist`, `right_wrist`), named with
                                           what each shows and their resolution
  tasks/roboarc/readme.toml                the robot's display name; the base's `others` text
  README.md, DIGEST                        rendered by scripts/task_conventions.py (run at the end)
Nothing else in the task directories changes. A sentence the inputs cannot fill gets a visible marker
`[TODO yam-port <key>: ...]`; the script lists them and exits 3 while any is left. It never writes a coordinate, a table
height or a base pose into a text.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import shutil
import struct
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIDTH = 120
ROBOT_KEY = "i2rt-yam-bimanual"                                     # docs/TAXONOMY.md `robot`
# The YAMLab station's cameras (images/roboarc/yam/topogym/config/profiles/env_configs/world_tabletop_yam_v1.yaml
# `station.cameras`): what each one shows, in words. Checked against the instance: a station instance has exactly these.
STATION_CAMERAS = {
    "top": "it is fixed above and behind the two arm bases and looks down and forward over the whole table top: the far "
           "edge of the table is towards the top of its image, the arm bases are at the bottom, the left arm is on the left",
    "left_wrist": "it sits above the left gripper and looks along its fingers, whose tips are at the lower edge of its image: "
                  "it shows what the left gripper is about to take or is holding",
    "right_wrist": "it sits above the right gripper and looks along its fingers, whose tips are at the lower edge of its "
                   "image: it shows what the right gripper is about to take or is holding",
}
# Camera names of the rigs a source text or an earlier YAM port may name; none may be left in a ported text.
OLD_CAMERAS = ("cam_high", "cam_low", "cam_left_wrist", "cam_right_wrist", "agentview", "front_oblique", "wrist_cam", "cam_wrist")
ROBOT_NAME = "Two I2RT YAM arms, each with 6 joints and its linear parallel-jaw gripper (MuJoCo Menagerie)"
ROBOT_SENTENCE = "Two 6-DoF I2RT YAM arms with linear parallel-jaw grippers on fixed bases"
OLD_ROBOT_SENTENCES = (r"A 7-DoF Franka Panda arm with a Robotiq 2F-85 parallel gripper on a fixed base",
                       r"Two 6-DoF ALOHA \(ViperX\) arms with parallel-jaw grippers on a fixed base",
                       re.escape(ROBOT_SENTENCE))        # a base that is ported again (the station): the sentence is there
OLD_DESCRIPTION_ROBOTS = ("Franka Panda + Robotiq 2F-85", "ALOHA 2")
OLD_KEYWORDS = ("panda_robotiq", "aloha")
OLD_ROBOT_KEYS = ("franka-robotiq-2f85", "aloha-2")
# words of the robots the bases come from: any left in a ported text is reported
LEFTOVER = re.compile(r"Panda|Franka|Robotiq|2F-85|ALOHA|ViperX|arm_tcp|arm_native_gripper|`arm`|"
                      r"\"arm\"|'arm'|waist|forearm_roll|wrist_angle|wrist_rotate|gripper_base|link `hand`")
TODO = re.compile(r"\[TODO\s+yam-port\s[^\]]*\]")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def canonical_sha(value) -> str:
    """topogym.simulator.frozen_binding.canonical_hash"""
    return sha(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def todo(key: str, what: str) -> str:
    return f"[TODO yam-port {key}: {what}]"


def num(v: float) -> str:
    return f"{float(v):g}"


# ----------------------------------------------------------------------------------------------- .npz without numpy
def npy(b: bytes):
    """(descr, shape, value) of one .npy member: value is the scalar or flat list of a string / integer array, else None."""
    if b[:6] != b"\x93NUMPY":
        raise SystemExit("trajectory: a member is not a .npy array")
    n, off = (struct.unpack("<H", b[8:10])[0], 10) if b[6] == 1 else (struct.unpack("<I", b[8:12])[0], 12)
    head = ast.literal_eval(b[off:off + n].decode("latin1"))
    descr, shape, data = head["descr"], tuple(head["shape"]), b[off + n:]
    count = 1
    for s in shape:
        count *= s
    value = None
    if descr.startswith("<U"):
        w = 4 * int(descr[2:])
        value = [data[i * w:(i + 1) * w].decode("utf-32-le").rstrip("\x00") for i in range(count)]
    elif descr in ("<i8", "<i4"):
        value = list(struct.unpack("<" + ("q" if descr == "<i8" else "i") * count, data[:count * int(descr[2:])]))
    if value is not None and shape == ():
        value = value[0]
    return descr, shape, value


def read_trajectory(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        raw = {n[:-4]: z.read(n) for n in z.namelist() if n.endswith(".npy")}
    out = {"_actions_npy": raw.get("actions")}
    for k, b in raw.items():
        descr, shape, value = npy(b)
        out[k] = {"descr": descr, "shape": shape, "value": value}
    return out


# ----------------------------------------------------------------------------------------------- the robot's facts
class Robot:
    def __init__(self, inst: dict, desc: dict, facts: dict):
        self.facts = facts
        self.arms = list(desc["arms"])
        self.layout = list(inst["action_layout"])
        if list(desc["action_layout"]) != self.layout:
            raise SystemExit("--describe is not of this instance (action_layout differs)")
        self.dim = len(self.layout)
        spec = desc["robot_spec"]
        self.grippers = spec["grippers"]
        self.robot_joints = list(spec.get("joints") or [])
        self.tcp = list(spec["tcp"])
        self.tcp_definition = spec["tcp"][self.tcp[0]]["definition"]
        self.hz = float(inst["control_hz"])                      # the instance's control rate, never a constant
        if float(desc["control_hz"]) != self.hz:
            raise SystemExit("--describe is not of this instance (control_hz differs)")
        self.substeps = int(desc["physics_substeps"])
        self.cameras = desc["cameras"]
        self.static = [c for c, v in self.cameras.items() if not v.get("moves")]
        self.moving = [c for c, v in self.cameras.items() if v.get("moves")]
        size = {tuple(v["image_size"]) for v in self.cameras.values()}
        self.image_size = size.pop() if len(size) == 1 else None
        self.arm_joints = {a: [n for n in self.layout if n.startswith(a + "/")] for a in self.arms}
        self.gripper_entry = {a: next(n for n in self.layout if n.startswith(a + "_") and n.endswith("gripper")) for a in self.arms}
        self.grasp_rules = str(desc.get("grasp_rules") or "")
        self.assist = inst["simulator"].get("grasp_assist") or {}
        self.gripper_space = inst["gripper_space"]

    def hz_text(self) -> str:
        return f"1/{num(self.hz)}"

    def gripper_text(self, arm: str) -> str:
        g = self.grippers[arm]
        if g.get("command_space") != "native":
            return todo("gripper", f"gripper command space {g.get('command_space')!r}: write the command sentence by hand")
        lo, hi = (round(float(x), 5) for x in g["command_limits"])
        return (f"`{self.gripper_entry[arm]}` = native drive target ({g['command_unit']}, limits {num(lo)} .. {num(hi)}: "
                f"{num(g['closed_target'])} = closed, {num(g['open_target'])} = open, one finger's travel; open/closed targets "
                "in robot_spec)")

    def arm_text(self, arm: str) -> str:
        return f"arm `{arm}`: {len(self.arm_joints[arm])} joint targets (rad), then {self.gripper_text(arm)}"

    def sec(self, mode: str = "privileged") -> str:
        v = self.facts.get("sec_per_control_step_standard" if mode == "standard" else "sec_per_control_step")
        return num(v) if v is not None else todo("sec_per_control_step" + ("_standard" if mode == "standard" else ""),
                                                 "wall clock of one control step, s")

    def chunk_wall(self, chunk_s: float = 10.0) -> str:
        v = self.facts.get("sec_per_control_step_standard")
        return str(round(chunk_s * self.hz * float(v))) if v is not None else todo("sec_per_control_step_standard", "wall clock of a 10 s chunk")

    def joint_step(self) -> str:
        """The standard service's joint step limit (rcb_topogym.JOINT_STEP_LIMIT_RAD per control step, every robot), as
        the sentence states it. It is the binding limit only while it is slower than every arm joint's own speed
        limit (robot_spec velocity_limit, which the simulator enforces on top): otherwise the sentence needs a hand."""
        step = self.facts["joint_step_limit_rad"]
        speed = step * self.hz
        own = [float(j["velocity_limit"]) for j in self.robot_joints if j.get("velocity_limit") is not None and str(j.get("group", "")).startswith("arm_")]
        if own and min(own) < speed:
            return todo("joint_step", f"the robot's slowest arm joint ({num(min(own))} rad/s) is below the service's {num(speed)} rad/s: state both")
        return f"moves at most {num(step)} rad per control step ({num(speed)} rad/s,"

    def fingertips(self) -> str:
        v = self.facts.get("fingertip_reach_mm")
        reach = num(v) if v is not None else todo("fingertip_reach_mm", "reach beyond the tool frame, mm")
        return f"The fingertips reach about {reach} mm beyond the tool frame (TCP) along its approach axis, open or closed."

    def proprio(self) -> str:
        v = self.facts.get("proprio_names")
        return str(int(v)) if v is not None else todo("proprio_names", "length of the service's proprio layout")

    def cameras_text(self) -> str:
        """The camera list of the standard text: each camera's name, what it shows and whether it moves. The YAMLab
        station's three cameras are described in words (STATION_CAMERAS); never a coordinate, a height or a pose."""
        parts = []
        for c, v in self.cameras.items():
            shows = STATION_CAMERAS.get(c)
            if shows is None and set(self.cameras) == set(STATION_CAMERAS):
                raise SystemExit(f"camera {c}: no words for it")
            if not v.get("moves"):
                parts.append(f"`{c}` (static{'; ' + shows if shows else ''})")
            else:
                parts.append(f"`{c}` (on the robot link `{v['mount']['parent_link']}`{'; ' + shows if shows else ''}; it moves, so "
                             "use the pose that comes with each frame)")
        return "- Cameras: " + "; ".join(parts) + ". "

    def camera_names(self) -> str:
        return ", ".join(f'"{c}"' for c in self.cameras)


# ----------------------------------------------------------------------------------------------- text rewriting
def blocks(text: str) -> list[list[str]]:
    """The file as blocks of lines: a paragraph, one bullet with its continuation lines, a code fence, a heading or a
    blank line each."""
    out, cur, fence = [], [], False
    for line in text.split("\n"):
        if line.startswith("```"):
            if fence:
                cur.append(line); out.append(cur); cur = []; fence = False
            else:
                if cur:
                    out.append(cur)
                cur = [line]; fence = True
            continue
        if fence:
            cur.append(line)
            continue
        if not line.strip() or line.startswith("#"):
            if cur:
                out.append(cur)
            out.append([line]); cur = []
        elif line.startswith("- ") or (cur and cur[0].startswith("- ") and not line.startswith("  ")):
            if cur:
                out.append(cur)
            cur = [line]
        else:
            cur.append(line)
    if cur:
        out.append(cur)
    return out


def rewrap(text: str) -> list[str]:
    """Wrapped as the task texts are (120 columns, a bullet's continuation lines indented); a TODO marker stays on one line."""
    bullet = text.startswith("- ")
    text = TODO.sub(lambda m: m.group(0).replace(" ", "\x00"), text)
    lines = textwrap.wrap(text, WIDTH, subsequent_indent="  " if bullet else "", break_long_words=False, break_on_hyphens=False)
    return [l.replace("\x00", " ") for l in lines]


class Rewriter:
    def __init__(self, name: str):
        self.name, self.fired, self.rules = name, {}, []

    def rule(self, key: str, pattern: str, repl, code: bool | None = None, required: bool = True):
        """code: True = lines of code fences only, False = prose blocks only, None = both."""
        self.rules.append((key, re.compile(pattern, re.S), repl, code, required))
        self.fired.setdefault(key, 0)

    def run(self, text: str) -> str:
        out = []
        for b in blocks(text):
            if b[0].startswith("```"):
                for i, line in enumerate(b):
                    for key, pat, repl, code, _ in self.rules:
                        if code is not False:
                            line, n = pat.subn(repl, line)
                            self.fired[key] += n
                    b[i] = line
                out += b
                continue
            if len(b) == 1 and (not b[0].strip() or b[0].startswith("#")):
                out += b
                continue
            flat = " ".join([b[0]] + [l.strip() for l in b[1:]])
            new = flat
            for key, pat, repl, code, _ in self.rules:
                if code is not True:
                    new, n = pat.subn(repl, new)
                    self.fired[key] += n
            out += b if new == flat else rewrap(new)
        return "\n".join(out)

    def unmatched(self) -> list[str]:
        return [k for k, _, _, _, required in self.rules if required and not self.fired[k]]


def instruction_rules(rw: Rewriter, r: Robot, mode: str, old_arms: list[str]) -> None:
    a0, t0 = r.arms[0], r.tcp[0]
    cam0 = (r.static or list(r.cameras))[0]
    cam1 = (r.moving or list(r.cameras))[-1]
    sentence = r.facts.get("robot_sentence") or ROBOT_SENTENCE
    rw.rule("robot sentence", "(?:" + "|".join(OLD_ROBOT_SENTENCES) + "), at a table", lambda m: sentence + ", at a table", code=False)
    # numbers that follow from the action layout and the control rate
    rw.rule("actions shape", r"\(T, \d+\) actions", f"(T, {r.dim}) actions", required=mode == "privileged")
    rw.rule("control step", r"control step \(1/\d+ s\)", f"control step ({r.hz_text()} s)", required=mode == "privileged")
    rw.rule("action entries", r"\(\d+ entries, below\)", f"({r.dim} entries, below)", code=True, required=False)
    rw.rule("control rate", r"Control runs at [\d.]+ Hz \(\d+ physics step\(s\) per control step\)\. One control step takes about "
            r"[\d.]+ s of wall clock here", lambda m: f"Control runs at {num(r.hz)} Hz ({r.substeps} physics step(s) per control "
            f"step). One control step takes about {r.sec()} s of wall clock here", code=False, required=mode == "privileged")
    rw.rule("tool frame axes", r"approach axis \(hand -> fingertips\) = local \[[^\]]*\], finger-closing axis = local \[[^\]]*\]",
            lambda m: re.search(r"approach axis \(hand -> fingertips\) = local \[[^\]]*\], finger-closing axis = local \[[^\]]*\]",
                                r.tcp_definition).group(0), code=False, required=mode == "privileged")
    rw.rule("fingertip reach", r"The fingertips reach about .*?(?:, open or closed\.|as they close\)\.)", lambda m: r.fingertips(), code=False)
    # arms, tool frames and cameras named in the examples
    if old_arms != r.arms:
        for o in old_arms:
            rw.rule(f"arm name {o}", rf'\("{re.escape(o)}"', f'("{a0}"', code=True, required=mode == "privileged")
    rw.rule("arms list", r"\(arms: \[[^\]]*\]\)", f"(arms: {r.arms!r})", code=True, required=mode == "privileged")
    rw.rule("tool frames list", r"tool frames \[[^\]]*\]", f"tool frames {r.tcp!r}", code=True, required=mode == "privileged")
    rw.rule("ik target", r'"targets": \{"\w+": pose7\}', f'"targets": {{"{t0}": pose7}}', code=True, required=mode == "privileged")
    rw.rule("static camera", r'((?:render_frame|render_depth)\(|res\.(?:video|frames)\[)"\w+"', lambda m: f'{m.group(1)}"{cam0}"', code=True)
    if r.image_size:
        # image shapes in the examples: (H, W, 3), (N,H,W,3), (H, W), with the source text's own spacing
        w, h = r.image_size
        rw.rule("image shape", r"\((N,\s*)?\d{3},(\s*)\d{3}(,\s*3)?\)",
                lambda m: f"({m.group(1) or ''}{h},{m.group(2)}{w}{m.group(3) or ''})", code=True, required=False)
    if mode == "privileged":
        rw.rule("camera names", r"from one camera \(s\.VIDEO_CAMERAS[^)]*\)", lambda m: f"from one camera (s.VIDEO_CAMERAS: {r.camera_names()})",
                code=True, required=False)
    rw.rule("moving camera", r'(res\.(?:last|extrinsic_cv)\[)"\w+"', lambda m: f'{m.group(1)}"{cam1}"', code=True, required=mode == "standard")
    # grasping: the instance's assistance and the robot's weld limits
    if r.assist.get("model") == "contact_weld_v1":
        rw.rule("grasp distance", r"the tool frame is within [\d.]+ cm of it", f"the tool frame is within {num(float(r.assist['max_tcp_distance_m']) * 100)} cm of it", code=False)
        slip = re.search(r"with more than ([\d.]+) N averaged over ([\d.]+) ms", r.grasp_rules)
        lost = re.search(r"no finger has touched the part for ([\d.]+) s", r.grasp_rules)
        # the source sentence ends either way: with the finger-contact clause (Panda, a YAM base ported since
        # WELD_CONTACT_LOST_S has a yam entry) or without it (ALOHA, the first YAM base)
        # (\s+ everywhere: the sentence is matched however it is wrapped)
        old = (r",(?:\s+or)?\s+the\s+hold\s+has\s+to\s+push\s+or\s+pull\s+its\s+part\s+with\s+more\s+than\s+[\d.]+\s+N\s+averaged"
               r"\s+over\s+[\d.]+\s+ms(?:,\s+or\s+no\s+finger\s+has\s+touched\s+the\s+part\s+for\s+[\d.]+\s+s)?\.")
        if slip and lost:
            new = f", the hold has to push or pull its part with more than {slip.group(1)} N averaged over {slip.group(2)} ms, or no finger has touched the part for {lost.group(1)} s."
        elif slip:
            new = f", or the hold has to push or pull its part with more than {slip.group(1)} N averaged over {slip.group(2)} ms."
        else:
            new = " " + todo("grasp", "the hold-loss conditions: describe's grasp_rules names no weld force limit") + "."
        rw.rule("hold loss", old, lambda m: new, code=False)
    if mode == "privileged":
        rw.rule("action", r"^- Action \(\d+\): .*?; absolute position targets tracked by PD controllers",
                lambda m: f"- Action ({r.dim}): " + "; ".join(r.arm_text(a) for a in r.arms) + "; absolute position targets tracked by PD controllers", code=False)
        return
    n_arm = sum(len(v) for v in r.arm_joints.values())
    rw.rule("camera count", r"current frames from \d+ cameras", f"current frames from {len(r.cameras)} cameras", code=True)
    rw.rule("proprio layout", r'\{"layout": \[\d+ names\]', lambda m: f'{{"layout": [{r.proprio()} names]', code=True)
    rw.rule("proprio rows", r"float32 \(N, \d+\) proprio", lambda m: f"float32 (N, {r.proprio()}) proprio", code=True)
    rw.rule("joint rows", r"# A: \(T, \d+\) rows dt seconds apart; streamed at [\d.]+ Hz", f"# A: (T, {r.dim}) rows dt seconds apart; streamed at {num(r.hz)} Hz", code=True)
    rw.rule("pose rows", r"# P: \(T, \d+\) tool-frame", f"# P: (T, {8 * len(r.arms)}) tool-frame", code=True)
    rw.rule("fk example", r'r\.fk\(q\)\["poses"\]\["\w+"\](\s+)# forward kinematics of the \d+ arm joints',
            lambda m: f'r.fk(q)["poses"]["{t0}"]{m.group(1)}# forward kinematics of the {n_arm} arm joints', code=True)
    rw.rule("ik example", r'r\.ik\(\{"\w+": pose\}', f'r.ik({{"{t0}": pose}}', code=True)
    rw.rule("step wall clock", r"One control step takes about [\d.]+ s of wall clock here\.", lambda m: f"One control step takes about {r.sec('standard')} s of wall clock here.", code=False)
    rw.rule("joint step limit", r"moves at most [\d.]+ rad per control step \([\d.]+ rad/s,", lambda m: r.joint_step(), code=False)
    # the sentence ends "and fits (with a 2x margin)" in the rigid texts and "; a `hold(s)` of up to 10 s fits as well" in the soft ones
    rw.rule("chunk wall clock", r"takes about \d+ s here(?= and fits|;| \()", lambda m: f"takes about {r.chunk_wall()} s here", code=False)
    # a source text written for a slow simulator says the chunk is close to the call limit; with the measured time it is not
    rw.rule("chunk near the limit", r" \(close to that limit on a slower host\); a `hold\(s\)` fits up to about \d+ control steps "
            r"\([\d.]+ s, a 2x margin\), and a longer one is cut short the same way\.",
            lambda m: ("; a `hold(s)` of up to 10 s fits as well." if r.facts.get("sec_per_control_step_standard") is not None
                       and 2 * 10.0 * r.hz * float(r.facts["sec_per_control_step_standard"]) <= 900 else
                       " " + todo("chunk_wall", "a 10 s chunk is close to the 900 s call limit: write the hold sentence by hand")), code=False, required=False)
    rw.rule("joint_position", r"^- `joint_position` \(\d+\): .*?\. Absolute targets tracked by PD controllers\.",
            lambda m: f"- `joint_position` ({r.dim}): " + ", ".join(f"`{n}`" for n in r.layout) + ". " + "; ".join(r.arm_text(a) for a in r.arms)
            + ". Absolute targets tracked by PD controllers.", code=False)
    rw.rule("dt range", r"`1/\d+ ≤ dt", f"`{r.hz_text()} ≤ dt", code=False)
    rw.rule("starting row", r'\["now"\]\[:\d+\]', f'["now"][:{r.dim}]', code=False)
    rw.rule("ee_pose", r"^- `ee_pose` \(\d+\): per arm, in the order \[[^\]]*\]", f"- `ee_pose` ({8 * len(r.arms)}): per arm, in the order {r.arms!r}", code=False)
    res = f"Resolution {r.image_size[0]}×{r.image_size[1]}." if r.image_size else todo("cameras", "the cameras differ in resolution") + "."
    rw.rule("cameras", r"^- Cameras: .*?Resolution \d+×\d+\.", lambda m: r.cameras_text() + res, code=False)


def port_instruction(path: Path, r: Robot, mode: str, report: list[str]) -> None:
    text = path.read_text()
    m = re.search(r"\(arms: (\[[^\]]*\])\)", text) or re.search(r"per arm, in the order (\[[^\]]*\])", text)
    old_arms = ast.literal_eval(m.group(1)) if m else []
    if not old_arms:
        report.append(f"{path}: the arm names of the source text were not found (the arm-name examples are not rewritten)")
    old_cameras = set(re.findall(r'`(\w+)` \((?:static|on the robot link)', text)) | set(re.findall(r'render_frame\("(\w+)"\)', text))
    rw = Rewriter(path.name)
    instruction_rules(rw, r, mode, old_arms)
    new = rw.run(text)
    for c in sorted((old_cameras | set(OLD_CAMERAS)) - set(r.cameras)):
        if re.search(rf'(?<![A-Za-z0-9_]){re.escape(c)}(?![A-Za-z0-9_])', new):
            report.append(f"{path}: still names the camera `{c}`, which this instance does not have (a goal text that says "
                          "\"as seen in\" a camera has to be rewritten by hand for the station's `top` camera, and checked on a frame)")
    for k in rw.unmatched():
        report.append(f"{path}: rule `{k}` matched nothing: that sentence of the source text is not as expected, rewrite it by hand")
    for a in (r.assist.get("targets") or []):
        if "radius_m" not in a:            # cloth grasp targets have no sphere
            continue
        flat_new = " ".join(new.split())       # the texts write 25 mm or 89.3 mm
        if not any(f"radius {r} mm" in flat_new for r in (f"{float(a['radius_m']) * 1000:.1f}", num(round(float(a['radius_m']) * 1000, 1)))):
            report.append(f"{path}: grasp region of {a['entity']}: the text does not state radius {float(a['radius_m']) * 1000:.1f} mm (check Grasping)")
    path.write_text(new)


def port_task_toml(path: Path, base: str, report: list[str]) -> None:
    s = path.read_text()
    n_desc = 0
    for old in OLD_DESCRIPTION_ROBOTS:
        s, n = re.subn(r"(?m)^(description = \"RoboARC \w+ \()" + re.escape(old) + r"(, MuJoCo\))", r"\1two I2RT YAM arms\2", s)
        n_desc += n
    if "-privileged" in path.parent.name and not n_desc and "two I2RT YAM arms, MuJoCo" not in s:
        report.append(f"{path}: the description names no known robot: write it by hand")
    for old in OLD_KEYWORDS:
        s = re.sub(r'(?m)^(keywords = \[.*?)"' + re.escape(old) + '"', r'\1"yam"', s)
    s, n = re.subn(r'(?m)^robot = "[^"]*"', f'robot = "{ROBOT_KEY}"', s)
    if n != 1:
        report.append(f"{path}: no single `robot = ` line")
    path.write_text(s)


def port_readme_toml(path: Path, base: str, facts: dict) -> None:
    s = path.read_text()
    if not re.search(rf"(?m)^{re.escape(ROBOT_KEY)} = ", s):
        m = re.search(r"(?m)^\[robots\]\n(?:.+\n)+", s)
        if not m:
            raise SystemExit(f"{path}: no [robots] table")
        s = s[:m.end()] + f'{ROBOT_KEY} = "{ROBOT_NAME}"\n' + s[m.end():]
    words = [facts.get("mount_words") or todo("mount_words", "where the arm pair stands, in words"),
             facts.get("arm_roles") or todo("arm_roles", "which arm does what in the reference")]
    text = ("- Robot of this base: two I2RT YAM arms with the linear_4310 gripper (MuJoCo Menagerie `i2rt_yam`, MIT License), in "
            "place of the family's original robot. The puzzle, its goal and the success rule are unchanged. " + " ".join(w.strip() for w in words))
    block = 'others = """\n' + "\n".join(rewrap(text)) + '\n"""\n'
    head = f'[tasks."roboarc-{base}"]\n'
    i = s.find(head)
    if i < 0:
        s = s.rstrip("\n") + "\n\n" + head + block
    else:
        j = i + len(head)
        nxt = re.compile(r"(?m)^\[").search(s, j)
        body = s[j:nxt.start() if nxt else len(s)]
        body = re.sub(r'(?ms)^others = """\n.*?^"""\n', "", body)
        s = s[:j] + block + body + (s[nxt.start():] if nxt else "")
    path.write_text(s)


# ----------------------------------------------------------------------------------------------- the port
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--instance", required=True, type=Path)
    ap.add_argument("--trajectory", required=True, type=Path)
    ap.add_argument("--describe", required=True, type=Path)
    ap.add_argument("--facts", required=True, type=Path)
    ap.add_argument("--image-id", required=True)
    ap.add_argument("--image-reference")
    ap.add_argument("--image")
    ap.add_argument("--overlay", type=Path, help="a second source layer on top of the YAM image (images/roboarc/yam/claws: hands that start "
                    "closed on the pieces): its OVERLAY.json names the source, its VERSION the tag roboarc-yam-<layer>-<VERSION>, "
                    "its instances/ the instance store; default: images/roboarc/yam itself")
    ap.add_argument("--repo", type=Path, default=HERE.parents[2])
    ap.add_argument("--placeholder-trajectory", action="store_true",
                    help="dry runs only: accept a trajectory that is not of this instance (the result is not a task)")
    ap.add_argument("--no-normalize", action="store_true", help="do not run scripts/task_conventions.py (README.md, DIGEST)")
    a = ap.parse_args()
    repo, base = a.repo.resolve(), a.base
    yam = repo / "images/roboarc/yam"
    layer = a.overlay.resolve() if a.overlay else yam
    tag = "roboarc-yam" if layer == yam else f"roboarc-yam-{layer.name}"
    image = a.image or f"ghcr.io/mll-lab-nu/efe:{tag}-{(layer / 'VERSION').read_text().strip()}"
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", a.image_id):
        raise SystemExit("--image-id: sha256:<64 hex> (docker image inspect --format '{{.Id}}')")
    dirs = {m: repo / "tasks/roboarc" / f"roboarc-{base}-{m}" for m in ("privileged", "standard")}
    for d in dirs.values():
        if not (d / "task.toml").is_file():
            raise SystemExit(f"no task directory {d}")
    report: list[str] = []

    # --- the inputs agree with each other
    inst_path = a.instance / "instance.json"
    inst = json.loads(inst_path.read_text())
    family = re.search(r"--family (\S+)", (dirs["privileged"] / "tests/test.sh").read_text()).group(1)
    sim = inst["simulator"]
    want_source = json.loads((layer / "OVERLAY.json").read_text())["result"]
    for ok, what in ((inst.get("task") == family, f"instance task {inst.get('task')!r} is not the family {family!r}"),
                     (sim.get("robot_id") == "yam", f"instance robot {sim.get('robot_id')!r} is not yam"),
                     (sim.get("physics_engine") == "mujoco", "instance physics engine is not mujoco"),
                     (inst.get("topogym_source") == want_source, f"the instance was not made with {layer.relative_to(repo)}'s source (OVERLAY.json result)")):
        if not ok:
            raise SystemExit(what)
    desc = json.loads(a.describe.read_text().strip().splitlines()[-1])
    if desc["runtime_identity"]["source"] != want_source:
        raise SystemExit("--describe was not taken in the YAM image (its source identity differs)")
    facts = json.loads(a.facts.read_text())
    # the standard service's joint step limit is the tooling's constant (one tooling for every RoboARC task)
    facts["joint_step_limit_rad"] = float(re.search(r"^JOINT_STEP_LIMIT_RAD = ([\d.]+)", (repo / "embodied_first_exam/benchmarks/roboarc/rcb_topogym.py").read_text(), re.M).group(1))
    robot = Robot(inst, desc, facts)
    traj = read_trajectory(a.trajectory)
    max_rows = int(re.search(r"RCB_MAX_STEPS=(\d+)", (dirs["privileged"] / "tests/Dockerfile").read_text()).group(1))
    problems = []
    if traj.get("task", {}).get("value") != family:
        problems.append(f"trajectory task {traj.get('task', {}).get('value')!r} != {family!r}")
    if traj.get("action_layout", {}).get("value") != robot.layout:
        problems.append("trajectory action_layout is not the instance's")
    shape = traj.get("actions", {}).get("shape", ())
    if len(shape) != 2 or shape[1] != robot.dim or not 1 <= shape[0] <= max_rows:
        problems.append(f"trajectory actions {shape}: need (T, {robot.dim}) with 1 <= T <= {max_rows}")
    if traj.get("instance_sha", {}).get("value") != inst.get("state_sha"):
        problems.append(f"trajectory instance_sha {traj.get('instance_sha', {}).get('value')} != the instance's state_sha {inst.get('state_sha')}")
    if problems and not a.placeholder_trajectory:
        raise SystemExit("the trajectory is not a reference of this instance:\n  " + "\n  ".join(problems))
    report += [f"PLACEHOLDER trajectory (not a task until replaced): {p}" for p in problems]

    # --- the instance, into the image's instance store
    store = layer / "instances" / base
    if store.resolve() != a.instance.resolve():
        if store.exists():
            shutil.rmtree(store)
        store.mkdir(parents=True)
        shutil.copyfile(inst_path, store / "instance.json")
        shutil.copytree(a.instance / "instance_assets", store / "instance_assets", ignore=shutil.ignore_patterns("__pycache__"))
    assets = {}
    for p in sorted((store / "instance_assets").rglob("*")):
        if p.is_symlink():
            raise SystemExit(f"symlink in the instance assets: {p}")
        if p.is_file():
            assets["instance_assets/" + p.relative_to(store / "instance_assets").as_posix()] = sha(p.read_bytes())
            if p.stat().st_size > 2 * 1024 * 1024:
                report.append(f"{p.relative_to(repo)}: larger than 2 MB (CONTRIBUTING: no files > 2 MB in git)")

    # --- runtime_binding.json, every copy
    files = json.loads((repo / "images/roboarc-files/FILES.json").read_text())["files"]
    ident = desc["runtime_identity"]
    runtime = {k: v for k, v in ident.items() if k != "uipc_builds"}
    runtime["uipc_build_sha256"] = ident["uipc_builds"]["audited"]
    for mode, d in dirs.items():
        for rel in ("environment/runtime_binding.json", "environment/sim/runtime_binding.json", "tests/runtime_binding.json"):
            p = d / rel
            if not p.is_file():
                continue
            lock = json.loads(p.read_text())
            if (lock["tooling_sha256"], lock.get("render_bridge_sha256"), lock.get("nyx_direct_sha256")) != (
                    files["rcb_topogym.py"], files["render_bridge.py"], files["nyx_direct.py"]):
                raise SystemExit(f"{p}: its tooling hashes are not images/roboarc-files/FILES.json's")
            old_runtime = lock["runtime"]
            lock.update(instance_sha256=canonical_sha(inst), asset_files=assets, creation_source=inst["topogym_source"],
                        runtime={k: runtime[k] for k in old_runtime} | {k: v for k, v in runtime.items() if k not in old_runtime},
                        image={"reference": a.image_reference or image, "id": a.image_id, "repo_digests": []},
                        uipc_builds=ident["uipc_builds"])
            if {k: v for k, v in lock["runtime"].items() if k != "source"} != {k: v for k, v in old_runtime.items() if k != "source"}:
                report.append(f"{p}: the YAM image's runtime differs from the base's in more than the source (dependencies / python / libuipc)")
            p.write_text(json.dumps(lock, indent=2) + "\n")

    # --- Dockerfiles and compose: the YAM image, and where its instance comes from
    for d in dirs.values():
        n = 0
        for p in [*d.rglob("Dockerfile"), *d.rglob("docker-compose.yaml")]:
            s = p.read_text()
            new, k = re.subn(r"(?m)^FROM ghcr\.io/mll-lab-nu/efe:roboarc-(?:yam-(?:[a-z]+-)?)?\d[\w.\-]*(?:@sha256:[0-9a-f]{64})?$", f"FROM {image}", s)
            new = new.replace("images/roboarc/assets.json", f"{layer.relative_to(repo).as_posix()}/instances/")
            n += k
            if new != s:
                p.write_text(new)
        if n < 1:
            report.append(f"{d}: no `FROM ghcr.io/mll-lab-nu/efe:roboarc-<version>` line was rewritten")

    # --- the reference
    shutil.copyfile(a.trajectory, dirs["privileged"] / "solution/trajectory.npz")
    (dirs["standard"] / "solution/oracle_qpos.npy").write_bytes(traj["_actions_npy"])     # the same rows, as the rows array
    if traj["actions"]["descr"] != "<f4":
        report.append(f"trajectory actions are {traj['actions']['descr']}, the other references are <f4 (float32)")

    # --- texts
    for mode, d in dirs.items():
        port_task_toml(d / "task.toml", base, report)
        port_instruction(d / "instruction.md", robot, mode, report)
    port_readme_toml(repo / "tasks/roboarc/readme.toml", base, facts)
    objects = sorted(inst.get("objects") or {})
    for mode, d in dirs.items():
        text = (d / "instruction.md").read_text()
        missing = [o for o in objects if f"`{o}`" not in text]
        if missing:
            report.append(f"{d / 'instruction.md'}: the instance's objects {missing} are not named under Others")
        for i, line in enumerate(text.splitlines(), 1):
            if LEFTOVER.search(line):
                report.append(f"{d / 'instruction.md'}:{i}: still names the source robot: {line.strip()[:110]}")
    entry = re.search(rf'(?ms)^\[tasks\."roboarc-{re.escape(base)}"\]\n.*?(?=^\[|\Z)', (repo / "tasks/roboarc/readme.toml").read_text())
    for line in (entry.group(0).splitlines() if entry else []):
        if re.search(r"Panda|Franka|Robotiq|ALOHA|ViperX", line):
            report.append(f"tasks/roboarc/readme.toml [tasks.\"roboarc-{base}\"]: names the source robot: {line.strip()[:110]}")

    # --- README.md and DIGEST
    if not a.no_normalize:
        p = subprocess.run([sys.executable, str(repo / "scripts/task_conventions.py"), *map(str, dirs.values())], capture_output=True, text=True)
        if p.returncode:
            report.append("scripts/task_conventions.py failed: " + (p.stdout + p.stderr).strip()[-600:])

    todos = []
    for p in [*(d / n for d in dirs.values() for n in ("instruction.md", "task.toml", "README.md")), repo / "tasks/roboarc/readme.toml"]:
        todos += [f"{p.relative_to(repo)}: {m}" for m in sorted(set(TODO.findall(p.read_text())))]
    print(f"ported roboarc-{base}: instance {canonical_sha(inst)[:12]} ({len(assets)} asset files), reference {shape}, image {image}")
    for line in report:
        print("CHECK", line.replace(str(repo) + "/", ""))
    for line in todos:
        print("TODO ", line)
    print("next: rebuild the image with the new instance (images/roboarc/yam/README.md), replay the reference twice in it, then\n"
          "  ci_checks/check-task.sh <both task dirs>; ci_checks/check-dataset-manifest.sh <both>; ci_checks/check-tooling-identity.sh;\n"
          "  python3 ci_checks/benchmarks/roboarc/invariant-runtime-binding.py <both>; ci_checks/check-world-frame-texts.sh <both>;\n"
          "  python3 ci_checks/check-readmes.py; and add RoboARC to the `i2rt-yam-bimanual` entry of docs/TAXONOMY.md with the first base.")
    return 3 if todos or any(l.startswith("PLACEHOLDER") for l in report) else 0


if __name__ == "__main__":
    sys.exit(main())
