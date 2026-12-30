#!/usr/bin/env python3
"""Shared environment services, runner side (embodied_first_exam/shared_sim/, docs in its README.md).

  shared_sim.py digest <task dir> [--spec NAME]     the task's service digest and per-session split
  shared_sim.py classes [--suite S]                 standard/realtime tasks grouped by service digest (default split)
  shared_sim.py check                               every task mapped in services/index.toml hashes to its spec
  shared_sim.py spec-json NAME --state DIR          write the runtime spec the broker reads (<state>/specs/NAME.json)
  shared_sim.py attach <stamped copy> --state DIR --trial-id ID [--spec NAME] [--proxy-image IMG]
        rewrite the copy's `sim` service into the per-trial proxy and take a lease from efe-simd. Only for tasks whose
        spec is enabled in services/index.toml (or --spec given). Run after task_seed.py materialize and
        set_agent_egress.py, on the runner's copy; never on a task in tasks/.
        --pool: the copy is run K times by one Harbor job: every attempt's proxy claims its own session (pool lease)
  shared_sim.py attach-dir <dir of copies> --state DIR --job NAME
        attach --pool every standard task copy in <dir> whose spec is enabled (others stay per-trial); prints a JSON
        summary; exit 3 and every copy as it was when the broker does not answer or an attachment fails
  shared_sim.py order <task name>...                the names grouped by service class and scene (ORDER=by-scene)
  shared_sim.py hint --state DIR <task name>...      prefetch: prewarm a worker of each name's service (no wait)

EFE_SHARED_SIM=1 is the runner's switch (scripts/efe.py --shared-sim, run_agent_batch.sh); without it nothing here is
called. A spec is used when services/index.toml enables it or EFE_SHARED_SIM_SPECS (comma-separated names) lists it.
`any` in EFE_SHARED_SIM_SPECS (or --spec any): every other standard and realtime task too, without a spec file. Its sim
Dockerfile and compose service are read as they are (task.py); tasks with the same environment share a container, every
session has a process and a root of its own.
The broker's state dir: --state, else EFE_SIMD_STATE."""
from __future__ import annotations
import argparse, http.client, json, os, re, shutil, sys, tomllib
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "embodied_first_exam" / "shared_sim"), str(REPO / "scripts")]
import spec as S  # noqa: E402
import store  # noqa: E402
import task as T  # noqa: E402
import uds  # noqa: E402
import yaml  # noqa: E402

PROXY_IMAGE = os.environ.get("EFE_PROXY_IMAGE", "docker.io/library/python:3.12-slim")


def _interp(v: str) -> str:
    """compose's ${VAR:-default} (the default also when VAR is set but empty) / ${VAR} with the runner's environment."""
    return re.sub(r"\$\{(\w+)(?::-([^}]*))?\}", lambda m: os.environ.get(m.group(1)) or m.group(2) or "", str(v))


def per_session(spec: dict | None) -> dict:
    return (spec or {}).get("per_session") or S.DEFAULT_PER_SESSION


def cmd_digest(a) -> int:
    task = Path(a.task).resolve()
    spec = S.load_spec(a.spec) if a.spec else (S.spec_for_task(task) or (None, None))[1]
    side = S.task_sim_side(task, per_session(spec))
    out = {k: side[k] for k in ("service_digest", "config_env", "episode_env", "config_files", "seed_files", "resources")}
    out["config_key"] = S.config_key(side["service_digest"], side, task)
    if spec:
        out["spec"] = spec["name"]; out["spec_digest"] = spec.get("service_digest"); out["match"] = spec.get("service_digest") == side["service_digest"]
    print(json.dumps(out, indent=1))
    return 0


def _std_tasks(suite: str | None):
    for b in sorted((REPO / "tasks").iterdir()):
        if not b.is_dir() or (suite and b.name != suite):
            continue
        for t in sorted(b.iterdir()):
            if t.name.endswith(("-standard", "-realtime")) and (t / "environment" / "sim").is_dir():
                yield t


