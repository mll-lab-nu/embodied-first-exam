"""The blind rule of the standard and realtime modes: nothing a robot service answers tells the agent which simulator
runs it, any simulation parameter, or which benchmark, suite or task it is (docs/protocol/eai-standard.md, "Never
provided"). The agent gets a robot, never a simulator.

Every service layer passes everything it sends through `public()` (JSON bodies and the meta of RCB1 frames: /spec,
/status, the replies, the refusals), and turns an unexpected exception into `error_text()`:

  - keys that name the simulator, its parameters or the task's identity (DROP_KEYS, DROP_KEY_RE) are removed, at any
    depth;
  - in free text (a string with a space in it), a simulator's or a benchmark's name is replaced by a neutral word
    (NAMES), and file paths are cut to their last component;
  - an identifier that echoes an upstream project (a camera, robot or frame name: blind_names.json, one table per
    benchmark) is renamed to its public name wherever it appears: as a value, as a key, in free text, and in the names
    of RCB1 parts (`parts()`, e.g. "last/<camera>"); `private()` maps a request's public names back, so the simulator
    keeps its own. Any other identifier (a string without a space: a joint, link, camera or action name) is never
    changed; `leaks()` reports one that names a simulator or benchmark (ci_checks/check-blind-spec.py).

This file and blind_names.json are the sidecar's only (images/standard-files, copied to /srv/). They never ship into the
agent's container: their lists of names would themselves tell the agent what to look for.

    python3 blind.py spec.json     # what public() would serve, and the leaks it cannot fix
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

# blind_names.json: {"benchmarks": {folder: {internal name: public name}}}. One map for every benchmark (an internal name
# has one public name wherever it appears: ci_checks/check-blind-spec.py). Missing next to this file: the service does
# not start (fail closed).
NAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blind_names.json")


def _load_names(path: str = NAMES_FILE) -> dict[str, str]:
    with open(path) as f:
        tables = json.load(f)["benchmarks"]
    out: dict[str, str] = {}
    for table in tables.values():
        for internal, pub in table.items():
            if out.setdefault(internal, pub) != pub:
                raise ValueError(f"blind_names.json: {internal!r} has two public names")
    return out


RENAME: dict[str, str] = _load_names()
UNRENAME: dict[str, str] = {v: k for k, v in RENAME.items()}

try:
    with open(NAMES_FILE) as _f:
        DOCUMENTED: frozenset = frozenset(n for v in json.load(_f).get("documented_cameras", {}).values() for n in v)
except (OSError, ValueError):
    DOCUMENTED = frozenset()

# Keys removed wherever they appear (compared lower-case). Timing that is the robot's interface stays: control_dt,
# control_hz, max_chunk_s, the realtime clock (timing.*), the controller's own rate (robot_spec.controller.control_hz).
DROP_KEYS = frozenset({
    # the simulator and its software
    "simulator", "simulator_version", "sim", "sim_name", "sim_version", "engine", "physics_engine", "physics",
    "backend", "physics_backend", "renderer", "render_backend", "gl", "mujoco_gl",
    # the rendering stack (gl_backend "egl" / "osmesa", a camera's rgb_renderer): it names the renderer
    "gl_backend", "gl_platform", "pyopengl_platform", "egl", "osmesa", "opengl", "rgb_renderer",
    # simulation parameters
    "physics_hz", "physics_dt", "physics_substeps", "substeps", "n_substeps", "nsubsteps", "frame_skip", "sim_dt",
    "sim_hz", "timestep", "time_step", "sim_timestep", "solver", "integrator", "iterations", "solver_iterations",
    "physics_steps", "physics_steps_chunk", "physics_steps_total", "sim_steps", "sim_steps_chunk", "sim_steps_total",
    "physics_steps_per_control_step", "substeps_per_step",
    # files of the simulated scene
    "model_path", "model_file", "xml", "xml_path", "mjcf", "mjcf_path", "urdf", "urdf_path", "usd", "usd_path",
    "scene_file", "scene_path", "asset_path", "assets_path", "asset_root",
    # the task's identity
    "benchmark", "suite", "task_id", "task_name", "task_family", "family", "env", "env_id", "env_name",
    "environment_id", "scene_id", "scene_name", "layout_id", "style_id", "instance", "instance_id", "instance_seed",
    "variant", "version",
})
DROP_KEY_RE = re.compile(r"(?:^|_)(?:mujoco|isaac|sapien|physx|genesis|bullet|omnigibson|robosuite|maniskill|nyx)(?:_|$)"
                         r"|^physics_|substep", re.I)   # physics_steps_watch, n_substeps_per_row, ...: simulation parameters
# a content hash of the scene or the instance (state_sha, instance_start_sha, sha256, ...): it would identify the
# instance; the service's log keeps it
SHA_KEY_RE = re.compile(r"(?:^|_)sha(?:256|1)?(?:_|$)", re.I)
# a hex hash in free text ("the scene started at 3fa9c1...", "(state sha 0123abcd...)"): 12 or more hex digits with a
# letter and a digit among them; the words that only framed it go with it
_HEX_RE = re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*[0-9])[0-9a-f]{12,64}\b(?:\.\.\.|\u2026)?", re.I)
_HEX_LEFT = [(re.compile(r"\b(?:state\s+)?sha(?:-?256)?\s+(?=[,;)]|$)", re.I), ""),
             (re.compile(r"\b(?:state|start|frozen)\s+(?=[,;)])", re.I), ""),
             (re.compile(r"\(\s*[,;]?\s*\)"), ""), (re.compile(r"\s+([,;.)])"), r"\1"), (re.compile(r"  +"), " ")]


def _no_hash(s: str) -> str:
    if not _HEX_RE.search(s):
        return s
    s = _HEX_RE.sub("", s)
    for rx, new in _HEX_LEFT:
        s = rx.sub(new, s)
    return s


# Simulator, planner and benchmark names in free text -> a neutral word. Longest names first, at word boundaries, with an
# optional possessive ("RoboDojo's controller" -> "the robot's controller"). Distinctive names match in any case; names
# that are also plain words (Genesis, Warp, Bullet, Habitat, BEHAVIOR, ...) only as written here.
_SIM = ["NVIDIA Isaac Sim", "Isaac Sim", "Isaac Lab", "IsaacLab", "IsaacSim", "Isaac Gym", "Isaac", "Omniverse",
        "OmniGibson", "MuJoCo XLA", "MJX", "MuJoCo Warp", "MuJoCo Menagerie", "Menagerie", "MuJoCo", "SAPIEN", "PhysX",
        "PyBullet", "robosuite", "ManiSkill 3", "ManiSkill3", "ManiSkill", "mani_skill", "Habitat-Sim", "habitat-sim",
        "Half-Physics", "dm_control", "CoppeliaSim", "libmypaint", "MyPaint", "Webots", "Gazebo"]
_SIM_EXACT = ["Genesis", "Bullet", "Habitat", "Brax", "Drake", "Warp"]
_PLANNER = ["cuRobo", "CuRobo", "OMPL", "GR00T-WBC", "GR00T"]
_BENCH = ["RoboTwin 2.0", "RoboTwin", "DexToolBench", "MuJoCo Playground", "KinDER", "HumanoidBench", "MetaWorld+",
          "Meta-World", "MetaWorld", "RoboWits", "RoboPaint", "RoboLab", "BEHAVIOR-1K", "ManiGuard", "MolmoSpaces",
          "molmo_spaces", "MyoSuite", "DexJoCo", "DexHand", "VLABench", "RoboCasa-GR1", "RoboCasa GR1", "RoboCasa365",
          "RoboCasa", "LIBERO-MAX", "LIBERO-PRO", "LIBERO", "RoboARC", "BiGym 2.0", "BiGym", "YAMLab", "RoboDojo",
          "Embodied Olympics", "RoboOlympics", "Embodied Safety Exam", "Panda Dynamic Scenes", "AM-Bench", "iSpatialGym",
          "roboEngineer", "LabUtopia", "AutoBio", "ABC Sim", "abc_sim", "EmbodiedSWE", "HumanCLAW", "HumanClawBench",
          "MotionDiT", "MyoChallenge", "MyoDex", "TCDM", "TopoGym", "Embodied First Exam"]
_BENCH_EXACT = ["BEHAVIOR", "DROID", "HSSD", "Playground", "GRAB", "Nyx"]
NAMES = sorted(set(_SIM + _SIM_EXACT + _PLANNER + _BENCH + _BENCH_EXACT), key=len, reverse=True)


def _alt(names):
    return "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))


_EDGE_L, _EDGE_R = r"(?<![\w-])", r"(?P<pos>'s|\u2019s)?(?![\w+])"
# an article before the name ("a MuJoCo camera") and a version after it ("Isaac Sim 4.5") go with it
_ART, _VER = r"(?P<art>\b(?:[Aa]n?|[Tt]he)\s+)?", r"(?P<ver>\s+v?\d+(?:\.\d+)+\b)?"
_ANY_RE = re.compile(_EDGE_L + _ART + "(?P<name>(?i:" + _alt(_SIM + _PLANNER + _BENCH) + "))" + _VER + _EDGE_R)
_EXACT_RE = re.compile(_EDGE_L + _ART + "(?P<name>" + _alt(_SIM_EXACT + _BENCH_EXACT) + ")" + _VER + _EDGE_R)
_KIND = {**{n.lower(): "the simulator" for n in _SIM + _SIM_EXACT}, **{n.lower(): "the planner" for n in _PLANNER}}
# a path that locates something in the simulator's container (/opt/RoboTwin/..., /srv/server.py, ./assets/x.xml)
_PATH_RE = re.compile(r"(?<![\w.])(?:/(?:opt|srv|usr|root|home|data|tmp|app|workspace|isaac-sim|venv)[\w./+-]*|"
                      r"[\w.+-]+(?:/[\w.+-]+)+\.(?:py|xml|urdf|usd[az]?|mjcf|obj|stl|glb|json|yaml|npz))")


# a simulator's own warning names (MuJoCo's mjWARN_BADQACC ...), with the simulator's name before them if it is there
_WARN_RE = re.compile(r"(?:\bMuJoCo\s+)?\b(?:mjWARN_)?BADQ(?:ACC|POS|VEL)\b(?:\s*/\s*(?:mjWARN_)?BADQ(?:ACC|POS|VEL)\b)*")
_RENAME_RE = (re.compile(r"(?<![\w:-])(" + "|".join(re.escape(n) for n in sorted(RENAME, key=len, reverse=True))
                         + r")(?![\w:-])") if RENAME else None)


def _neutral(m: re.Match) -> str:
    cap = (m.group("art") or "")[:1].isupper()
    if m.group("pos"):                      # a possessive: "RoboTwin's end-effector frame"
        out = "the robot's"
    else:
        out = _KIND.get(m.group("name").lower(), "this setup")
    return out[0].upper() + out[1:] if cap else out


def name_in(s: str) -> str | None:
    """The first simulator, planner or benchmark name in `s`, or None."""
    m = _ANY_RE.search(s) or _EXACT_RE.search(s)
    return m.group("name") if m else None


# The simulator, physics-engine and renderer names alone: no mode's instruction.md names one, privileged included
# (owner, 12-15); ci_checks/check-blind-spec.py R7.
ENGINES = sorted(set(_SIM + _SIM_EXACT + ["Nyx"]), key=len, reverse=True)
_ENGINE_ANY_RE = re.compile(_EDGE_L + "(?P<name>(?i:" + _alt(_SIM) + "))" + _EDGE_R)
_ENGINE_EXACT_RE = re.compile(_EDGE_L + "(?P<name>" + _alt(_SIM_EXACT + ["Nyx"]) + ")" + _EDGE_R)


def engine_in(s: str) -> str | None:
    """The first simulator, physics-engine or renderer name in `s` (benchmark and planner names aside), or None."""
    m = _ENGINE_ANY_RE.search(s) or _ENGINE_EXACT_RE.search(s)
    return m.group("name") if m else None


_BENCH_ANY_RE = re.compile(_EDGE_L + "(?P<name>(?i:" + _alt(_BENCH) + "))" + _EDGE_R)
_BENCH_EXACT_RE = re.compile(_EDGE_L + "(?P<name>" + _alt(_BENCH_EXACT) + ")" + _EDGE_R)


def source_in(s: str) -> str | None:
    """The first simulator, engine, renderer or source-benchmark name in `s` (planner names aside), or None: what no
    mode's instruction.md names, privileged included (owner, 12-15)."""
    hit = engine_in(s)
    if hit:
        return hit
    m = _BENCH_ANY_RE.search(s) or _BENCH_EXACT_RE.search(s)
    return m.group("name") if m else None


