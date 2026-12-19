#!/usr/bin/env python3
"""For a change of how a standard or realtime task's sim service gets its files (docs/protocol/tasks.md#seeds: the
per-seed files mounted instead of built into the sim image): what every container of a trial reads is unchanged
against a base revision, on every seed. Run by hand on such a pull request; not part of run_all.sh.

    python3 ci_checks/check-sim-srv-unchanged.py --base origin/main [task dirs]   # default: the tasks that differ

For every task and every seed it may run from (the default and each allowed seed, both copies made by
scripts/task_seed.py materialize, from the base revision's files and from the working tree's):
  - /srv of the sim service: the files `COPY . /srv/` builds in (the ones environment/sim/.dockerignore keeps) together
    with the sim service's bind mounts of ./sim/<file> at /srv/<file>: the same paths, with the same bytes;
  - each mount is read-only, and no mounted path is also built into the image;
  - environment/sim/Dockerfile, the agent's image (environment/Dockerfile and every other file of environment/ outside
    sim/), the verifier's files (tests/), solution/, task.toml, instruction.md and README.md: byte-identical;
  - docker-compose.yaml, parsed: identical once the sim service's new per-seed mounts are taken out.
DIGEST is expected to change. Needs pyyaml. Exit 1 on any difference.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import task_conventions as tc  # noqa: E402
import task_seed  # noqa: E402

SAME = ("task.toml", "instruction.md", "README.md")
SAME_DIRS = ("tests", "solution")


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True).stdout


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tree(d: Path, skip: tuple[str, ...] = ()) -> dict[str, str]:
    return (
        {
            p.relative_to(d).as_posix(): sha(p)
            for p in sorted(d.rglob("*"))
            if p.is_file()
            and not any(
                p.relative_to(d).as_posix() == s or p.relative_to(d).as_posix().startswith(s + "/") for s in skip
            )
        }
        if d.is_dir()
        else {}
    )


def base_copy(task: Path, base: str, into: Path) -> Path:
    """The task directory as it is at `base`: the working tree's copy, with every file that differs from `base` put
    back."""
    rel = task.resolve().relative_to(ROOT).as_posix()
    dst = into / task.parent.name / task.name
    shutil.copytree(task, dst, symlinks=True)
    for f in git("diff", "--name-only", "--no-renames", base, "--", rel).decode().split():
        p = dst / Path(f).relative_to(rel)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(git("show", f"{base}:{f}"))
        except subprocess.CalledProcessError:  # not in base: added since
            p.unlink(missing_ok=True)
    return dst


def compose_of(task: Path) -> dict:
    return yaml.safe_load((task / "environment" / "docker-compose.yaml").read_text()) or {}


def srv(task: Path) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """(/srv path -> sha256 of what the sim service sees there, the mounted part of it, problems)."""
    sim, problems = task / "environment" / "sim", []
    built = {f"/srv/{r}": sha(sim / r) for r in tc.sim_build_files(task)}
    mounted = {}
    for v in ((compose_of(task).get("services") or {}).get("sim") or {}).get("volumes") or []:
        if not isinstance(v, str) or not v.startswith("./sim/"):
            continue
        src, target, *mode = v.split(":")
        if mode != ["ro"]:
            problems.append(f"mount {v} is not read-only")
        if target in built:
            problems.append(f"{target} is both built into the image and mounted")
        mounted[target] = sha(task / "environment" / src)
    return {**built, **mounted}, mounted, problems


def without_mounts(c: dict, mounts: set[str]) -> dict:
    sim = (c.get("services") or {}).get("sim")
    if isinstance(sim, dict) and isinstance(sim.get("volumes"), list):
        sim["volumes"] = [v for v in sim["volumes"] if v not in mounts]
    return c


def compare(old: Path, new: Path) -> tuple[list[str], dict[str, str]]:
    errs = []
    s_old, m_old, p_old = srv(old)
    s_new, m_new, p_new = srv(new)
    errs += p_new
    for path in sorted(set(s_old) | set(s_new)):
        if s_old.get(path) != s_new.get(path):
            errs.append(f"/srv: {path} was {s_old.get(path, 'absent')[:12]}, is {s_new.get(path, 'absent')[:12]}")
    if sha(old / "environment/sim/Dockerfile") != sha(new / "environment/sim/Dockerfile"):
        errs.append("environment/sim/Dockerfile differs")
    skip = ("sim", "docker-compose.yaml")
    if tree(old / "environment", skip) != tree(new / "environment", skip):
        errs.append("the agent's image inputs (environment/ outside sim/) differ")
    for d in SAME_DIRS:
        if tree(old / d) != tree(new / d):
            errs.append(f"{d}/ differs")
    for f in SAME:
        if (old / f).is_file() != (new / f).is_file() or ((old / f).is_file() and sha(old / f) != sha(new / f)):
            errs.append(f"{f} differs")
    added = {f"./sim/{t.removeprefix('/srv/')}:{t}:ro" for t in set(m_new) - set(m_old)}
    if without_mounts(compose_of(old), set()) != without_mounts(compose_of(new), added):
        errs.append("docker-compose.yaml differs beyond the sim service's per-seed mounts")
    return errs, m_new


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("tasks", nargs="*", type=Path)
    a = ap.parse_args(argv)
    tasks = [t.resolve() for t in a.tasks] or sorted(
        {
            (ROOT / Path(f).parents[len(Path(f).parts) - 4])
            for f in git("diff", "--name-only", a.base, "--", "tasks/").decode().split()
            if len(Path(f).parts) >= 4
        }
    )
    tasks = [t for t in tasks if (t / "task.toml").is_file() and tc.mode_of(t) in tc.SIDECAR_MODES]
    bad, pairs, mounted = 0, 0, collections.Counter()
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for n, task in enumerate(tasks):
            base_tasks = td / f"base{n}"
            old = base_copy(task, a.base, base_tasks)
            twin = tc.twin_of(task)
            if twin is not None and twin.is_dir():  # the seeds' holder, as it is at base
                base_copy(twin, a.base, base_tasks)
            sd = task_seed.seeds(task)
            if sd["build"] == "runtime":
                print(f'FAIL {task.name}: build = "runtime" (not covered: each seed is built at run time)')
                bad += 1
                continue
            allowed = sd["allowed"] if isinstance(sd["allowed"], list) else []
            for seed in sorted({sd["default"], *allowed}):
                o, w = td / f"o{n}-{seed}", td / f"w{n}-{seed}"
                errs, m = compare(task_seed.materialize(old, seed, o), task_seed.materialize(task, seed, w))
                pairs += 1
                mounted.update(t.removeprefix("/srv/") for t in m)
                for e in errs:
                    print(f"FAIL {task.name} seed {seed}: {e}")
                bad += bool(errs)
                shutil.rmtree(o)
                shutil.rmtree(w)
            shutil.rmtree(base_tasks)
    print(
        f"check-sim-srv-unchanged: {len(tasks)} task(s), {pairs} (task, seed) copies against {a.base}: "
        f"{'no difference' if not bad else f'{bad} with differences'} in what the sim service sees at /srv (built + "
        f"mounted), the agent's image inputs, the verifier's files, solution/, task.toml, instruction.md, README.md "
        f"and the compose file beyond the new mounts; mounted: "
        + ", ".join(f"{k} x{v}" for k, v in sorted(mounted.items()))
    )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