def cmd_classes(a) -> int:
    groups = defaultdict(list); skipped = []
    for t in _std_tasks(a.suite):
        try:
            compose = yaml.safe_load((t / "environment" / "docker-compose.yaml").read_text())
            extra = sorted(set(compose["services"]) - {"main", "sim", "rcb_monitor"})
            if extra:
                skipped.append((t.name, f"extra services {extra}")); continue
            side = S.task_sim_side(t, S.DEFAULT_PER_SESSION)
            groups[side["service_digest"]].append(t.name)
        except Exception as exc:  # noqa: BLE001
            skipped.append((t.name, repr(exc)[:120]))
    rows = sorted(groups.items(), key=lambda kv: -len(kv[1]))
    n = sum(len(v) for v in groups.values())
    print(f"{n} tasks in {len(rows)} service classes (default per-session split); {len(skipped)} not classed")
    for d, ts in rows[: a.top]:
        print(f"{len(ts):4d}  {d[:23]}  {ts[0]}{' ... ' + ts[-1] if len(ts) > 1 else ''}")
    if a.json:
        json.dump({"classes": {d: ts for d, ts in rows}, "skipped": skipped}, open(a.json, "w"), indent=1)
    return 0


def cmd_check(a) -> int:
    bad = 0
    for ent in S.load_index():
        spec = S.load_spec(ent["spec"].split("@")[0])
        for t in _std_tasks(None):
            if not S.matches(ent, t.name):
                continue
            side = S.task_sim_side(t, per_session(spec))
            if side["service_digest"] != spec.get("service_digest"):
                bad += 1; print(f"MISMATCH {t.name}: {side['service_digest'][:23]} != spec {str(spec.get('service_digest'))[:23]}")
    print("ok" if not bad else f"{bad} mismatches")
    return 1 if bad else 0


def cmd_spec_json(a) -> int:
    d = Path(a.state) / "specs"; d.mkdir(parents=True, exist_ok=True)
    rs = S.runtime_spec(S.load_spec(a.name))
    if a.image:
        rs["image"]["ref"] = a.image
    (d / f"{a.name}.json").write_text(json.dumps(rs, indent=1))
    print(d / f"{a.name}.json")
    return 0


def cmd_build(a) -> int:
    """The service image: the reference task's sim Dockerfile (base recipe + shared files, COPY --from pins) without
    its per-task `COPY . /srv/` (per-session files are bound per worker by sessiond)."""
    import subprocess
    spec = S.load_spec(a.name)
    ref = next(iter(sorted((REPO / "tasks").glob(f"*/{spec['image']['reference_task']}"))))
    text = S.collapse_recipe((ref / "environment" / "sim" / "Dockerfile").read_text(), S.cache_from(ref))
    lines = [ln for ln in text.splitlines() if ln.strip() != "COPY . /srv/"]
    ctx = Path(a.out or f"/tmp/efe-svc-build-{a.name}"); ctx.mkdir(parents=True, exist_ok=True)
    (ctx / "Dockerfile").write_text("\n".join(lines) + f"\nLABEL org.efe.service={spec['name']} org.efe.service_digest={spec.get('service_digest', '')}\n")
    tag = spec["image"].get("ref") or f"localhost/efe-svc:{spec['name']}-{spec.get('version')}"
    print(f"build context {ctx} -> {tag}")
    if a.engine:
        return subprocess.call([a.engine, "build", "-t", tag, str(ctx)])
    return 0


ANY = {"name": "any"}


def any_session(task: Path, state: Path, tdir: Path) -> dict:
    """The session of a task without a spec file: writes its environment's runtime spec (state/specs/env-*.json), builds or
    finds the image, lays the task's own files out under tdir/cfg/layer. SystemExit: the task keeps its own container."""
    images = state / "images.json"                       # optional: {image named in a Dockerfile: image or directory here}
    try:
        t = T.read_task(task)
        if len(t.records) > 1:
            raise T.Unsupported(f"records in more than one directory: {t.records}")
        records = (t.records or ("/data",))[0]             # /out where /data is the simulator's data set
        if len(t.collect) > 1:
            raise T.Unsupported("more than one collect command for sim")
        st = store.Store(state, os.environ.get("EFE_CONTAINER_ENGINE") or ("podman" if shutil.which("podman") else "docker"),
                         json.loads(images.read_text()) if images.is_file() else None, REPO)
        image, layer = st.image(t.environment), st.layer(t)
        command = t.command or st.command(image)
    except (T.Unsupported, RuntimeError, OSError, KeyError) as exc:
        raise SystemExit(f"{task.name}: {exc}")
    sim = tomllib.loads((task / "task.toml").read_text())
    svc = yaml.safe_load((task / "environment" / "docker-compose.yaml").read_text())["services"]["sim"]
    caps = {"cpus": t.cpus, "memory_gb": (t.memory_mb or 0) / 1024, "pids": int(svc.get("pids_limit") or 0)}
    name = f"env-{t.environment.key}-{S.sha(caps)[7:13]}"
    (state / "specs").mkdir(parents=True, exist_ok=True)
    spec = {"name": name, "version": "0", "service_digest": f"env:{t.environment.key}", "image": {"ref": image}, "resources": caps,
            "runtime": {"private": True, "gpu": t.environment.gpu, "mounts": [list(m) for m in t.environment.mounts], "python": "python",
                        "data_dir": records},
            "reuse": {"level": "none"}, "capacity": {"max_workers": int(os.environ.get("EFE_SHARED_SIM_SESSIONS") or 8), "idle_workers": 1}}
    tmp = state / "specs" / f"{name}.json.{os.getpid()}-{tdir.name}"
    tmp.write_text(json.dumps(spec, indent=1)); tmp.rename(state / "specs" / f"{name}.json")
    if layer:
        shutil.copytree(layer, tdir / "cfg" / "layer", symlinks=True)
    return {"spec": name, "service_digest": spec["service_digest"], "config_key": S.sha([spec["service_digest"], task.name]), "env": t.env,
            "files": {}, "seed": sim.get("metadata", {}).get("instance_seed"), "layers": ["layer"] if layer else [], "command": command, "cwd": t.cwd,
            "restart_max": t.restarts, "shm_mb": t.shm_mb, "scratch": list(t.scratch), "binds": {dst: src for src, dst in t.binds},
            "collect": t.collect[0]["command"] if t.collect else "true", "records": records}


