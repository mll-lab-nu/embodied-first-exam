"""The runner's side: start a broker, attach a copy of a task to it, drop a trial.

attach() changes a copy of a task directory so that its `sim` container leads to a session in a shared container (inside/proxy.py); when none opens, the
task's own server starts in it, as without us. Harbor then runs the copy as any other task. The agent finds the service at the same address, and the task's own
collect hook and verifier decide. What the broker needs of the task is written to <state>/trials/<trial id>/ and <state>/specs/."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import yaml

from . import broker, store
from . import task as reader
from .inside import uds

INSIDE = Path(__file__).resolve().parent / "inside"
LEVELS = ("imports", "start")
BROKER_GONE = (OSError, http.client.HTTPException)      # what uds.call raises when the broker does not answer


class CannotShare(Exception):
    """This task keeps its own container (the message says why). The copy is unchanged."""


def sha(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def engine_here() -> str:
    return os.environ.get("SIMSHARE_ENGINE") or ("podman" if shutil.which("podman") else "docker")


def broker_up(state: Path) -> bool:
    try:
        return uds.call(str(state / "broker.sock"), "GET", "/v1/state", timeout=10)[0] == 200
    except BROKER_GONE:
        return False


def up(state: Path, engine: str = "", *, gpu: str = "", cpus: str = "", lease_s: str = "") -> int:
    """The pid of the broker started here, 0 when one answered already. Several processes may call it at once."""
    uds.private_dir(state)
    more = [x for k, v in (("--gpu", gpu), ("--cpus", cpus), ("--lease-idle", lease_s), ("--lease-max", lease_s)) if v for x in (k, str(v))]
    with open(state / "up.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if broker_up(state):
            return 0
        with open(state / "broker.log", "ab") as log:
            p = subprocess.Popen([sys.executable, str(INSIDE.parent), "broker", "--state", str(state), "--engine", engine or engine_here(), *more],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, cwd="/")
        for _ in range(300):
            if broker_up(state):
                return p.pid
            if p.poll() is not None:
                break
            time.sleep(0.1)
    raise RuntimeError(f"the broker did not start: {state}/broker.log")


def _trial_dir(state: Path, trial_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", trial_id):
        raise ValueError(f"not a trial id: {trial_id!r}")
    return state / "trials" / trial_id


@contextlib.contextmanager
def _locked(trial: Path):
    """Serialize attach/drop for one directory generation, including the broker round trip."""
    try:
        fd = os.open(trial, os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        yield False
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            current = os.path.samestat(os.fstat(fd), trial.lstat())
        except FileNotFoundError:
            current = False
        yield current
    finally:
        os.close(fd)


def drop(state: Path, trial_id: str, *, keep: bool = False) -> None:
    """An older broker may acknowledge DELETE without closing pool claims. Keep unresolved mounts."""
    trial = _trial_dir(state, trial_id)
    with _locked(trial) as current:
        if not current:
            return
        try:
            code, reply = uds.call(str(state / "broker.sock"), "DELETE", f"/v1/leases/{trial_id}", timeout=150)
        except BROKER_GONE:
            code, reply = (503 if (state / "broker.sock").exists() else 404), {}
        released = code == 200 and reply.get("released")
        unleased = code == 404 and not (trial / "ctl.sock").exists()
        if not (released or unleased):
            print(f"[simshare] retaining {trial_id}: lease release unconfirmed ({code})", file=sys.stderr)
            return
        if not keep:
            shutil.rmtree(trial)


def snapshot(copy: Path) -> dict[Path, bytes]:
    """The files attach() rewrites; restore() makes the copy as it was."""
    return {p: p.read_bytes() for p in (copy / "environment" / "docker-compose.yaml", copy / "task.toml")}


def restore(snap: dict[Path, bytes]) -> None:
    for p, data in snap.items():
        if p.read_bytes() != data:                       # an untouched file keeps its mtime
            p.write_bytes(data)


def session_of(task: Path, state: Path, tdir: Path, reuse: str = "", plugin: dict | None = None,
               files: Callable[[str, Path], bool] | None = None) -> dict:
    """What a session of this task needs. Writes its environment's runtime spec (state/specs/env-*.json), finds or builds the image, lays the
    task's own files out under tdir/cfg/layer."""
    images = state / "images.json"                       # optional: {image named in a Dockerfile: image or directory here}
    try:
        t = reader.read_task(task)
        if len(t.records) > 1:
            raise reader.Unsupported(f"records in more than one directory: {t.records}")
        records = (t.records or ("/data",))[0]             # /out where /data is the simulator's data set
        if len(t.collect) > 1:
            raise reader.Unsupported("more than one collect command for sim")
        st = store.Store(state, engine_here(), json.loads(images.read_text()) if images.is_file() else None, files)
        image, layer = st.image(t.environment, t.prebuilt), st.layer(t)
        command = t.command or st.command(image)
        if plugin and layer and any(p.parts[0] != "srv" for p in (f.relative_to(layer) for f in layer.rglob("*") if f.is_file())):
            raise reader.Unsupported("a plugin needs all of the task's own files in /srv")
    except (reader.Unsupported, RuntimeError, OSError, KeyError) as exc:
        raise CannotShare(f"{task.name}: {exc}") from exc
    sim = reader.tomllib.loads((task / "task.toml").read_text())
    svc = yaml.safe_load((task / "environment" / "docker-compose.yaml").read_text())["services"]["sim"]
    caps = {"cpus": t.cpus, "memory_gb": (t.memory_mb or 0) / 1024, "pids": int(svc.get("pids_limit") or 0)}
    name = f"env-{t.environment.key}-{sha([caps, t.image_entry])[7:13]}"
    spec = {"name": name, "version": "0", "service_digest": f"env:{t.environment.key}", "image": {"ref": image}, "resources": caps,
            "runtime": {"private": True, "gpu": t.environment.gpu, "image_entry": t.image_entry, "mounts": [list(m) for m in t.environment.mounts], "python": "python",
                        "data_dir": records},
            "reuse": {"level": "none"},
            "capacity": {"max_workers": int(os.environ.get("SIMSHARE_SESSIONS") or 8), "idle_workers": 1,
                         **({"keep_starts": int(os.environ.get("SIMSHARE_STARTS") or 4),
                             "keep_mb": int(os.environ.get("SIMSHARE_STARTS_MB") or 4096)} if reuse else {})}}
    if plugin:
        spec["runtime"]["shm_mb"] = t.shm_mb             # its worker has one /dev/shm for all of its sessions
        name = with_plugin(spec, plugin)
    (state / "specs").mkdir(parents=True, exist_ok=True)
    tmp = state / "specs" / f"{name}.json.{os.getpid()}-{tdir.name}"
    tmp.write_text(json.dumps(spec, indent=1))
    tmp.rename(state / "specs" / f"{name}.json")
    if layer:
        shutil.copytree(layer, tdir / "cfg" / "layer", symlinks=True)
    out = {"spec": name, "service_digest": spec["service_digest"], "config_key": sha([spec["service_digest"], task.name]), "env": t.env,
           "seed": sim.get("metadata", {}).get("instance_seed"), "layers": ["layer"] if layer else [], "command": command, "cwd": t.cwd,
           "restart_max": t.restarts, "shm_mb": t.shm_mb, "scratch": list(t.scratch), "tmpfs": list(t.tmpfs), "binds": {dst: src for src, dst in t.binds},
           "collect": t.collect[0]["command"] if t.collect else "true", "records": records}
    if reuse:
        key = [t.environment.key, layer.name if layer else "", t.env, command, t.cwd, t.shm_mb, list(t.scratch), [list(b) for b in t.binds]]
        out.update(reuse=reuse, start_key=sha(key)[7:39])
    return out


