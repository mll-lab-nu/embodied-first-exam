"""The blind rule of the standard and realtime modes: nothing a robot service answers tells the agent which simulator
runs it, any simulation parameter, or which benchmark, suite or task it is (docs/protocol/eai-standard.md, "Never
provided"). The agent gets a robot, never a simulator.

Every service layer passes everything it sends through `public()` (JSON bodies and the meta of RCB1 frames: /spec,
/status, the replies, the refusals), and turns an unexpected exception into `error_text()`:

  - keys that name the simulator, its parameters or the task's identity (DROP_KEYS, DROP_KEY_RE) are removed, at any
    depth;
  - in free text (a string with a space in it), a simulator's or a benchmark's name is replaced by a neutral word
    (NAMES), and file paths are cut to their last component;
  - an identifier (a string without a space: a joint, link, camera or action name) is never changed, since the agent
    names it back in its requests; `leaks()` reports one that names a simulator or benchmark, for the adapter's author
    to rename (ci_checks/check-blind-spec.py, the startup log).

This file is the sidecar's only (images/standard-files, copied to /srv/blind.py). It never ships into the agent's
container: its list of names would itself tell the agent what to look for.

    python3 blind.py spec.json     # what public() would serve, and the leaks it cannot fix
"""
from __future__ import annotations

import json
import re
import sys
from typing import Any

# Keys removed wherever they appear (compared lower-case). Timing that is the robot's interface stays: control_dt,
# control_hz, max_chunk_s, the realtime clock (timing.*), the controller's own rate (robot_spec.controller.control_hz).
DROP_KEYS = frozenset({
    # the simulator and its software
    "simulator", "simulator_version", "sim", "sim_name", "sim_version", "engine", "physics_engine", "physics",
    "backend", "physics_backend", "renderer", "render_backend", "gl", "mujoco_gl",
    # simulation parameters
    "physics_hz", "physics_dt", "physics_substeps", "substeps", "n_substeps", "nsubsteps", "frame_skip", "sim_dt",
    "sim_hz", "timestep", "time_step", "sim_timestep", "solver", "integrator", "iterations", "solver_iterations",
    "physics_steps", "physics_steps_chunk", "physics_steps_total", "sim_steps", "sim_steps_chunk", "sim_steps_total",
    "physics_steps_per_control_step", "substeps_per_step",
    # files of the simulated scene
    "model_path", "model_file", "xml", "xml_path", "mjcf", "mjcf_path", "urdf", "urdf_path", "usd", "usd_path",
    "scene_file", "scene_path", "asset_path", "assets_path", "asset_root",
    # the task's identity
    "benchmark", "suite", "task", "task_id", "task_name", "task_family", "family", "env", "env_id", "env_name",
    "environment_id", "scene_id", "scene_name", "layout_id", "style_id", "instance", "instance_id", "instance_seed",
    "seed", "variant", "version", "protocol_compat",
})
DROP_KEY_RE = re.compile(r"(?:^|_)(?:mujoco|isaac|sapien|physx|genesis|bullet|omnigibson|robosuite|maniskill)(?:_|$)",
                         re.I)

# Simulator and benchmark names in free text -> a neutral word. Longest names first; matched case-insensitively at word
# boundaries, with an optional possessive ("RoboDojo's controller" -> "the robot's controller").
_SIM = ["NVIDIA Isaac Sim", "Isaac Sim", "Isaac Lab", "IsaacLab", "IsaacSim", "Isaac Gym", "Omniverse", "OmniGibson",
        "MuJoCo XLA", "MJX", "MuJoCo Warp", "MuJoCo", "mujoco", "SAPIEN", "PhysX", "PyBullet", "Bullet", "Genesis",
        "robosuite", "ManiSkill 3", "ManiSkill3", "ManiSkill", "Habitat-Sim", "Habitat Sim", "Habitat", "Half-Physics",
        "dm_control", "Brax", "Drake", "Gazebo", "Webots", "CoppeliaSim", "libmypaint", "MyPaint", "cuRobo", "CuRobo",
        "Warp"]