def enabled_spec(task: Path) -> dict | None:
    """The task's spec when the shared path applies: a standard task (realtime stays per-trial) mapped by
    services/index.toml to a spec that is enabled there or listed in EFE_SHARED_SIM_SPECS."""
    extra = {x.strip() for x in os.environ.get("EFE_SHARED_SIM_SPECS", "").split(",") if x.strip()}
    found = S.spec_for_task(task) if task.name.endswith("-standard") else None
    if found and (found[0].get("enabled") or found[1]["name"] in extra):
        return found[1]
    return ANY if "any" in extra and task.name.endswith(("-standard", "-realtime")) else None


BROKER_GONE = (OSError, http.client.HTTPException)      # what uds.call raises when the broker does not answer


def snapshot(copy: Path) -> dict[Path, bytes]:
    """The files attach() rewrites; restore() makes the copy per-trial again."""
    return {p: p.read_bytes() for p in (copy / "environment" / "docker-compose.yaml", copy / "task.toml")}


def restore(snap: dict[Path, bytes]) -> None:
    for p, data in snap.items():
        if p.read_bytes() != data:                       # an untouched file keeps its (stamped) mtime
            p.write_bytes(data)


def attach(copy: Path, state: Path, trial_id: str, spec_name: str | None = None, proxy_image: str = PROXY_IMAGE,
           lease: bool = True, pool: bool = False, task: Path | None = None) -> dict:
    """`task`: the task the copy was made from, when the copy's `sim` was changed for this host's engine (scripts/efe.py
    podman_copies): the service digest and the session are the task's, and the changed `sim` is replaced anyway."""
    copy = copy.resolve()
    if spec_name:
        spec = ANY if spec_name == "any" else S.load_spec(spec_name)
    else:
        spec = enabled_spec(copy)
        if spec is None:
            raise SystemExit(f"{copy.name}: no enabled spec in services/index.toml; leaving the per-trial task")
    any_ = spec is ANY or spec["name"] == "any"
    side = {} if any_ else S.task_sim_side(Path(task or copy).resolve(), per_session(spec))
    if not any_ and spec.get("service_digest") and spec["service_digest"] != side["service_digest"]:
        raise SystemExit(f"{copy.name}: service digest {side['service_digest'][:23]} != spec {spec['service_digest'][:23]}")
    toml = tomllib.loads((copy / "task.toml").read_text())
    tdir = state / "trials" / trial_id
    if tdir.exists():
        shutil.rmtree(tdir)
    (tdir / "cfg").mkdir(parents=True); (tdir / "proxy").mkdir()
    if not pool:
        (tdir / "data").mkdir(); (tdir / "ctl").mkdir()
    if any_:
        own = any_session(Path(task or copy).resolve(), state, tdir)
        env = own["env"]; spec = {"name": own["spec"]}
    else:
        sim_dir = Path(side["sim_dir"])
        files = {}
        for dst, name in {**side["config_files"], **side["seed_files"]}.items():
            if (sim_dir / name).exists():
                shutil.copy2(sim_dir / name, tdir / "cfg" / name); files[dst] = name
        env = {k: _interp(v) for k, v in side["env"].items()}
        own = {"spec": spec["name"], "service_digest": side["service_digest"],
               "config_key": S.config_key(side["service_digest"], side, copy), "env": env, "files": files,
               "seed": toml.get("metadata", {}).get("instance_seed")}
    collect = [c for c in toml.get("verifier", {}).get("collect", []) if c.get("service") == "sim"]
    hook_s = float(collect[0].get("timeout_sec", 3600)) if collect else 3600.0
    session = {**own, "task": copy.name,
               "open_timeout_s": float(env.get("RCB_STARTUP_TIMEOUT_S") or 1800), "pool": pool}
    (tdir / "session.json").write_text(json.dumps(session, indent=1))
    fin = tdir / "proxy" / "finalize.sh"
    fin.write_text(f"#!/bin/sh\nexec python3 /opt/efe-proxy/proxy.py finalize {max(60.0, hook_s - 60):.0f}\n"); fin.chmod(0o755)
    out = {"trial_dir": str(tdir), "session": session}
    records = own.get("records", "/data")                  # where Harbor collects the sim's files
    if lease:                            # the lease first: a refused lease leaves the copy unchanged (per-trial)
        code, r = uds.call(str(state / "broker.sock"), "POST", "/v1/leases", {"trial_id": trial_id, "spec": spec["name"], "pool": pool})
        if code >= 300:
            raise SystemExit(f"lease refused: {r}")
        out["lease"] = r
    # the copy's compose: `sim` becomes the proxy (same name, same netns arrangement, same collect hook path)
    cpath = copy / "environment" / "docker-compose.yaml"
    compose = yaml.safe_load(cpath.read_text())
    old = compose["services"]["sim"]
    compose["services"]["sim"] = {
        "image": proxy_image, "command": ["python3", "/opt/efe-proxy/proxy.py"], "restart": "on-failure:3",
        "working_dir": "/tmp", "cpus": 1, "mem_limit": "512m", "pids_limit": 128,
        "volumes": [f"{tdir}:/efe", *([] if pool else [f"{tdir / 'data'}:{records}"]),
                    f"{REPO / 'embodied_first_exam' / 'shared_sim'}:/opt/efe-proxy:ro", f"{fin}:/srv/finalize.sh:ro"],
        **({"environment": e} if (e := {**({"EFE_POOL": "1"} if pool else {}), **({"EFE_PROXY_DATA": records} if records != "/data" else {})}) else {}),
        **{k: old[k] for k in ("networks", "network_mode", "hostname") if k in old},
    }
    cpath.write_text(yaml.safe_dump(compose, sort_keys=False))
    t = (copy / "task.toml").read_text()
    if any_ and collect and collect[0]["command"] != "sh /srv/finalize.sh":      # the hook's own text runs in the session
        old_line = next(ln for ln in t.splitlines() if ln.startswith("command") and tomllib.loads(ln)["command"] == collect[0]["command"])
        t = t.replace(old_line, 'command = "sh /srv/finalize.sh"', 1); (copy / "task.toml").write_text(t)
    if f"{records}/env_session.json" not in t:
        t = t.replace('artifacts = [', f'artifacts = [{{ source = "{records}/env_session.json", service = "sim" }}, ', 1)
        (copy / "task.toml").write_text(t)
    return out