def text(s: str) -> str:
    """A free text with no simulator or benchmark name and no file path in it."""
    s = _PATH_RE.sub(lambda m: m.group(0).rstrip("/").rsplit("/", 1)[-1] if "/" in m.group(0) else m.group(0), s)
    s = _WARN_RE.sub("solver instability", s)
    s = _no_hash(s)
    if _RENAME_RE is not None:
        s = _RENAME_RE.sub(lambda m: RENAME[m.group(0)], s)
    return _EXACT_RE.sub(_neutral, _ANY_RE.sub(_neutral, s))


def is_text(s: str) -> bool:
    return " " in s.strip()


def drop_key(k: Any) -> bool:
    k = str(k)
    return k.lower() in DROP_KEYS or bool(DROP_KEY_RE.search(k)) or bool(SHA_KEY_RE.search(k))


def public(obj: Any) -> Any:
    """What a service may send: `obj` without the dropped keys and with its free texts neutral (a new object; numbers,
    identifiers and arrays unchanged)."""
    if isinstance(obj, dict):
        return {RENAME.get(k, k) if isinstance(k, str) else k: public(v) for k, v in obj.items() if not drop_key(k)}
    if isinstance(obj, (list, tuple)):
        if obj and all(isinstance(x, (int, float)) for x in obj[:64]):
            return obj                          # a numeric row: nothing to look at
        return [public(v) for v in obj]
    if isinstance(obj, str):
        if obj in RENAME:
            return RENAME[obj]
        return text(obj) if is_text(obj) else obj
    return obj