def with_plugin(spec: dict, plugin: dict) -> str:
    """A plugin's worker keeps the simulator in its own process (README.md, "Plugins"). plugin: {path, level: seed | config, max_sessions,
    processes (how many at most, SIMSHARE_SESSIONS), keep_s (how long an unused one stays, 900), wait_s (how long a session waits for a place,
    60), and more keys for `runtime` (env, cache_volume, cache_dirs, shm_gb)}. Returns the spec's new name."""
    path = Path(plugin["path"]).resolve()
    spec["name"] += "-" + sha([path.read_text(), {k: v for k, v in plugin.items() if k != "path"}])[7:13]
    spec["reuse"] = {"level": plugin.get("level", "config"), "plugin": f"/simshare/plugin/{path.name}", "purge_roots": ["/srv/"],
                     "max_sessions": int(plugin.get("max_sessions", 12))}
    spec["runtime"].update({k: v for k, v in plugin.items() if k in ("env", "cache_volume", "cache_dirs", "shm_gb")}, plugin=str(path))
    cap = spec["capacity"]
    cap["max_workers"] = int(plugin.get("processes") or cap["max_workers"])
    if plugin.get("keep_s"):
        cap["idle_ttl_s"] = cap["inst_idle_s"] = float(plugin["keep_s"])
    if plugin.get("wait_s"):
        cap["full_wait_s"] = float(plugin["wait_s"])
    return spec["name"]


