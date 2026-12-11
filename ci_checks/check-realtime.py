#!/usr/bin/env python3
"""Realtime tasks (docs/protocol/tasks.md): each task declares its slowdown S and its reset budget, and the
declarations agree. The values are the task's own choice (docs/protocol/tasks.md gives the defaults); this check holds no
per-benchmark list. For every task on the realtime clock (its directory ends in `-realtime` or `-realtime-sim`,
task_conventions.REALTIME_MODES):
  - slowdown: its sim service sets `RCB_SLOWDOWN` with a default (`"${RCB_SLOWDOWN:-S}"`, S > 0) in
    environment/docker-compose.yaml (a task a benchmark exports with its own service, docs/protocol/tasks.md#modes, may set its own
    variable instead: `RO_SLOWDOWN`); task.toml keeps no copy of it (`[metadata] slowdown`); the instruction states it,
    as `S = <S>` (or, for S = 1, says the robot runs "in real time");
  - reset budget: a service on the realtime layer declares it, `RCB_RESET_BUDGET` with a whole-number default
    (`"${RCB_RESET_BUDGET:-N}"`, or a fixed `"N"`); a benchmark's own service may declare none (then it has no reset: N = 0);
    task.toml keeps no copy of it (`[metadata] reset_budget`); every "K resets" the instruction states is N; with
    N > 0 the instruction states N or points to `spec()["budget"]["reset"]`; with a declared N = 0 it says "no reset";
  - evidence: a task on the shared realtime layer collects /data/latency.jsonl (task.toml artifacts;
    task_conventions.realtime_artifacts, added by normalize);
  - practice copy (a `-realtime-sim` task, docs/protocol/eai-standard.md "Practice service"): its `-realtime` twin exists;
    its sim service runs `rcb_practice.py --then` before the live service; its sim image copies
    `/practice/rcb_practice.py`; its agent image copies `/practice/practice_client.py` and the standard client to
    `/opt/tools/practice/rcb_client.py`; it collects /data/practice/; task.toml declares the efe-practice MCP server;
    its instruction has the "### Practice simulator" section; its solve.sh runs solution/practice_probe.py.

    python3 ci_checks/check-realtime.py [task dirs]      # default: every task
Standard library only.
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import task_conventions as tc  # noqa: E402

RESET_DECL = tc.RESET_DECL_RE   # RCB_RESET_BUDGET's default: overridable (`"${RCB_RESET_BUDGET:-N}"`) or fixed (`"N"`)
RESET_ANY = re.compile(r'^\s*RCB_RESET_BUDGET:', re.M)
STATED = re.compile(r"\b(\d+)\*{0,2}\s+resets?\b", re.I)            # "10 resets", "**50 resets**"
POINTER = re.compile(r"""\[["']budget["']\]\s*\[["']reset["']\]""")    # spec()["budget"]["reset"]
NO_RESET = re.compile(r"\bno resets?\b", re.I)
REAL_TIME = re.compile(r"\bin real time\b", re.I)


def check(task: Path) -> list[str]:
    errs = []
    compose = tc.read_text(task / "environment/docker-compose.yaml") or ""
    md = tomllib.loads((task / "task.toml").read_text()).get("metadata", {})
    text = tc.read_text(task / "instruction.md") or ""
    own = tc.service_layer(task) != "realtime"     # docs/protocol/tasks.md#modes: a benchmark's own service
    # slowdown S
    m = tc.SLOWDOWN_RE.search(compose) or (tc.OWN_SLOWDOWN_RE.search(compose) if own else None)
    if not m:
        errs.append(f'{task.name}: its sim service needs `RCB_SLOWDOWN: "${{RCB_SLOWDOWN:-S}}"` in environment/docker-compose.yaml')
    else:
        S = float(m.group(1))
        if not S > 0:
            errs.append(f"{task.name}: RCB_SLOWDOWN's default must be > 0 (got {m.group(1)})")
        if "slowdown" in md:
            errs.append(f"{task.name}: [metadata] slowdown copies its service's default ({S:g}): delete the `slowdown = ...` line from task.toml's [metadata] by hand")
        if not re.search(rf"\bS = {re.escape(tc.slowdown_text(S))}\b", text) and not (S == 1 and REAL_TIME.search(text)):
            errs.append(f"{task.name}: instruction.md must state the slowdown as `S = {tc.slowdown_text(S)}`"
                        + (" (or say the robot runs `in real time`)" if S == 1 else ""))
    # evidence and the practice copy
    toml_text = (task / "task.toml").read_text()
    for w in tc.realtime_artifacts(task):
        if f'source = "{w}"' not in toml_text:
            errs.append(f"{task.name}: task.toml must collect {w} from the sim service (run scripts/task_conventions.py "
                        f"on the task: normalize adds it)")
    if tc.mode_of(task) == "realtime-sim":
        sim_df = tc.read_text(task / "environment/sim/Dockerfile") or ""
        agent_df = tc.read_text(task / "environment/Dockerfile") or ""
        twin = task.name[: -len("-realtime-sim")] + "-realtime"
        if not ((task.parent / twin).is_dir() or tc.task_dir(twin).is_dir()):
            errs.append(f"{task.name}: a -realtime-sim task needs its -realtime twin ({twin})")
        if not re.search(r"\brcb_practice\.py --then\b", compose):
            errs.append(f"{task.name}: its sim service must start the practice copy first "
                        f"(`command: python /srv/rcb_practice.py --then python /srv/rcb_realtime.py`)")
        if "/practice/rcb_practice.py" not in sim_df:
            errs.append(f"{task.name}: environment/sim/Dockerfile must copy /practice/rcb_practice.py")
        if "/practice/practice_client.py" not in agent_df or "/opt/tools/practice/" not in agent_df:
            errs.append(f"{task.name}: environment/Dockerfile must copy /practice/practice_client.py and the standard "
                        f"client to /opt/tools/practice/ (the practice client)")
        if not re.search(r'(?m)^name = "efe-practice"$', toml_text):
            errs.append(f"{task.name}: task.toml must declare the efe-practice MCP server (scripts/task_conventions.py)")
        if not re.search(r"(?m)^### Practice simulator$", text):
            errs.append(f"{task.name}: instruction.md must have the \"### Practice simulator\" section")
        solve = tc.read_text(task / "solution/solve.sh") or ""
        if not ((task / "solution/practice_probe.py").is_file()
                and re.search(r"(?m)^python /solution/practice_probe\.py$", solve)):
            errs.append(f"{task.name}: its oracle must run the practice probe first: solution/practice_probe.py and a "
                        f"`python /solution/practice_probe.py` line in solution/solve.sh (realtime_sim_twin.py)")
    # reset budget N
    r = RESET_DECL.search(compose)
    if r is None and (RESET_ANY.search(compose) or not own):
        errs.append(f"{task.name}: its sim service must declare its reset budget, `RCB_RESET_BUDGET` with a whole-number "
                    f"default (\"${{RCB_RESET_BUDGET:-N}}\" or \"N\") in environment/docker-compose.yaml")
        return errs
    declared = r is not None
    n = int(r.group(1) or r.group(2)) if declared else 0
    if "reset_budget" in md:
        errs.append(f"{task.name}: [metadata] reset_budget copies its service's default ({n}): delete the `reset_budget = ...` line from task.toml's [metadata] by hand")
    stated = {int(k) for k in STATED.findall(text)}
    if stated - {n}:
        errs.append(f"{task.name}: instruction.md states {', '.join(f'{k} resets' for k in sorted(stated - {n}))}, "
                    f"but the task's reset budget is {n}")
    if n > 0 and n not in stated and not POINTER.search(text):
        errs.append(f"{task.name}: instruction.md must state the reset budget ({n} resets) or point to "
                    f'spec()["budget"]["reset"]')
    if declared and n == 0 and not NO_RESET.search(text):
        errs.append(f"{task.name}: the reset budget is 0, so instruction.md must say there is no reset")
    return errs


def main(argv: list[str]) -> int:
    dirs = [Path(a) for a in argv] or tc.iter_tasks()
    tasks = [d for d in dirs if tc.is_realtime(d)]   # -realtime and -realtime-sim (tc.REALTIME_MODES)
    errs = [e for t in tasks for e in check(t)]
    if errs:
        print("FAIL realtime tasks (docs/protocol/tasks.md: the slowdown S and the reset budget declared and consistent):")
        for e in errs[:60]:
            print("  -", e)
        if len(errs) > 60:
            print(f"  ... {len(errs) - 60} more")
        return 1
    print(f"check-realtime: {len(tasks)} realtime task(s) OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