def cameras(names) -> dict[str, str]:
    """An adapter that finds its cameras at run time (in the scene file, the first frame, the instance) names them here,
    once, before it serves /spec. A camera of blind_names.json keeps its public name, one the instructions cite
    (DOCUMENTED) keeps its own; every other one gets a generic public name, camera_0, camera_1, ... in sorted order,
    so an undocumented upstream name never reaches the agent. Returns the map {internal: public} it added."""
    global _RENAME_RE
    taken = set(RENAME.values()) | set(DOCUMENTED) | {n for n in names if n in DOCUMENTED}
    added: dict[str, str] = {}
    i = 0
    for n in sorted(set(names)):
        if n in RENAME or n in DOCUMENTED or n in UNRENAME:
            continue
        while f"camera_{i}" in taken or f"camera_{i}" in RENAME:
            i += 1
        added[n] = f"camera_{i}"
        taken.add(added[n])
        i += 1
    if added:
        RENAME.update(added)
        UNRENAME.update({v: k for k, v in added.items()})
        _RENAME_RE = re.compile(r"(?<![\w:-])(" + "|".join(re.escape(n) for n in sorted(RENAME, key=len, reverse=True))
                                + r")(?![\w:-])")
    return added


def private(obj: Any) -> Any:
    """A request as the simulator names things: every public name of blind_names.json (a value or a key) back to its
    internal name. Numbers, other strings and arrays unchanged."""
    if not UNRENAME:
        return obj
    if isinstance(obj, dict):
        return {UNRENAME.get(k, k) if isinstance(k, str) else k: private(v) for k, v in obj.items()}
    if isinstance(obj, list):
        if obj and all(isinstance(x, (int, float)) for x in obj[:64]):
            return obj
        return [private(v) for v in obj]
    if isinstance(obj, str):
        return UNRENAME.get(obj, obj)
    return obj