def _state(a) -> Path:
    st = a.state or os.environ.get("EFE_SIMD_STATE")
    if not st:
        raise SystemExit("--state or EFE_SIMD_STATE: the broker's state dir")
    return Path(st).resolve()


def broker_up(state: Path) -> bool:
    try:
        return uds.call(str(state / "broker.sock"), "GET", "/v1/state", timeout=10)[0] == 200
    except BROKER_GONE:
        return False


def cmd_attach(a) -> int:
    print(json.dumps(attach(Path(a.copy), _state(a), a.trial_id, a.spec, a.proxy_image, not a.no_lease, a.pool), indent=1))
    return 0


def attach_dir(d: Path, state: Path, job: str, proxy_image: str = PROXY_IMAGE) -> dict:
    """attach --pool every standard copy under d (direct children with task.toml) whose spec is enabled. All or nothing
    when the broker goes away meanwhile (or on any other error): every copy is per-trial again and the error is raised."""
    out = {"attached": {}, "per_trial": {}}
    snaps: list[dict[Path, bytes]] = []
    try:
        _attach_dir(d, state, job, proxy_image, out, snaps)
    except BaseException:
        for snap in snaps:
            restore(snap)
        raise
    return out


def _attach_dir(d: Path, state: Path, job: str, proxy_image: str, out: dict, snaps: list) -> None:
    for t in sorted(p for p in d.iterdir() if (p / "task.toml").is_file()):
        spec = enabled_spec(t)
        if spec is None:
            out["per_trial"][t.name] = "no enabled spec" if t.name.endswith("-standard") else "not standard"
            continue
        side = {} if spec is ANY else S.task_sim_side(t, per_session(spec))
        if spec.get("service_digest") and spec["service_digest"] != side["service_digest"]:
            out["per_trial"][t.name] = "service digest differs from the spec (spec out of date): per-trial"
            continue
        tid = re.sub(r"[^A-Za-z0-9._-]", "_", f"{job}--{t.name}")[:180]
        snaps.append(snapshot(t))
        try:
            r = attach(t, state, tid, spec["name"], proxy_image, True, True)
        except SystemExit as exc:                        # the broker refused this one: only it stays per-trial
            restore(snaps.pop()); out["per_trial"][t.name] = str(exc)
            continue
        out["attached"][t.name] = {"trial_id": tid, "spec": spec["name"], "config_key": r["session"]["config_key"][:19]}


