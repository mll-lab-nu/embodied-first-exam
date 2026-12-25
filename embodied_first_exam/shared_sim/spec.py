"""Service specs (services/<name>.toml) and the task side of them: canonical form of a task's `sim` side, the
service digest, the per-session split, the config key. Runner-side only (never in a task image).

A field of a task's sim side is per-session only if the spec lists it (or it is a per-seed file the compose file
mounts read-only at /srv/<file>); everything else is service part and must hash equal across the spec's tasks."""
from __future__ import annotations
import fnmatch, hashlib, json, re, tomllib
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SERVICES = REPO / "services"
# the default per-session split for `classes` (tasks not yet mapped to a spec)
DEFAULT_PER_SESSION = {
    "config_env": ["RCB_TASK", "RCB_TASK_TEXT", "RCB_TASK_INFO", "RCB_INSTANCE_SHA", "RCB_START_SHA", "RCB_EPISODE"],
    "config_files": ["task.json", "task_text.txt"],
    "seed_files": ["instance.json", "instance.npz", "task.json", "seed"],
    "episode_env": ["RCB_STEP_LIMIT", "RCB_WALL_CLOCK_S", "RCB_AGENT_END", "RCB_RESET_BUDGET", "RCB_SLOWDOWN",
                    "RCB_STARTUP_TIMEOUT_S", "RCB_MAX_RESUMES", "RCB_MAX_CALL_WALL_S", "RCB_MAX_CONTROL_STEPS",
                    "RCB_COLLECT_BUDGET_S", "RCB_COLLECT_VIDEO_MAX_S", "RCB_VIDEO"],
}
RESOURCE_KEYS = ("cpus", "mem_limit", "pids_limit", "x-gpu-memory-gb", "shm_size")
COMPOSE_DROP = ("cache_from",)


def sha(obj) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_spec(name: str) -> dict:
    return tomllib.loads((SERVICES / f"{name}.toml").read_text())


def load_index() -> list[dict]:
    p = SERVICES / "index.toml"
    return tomllib.loads(p.read_text()).get("service", []) if p.exists() else []


def matches(ent: dict, name: str) -> bool:
    return any(fnmatch.fnmatch(name, g) for g in ent.get("tasks", [])) and not any(fnmatch.fnmatch(name, g) for g in ent.get("exclude", []))


def spec_for_task(task: Path) -> tuple[dict, dict] | None:
    """(index entry, spec) of the first index entry whose globs match the task's name, else None."""
    for ent in load_index():
        if matches(ent, task.name):
            return ent, load_spec(ent["spec"].split("@")[0])
    return None


def _norm_dockerfile(text: str) -> list[str]:
    lines, cur = [], ""
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        cur += (" " if cur else "") + s.rstrip("\\").strip()
        if not s.endswith("\\"):
            lines.append(re.sub(r"\s+", " ", cur)); cur = ""
    return lines


def mounted_files(sim: dict) -> dict[str, str]:
    """Per-seed files the compose file mounts read-only from ./sim/: {container path: name in environment/sim}."""
    out = {}
    for v in sim.get("volumes", []) or []:
        if isinstance(v, str):
            parts = v.split(":")
            if len(parts) >= 2 and parts[0].startswith("./sim/"):
                out[parts[1]] = parts[0][len("./sim/"):]
    return out


