"""Read a Harbor task directory and say how its `sim` service runs in a shared container.

A task's `environment/sim/Dockerfile` has two parts. Everything up to its last RUN makes the *environment*: the simulator
and its libraries. What follows only copies the task's own files. Tasks whose first parts are equal share one
image and one container; the second part becomes a read-only layer of the session."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import posixpath
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

try:
    import tomllib
except ImportError:                 # Python 3.10
    import tomli as tomllib

KNOWN = {"build", "command", "environment", "volumes", "restart", "working_dir", "cpus", "mem_limit", "pids_limit", "shm_size", "deploy", "healthcheck",
         "depends_on", "init", "stop_grace_period", "expose", "stop_signal", "ulimits", "image", "networks", "hostname", "cap_drop", "security_opt", "read_only",
         "tmpfs", "user", "entrypoint", "runtime", "stdin_open", "tty", "platform", "logging", "labels", "ipc", "memswap_limit", "pull_policy", "container_name"}


class Unsupported(Exception):
    """This task can't share a container (the message says why): run it with its own, as the task says."""


@dataclass(frozen=True)
class Copy:
    sources: tuple[str, ...]
    dest: str                       # absolute; ends with / when it names a directory
    image: str | None = None        # None: from the task's build context
    mode: int | None = None


@dataclass(frozen=True)
class Environment:
    """What a container is made from. Tasks with the same `key` share containers."""
    base: str                       # the image, or the base of `recipe`
    recipe: str = ""                # Dockerfile text to build first; "": the base image itself
    context: str = ""               # its build context
    gpu: bool = False
    mounts: tuple[tuple[str, str], ...] = ()          # host path -> path in the container, read-only (data sets)
    context_sha: str = ""
    mount_keys: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return hashlib.sha256(json.dumps([self.base, self.recipe, self.context_sha, self.gpu, self.mount_keys or self.mounts]).encode()).hexdigest()[:12]


@dataclass
class SimSpec:
    name: str
    mode: str                       # standard | realtime
    path: Path
    environment: Environment
    copies: tuple[Copy, ...]
    env: dict[str, str]
    command: list[str] | None       # None: the image's own
    cwd: str | None
    restarts: int
    cpus: int
    memory_mb: int | None
    shm_mb: int
    records: tuple[str, ...]        # directories whose files the runner collects, such as /data
    scratch: tuple[str, ...]        # named volumes: at the start of each session what the image has there, as an engine fills a new volume
    binds: tuple[tuple[str, str], ...] = ()           # container path (of Environment.mounts) -> path in the session
    collect: tuple[dict[str, Any], ...] = field(default=())
    tmpfs: tuple[str, ...] = ()     # those of scratch that start empty
    prebuilt: str = ""              # build.cache_from: the image that was made from this Dockerfile's recipe
    image_entry: bool = False       # the command goes through the ENTRYPOINT of the base image (it may set the environment: conda)


def instructions(text: str) -> list[tuple[str, str, str]]:
    """(instruction, its arguments on one line, its text as written, here-documents included)"""
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        if not lines[i].strip() or lines[i].lstrip().startswith("#"):
            i += 1
            continue
        raw = [lines[i]]
        while raw[-1].rstrip().endswith("\\") and i + 1 < len(lines):
            i += 1
            if lines[i].strip() and not lines[i].lstrip().startswith("#"):
                raw.append(lines[i])
        i += 1
        one = " ".join(re.sub(r"\\\s*$", "", x).strip() for x in raw)
        op, _, rest = one.partition(" ")
        if op.upper() in ("RUN", "COPY", "ADD"):
            for word in re.findall(r"<<-?['\"]?(\w+)['\"]?", rest):
                while i < len(lines):
                    raw.append(lines[i])
                    i += 1
                    if raw[-1].strip() == word:
                        break
        out.append((op.upper(), rest.strip(), "\n".join(raw)))
    return out


def expand(text: str, env: dict[str, str], need: bool = True) -> str:
    """${A}, $A, ${A:-default}, ${A-default}, ${A:?message}, $$, as Compose and Dockerfiles have them."""
    def sub(m: re.Match) -> str:
        if m[0] == "$$":
            return "$"
        name, op, alt = m["b"] or m["a"], m["op"], m["alt"]
        val = env.get(name)
        if op and (val is None or op.startswith(":") and val == ""):
            if op.endswith("?"):
                raise Unsupported(f"{name} is not set: {alt}")
            return expand(alt, env, need)
        return "" if val is None else val
    return re.sub(r"\$\$|\$\{(?P<b>\w+)(?:(?P<op>:?[-?])(?P<alt>(?:[^{}]|\{[^{}]*\})*))?\}|\$(?P<a>\w+)", sub, text)