def cmd_attach_dir(a) -> int:
    state = _state(a)
    if not broker_up(state):
        print(json.dumps({"error": f"efe-simd does not answer on {state}/broker.sock: every task stays per-trial"}))
        return 3
    try:
        out = attach_dir(Path(a.dir), state, a.job, a.proxy_image)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"attaching failed ({exc!r}): every task stays per-trial"}))
        return 3
    print(json.dumps(out, indent=1))
    return 0


def _repo_task(name: str) -> Path | None:
    try:
        import task_conventions as tc
        return tc.task_dir(name)
    except Exception:  # noqa: BLE001
        return None


def cmd_order(a) -> int:
    """Task names (or bases: <base>-standard is looked up) grouped by service class, then scene (config_key); names
    without a mapped service keep their order, after the rest."""
    def key(item):
        i, n = item
        t = _repo_task(n if n.endswith(("-standard", "-privileged", "-realtime")) else n + "-standard")
        found = S.spec_for_task(t) if t is not None and t.exists() else None
        if not found:
            return (1, "", "", i)
        spec = found[1]
        side = S.task_sim_side(t, per_session(spec))
        return (0, spec["name"], S.config_key(side["service_digest"], side, t), i)
    print("\n".join(n for _, n in sorted(enumerate(a.names), key=key)))
    return 0


def cmd_hint(a) -> int:
    """Prefetch: one prewarmed worker for each named task's service (the broker boots the instance if needed)."""
    state = _state(a)
    names = set()
    for n in a.names:
        t = _repo_task(n if n.endswith("-standard") else n + "-standard")
        spec = enabled_spec(t) if t is not None and t.exists() else None
        if spec:
            names.add(spec["name"])
    for name in sorted(names):
        try:
            print(name, uds.call(str(state / "broker.sock"), "POST", f"/v1/specs/{name}/prewarm", {"n": 1, "wait": False}, timeout=30))
        except BROKER_GONE as exc:
            print(name, f"broker: {exc!r}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("digest"); p.add_argument("task"); p.add_argument("--spec"); p.set_defaults(f=cmd_digest)
    p = sp.add_parser("classes"); p.add_argument("--suite"); p.add_argument("--top", type=int, default=40); p.add_argument("--json")
    p.set_defaults(f=cmd_classes)
    p = sp.add_parser("check"); p.set_defaults(f=cmd_check)
    p = sp.add_parser("spec-json"); p.add_argument("name"); p.add_argument("--state", required=True); p.add_argument("--image")
    p.set_defaults(f=cmd_spec_json)
    p = sp.add_parser("build"); p.add_argument("name"); p.add_argument("--engine", default=""); p.add_argument("--out")
    p.set_defaults(f=cmd_build)
    p = sp.add_parser("attach"); p.add_argument("copy"); p.add_argument("--state", required=True); p.add_argument("--trial-id", required=True)
    p.add_argument("--spec"); p.add_argument("--proxy-image", default=PROXY_IMAGE); p.add_argument("--no-lease", action="store_true")
    p.add_argument("--pool", action="store_true")
    p.set_defaults(f=cmd_attach)
    p = sp.add_parser("attach-dir"); p.add_argument("dir"); p.add_argument("--state"); p.add_argument("--job", required=True)
    p.add_argument("--proxy-image", default=PROXY_IMAGE); p.set_defaults(f=cmd_attach_dir)
    p = sp.add_parser("order"); p.add_argument("names", nargs="+"); p.set_defaults(f=cmd_order)
    p = sp.add_parser("hint"); p.add_argument("names", nargs="+"); p.add_argument("--state"); p.set_defaults(f=cmd_hint)
    a = ap.parse_args()
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