def attach(copy: Path, state: Path, trial_id: str, *, task: Path | None = None, lease: bool = True, pool: bool = False, reuse: str = "",
           plugin: dict | None = None, files: Callable[[str, Path], bool] | None = None) -> dict:
    """Attach a copy of a task. CannotShare: it stays as it was and runs in its own container.

    task: the task the copy was made from, when the copy's own `sim` was changed (it is replaced anyway). pool: every run of the copy claims a
    session of its own. reuse: "" a new simulator process per session, or a level of README.md, "Processes that stay open". files: see store.py."""
    if reuse not in ("", "0", *LEVELS):
        raise ValueError(f"reuse={reuse!r}: expected one of {LEVELS}")
    copy, src = copy.resolve(), Path(task or copy).resolve()
    tdir = _trial_dir(state, trial_id)
    uds.private_dir(state)
    tdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _locked(tdir) as current:
        if not current or (tdir / "ctl.sock").exists():
            raise CannotShare(f"trial {trial_id} already leased or being dropped")
        tdir.chmod(0o700)
        for child in tdir.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        (tdir / "cfg").mkdir()
        (tdir / "proxy").mkdir()
        (tdir / "own").mkdir()       # the proxy writes fallback reasons here as container root
        if not pool:
            (tdir / "data").mkdir()
            (tdir / "ctl").mkdir()
        own = session_of(src, state, tdir, "" if reuse == "0" else reuse, plugin, files)
        toml = reader.tomllib.loads((copy / "task.toml").read_text())
        collect = [c for c in toml.get("verifier", {}).get("collect", []) if c.get("service") == "sim"]
        hook_s = float(collect[0].get("timeout_sec", 3600)) if collect else 3600.0
        session = {**own, "task": copy.name, "open_timeout_s": float(own["env"].get("RCB_STARTUP_TIMEOUT_S") or 1800), "pool": pool}
        (tdir / "session.json").write_text(json.dumps(session, indent=1))
        (tdir / "proxy" / "run.sh").write_text(RUN)
        (tdir / "proxy" / "own.sh").write_text(own["collect"] + "\n")
        (tdir / "proxy" / "finalize.sh").write_text(FINALIZE.format(s=f"{max(60.0, hook_s - 60):.0f}"))
        out = {"trial_dir": str(tdir), "session": session}
        if lease:                            # the lease first: a refused lease leaves the copy unchanged
            code, r = uds.call(str(state / "broker.sock"), "POST", "/v1/leases", {"trial_id": trial_id, "spec": own["spec"], "pool": pool})
            if code >= 300:
                raise CannotShare(f"{src.name}: lease refused: {r}")
            out["lease"] = r
        out["proxy"] = _rewrite(copy, tdir, own, collect, pool, session["open_timeout_s"])
        return out


# What the trial's `sim` container runs in place of the task's command, with that command as its arguments. A container without a usable Python runs it at once.
RUN = """#!/bin/sh
p=$(command -v python3 || command -v python)
if [ -n "$p" ] && "$p" -I -c 'import asyncio, http.client, json' 2>/dev/null; then exec "$p" -I /simshare/code/proxy.py run "$@"; fi
exec "$@"
"""
FINALIZE = """#!/bin/sh
p=$(command -v python3 || command -v python)
if [ -n "$p" ] && "$p" -I -c 'import asyncio, http.client, json' 2>/dev/null; then
  "$p" -I /simshare/code/proxy.py finalize {s}; rc=$?
  [ $rc -ne 77 ] && exit $rc
  sh /simshare/trial/proxy/own.sh; rc=$?
  "$p" -I /simshare/code/proxy.py own-record
  exit $rc
fi
exec sh /simshare/trial/proxy/own.sh
"""