def tree_sha(paths: list[Path]) -> str:
    s = hashlib.sha256()
    for top in paths:
        for p in sorted([top] if top.is_file() else (q for q in top.rglob("*") if q.is_file())):
            s.update(f"{p.relative_to(top.parent)}\0{p.stat().st_mode & 0o777:o}\0".encode())
            s.update(hashlib.sha256(p.read_bytes()).digest())
    return s.hexdigest()


def bind_source(task: Path, src: str) -> Path:
    """Only plain files and directories inside this task can back a shared mount."""
    host = task / "environment" / src
    if ".." in host.parts or not host.is_relative_to(task) or host == task:
        raise Unsupported(f"unsafe bind source: {src}")
    for part in host.relative_to(task).parts:
        task = task / part
        if task.is_symlink():
            raise Unsupported(f"symlink in bind source: {src}")
    if not (host.is_file() or host.is_dir()):
        raise Unsupported(f"missing or special bind source: {src}")
    return host


def bind_key(host: Path, dst: str) -> str:
    """Hash the tree, including empty directories, without the checkout's absolute path."""
    digest = hashlib.sha256()
    digest.update(os.fsencode(dst) + b"\0")
    pending = [host]
    while pending:
        path = pending.pop()
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise Unsupported(f"unsafe bind entry: {path.name}")
        digest.update(os.fsencode(path.relative_to(host)) + b"\0")
        digest.update(f"{path.stat().st_mode:o}\0".encode())
        if path.is_dir():
            pending.extend(sorted(path.iterdir(), reverse=True))
        else:
            content = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    content.update(block)
            digest.update(content.digest())
    return digest.hexdigest()


def parse_copy(op: str, rest: str, cwd: str, stages: dict[str, str]) -> Copy:
    if "<<" in rest:
        raise Unsupported("COPY of a here-document after the environment's part")
    words, flags = shlex.split(rest), {}
    if rest.startswith("["):
        words = json.loads(rest)
    while words and words[0].startswith("--"):
        k, _, v = words.pop(0)[2:].partition("=")
        flags[k] = v
    if set(flags) - {"from", "chmod", "chown", "link"} or flags.get("chown", "root") not in ("root", "root:root", "0", "0:0"):
        raise Unsupported(f"COPY with {sorted(flags)}")
    if op == "ADD" and any(re.search(r"://|\.(tar|tgz|gz|bz2|xz)", w) for w in words[:-1]):
        raise Unsupported("ADD of an archive or an address")
    dest = words[-1]
    folder = dest.endswith("/") or dest in (".", "..") or len(words) > 2
    dest = posixpath.normpath(posixpath.join(cwd, dest)) + ("/" if folder else "")
    src = flags.get("from")
    return Copy(tuple(words[:-1]), dest, stages.get(src, src) if src else None, int(flags["chmod"], 8) if "chmod" in flags else None)