def task_sim_side(task: Path, per: dict) -> dict:
    """The canonical sim side of a task with the per-session parts split off."""
    env_dir = task / "environment"
    compose = yaml.safe_load((env_dir / "docker-compose.yaml").read_text())
    sim = dict(compose["services"]["sim"])
    mounted = mounted_files(sim)
    session_names = set(mounted.values()) | set(per.get("config_files", [])) | set(per.get("seed_files", []))
    ctx = {}
    sim_dir = env_dir / "sim"
    for p in sorted(sim_dir.rglob("*")):
        rel = p.relative_to(sim_dir).as_posix()
        if p.is_file() and rel not in ("Dockerfile", ".dockerignore") and rel not in session_names:
            ctx[rel] = file_sha(p)
    env = {k: str(v) for k, v in (sim.get("environment") or {}).items()}
    session_env_keys = set(per.get("config_env", [])) | set(per.get("episode_env", []))
    service_env = {k: v for k, v in env.items() if k not in session_env_keys}
    resources = {k: sim.pop(k) for k in RESOURCE_KEYS if k in sim}
    build = dict(sim.pop("build", {}) or {})
    for k in COMPOSE_DROP:
        build.pop(k, None)
    vols = []
    for v in sim.pop("volumes", []) or []:
        if isinstance(v, str) and v.split(":")[0].startswith("./sim/"):
            continue                                       # per-seed mounts: per-session
        vols.append(re.sub(r"^rcb_[a-z0-9_]+_trusted:", "<trusted>:", v) if isinstance(v, str) else v)
    sim.pop("environment", None)
    toml = tomllib.loads((task / "task.toml").read_text())
    collect = [c for c in toml.get("verifier", {}).get("collect", []) if c.get("service") == "sim"]
    arts = sorted(a["source"] for a in toml.get("artifacts", []) if isinstance(a, dict) and a.get("service") == "sim")
    canon = {
        "dockerfile": _norm_dockerfile((sim_dir / "Dockerfile").read_text()),
        "context": ctx,
        "compose": {**{k: v for k, v in sim.items()}, "build": build, "volumes": vols, "environment": service_env},
        "collect": [{"command": c.get("command"), "timeout_sec": c.get("timeout_sec")} for c in collect],
        "artifacts": arts,
        "gpu_types": sorted(toml.get("environment", {}).get("gpu_types", []) or []),
    }
    files = {dst: name for dst, name in mounted.items()}
    for name in per.get("config_files", []):
        if (sim_dir / name).exists() and f"/srv/{name}" not in files:
            files[f"/srv/{name}"] = name
    config_files = {dst: name for dst, name in files.items() if name in per.get("config_files", []) and name not in per.get("seed_files", [])}
    seed_files = {dst: name for dst, name in files.items() if dst not in config_files}
    return {
        "canonical": canon,
        "service_digest": sha(canon),
        "config_env": {k: v for k, v in env.items() if k in per.get("config_env", [])},
        "episode_env": {k: v for k, v in env.items() if k in per.get("episode_env", [])},
        "service_env": service_env,
        "env": env,
        "config_files": config_files,
        "seed_files": seed_files,
        "resources": resources,
        "sim_dir": str(sim_dir),
    }


def config_key(service_digest: str, side: dict, task: Path) -> str:
    """Identifies a loaded scene: the service digest, the config env and the config files' hashes (not the seed)."""
    sim_dir = Path(side["sim_dir"])
    return sha({"service": service_digest, "env": side["config_env"],
                "files": {d: file_sha(sim_dir / n) for d, n in side["config_files"].items()}, "task": task.name})


def runtime_spec(spec: dict) -> dict:
    """The JSON the broker and sessiond read (services/<name>.toml's runtime part)."""
    return {"name": spec["name"], "version": spec.get("version"), "image": spec.get("image", {}),
            "resources": ((spec.get("per_session") or {}).get("resources") or {}).get("max", {}),
            "runtime": spec.get("runtime", {}), "reuse": spec.get("reuse", {}), "capacity": spec.get("capacity", {})}


def collapse_recipe(text: str, base_ref: str | None) -> str:
    """A task sim Dockerfile whose base recipe is inlined verbatim (`# >>> images/<x>/Dockerfile` ... `# <<<`) with the
    recipe replaced by FROM <the prebuilt base image> (what a registry cache hit on cache_from amounts to; podman's
    builder does not take a pulled image as layer cache)."""
    if not base_ref:
        return text
    out, skip = [], False
    for ln in text.splitlines():
        if re.match(r"#\s*>>>\s*images/.*/Dockerfile", ln.strip()):
            skip = True; out.append(f"FROM {base_ref}"); continue
        if re.match(r"#\s*<<<\s*images/.*/Dockerfile", ln.strip()):
            skip = False; continue
        if not skip:
            out.append(ln)
    return "\n".join(out) + "\n"


def cache_from(task: Path) -> str | None:
    compose = yaml.safe_load((task / "environment" / "docker-compose.yaml").read_text())
    cf = ((compose["services"]["sim"].get("build") or {}).get("cache_from") or [None])[0]
    return cf