def part_name(name: str) -> str:
    """An RCB1 part's name ("last/<camera>", "frames/<camera>", ...) with its camera's public name."""
    head, sep, tail = name.partition("/")
    if sep and tail in RENAME:
        return head + "/" + RENAME[tail]
    return RENAME.get(name, name)


def parts(ps: list) -> list:
    """RCB1 parts [(name, kind, blob, extra), ...] with public names (the same list object, renamed in place)."""
    if RENAME:
        for i, p in enumerate(ps):
            if isinstance(p, tuple) and p and isinstance(p[0], str):
                n = part_name(p[0])
                if n != p[0]:
                    ps[i] = (n,) + tuple(p[1:])
    return ps


def leaks(obj: Any, path: str = "") -> list[str]:
    """What public() leaves that still names a simulator or benchmark (identifiers it does not change), and, before
    public(), what it would remove. Paths like `cameras.droid_cam` / `kinematics.links[3]`."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if drop_key(k):
                out.append(f"{p} (key)")
                continue
            if name_in(str(k)):
                out.append(f"{p} (key names {name_in(str(k))})")
            out += leaks(v, p)
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out += leaks(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        n = name_in(obj)
        if n:
            out.append(f"{path} ({'text' if is_text(obj) else 'identifier'} names {n})")
        elif is_text(obj) and _PATH_RE.search(obj):
            out.append(f"{path} (text with a path)")
    return out


GENERIC_ERROR = "the robot service failed on this request"


def error_text(exc: BaseException | None = None) -> str:
    """The text an unexpected exception (a 500) shows the agent: its class name only where it is a plain Python one
    (ValueError, ...), never the message, a traceback or a module path. The full text stays in the service's log."""
    name = type(exc).__name__ if exc is not None else ""
    if exc is not None and type(exc).__module__ == "builtins" and not name_in(name):
        return f"{GENERIC_ERROR} ({name})"
    return GENERIC_ERROR


def refusal_text(msg: str) -> str:
    """A refusal (4xx) the service words for the agent from an exception: kept, made neutral (no names, no paths)."""
    return text(str(msg))


if __name__ == "__main__":
    spec = json.load(open(sys.argv[1]))
    print(json.dumps(public(spec), indent=1))
    rest = leaks(public(spec))
    print("\nleaks public() cannot fix:", *(rest or ["none"]), sep="\n  ", file=sys.stderr)
