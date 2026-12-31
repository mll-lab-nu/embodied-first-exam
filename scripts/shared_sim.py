#!/usr/bin/env python3
"""EFE's side of the shared simulators. The simulators are simshare/ (its README.md): a package of its own that knows nothing of EFE. Here is
what it can't know: what was compared, what a seed is, where an image's files lie in this repository. Without the folder simshare/
every task runs in its own container.

  shared_sim.py up | drop | attach ...                 as `python simshare ...` (each has --help)
  shared_sim.py attach-dir <dir of copies> --job NAME  attach every task copy in <dir> that may share, for any number of runs; prints a JSON summary;
        exit 3 and every copy as it was when the broker does not answer or an attachment fails
  shared_sim.py fell-back --job NAME                   after the job: its trials whose session did not open, and why
  shared_sim.py suites                                 what was compared with the tasks' own containers, and which suites are off (services/shared_sim.toml)
  shared_sim.py order <task name>...                   the names with those that share a container next to each other (ORDER=by-scene)

EFE_SHARED_SIM=1 (or `efe run --shared-sim`) is the runners' switch; without it nothing here is called. With it every standard and realtime task shares that
the engine can read, compared or not; a run names the suites that were not. A session that does not open costs no trial: the task's own server starts instead.
EFE_SIMD_STATE           the broker's state directory (else --state)
EFE_SHARED_SIM_SUITES    only these suites (folder names under tasks/, comma-separated); unset or `all`: every one that is not off
EFE_SHARED_SIM_REUSE     1: sessions start from a simulator process that stays open, where services/shared_sim.toml has it; imports, start: that level for every
                         suite. Read by reuse_of() for training clients and comparisons; `efe run` and attach-dir always use a new process
SIMSHARE_SESSIONS, SIMSHARE_STARTS, SIMSHARE_STARTS_MB: simshare/README.md"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(REPO), str(REPO / "scripts")) if p not in sys.path]
try:
    from simshare import attach as engine
    from simshare import task as reader
except ImportError as exc:                               # the folder is not here (or PyYAML is not): own containers
    engine, WHY = None, str(exc)
MODES = ("standard", "realtime")                         # the modes with a simulator service
TABLE = REPO / "services" / "shared_sim.toml"
BROKER_GONE = engine.BROKER_GONE if engine else ()
CannotShare = engine.CannotShare if engine else RuntimeError
if os.environ.get("EFE_CONTAINER_ENGINE"):
    os.environ.setdefault("SIMSHARE_ENGINE", os.environ["EFE_CONTAINER_ENGINE"])


def split(name: str) -> tuple[str, str]:
    """(suite, mode) of a task by its name: a runner's copy lies elsewhere."""
    import task_conventions as tc
    try:
        d = tc.task_dir(name)
        return (d.parent.name, name.rsplit("-", 1)[-1]) if d.is_dir() else ("", "")
    except Exception:  # noqa: BLE001
        return "", ""


def table() -> dict:
    return tomllib.loads(TABLE.read_text())


def row_of(name: str) -> dict:
    """What was compared for this task's suite and mode; {}: nothing."""
    suite, mode = split(name)
    row = table().get("suite", {}).get(suite, {})
    return row if mode in row.get("modes", ()) else {}


def why_not(name: str) -> str:
    """"" when this task may share."""
    suite, mode = split(name)
    asked = {x.strip() for x in os.environ.get("EFE_SHARED_SIM_SUITES", "").split(",") if x.strip()}
    if engine is None:
        return f"no simshare here ({WHY})"
    if mode not in MODES:
        return "no simulator service of its own (not a standard or realtime task)"
    if suite in table().get("off", {}):
        return "off in services/shared_sim.toml: " + table()["off"][suite]
    return "" if not asked or asked & {"all", suite} else "not in EFE_SHARED_SIM_SUITES"


def may_share(name: str) -> bool:
    return not why_not(name)


def not_compared(names: list[str]) -> str:
    """One line for a run's log: the suites that share although nobody compared them with their own containers; "" when there is none."""
    suites = sorted({"-".join(split(n)) for n in names if not row_of(n)})
    return f"sharing without a comparison (services/shared_sim.toml): {', '.join(suites)}" if suites else ""


def fell_back(state: Path, job: str) -> list[str]:
    """After a job: a line for each of its containers in which the task's own server ran after all."""
    pre = tid_of(job, "")
    return [f"a trial of {d.name[len(pre):]} ran in its own container: {why}" for d in sorted((state / "trials").glob(pre + "*")) for why in engine.fell_back(state, d.name)] if engine else []