def _words(v: str | list | None) -> list[str]:
    return shlex.split(v) if isinstance(v, str) else [str(x) for x in v or []]


def _seconds(v: str | None) -> float:
    """A compose duration, such as 1m30s."""
    unit = {"h": 3600, "m": 60, "s": 1, "ms": 0.001, "us": 1e-6, "ns": 1e-9}
    return sum(float(n) * unit[u] for n, u in re.findall(r"([\d.]+)(ms|us|ns|h|m|s)", v or ""))


def _rewrite(copy: Path, tdir: Path, own: dict, collect: list, pool: bool, open_s: float) -> dict:
    """The copy's `sim` stays the task's own service, but proxy.py comes first; its collect hook is ours, and env_session.json is one more artifact.
    Returns what the proxy alone needs, to run it in a container of another image."""
    cpath = copy / "environment" / "docker-compose.yaml"
    compose = yaml.safe_load(cpath.read_text())
    sim, records = compose["services"]["sim"], own["records"]
    wrap = ["sh", "/simshare/trial/proxy/run.sh"]
    if sim.get("entrypoint") is not None:
        sim["entrypoint"] = wrap + _words(sim["entrypoint"])
    elif sim.get("command") is not None:                 # the image's own ENTRYPOINT still comes before it
        sim["command"] = wrap + _words(sim["command"])
    else:
        sim["entrypoint"] = wrap + [x.replace("$", "$$") for x in own["command"]]
    env = {"SIMSHARE_START_S": f"{open_s + 900:.0f}", **({"SIMSHARE_POOL": "1"} if pool else {}), **({"SIMSHARE_RECORDS": records} if records != "/data" else {})}
    if isinstance(sim.get("environment"), list):
        sim["environment"] = sim["environment"] + [f"{k}={v}" for k, v in env.items()]
    else:
        sim["environment"] = {**(sim.get("environment") or {}), **env}
    mounts = [f"{tdir}:/simshare/trial", f"{broker.kept_copy(str(tdir.parents[1]), str(INSIDE))}:/simshare/code:ro"]
    sim["volumes"] = [*(sim.get("volumes") or []), *mounts]
    if (sim.get("healthcheck") or {}).get("test"):       # a runner may wait for it: a session that does not open costs time before the own server starts
        sim["healthcheck"]["start_period"] = f"{_seconds(sim['healthcheck'].get('start_period')) + open_s + 60:.0f}s"
    if broker.selinux_enforcing() and "label=disable" not in (sim.get("security_opt") or []):
        sim["security_opt"] = [*(sim.get("security_opt") or []), "label=disable"]
    cpath.write_text(yaml.safe_dump(compose, sort_keys=False))
    t = (copy / "task.toml").read_text()
    hook = 'command = "sh /simshare/trial/proxy/finalize.sh"'
    if collect:                                          # the hook's own text runs in the session, or in own.sh
        line = next(ln for ln in t.splitlines() if ln.startswith("command") and reader.tomllib.loads(ln)["command"] == collect[0]["command"])
        t = t.replace(line, hook, 1)
    else:
        t = t.rstrip("\n") + f'\n\n[[verifier.collect]]\nservice = "sim"\n{hook}\ntimeout_sec = 3600\n'
    if f"{records}/env_session.json" not in t:
        t = t.replace('artifacts = [', f'artifacts = [{{ source = "{records}/env_session.json", service = "sim" }}, ', 1)
    (copy / "task.toml").write_text(t)
    return {"volumes": mounts, "environment": env, "command": ["python3", "/simshare/code/proxy.py", "serve"], "finalize": ["sh", "/simshare/trial/proxy/finalize.sh"]}


def fell_back(state: Path, trial_id: str) -> list[str]:
    """Why containers of this trial (a pool: of its runs) took the task's own server after all. To ask before drop()."""
    return [json.loads(f.read_text()).get("reason", "") for f in sorted((state / "trials" / trial_id / "own").glob("*.json"))]