def read_dockerfile(sim: Path) -> tuple[Environment, list[Copy], dict[str, str], str | None, list[str] | None, list[str]]:
    ins = instructions((sim / "Dockerfile").read_text())
    if any(op == "ONBUILD" for op, _, _ in ins):
        raise Unsupported("ONBUILD")
    args = {}
    for op, rest, _ in ins:
        if op == "ARG" and "=" in rest:
            k, _, v = rest.partition("=")
            args[k] = v.strip("\"'")
    froms = [i for i, (op, _, _) in enumerate(ins) if op == "FROM"]
    stages = {}                     # name -> its image if nothing was done to it, else ""
    for n, i in enumerate(froms[:-1]):
        words, end = expand(ins[i][1], args).split(), froms[n + 1]
        name = words[words.index("AS") + 1] if "AS" in words else words[words.index("as") + 1] if "as" in words else str(n)
        stages[name] = stages[str(n)] = stages.get(words[0], words[0]) if all(op == "ARG" for op, _, _ in ins[i + 1:end]) else ""
    last = [w for w in expand(ins[froms[-1]][1], args).split() if not w.startswith("--")][0]
    baked = froms[-1] if len(froms) == 1 or stages.get(last, last) else froms[-1] + 1
    base = stages.get(last) or last
    needs_build = last in stages and stages[last] == ""
    env, cwd, copies, cmd, entry, seen_cwd = {}, None, [], None, [], "/"
    for i in range(froms[-1] + 1, len(ins)):
        op, rest, _ = ins[i]
        src = re.search(r"--from=(\S+)", rest) if op == "COPY" else None
        if op == "RUN" or src and stages.get(src[1]) == "":
            baked, needs_build = i + 1, True
    for i in range(froms[-1] + 1, len(ins)):
        op, rest, _ = ins[i]
        if op == "WORKDIR":
            seen_cwd = posixpath.normpath(posixpath.join(seen_cwd, expand(rest, {**args, **env})))
        if op == "CMD" or op == "ENTRYPOINT":
            words = json.loads(rest) if rest.startswith("[") else ["/bin/sh", "-c", rest]
            cmd, entry = (words, entry) if op == "CMD" else (cmd, words)
        if i < baked and needs_build:
            continue                # part of the image that is built
        if op in ("COPY", "ADD"):
            copies.append(parse_copy(op, expand(rest, {**args, **env}), seen_cwd, stages))
        elif op == "ENV":
            pairs = re.findall(r'(\w+)=("(?:[^"\\]|\\.)*"|\S*)', rest) if re.match(r"\w+=", rest) else [tuple(rest.split(None, 1))]
            env.update({k: v.strip('"') for k, v in pairs})
        elif op == "WORKDIR":
            cwd = seen_cwd
        elif op == "USER" and rest not in ("root", "0"):
            raise Unsupported(f"USER {rest}")
        elif op not in ("ARG", "CMD", "ENTRYPOINT", "EXPOSE", "LABEL", "STOPSIGNAL", "HEALTHCHECK", "FROM", "USER"):
            raise Unsupported(f"{op} after the environment's part of the Dockerfile")
    command = entry + (cmd or []) or None
    if not needs_build:
        return Environment(base), copies, env, cwd, command, entry
    first = ins[:baked]
    local = []
    for op, rest, raw in first:
        if op in ("COPY", "ADD") and "--from=" not in rest:
            if "<<" in rest:        # its text is in the recipe
                continue
            words = json.loads(rest) if rest.startswith("[") else shlex.split(expand(rest, args))
            for s in [w for w in words if not w.startswith("--")][:-1]:
                if "://" not in s:
                    p = sim / s
                    if s in (".", "./") or any(ch in s for ch in "*?["):
                        raise Unsupported(f"the environment's part of the Dockerfile copies {s}")
                    local.append(p)
    recipe = "\n".join(raw for _, _, raw in first) + "\n"
    return Environment(base, recipe, str(sim), context_sha=tree_sha(local)), copies, env, cwd, command, entry


def megabytes(v: Any) -> int:
    m = re.fullmatch(r"([\d.]+)\s*([bkmgt]?)i?b?", str(v).strip().lower())
    if not m:
        raise Unsupported(f"the size {v!r}")
    return int(float(m[1]) * {"": 1 / 1048576, "b": 1 / 1048576, "k": 1 / 1024, "m": 1, "g": 1024, "t": 1048576}[m[2]])


def ignored(sim: Path) -> list[str]:
    f = sim / ".dockerignore"
    rules = [x.strip().strip("/") for x in f.read_text().splitlines() if x.strip() and not x.lstrip().startswith("#")] if f.is_file() else []
    if any(r.startswith("!") or "**" in r for r in rules):
        raise Unsupported(".dockerignore with ! or **")
    return rules


def is_ignored(rel: str, rules: list[str]) -> bool:
    parts = rel.split("/")
    return any(fnmatch.fnmatch("/".join(parts[:n]), r) for r in rules for n in range(1, len(parts) + 1))


OBSERVERS = ("rcb_monitor",)       # services that only watch: a volume of theirs is no reason to keep a task to itself


def shared_volumes(compose: dict, service: str) -> list[str]:
    """Named volumes this service has in common with another one. A session has volumes of its own, so neither would see what the other writes."""
    def used(svc: dict) -> set[str]:
        return {v.split(":")[0] if isinstance(v, str) else v.get("source", "") for v in svc.get("volumes") or []} & set(compose.get("volumes") or {})
    services = compose.get("services") or {}
    seen = {n for o in OBSERVERS for n in used(services.get(o) or {})}
    return sorted(f"{n} ({o})" for o, svc in services.items() if o != service for n in (used(services[service]) & used(svc or {})) - seen)


