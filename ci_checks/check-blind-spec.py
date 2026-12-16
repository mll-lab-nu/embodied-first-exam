#!/usr/bin/env python3
"""The blind rule (docs/protocol/eai-standard.md, "Never provided"; embodied_first_exam/standard/blind.py): in the
standard and realtime modes nothing the agent reads names the simulator, a simulation parameter, or the benchmark, suite
or task; in every mode, privileged included, no instruction names the simulator, physics engine, renderer or source
benchmark. Static: no simulator, no docker. Rules (any finding fails: exit 1):

  R1  every service that answers the agent sends through blind.public(): the service layers (rcb_limited.py,
      operations/rcb_limited.py, sidecar/rcb_service.py, and the realtime layer through it) and every server with an
      HTTP handler of its own (benchmarks' sim/server*.py, a base image's tools/**/server.py, a task's own
      environment/sim/server.py) that writes JSON or RCB1 itself;
  R2  no served error carries an exception's text: no `"detail": repr(exc)` / `str(exc)` in those sources
      (blind.error_text(exc) instead);
  R3  every standard / realtime sidecar that takes rcb1.py from standard-files into /srv also takes /blind.py there
      (the service layers import it);
  R4  what reaches the agent's container from standard-files (the clients, rcb1.py, the MCP server) and every task's
      environment/efe_mcp/manifest.json names no simulator or benchmark; a manifest has no suite / task / benchmark key;
  R5  blind.py and blind_names.json never reach the agent's container (their lists of names would tell the agent what to
      look for);
  R6  blind_names.json maps each internal name to one public name that names no simulator or benchmark;
  R7  no task's instruction.md names a simulator, physics engine, renderer or source benchmark (blind.source_in),
      privileged included (owner, 12-15); a standard or realtime instruction.md also names no planner (blind.name_in). INSTR_IMPORT_NAMES below lists the package names an instruction may give for an import (as written,
      lowercase), each with its reason;
  R8  no free-text string literal in a server's source (the /spec dicts, served notes, errors and status texts; not
      docstrings, log or print calls, or the values of keys blind.public() drops) names a simulator or a benchmark.
      blind.public() would make it neutral when served, but the source says it itself. A literal that is never served
      (it is matched against a library's error text, or is code run in a subprocess) carries `# blind: not served` on
      its line.

The task families that are not blind by design (a task that hands the agent a model of its own to tune, a match whose
exported core is unchanged) are BLIND_EXEMPT below, each with its reason.

    python3 ci_checks/check-blind-spec.py [--repo DIR] [--list] [--tier invariants|advisory] [task dirs]
      --list: every finding, not the first 200; --tier: kept for ci_checks/run_invariants.sh (H.3), the rules are the
      same in both tiers (R1-R8 are all invariants); task dirs: R3-R5 and R7 on those tasks only (the repo-level rules
      are skipped)
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAYERS = ("embodied_first_exam/standard/rcb_limited.py", "embodied_first_exam/standard/operations/rcb_limited.py",
          "embodied_first_exam/standard/sidecar/rcb_service.py")
AGENT_FILES = ("rcb1.py", "rcb_client.py", "operations/rcb_client.py", "realtime/rcb_client.py", "sidecar/rcb_client.py",
               "sidecar/clients/compact/rcb_client.py", "sidecar/clients/kinder/rcb_client.py",
               "sidecar/clients/robocasa/rcb_client.py", "mcp/server.py", "mcp/rcb_tools.py", "mcp/schema.py",
               "mcp/workspace.py", "mcp/suites.py", "mcp/schema/tools.json")
# not blind by design (owner's decision pending for each; the report lists them)
BLIND_EXEMPT = {
    "roboengineer": "its agent tunes a controller on a public nominal model in its own container (eai-policy/1.x)",
    "embodied-olympics-match/sim": "the match's exported core (sim/core/) is unchanged; its eai_std/ layer is blind",
}
# R7: the identifiers an instruction may still give, per benchmark (owner, 12-15): only the package names the agent
# imports and the paths it reads or imports from, as written; any name in prose still fails
INSTR_IMPORT_NAMES = {
    "embodied-olympics-match": ("mujoco",),          # the match program's import allowlist and the toolkit's package
    "autobio": ("/opt/AutoBio/autobio",),            # the code the agent imports once a Session exists (IK, timing)
    "bigym2": ("bigym",),                            # the installed package whose source the agent is told to use
    "molmospaces": ("molmo_spaces",),                # the installed simulator package the instruction documents
    "embodied-olympics-fun": ("/opt/roboolympics",),  # the robot library: model, meshes, limits, gait policy weights
    "labutopia": ("/opt/labutopia",),                # importable code and the motion-generation wrapper
    "robotwin-2": ("/opt/RoboTwin",),                # env sources the agent reads; `envs.utils` is imported from there
    "humanclaw": ("/opt/humanclaw/src/humanclaw_bench",),   # the source of the hc_tools modules the agent uses
    "embodiedswe": ("/opt/embodiedswe",),           # the env sources that document the rest of the env API
}
NOT_SERVED = "blind: not served"
DETAIL_RE = re.compile(r"""["']detail["']\s*:\s*(?:repr|str)\(\s*\w+\s*\)""")
LIST = False
MANIFEST_KEYS = ("suite", "task", "benchmark", "task_id", "task_name")


def exempt(path: str) -> bool:
    return any(f"/{k}/" in f"/{path}" for k in BLIND_EXEMPT)


def own_handler(src: str) -> bool:
    """A server that writes its HTTP answers itself (not only through a shared layer's handler)."""
    return "BaseHTTPRequestHandler" in src and "wfile.write" in src


def servers(repo: Path) -> list[Path]:
    out = sorted(repo.glob("embodied_first_exam/benchmarks/**/server*.py"))
    out += sorted(repo.glob("embodied_first_exam/benchmarks/**/eai_std/serve.py"))
    out += sorted(repo.glob("images/*/tools/**/server*.py"))
    seen = set()
    for p in sorted(repo.glob("tasks/*/*/environment/sim/server.py")):
        if p.parent.parent.parent.name.endswith("-privileged"):
            continue
        h = p.read_bytes()
        if h not in seen:                     # task-local copies: one of each content is enough
            seen.add(h)
            out.append(p)
    return [p for p in out if "/privileged/" not in str(p)]


LOG_CALLS = {"print", "log", "write", "print_exc", "debug", "info", "warning", "error", "exception"}


def free_text_literals(src: str, name_in, drop_key=lambda k: False) -> list[tuple[int, str]]:
    """Literals of free text that name a simulator or benchmark and may be served: not docstrings, not what a log or
    print call writes (the service's own log), not the value of a key blind.public() drops."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    doc = {id(n.body[0].value) for n in ast.walk(tree)
           if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and n.body
           and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    skip: set = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            fn = n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id if isinstance(n.func, ast.Name) else ""
            if fn in LOG_CALLS:
                skip |= {id(x) for a in n.args + [k.value for k in n.keywords] for x in ast.walk(a)}
        elif isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and drop_key(k.value) and v is not None:
                    skip |= {id(x) for x in ast.walk(v)}
        elif isinstance(n, ast.Raise) and n.exc is not None:
            pass
    out = []
    lines = src.splitlines()
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc and id(n) not in skip \
                and " " in n.value.strip() and NOT_SERVED not in lines[n.lineno - 1]:
            hit = name_in(n.value)
            if hit:
                out.append((n.lineno, hit))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(HERE.parent))
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--tier", choices=("invariants", "advisory"), default="advisory")
    ap.add_argument("tasks", nargs="*")
    a = ap.parse_args()
    global LIST
    LIST = a.list
    repo = Path(a.repo)
    sys.path.insert(0, str(repo / "embodied_first_exam/standard"))
    try:
        import blind
    except ImportError as exc:
        print(f"FAIL check-blind-spec: embodied_first_exam/standard/blind.py cannot be imported ({exc})")
        return 2
    # the rule itself still fires (a check that went blind fails here)
    probe = blind.public({"simulator": "MuJoCo 3", "physics_substeps": 4, "task_id": "x",
                          "note": "RoboTwin's frame, see /opt/RoboTwin/a.py"})
    if probe != {"note": "the robot's frame, see a.py"} or not blind.name_in("Isaac Sim") or blind.name_in("a behavior") \
            or blind.engine_in("LIBERO's frame") or not blind.source_in("LIBERO's frame") or blind.source_in("cuRobo") or blind.engine_in("mujoco_link0") or not blind.engine_in("`mujoco.mj_step`"):
        print(f"FAIL check-blind-spec: blind.public no longer removes what it must ({probe})")
        return 2
    bad: list[str] = []
    std = repo / "embodied_first_exam/standard"
    # R1 / R2: the layers and the servers with handlers of their own
    repo_level = not a.tasks           # task dirs given: R3-R5 on them only
    for rel in (LAYERS if repo_level else ()):
        src = (repo / rel).read_text()
        if "import blind" not in src or src.count("blind.public(") < 2:
            bad.append(f"R1 {rel}: its JSON and RCB1 answers do not pass blind.public()")
        if DETAIL_RE.search(src):
            bad.append(f"R2 {rel}: a served error carries the exception's text (blind.error_text(exc))")
    for rel in (("embodied_first_exam/standard/realtime/rcb_realtime.py", "embodied_first_exam/standard/agent_end/rcb_agent_end.py")
                if repo_level else ()):
        if DETAIL_RE.search((repo / rel).read_text()):
            bad.append(f"R2 {rel}: a served error carries the exception's text (blind.error_text(exc))")
    for p in (servers(repo) if repo_level else ()):
        rel = str(p.relative_to(repo))
        if exempt(rel):
            continue
        src = p.read_text(errors="replace")
        if own_handler(src) and "eai_std" not in rel and not ("import blind" in src and "blind.public(" in src):
            bad.append(f"R1 {rel}: an HTTP handler of its own that does not send through blind.public()")
        for m in DETAIL_RE.finditer(src):
            bad.append(f"R2 {rel}:{src[:m.start()].count(chr(10)) + 1}: a served error carries the exception's text")
        bad += [f"R8 {rel}:{ln}: a free-text literal names {hit} (reword it, or mark a never-served one `# {NOT_SERVED}`)"
                for ln, hit in free_text_literals(src, blind.name_in, blind.drop_key)]
    # R6: the rename table (blind_names.json): an internal name has one public name, a public name is no internal name
    # and names no simulator or benchmark
    try:
        tables = json.loads((std / "blind_names.json").read_text())["benchmarks"] if repo_level else {}
        seen: dict = {}
        for bench, table in tables.items():
            for internal, pub in table.items():
                if seen.setdefault(internal, pub) != pub:
                    bad.append(f"R6 blind_names.json: {internal!r} has two public names")
                if pub in seen and pub != internal and pub in tables.get(bench, {}):
                    bad.append(f"R6 blind_names.json {bench}: public name {pub!r} is also an internal name")
                if blind.name_in(pub):
                    bad.append(f"R6 blind_names.json {bench}: public name {pub!r} names {blind.name_in(pub)}")
    except (OSError, ValueError, KeyError) as exc:
        bad.append(f"R6 embodied_first_exam/standard/blind_names.json: unreadable ({exc})")
    # R3 / R5: the Dockerfiles
    only = [Path(x).resolve() for x in a.tasks]
    def task_glob(pat: str) -> list:
        if not only:
            return sorted(repo.glob("tasks/*/*/" + pat))
        return sorted(p for d in only for p in d.glob(pat))
    def rel_of(p: Path) -> str:
        try:
            return str(p.relative_to(repo))
        except ValueError:
            return str(p)
    for d in task_glob("environment/sim/Dockerfile"):
        task = d.parents[2].name
        if task.endswith("-privileged") or exempt(rel_of(d)):
            continue
        t = d.read_text().replace("\\\n", " ")
        if re.search(r"standard-files\S*\s[^\n]*/rcb1\.py", t) and not ("/blind.py" in t and "/blind_names.json" in t):
            bad.append(f"R3 {rel_of(d)}: takes rcb1.py from standard-files but not /blind.py and /blind_names.json")
    for d in task_glob("environment/Dockerfile"):
        if re.search(r"blind(?:\.py|_names\.json)", d.read_text()):
            bad.append(f"R5 {rel_of(d)}: blind.py or blind_names.json in the agent's container")
    # R7: every mode's instruction.md
    for f in task_glob("instruction.md"):
        task, bench = f.parent.name, f.parent.parent.name
        s = f.read_text(errors="replace")
        for name in INSTR_IMPORT_NAMES.get(bench, ()):
            s = re.sub(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", "", s)
        blind_mode = task.endswith("-standard") or "-realtime" in task
        hit = blind.name_in(s) if blind_mode else blind.source_in(s)
        if hit:
            bad.append(f"R7 {rel_of(f)}: names {hit} (the agent reads this file)")
    # R4: what the agent's container gets
    for rel in (AGENT_FILES if repo_level else ()):
        p = std / rel
        if not p.exists():
            bad.append(f"R4 embodied_first_exam/standard/{rel}: missing (listed in AGENT_FILES)")
            continue
        for i, line in enumerate(p.read_text().splitlines(), 1):
            hit = blind.name_in(line)
            if hit:
                bad.append(f"R4 embodied_first_exam/standard/{rel}:{i}: names {hit} (the agent reads this file)")
    for mf in task_glob("environment/efe_mcp/manifest.json"):
        m = json.loads(mf.read_text())
        keys = [k for k in MANIFEST_KEYS if k in m]
        if keys:
            bad.append(f"R4 {rel_of(mf)}: names {keys} (the agent reads this file)")
        hit = blind.name_in(json.dumps(m))
        if hit:
            bad.append(f"R4 {rel_of(mf)}: names {hit}")
    if bad:
        print(f"FAIL check-blind-spec: {len(bad)} finding(s)")
        for b in bad[:200] if not LIST else bad:
            print("  " + b)
        if len(bad) > 200:
            print(f"  ... and {len(bad) - 200} more")
        return 1
    print("check-blind-spec: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