def tid_of(job: str, name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", f"{job}--{name}")[:180]


def reuse_of(task: Path, ask: str | None = None) -> str:
    """The level for one task: `reuse` of simshare's attach() and Sims()."""
    ask = (os.environ.get("EFE_SHARED_SIM_REUSE") or "") if ask is None else ask
    if ask == "1":
        return row_of(task.name).get("reuse", "")
    if ask not in ("", "0", *engine.LEVELS):
        raise SystemExit(f"EFE_SHARED_SIM_REUSE={ask!r}: expected 1, {' or '.join(engine.LEVELS)}")
    return "" if ask == "0" else ask


def seeds(task: Path, seed: int, out: Path) -> Path:
    """`seeds` of simshare's Sims: scripts/task_seed.py puts the seed in place."""
    import task_seed
    return Path(task_seed.materialize(task, int(seed), out))


def find(name: str) -> Path:
    import task_conventions as tc
    return Path(name) if os.sep in name else Path(tc.task_dir(name))


def files(image: str, out: Path) -> bool:
    """A files-only image is made of files in this repository (images/*/FILES.json): when every one is unchanged, no pull."""
    for f in REPO.glob("images/*/FILES.json"):
        listing = json.loads(f.read_text())
        if listing.get("image") != image:
            continue
        for rel, sha in listing["files"].items():
            src = REPO / listing["source"] / rel
            if not src.is_file() or hashlib.sha256(src.read_bytes()).hexdigest() != sha:
                return False
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out / rel)
        return True
    return False


def broker_up(state: Path) -> bool:
    return engine is not None and engine.broker_up(state)


def attach(copy: Path, state: Path, trial_id: str, **k) -> dict:
    return engine.attach(copy, state, trial_id, files=files, **k)


def snapshot(copy: Path) -> dict:
    return engine.snapshot(copy)


def restore(snap: dict) -> None:
    engine.restore(snap)


def attach_dir(d: Path, state: Path, job: str) -> dict:
    """All or nothing when the broker goes away meanwhile (or on any other error): every copy is as it was, and the error is raised."""
    out, snaps = {"attached": {}, "per_trial": {}}, []
    try:
        for t in sorted(p for p in d.iterdir() if (p / "task.toml").is_file()):
            if not may_share(t.name):
                out["per_trial"][t.name] = why_not(t.name)
                continue
            tid = tid_of(job, t.name)
            snaps.append(snapshot(t))
            try:
                r = attach(t, state, tid, pool=True)
            except CannotShare as exc:                   # only this one keeps its own container
                restore(snaps.pop())
                out["per_trial"][t.name] = str(exc)
                continue
            out["attached"][t.name] = {"trial_id": tid, "spec": r["session"]["spec"]}
    except BaseException:
        for snap in snaps:
            restore(snap)
        raise
    out["note"] = not_compared(list(out["attached"]))
    return out


def cmd_attach_dir(a) -> int:
    state = Path(a.state).resolve()
    if not broker_up(state):
        print(json.dumps({"error": f"no broker answers on {state}/broker.sock: every task stays per-trial"}))
        return 3
    try:
        out = attach_dir(Path(a.dir), state, a.job)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"attaching failed ({exc!r}): every task stays per-trial"}))
        return 3
    print(json.dumps(out, indent=1))
    return 0


def cmd_suites(a) -> int:
    t = table()
    for name, row in t.get("suite", {}).items():
        print(f"{name:24} compared: {', '.join(row.get('modes', []))}; {row.get('card', '?')}; {row.get('result', '')}. {row.get('record', '')}")
    for name, why in t.get("off", {}).items():
        print(f"{name:24} off: {why}")
    print("every other suite: not compared; it shares all the same")
    return 0


def cmd_order(a) -> int:
    """Names, or bases (<base>-standard is looked up), grouped by environment; the others keep their order, after the rest."""
    def key(item):
        i, name = item
        try:
            return 0, reader.read_task(find(name if name.endswith(tuple("-" + m for m in (*MODES, "privileged"))) else name + "-standard")).environment.key, i
        except Exception:  # noqa: BLE001
            return 1, "", i
    print("\n".join(n for _, n in sorted(enumerate(a.names), key=key)))
    return 0


def main(argv: list[str]) -> int:
    state = os.environ.get("EFE_SIMD_STATE")
    if argv[:1] in (["up"], ["drop"], ["attach"], ["broker"]):
        if engine is None:
            print(f"simshare: {WHY}", file=sys.stderr)
            return 3
        if state:
            os.environ.setdefault("SIMSHARE_STATE", state)
        from simshare.__main__ import main as simshare
        return simshare(argv)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("attach-dir")
    p.add_argument("dir")
    p.add_argument("--state", default=state, required=not state)
    p.add_argument("--job", required=True)
    p.set_defaults(f=cmd_attach_dir)
    p = sp.add_parser("fell-back")
    p.add_argument("--state", default=state, required=not state)
    p.add_argument("--job", required=True)
    p.set_defaults(f=lambda a: print(*fell_back(Path(a.state).resolve(), a.job), sep="\n") or 0)
    sp.add_parser("suites").set_defaults(f=cmd_suites)
    p = sp.add_parser("order")
    p.add_argument("names", nargs="+")
    p.set_defaults(f=cmd_order)
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