def read_task(path: str | Path, environ: dict[str, str] | None = None, service: str = "sim") -> SimSpec:
    path = Path(path).resolve()
    environ = dict(os.environ if environ is None else environ)
    toml = tomllib.loads((path / "task.toml").read_text())
    compose_file = path / "environment/docker-compose.yaml"
    compose = yaml.safe_load(compose_file.read_text()) if compose_file.is_file() else {}
    svc = (compose.get("services") or {}).get(service)
    if svc is None:
        raise Unsupported("no simulator service: agent and simulator share one container (privileged mode)")
    extra = sorted(k for k in svc if k not in KNOWN and not k.startswith("x-"))
    if extra:
        raise Unsupported(f"the sim service sets {', '.join(extra)}")
    if svc.get("user") not in (None, "root", 0, "0") or svc.get("ipc"):
        raise Unsupported("the sim service sets user or ipc")
    if both := shared_volumes(compose, service):
        raise Unsupported(f"the sim service shares a volume with another service: {', '.join(both)}")
    build = svc.get("build")
    if build is None:
        env0, copies, env, cwd, command, entry = Environment(expand(svc["image"], environ)), [], {}, None, None, []
    else:
        context, name = (build, "Dockerfile") if isinstance(build, str) else (build.get("context", "."), build.get("dockerfile", "Dockerfile"))
        if name != "Dockerfile" or isinstance(build, dict) and set(build) - {"context", "dockerfile", "cache_from"}:
            raise Unsupported(f"a sim build with {sorted(build)}")
        env0, copies, env, cwd, command, entry = read_dockerfile((path / "environment" / context).resolve())
    sim_dir = str((path / "environment" / (build if isinstance(build, str) else (build or {}).get("context", "."))).resolve())
    given = svc.get("environment") or {}
    if isinstance(given, list):
        given = dict(x.partition("=")[::2] for x in given)
    env.update({k: environ.get(k, "") if v is None else expand(str(v) if not isinstance(v, bool) else str(v).lower(), environ) for k, v in given.items()})
    words = lambda v: shlex.split(expand(v, environ)) if isinstance(v, str) else [expand(str(x), environ) for x in v or []]  # noqa: E731
    if svc.get("entrypoint") is not None:
        command = words(svc["entrypoint"]) + words(svc.get("command"))
    elif svc.get("command") is not None:
        command = entry + words(svc["command"])
    named, mounts, binds, scratch = compose.get("volumes") or {}, [], [], []
    for v in svc.get("volumes") or []:
        v = expand(v, environ) if isinstance(v, str) else v
        src, dst, how = (v.split(":") + ["", ""])[:3] if isinstance(v, str) else (v.get("source", ""), v["target"], "ro" if v.get("read_only") else "")
        if src in named or not src:
            scratch.append(dst)
        elif "ro" not in how.split(","):
            raise Unsupported(f"a writable host directory: {src}")
        else:
            source = bind_source(path, src).resolve()
            host = str(source)
            if build is not None and host.startswith(sim_dir + "/") and os.path.isfile(host):
                copies.append(Copy((os.path.relpath(host, sim_dir),), dst))      # a seed's own file: the session's, not the container's
                continue
            inside = "/simshare/data/" + bind_key(source, dst)
            mounts.append((host, inside))
            binds.append((inside, dst))
    tmpfs = svc.get("tmpfs") or []
    tmpfs = [t.split(":")[0] for t in ([tmpfs] if isinstance(tmpfs, str) else tmpfs)]
    scratch += tmpfs
    gpu = any("gpu" in (d.get("capabilities") or []) for d in (((svc.get("deploy") or {}).get("resources") or {}).get("reservations") or {}).get("devices") or [])
    limits = ((svc.get("deploy") or {}).get("resources") or {}).get("limits") or {}
    restart = str(svc.get("restart") or "no")
    restarts = int(restart.partition(":")[2] or 6) if restart.startswith("on-failure") else 0 if restart == "no" else 6
    records = sorted({"/" + a["source"].strip("/").split("/")[0] for a in toml.get("artifacts") or [] if isinstance(a, dict) and a.get("service") == service})
    mode = path.name.rsplit("-", 1)[-1]
    env0 = Environment(env0.base, env0.recipe, env0.context, gpu, tuple(sorted(set(mounts))), env0.context_sha,
                       tuple(sorted(inside for _, inside in mounts)))
    return SimSpec(
        name=path.name, mode=mode if mode in ("standard", "realtime") else "standard", path=path, environment=env0, copies=tuple(copies), env=env,
        command=command, cwd=svc.get("working_dir") or cwd, restarts=restarts, cpus=int(float(svc.get("cpus") or limits.get("cpus") or 0)),
        memory_mb=megabytes(svc["mem_limit"]) if svc.get("mem_limit") else None, shm_mb=megabytes(svc.get("shm_size", "64m")),
        records=tuple(r for r in records if r not in scratch), scratch=tuple(scratch), tmpfs=tuple(tmpfs), binds=tuple(binds),
        prebuilt=expand(next(iter(build.get("cache_from") or []), ""), environ) if isinstance(build, dict) else "",
        image_entry=svc.get("entrypoint") is None and svc.get("command") is not None and not entry,
        collect=tuple(c for c in (toml.get("verifier") or {}).get("collect") or [] if c.get("service") == service))
