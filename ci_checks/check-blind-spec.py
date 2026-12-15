#!/usr/bin/env python3
"""The blind rule of the standard and realtime modes (docs/protocol/eai-standard.md, "Never provided";
embodied_first_exam/standard/blind.py): nothing the agent reads names the simulator, a simulation parameter, or the
benchmark, suite or task. Static: no simulator, no docker. Rules (a finding of R1-R6 fails: exit 1):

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
  R6  blind_names.json maps each internal name to one public name that names no simulator or benchmark.

Advisory (exit 3 when R1-R6 hold): string literals of free text in the servers' sources that name a simulator or a
benchmark. blind.public() makes them neutral when served; the author's own wording is better.

The task families that are not blind by design (a task that hands the agent a model of its own to tune, a match whose
exported core is unchanged) are BLIND_EXEMPT below, each with its reason.

    python3 ci_checks/check-blind-spec.py [--repo DIR] [--list]     # --list: every advisory finding, not a summary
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


def free_text_literals(src: str, name_in) -> list[tuple[int, str]]:
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    doc = {id(n.body[0].value) for n in ast.walk(tree)
           if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and n.body
           and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc and " " in n.value.strip():
            hit = name_in(n.value)
            if hit:
                out.append((n.lineno, hit))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(HERE.parent))
    ap.add_argument("--list", action="store_true")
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
    if probe != {"note": "the robot's frame, see a.py"} or not blind.name_in("Isaac Sim") or blind.name_in("a behavior"):
        print(f"FAIL check-blind-spec: blind.public no longer removes what it must ({probe})")
        return 2
    bad: list[str] = []
    std = repo / "embodied_first_exam/standard"
    # R1 / R2: the layers and the servers with handlers of their own
    for rel in LAYERS:
        src = (repo / rel).read_text()
        if "import blind" not in src or src.count("blind.public(") < 2:
            bad.append(f"R1 {rel}: its JSON and RCB1 answers do not pass blind.public()")
        if DETAIL_RE.search(src):
            bad.append(f"R2 {rel}: a served error carries the exception's text (blind.error_text(exc))")
    for rel in ("embodied_first_exam/standard/realtime/rcb_realtime.py", "embodied_first_exam/standard/agent_end/rcb_agent_end.py"):
        if DETAIL_RE.search((repo / rel).read_text()):
            bad.append(f"R2 {rel}: a served error carries the exception's text (blind.error_text(exc))")
    advisory: list[str] = []
    for p in servers(repo):
        rel = str(p.relative_to(repo))
        if exempt(rel):
            continue
        src = p.read_text(errors="replace")
        if own_handler(src) and "eai_std" not in rel and not ("import blind" in src and "blind.public(" in src):
            bad.append(f"R1 {rel}: an HTTP handler of its own that does not send through blind.public()")
        for m in DETAIL_RE.finditer(src):
            bad.append(f"R2 {rel}:{src[:m.start()].count(chr(10)) + 1}: a served error carries the exception's text")
        advisory += [f"{rel}:{ln}: names {hit}" for ln, hit in free_text_literals(src, blind.name_in)]
    # R6: the rename table (blind_names.json): an internal name has one public name, a public name is no internal name
    # and names no simulator or benchmark
    try:
        tables = json.loads((std / "blind_names.json").read_text())["benchmarks"]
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
    for d in sorted(repo.glob("tasks/*/*/environment/sim/Dockerfile")):
        task = d.parents[2].name
        if task.endswith("-privileged") or exempt(str(d.relative_to(repo))):
            continue
        t = d.read_text().replace("\\\n", " ")
        if re.search(r"standard-files\S*\s[^\n]*/rcb1\.py", t) and not ("/blind.py" in t and "/blind_names.json" in t):
            bad.append(f"R3 {d.relative_to(repo)}: takes rcb1.py from standard-files but not /blind.py and /blind_names.json")
    for d in sorted(repo.glob("tasks/*/*/environment/Dockerfile")):
        if re.search(r"blind(?:\.py|_names\.json)", d.read_text()):
            bad.append(f"R5 {d.relative_to(repo)}: blind.py or blind_names.json in the agent's container")
    # R4: what the agent's container gets
    for rel in AGENT_FILES:
        p = std / rel
        if not p.exists():
            bad.append(f"R4 embodied_first_exam/standard/{rel}: missing (listed in AGENT_FILES)")
            continue
        for i, line in enumerate(p.read_text().splitlines(), 1):
            hit = blind.name_in(line)
            if hit:
                bad.append(f"R4 embodied_first_exam/standard/{rel}:{i}: names {hit} (the agent reads this file)")
    for mf in sorted(repo.glob("tasks/*/*/environment/efe_mcp/manifest.json")):
        m = json.loads(mf.read_text())
        keys = [k for k in MANIFEST_KEYS if k in m]
        if keys:
            bad.append(f"R4 {mf.relative_to(repo)}: names {keys} (the agent reads this file)")
        hit = blind.name_in(json.dumps(m))
        if hit:
            bad.append(f"R4 {mf.relative_to(repo)}: names {hit}")
    if bad:
        print(f"FAIL check-blind-spec: {len(bad)} finding(s)")
        for b in bad[:200] if not LIST else bad:
            print("  " + b)
        if len(bad) > 200:
            print(f"  ... and {len(bad) - 200} more")
        return 1
    if advisory:
        files: dict[str, int] = {}
        for x in advisory:
            files[x.split(":")[0]] = files.get(x.split(":")[0], 0) + 1
        print(f"check-blind-spec: R1-R6 hold; {len(advisory)} free-text literal(s) in {len(files)} server source(s) name a "
              "simulator or benchmark (blind.public() makes them neutral when served; better reworded at the source):")
        for x in (advisory if a.list else [f"{f}: {n}" for f, n in sorted(files.items(), key=lambda kv: -kv[1])]):
            print("  " + x)
        return 3
    print("check-blind-spec: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