_BENCH = ["RoboTwin 2.0", "RoboTwin", "DexToolBench", "MuJoCo Playground", "KinDER", "HumanoidBench", "MetaWorld+",
          "Meta-World", "MetaWorld", "RoboWits", "RoboPaint", "RoboLab", "BEHAVIOR-1K", "BEHAVIOR", "ManiGuard",
          "MolmoSpaces", "molmo_spaces", "MyoSuite", "DexJoCo", "DexHand", "VLABench", "RoboCasa-GR1", "RoboCasa GR1",
          "RoboCasa365", "RoboCasa", "LIBERO-MAX", "LIBERO", "RoboARC", "BiGym 2.0", "BiGym", "YAMLab", "RoboDojo",
          "Embodied Olympics", "Embodied Safety Exam", "Panda Dynamic Scenes", "AM-Bench", "iSpatialGym",
          "roboEngineer", "LabUtopia", "AutoBio", "ABC Sim", "EmbodiedSWE", "HumanCLAW", "HumanClawBench", "HSSD",
          "Embodied First Exam", "DROID"]
NAMES = sorted(set(_SIM + _BENCH), key=len, reverse=True)
_NAME_RE = re.compile(r"(?<![\w-])(" + "|".join(re.escape(n) for n in NAMES) + r")(?:'s|’s)?(?![\w+])", re.I)
_SIM_SET = {n.lower() for n in _SIM}
# a path that locates something in the simulator's container (/opt/RoboTwin/..., /srv/server.py, ./assets/x.xml)
_PATH_RE = re.compile(r"(?<![\w.])(?:/(?:opt|srv|usr|root|home|data|tmp|app|workspace|isaac-sim|venv)[\w./+-]*|"
                      r"[\w.+-]+(?:/[\w.+-]+)+\.(?:py|xml|urdf|usd[az]?|mjcf|obj|stl|glb|json|yaml|npz))")
_ID_RE = re.compile(r"\S+")


def _neutral(m: re.Match) -> str:
    name = m.group(1).lower()
    poss = m.group(0)[len(m.group(1)):]
    if poss:
        return "the robot's"
    return "the simulator" if name in _SIM_SET else "this setup"


def text(s: str) -> str:
    """A free text with no simulator or benchmark name and no file path in it."""
    s = _PATH_RE.sub(lambda m: m.group(0).rstrip("/").rsplit("/", 1)[-1] if "/" in m.group(0) else m.group(0), s)
    return _NAME_RE.sub(_neutral, s)


def is_text(s: str) -> bool:
    return " " in s.strip()


def drop_key(k: Any) -> bool:
    k = str(k)
    return k.lower() in DROP_KEYS or bool(DROP_KEY_RE.search(k))


def public(obj: Any) -> Any:
    """What a service may send: `obj` without the dropped keys and with its free texts neutral (a new object; numbers,
    identifiers and arrays unchanged)."""
    if isinstance(obj, dict):
        return {k: public(v) for k, v in obj.items() if not drop_key(k)}
    if isinstance(obj, (list, tuple)):
        if obj and all(isinstance(x, (int, float)) for x in obj[:64]):
            return obj                          # a numeric row: nothing to look at
        return type(obj)(public(v) for v in obj) if isinstance(obj, list) else [public(v) for v in obj]
    if isinstance(obj, str) and is_text(obj):
        return text(obj)
    return obj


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
            if _NAME_RE.search(str(k)):
                out.append(f"{p} (key names {_NAME_RE.search(str(k)).group(1)})")
            out += leaks(v, p)
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out += leaks(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        m = _NAME_RE.search(obj)
        if m:
            out.append(f"{path} ({'text' if is_text(obj) else 'identifier'} names {m.group(1)})")
        elif is_text(obj) and _PATH_RE.search(obj):
            out.append(f"{path} (text with a path)")
    return out


GENERIC_ERROR = "the robot service failed on this request"


def error_text(exc: BaseException | None = None) -> str:
    """The text an unexpected exception (a 500) shows the agent: its class name only where it is a plain Python one
    (ValueError, ...), never the message, a traceback or a module path. The full text stays in the service's log."""
    name = type(exc).__name__ if exc is not None else ""
    if exc is not None and type(exc).__module__ == "builtins" and not _NAME_RE.search(name):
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
