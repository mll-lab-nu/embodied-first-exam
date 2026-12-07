#!/usr/bin/env bash
# INVARIANT (docs/protocol/invariants.md H.1 verifier isolation, H.3 the standard trust boundary's topology, H.4 evidence
# from a sidecar, H.6 egress): part of the required CI job `invariants` (ci_checks/run_invariants.sh); no task value can
# turn a rule here off. The verifier must run in its own sandbox, never in the container the agent controlled.
# task.toml: [verifier].environment_mode = "separate"; tests/Dockerfile exists and ships /tests/test.sh (image pins:
# ci_checks/check-dockerfile.sh, advisory). Agent egress (H.6): a task is on the allowlist, whose hosts are those of
# scripts/set_agent_egress.py (one list for every task; an empty one breaks the agent's model API), unless its author
# declares open egress, `[agent] network_mode = "public"` (and no allowed_hosts).
# invariants.md H.1 adds two rules, because Harbor mounts /logs/verifier read-write into the agent's container and some
# simulators keep a cache of generated code:
# - tests/test.sh empties /logs/verifier before anything else (a planted reward.json must not survive a grader crash):
#   `rm -rf /logs/verifier/*`, or `find /logs/verifier -mindepth 1 ... -exec rm ...` (the form that keeps Harbor's
#   test-stdout.txt). Every task.
# - no writable volume crosses the trust boundary: named volumes mounted by a trusted container (the verifier, a
#   standard task's sim sidecar) are *_trusted and never mounted by the agent's container. Every task.
# The compose file is read without a YAML library, so the reader fails closed: a volumes entry or a service line it
# does not understand is a failure, never skipped (a trailing comment once hid every volume of a service from this
# check; ci_checks/check-ci-selftest.py now mutates real tasks and requires each rule to fire). Also, for every
# service but the generated rcb_monitor: nothing that widens a container (privileged, cap_add, devices, the host's
# namespaces, volumes_from ...), no published port on a sidecar, the agent's container binds only directories the
# runner names through an environment variable (never the task's own ./sim, ../tests, ../solution or a docker socket),
# beacons read-only; standard modes: the verifier's evidence is collected from a sidecar, never from `main`.
# Review round 3 (M4, M5) closed four ways around these rules, all of them green before:
# - a service with `networks:` or `network_mode:` is one Harbor's egress control leaves alone (harbor 0.23
#   docker.py _egress_controlled_service_names routes only services without either key through the allowlist): not
#   allowed on any service but the generated rcb_monitor (`network_mode: none`, ci_checks/check-monitor.py);
# - a volume source with a variable is a runner-named directory only as the whole source `${RCB_NAME}` or
#   `${RCB_NAME:?message}`, or a fixed subdirectory of it (`${RCB_NAME:?message}/sub/dir`: plain names, no `.`, `..`,
#   variable or glob): a default (`${V:-rcb_x_trusted}`, `${D:-./sim}`), a variable the runner does not own
#   (`${PWD}`, `${CONTEXT_DIR}`) or any other path after it resolves to a trusted volume, a task file or a host path;
# - the BEHAVIOR Data Bundle key (omnigibson.key, at the root of $RCB_BEHAVIOR_DATA and $RCB_MANIGUARD_DATA, KEY_DIRS)
#   never reaches the agent's container (docs/protocol/invariants.md H.1): main mounts such a directory only by key-free
#   subdirectories, never whole and never the key, and neither main's compose service nor its Dockerfile names the key;
#   a task whose main mounts one has the og_assets service (the only one that mounts the key, built from main's
#   Dockerfile, embodied_first_exam/og_assets/og_assets.py) and main's Dockerfile installs its decrypt_file(); main's
#   parts of the directory are read-only, no other service mounts it whole (a standard mode's sim excepted), and what
#   og_assets runs is pinned (its keys, its exact serve command with --root its read-only mount and --port main's
#   RCB_OG_ASSETS_URL, its healthcheck, restart: unless-stopped; main waits for it healthy; the agent network is the
#   allowlist), and its record reaches the verifier (the task.toml artifact, tests/Dockerfile's og_assets.py,
#   `og_assets.py verdict` in tests/test.sh);
# - the file's top level holds `services:` and `volumes:` only, and a top-level volume is a bare name: `name:`,
#   `external:` and `driver_opts:` alias one volume under two names or bind a path, `secrets:` / `configs:` /
#   `include:` hand a container files of the task;
# - H.6 for the verifier: [verifier] network_mode = "no-network" on every task, no other policy in
#   [verifier.environment], and no service of tests/docker-compose.yaml with `networks` or a `network_mode` other than none;
# - a service takes no `secrets`, `configs` or `env_file` (the same files by another road); `build` only as BUILD_KEYS
#   allows (main: `cache_from`; a sidecar: a Dockerfile of environment/ and `cache_from`), none in tests/.
t="$1"; python3 - "$t" "$(cd "$(dirname "$0")/.." && pwd)" <<'PY'
import sys, tomllib, pathlib, re
t = pathlib.Path(sys.argv[1]); root = pathlib.Path(sys.argv[2]); rc = 0
def fail(m):
    global rc; print(f"FAIL {t}: {m}"); rc = 1
d = tomllib.load(open(t / "task.toml", "rb"))
if (d.get("verifier") or {}).get("environment_mode") != "separate": fail('[verifier].environment_mode must be "separate"')
ag = d.get("agent") or {}
# invariants.md H.6: the default is the allowlist; open egress is the task author's own declaration in Harbor's own field,
# `[agent] network_mode = "public"` (task_conventions.network_of), never a list kept here
md = d.get("metadata") or {}
if "network" in md:
    fail(f'[metadata] network = {md["network"]!r}: the egress is declared by [agent] network_mode alone: delete the `network = ...` line from [metadata] by hand and declare the egress in [agent]: network_mode = "allowlist" with allowed_hosts = scripts/set_agent_egress.py HOSTS, or network_mode = "public" for open egress')
if ag.get("network_mode") == "public":
    if "allowed_hosts" in ag:
        fail('[agent] network_mode = "public" (open egress) with allowed_hosts: drop the list, or put the task on the allowlist')
elif ag.get("network_mode") != "allowlist":
    fail('[agent].network_mode must be "allowlist" (docs/protocol/invariants.md H.6: the model APIs and the package registries; scripts/set_agent_egress.py allowlist writes it), or "public" where the task\'s author chose open egress')
elif not ag.get("allowed_hosts"):
    fail('[agent] allowlist without allowed_hosts (the agent could not reach its model API)')
else:
    # one allowlist for every task: scripts/set_agent_egress.py HOSTS (a task that lacks a model API's host ends as a 0
    # without having acted; one that adds a host opens what the others close)
    m = re.search(r"(?s)^HOSTS = \[(.*?)\]", (root / "scripts/set_agent_egress.py").read_text(), re.M)
    hosts = re.findall(r'"([^"]+)"', m.group(1)) if m else []
    if not hosts: fail("cannot read HOSTS from scripts/set_agent_egress.py (the allowlist every task must have)")
    elif sorted(ag["allowed_hosts"]) != sorted(hosts):
        fail(f"[agent].allowed_hosts differs from scripts/set_agent_egress.py HOSTS (missing {sorted(set(hosts) - set(ag['allowed_hosts']))}, extra {sorted(set(ag['allowed_hosts']) - set(hosts))})")
# invariants.md H.6, the verifier: "the verifier has no network". Harbor 0.23 applies [verifier] network_mode to the separate
# verifier environment while tests/test.sh runs (trial/network_policy.py resolve_verifier_phase_policy: the egress sidecar's
# deny-all on every service of tests/docker-compose.yaml without a network setting of its own); without the key the
# verifier keeps the baseline, [verifier.environment]'s network_mode, by default public. The baseline itself may only be
# no-network too (or unset). task_conventions.normalize writes the line (normalize_verifier_network).
ver = d.get("verifier") or {}
if ver.get("network_mode") != "no-network" or "allowed_hosts" in ver:
    fail('[verifier].network_mode must be "no-network" (docs/protocol/invariants.md H.6: the verifier has no network; scripts/task_conventions.py normalize writes it), not '
         + (repr(ver["network_mode"]) if "network_mode" in ver else "unset (Harbor: the verifier environment's baseline, public)")
         + (" with allowed_hosts" if "allowed_hosts" in ver else ""))
venv = ver.get("environment") or {}
if venv.get("network_mode", "no-network") != "no-network" or "allowed_hosts" in venv:
    fail(f'[verifier.environment] sets network_mode = {venv.get("network_mode")!r}{" / allowed_hosts" if "allowed_hosts" in venv else ""}: leave it out (the verifier phase is no-network) or set "no-network" (docs/protocol/invariants.md H.6)')
# Harbor lets a step's own policy override [agent] (trial/network_policy.py: `[[steps]]` with `[steps.agent]`): no task has
# steps, and one that sets a network policy there would open what [agent] closes, and what a run's gateway-only copy narrows
for st in d.get("steps") or []:
    for role in ("agent", "verifier", "environment"):
        if isinstance(st, dict) and {"network_mode", "allowed_hosts"} & set((st.get(role) or {})):
            fail(f"[[steps]] {st.get('name', '?')}: a step sets its own network policy ([steps.{role}]); the task's [agent] / [verifier] policy must be the only one")
df = t / "tests/Dockerfile"
if not df.is_file(): fail("tests/Dockerfile missing (separate verifier image)")
elif "test.sh" not in df.read_text(): fail("tests/Dockerfile must COPY test.sh into /tests/")

# test.sh clears /logs/verifier first
CLEAR_LOGS = re.compile(r"^(rm\s+-[rRf]+\s+/logs/verifier/\*(\s|;|&|$)|find\s+/logs/verifier\s+-mindepth\s+1\b.*(-delete|-exec\s+rm))")
sh = t / "tests/test.sh"
if sh.is_file():
    cmds = [ln.strip() for ln in sh.read_text().splitlines() if ln.strip() and not ln.strip().startswith("#")]
    cmds = [c for c in cmds if not re.match(r"(set\s|mkdir\s+-p\s+/logs/verifier\s*$)", c)]
    if not cmds or not CLEAR_LOGS.match(cmds[0]):
        fail("tests/test.sh must empty /logs/verifier before anything else (`rm -rf /logs/verifier/*`, or find ... -exec rm keeping test-stdout.txt)")


def uncomment(line: str) -> str:
    """The line without its trailing comment (a `#` at the start or after white space, outside quotes)."""
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q: q = None
        elif ch in "'\"": q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"): return line[:i].rstrip()
    return line.rstrip()


BIND = (".", "/", "$", "~")     # a volume source that is a host path (bind mount), not a named volume
# A source with a variable: the whole source is one of the runner's directories (RUNNER_DIRS), without a default.
# Anything else (a default, another variable, a path or a name around it) resolves to something this reader cannot see.
# The runner's directories, each a host directory the runner sets for the tasks that need it (docs/protocol/invariants.md
# H.1): the BEHAVIOR Data Bundle (behavior-1k, ispatialgym), ManiGuard's data directory, RoboWits' BlenderKit assets. A
# new one is registered here, in review.
RUNNER_DIRS = ("RCB_BEHAVIOR_DATA", "RCB_MANIGUARD_DATA", "RCB_ROBOWITS_BLENDERKIT")
RUNNER_DIR = re.compile(r"^\$\{(" + "|".join(RUNNER_DIRS) + r")(:?\?[^}]*)?\}(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$")
VAR_RULE = ("a variable in a volume source must be the whole source, `${RCB_NAME}` or `${RCB_NAME:?message}`, or a fixed "
            "subdirectory of it, `${RCB_NAME:?message}/sub/dir` (no default; plain names after it: no `.`, `..`, variable or "
            f"glob), and RCB_NAME one of the runner's directories ({', '.join(RUNNER_DIRS)})")
TOP_LEVEL = ("services", "volumes")
LONG_KEYS = r"(type|source|target|read_only|bind|volume|tmpfs|consistency)"


def compose_services(compose: pathlib.Path):
    """({service: {"keys": {key: inline value}, "mounts": [(kind, source, rest)], "build": {key: value}}}, [what could not
    be read]).
    kind: "volume" (a named volume) or "bind"; rest: target and mode of the short form (`/cache:ro`), or "ro" / "" for
    the long form. Indentation-based (2 spaces a level, as images/monitor/rcb_monitor/inject.py writes and requires), no YAML
    dependency; whatever it does not understand inside `services:` is reported, never skipped."""
    out, bad = {}, []
    svc, in_services, in_vols, item, top, first = None, False, False, None, None, False
    in_build = False

    def close():
        nonlocal item
        if item is not None:
            typ, src = item.get("type", "volume"), item.get("source", "")
            if "$" in src and not RUNNER_DIR.match(src):
                bad.append(f"service {svc}: volume source `{src}`: {VAR_RULE}")
            elif typ in ("volume", "bind") and src:
                kind = "bind" if typ == "bind" or src.startswith(BIND) else "volume"
                out[svc]["mounts"].append((kind, src, "ro" if item.get("read_only", "").lower() == "true" else ""))
            elif typ not in ("tmpfs",):
                bad.append(f"service {svc}: volume entry {item} (long form) not understood")
        item = None

    for n, raw in enumerate(compose.read_text().splitlines(), 1):
        line = uncomment(raw)
        if not line.strip(): continue
        if "\t" in line[: len(line) - len(line.lstrip())]:
            bad.append(f"line {n}: tab in the indentation"); continue
        ind = len(line) - len(line.lstrip())
        text = line.strip()
        if ind == 0:
            close(); in_services = bool(re.match(r"services\s*:\s*$", text)); svc = None; in_vols = False
            if text.startswith("services") and not in_services: bad.append(f"line {n}: `{text}` (services must be a block)")
            top = text.partition(":")[0].strip().strip("'\"")
            if top not in TOP_LEVEL:
                bad.append(f"line {n}: top-level `{top}` is not allowed (only {' and '.join(TOP_LEVEL)}: include, secrets, configs and networks reach files and networks this check does not read)")
            elif top == "volumes" and text.partition(":")[2].strip():
                bad.append(f"line {n}: `{text}` (top-level volumes must be a block of bare names)")
            continue
        if not in_services:
            # a top-level volume is a bare name (a volume of this trial only): `name:` / `external:` alias one volume
            # under two names (or name one that outlives the trial), `driver_opts:` binds a path
            if top == "volumes" and not (ind == 2 and re.match(r"""^['"]?[A-Za-z0-9_.-]+['"]?\s*:\s*(\{\s*\}|null|~)?$""", text)):
                bad.append(f"line {n}: top-level volume line `{text}` is not a bare name (no name:, external:, driver or driver_opts: a volume belongs to one trial and has one name)")
            continue
        if ind == 2:
            close(); in_vols = False
            m = re.match(r"""^['"]?([A-Za-z0-9_.-]+)['"]?\s*:\s*$""", text)
            if not m:
                bad.append(f"line {n}: `{text}` is not a service line"); svc = None; continue
            svc = m.group(1); out[svc] = {"keys": {}, "mounts": [], "build": {}}; first = True
            continue
        if svc is not None and first and ind != 4:      # a service whose keys sit deeper would be read as having none
            bad.append(f"line {n}: service {svc}: `{text}` at an unexpected indentation (a service's keys are indented 4 spaces)"); svc = None; continue
        first = False
        if svc is None or ind < 4 or ind == 3:
            bad.append(f"line {n}: `{text}` at an unexpected indentation"); continue
        if ind == 4:
            close(); in_vols = False; in_build = False
            m = re.match(r"""^['"]?([A-Za-z0-9_.<-]+)['"]?\s*:\s*(.*)$""", text)
            if not m:
                bad.append(f"line {n}: service {svc}: `{text}` is not a key"); continue
            key, val = m.group(1), m.group(2).strip()
            out[svc]["keys"][key] = val
            if key == "build":
                if val: bad.append(f"line {n}: service {svc}: build `{val}` (use the block form, one key a line)")
                in_build = True
            if key == "volumes":
                if not val: in_vols = True
                elif val.startswith("[") and val.endswith("]"):
                    for it in [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]:
                        src, _, rest = it.partition(":")
                        if "$" in it: bad.append(f"line {n}: service {svc}: volume entry `{it}`: {VAR_RULE} (and in the block form)")
                        out[svc]["mounts"].append(("bind" if src.startswith(BIND) else "volume", src, rest))
                else: bad.append(f"line {n}: service {svc}: volumes `{val}` not understood")
            continue
        if in_build:                                # build's keys: one `key: value` a line, read for BUILD_KEYS below
            m = re.match(r"""^([A-Za-z_]+)\s*:\s*(.*)$""", text)
            if ind != 6 or not m:
                bad.append(f"line {n}: service {svc}: `{text}` inside build not understood (one `key: value` a line)"); continue
            out[svc]["build"][m.group(1)] = m.group(2).strip(); continue
        if not in_vols: continue                    # deeper lines of other keys (environment, deploy, ...)
        if text.startswith("-"):
            close()
            body = text[1:].strip()
            m = re.match(rf"^{LONG_KEYS}\s*:\s*(.*)$", body)
            if m:                                    # long form: `- type: volume` / `source: x` / `target: /y`
                item = {m.group(1): m.group(2).strip().strip("'\"")}
                continue
            body = body.strip("'\"")
            if not body or body.startswith(("{", "[", "*", "&")):
                bad.append(f"line {n}: service {svc}: volume entry `{text}` not understood"); continue
            if "$" in body:                          # ${RCB_VAR:?message with : in it}:/target -> a bind named by the runner
                m = re.match(r"^(\$\{[^}]*\}(?:/[^:]*)?)(?::(.*))?$", body)
                if m and RUNNER_DIR.match(m.group(1)) and "$" not in (m.group(2) or ""):
                    out[svc]["mounts"].append(("bind", m.group(1), m.group(2) or ""))
                else: bad.append(f"line {n}: service {svc}: volume entry `{body}`: {VAR_RULE}")
                continue
            src, _, rest = body.partition(":")
            out[svc]["mounts"].append(("bind" if src.startswith(BIND) else "volume", src, rest))
            continue
        m = re.match(rf"^{LONG_KEYS}\s*:\s*(.*)$", text)
        if item is not None and m:
            item[m.group(1)] = m.group(2).strip().strip("'\""); continue
        if item is not None and re.match(r"^[a-z_]+\s*:", text): continue      # options under bind: / volume: (nocopy, ...)
        bad.append(f"line {n}: service {svc}: `{text}` inside volumes not understood")
    close()
    return out, bad


def named_volumes(services: dict) -> dict:
    return {s: [src for kind, src, _ in v["mounts"] if kind == "volume"] for s, v in services.items()}


# The BEHAVIOR Data Bundle key (docs/protocol/invariants.md H.1): `omnigibson.key` at the root of these runner directories.
# In privileged mode the simulator runs in the agent's container, where the agent is root: whatever main can read (a
# file, an environment variable, a process's memory) can be sent to the model's provider. main mounts only key-free
# subdirectories; the og_assets service, built from main's own Dockerfile, holds the key and decrypts
# (embodied_first_exam/og_assets/og_assets.py).
KEY_DIRS = ("RCB_BEHAVIOR_DATA", "RCB_MANIGUARD_DATA")
KEY_FILE = "omnigibson.key"
OG_SERVICE, OG_URL, OG_INSTALL = "og_assets", "RCB_OG_ASSETS_URL", "/opt/og_assets/og_assets.py install"
OG_FILES = r"ghcr\.io/mll-lab-nu/efe:og-assets-files-[0-9.]+@sha256:[0-9a-f]{64}"
OG_COPY = re.compile(rf"^COPY --from={OG_FILES} /og_assets\.py /opt/og_assets/og_assets\.py$")
OG_TEST_COPY = re.compile(rf"^COPY --from={OG_FILES} /og_assets\.py /tests/og_assets\.py$")
# og_assets holds the key: what it runs is pinned. Its keys (the monitor adds the caps and LP_NUM_THREADS), its one
# command, its healthcheck.
OG_KEYS = ("build", "working_dir", "volumes", "restart", "command", "healthcheck", "cpus", "mem_limit", "pids_limit")
OG_COMMAND = '["python", "/opt/og_assets/og_assets.py", "serve", "--root", "{root}", "--port", "{port}"]'
OG_HEALTH = ('    healthcheck:\n      test: ["CMD", "python", "/opt/og_assets/og_assets.py", "ready", "--port", "{port}"]\n'
             "      interval: 10s\n      timeout: 10s\n      retries: 3\n      start_period: 120s")
# the one environment it may have: the monitor's generated LP_NUM_THREADS (inject.py render_threads, every capped service)
OG_ENV = re.compile(r'^    environment:   # rcb-monitor\n      LP_NUM_THREADS: "[1-9][0-9]*"   # rcb-monitor$', re.M)
OG_DEPENDS = "    depends_on:\n      og_assets:\n        condition: service_healthy"
OG_RECORD = "/var/og-assets/"   # og_assets.py STATUS: the service's record, collected for the verifier's `verdict`


def key_dir_of(src: str):
    """(variable, path after it) when a mount source is a key-holding runner directory or a path in one, else None."""
    m = re.match(r"^\$\{(RCB_[A-Z0-9_]+)(:?\?[^}]*)?\}(.*)$", src)
    return (m.group(1), m.group(3)) if m and m.group(1) in KEY_DIRS else None


def service_text(compose: pathlib.Path, svc: str) -> str:
    """The service's lines in the compose file, comments removed."""
    out, cur = [], None
    for raw in compose.read_text().splitlines():
        line = uncomment(raw)
        m = re.match(r"^  ['\"]?([A-Za-z0-9_.-]+)['\"]?\s*:\s*$", line)
        if m: cur = m.group(1)
        elif line.strip() and not line.startswith("  "): cur = None
        elif cur == svc: out.append(line)
    return "\n".join(out)


def key_dir_problems(services: dict) -> None:
    main = services.get("main", {"mounts": [], "keys": {}, "build": {}})
    used = []
    for kind, src, rest in main["mounts"]:
        k = key_dir_of(src) if kind == "bind" else None
        if not k: continue
        var, sub = k
        used.append(var)
        if not sub.strip("/"):
            fail(f"the agent container mounts ${{{var}}} whole: it holds the BEHAVIOR Data Bundle key ({KEY_FILE}); mount its key-free subdirectories (behavior-1k-assets/, omnigibson-robot-assets/, ...) and let the {OG_SERVICE} service decrypt (docs/protocol/invariants.md H.1)")
        elif KEY_FILE in sub.split("/"):
            fail(f"the agent container mounts the BEHAVIOR Data Bundle key (${{{var}}}{sub}) (docs/protocol/invariants.md H.1)")
        elif "ro" not in rest.split(":")[1:]:
            fail(f"the agent container mounts ${{{var}}}{sub} writable (the licensed dataset's parts are read-only: `:ro`)")
    # the key, as its directory whole or as the file: og_assets only (and a standard mode's simulator sidecar, where the
    # agent's code never runs). Any other service is in the trial's network namespace with main, so whatever it can read
    # it can serve to main.
    for svc, info in services.items():
        if svc in ("main", OG_SERVICE) or (sidecar_mode and svc == "sim"): continue
        for kind, src, rest in info["mounts"]:
            k = key_dir_of(src) if kind == "bind" else None
            if k and not k[1].strip("/"):
                fail(f"service {svc}: mounts ${{{k[0]}}} whole, with the BEHAVIOR Data Bundle key: only {OG_SERVICE} (and a standard mode's sim) may (docs/protocol/invariants.md H.1)")
            elif k and KEY_FILE in k[1].split("/"):
                fail(f"service {svc}: mounts the BEHAVIOR Data Bundle key (${{{k[0]}}}{k[1]}): only {OG_SERVICE} (and a standard mode's sim) may hold it (docs/protocol/invariants.md H.1)")
    for svc in services:
        if svc != OG_SERVICE and not (sidecar_mode and svc == "sim") and KEY_FILE in service_text(env_c, svc):
            fail(f"service {svc}: its compose service names {KEY_FILE} (the BEHAVIOR Data Bundle key is read by {OG_SERVICE} alone, and by a standard mode's sim; docs/protocol/invariants.md H.1)")
    dfile = t / "environment/Dockerfile"
    dlines = [ln.strip() for ln in (dfile.read_text().splitlines() if dfile.is_file() else []) if ln.strip() and not ln.strip().startswith("#")]
    froms = [i for i, ln in enumerate(dlines) if ln.upper().startswith("FROM ")]
    final = dlines[froms[-1]:] if froms else dlines
    for ln in dlines:
        if re.match(r"^(ENV|ARG|LABEL)\s", ln, re.I) and KEY_FILE in ln:
            fail(f"environment/Dockerfile: `{ln[:80]}` names {KEY_FILE} in the agent's image (docs/protocol/invariants.md H.1)")
    for ln in final:
        if re.match(r"^(COPY|ADD)\s", ln, re.I) and re.search(r"\.key(\s|$)", ln):
            fail(f"environment/Dockerfile: `{ln[:80]}` copies a key into the agent's image (docs/protocol/invariants.md H.1)")
    tsh = t / "tests/test.sh"
    runs_verdict = any(re.search(r"/tests/og_assets\.py verdict$", uncomment(ln).strip())
                       for ln in (tsh.read_text().splitlines() if tsh.is_file() else []))
    if not used:
        # the verdict reads the og_assets service's record, and its absence makes a failed episode infra: it belongs to a
        # task that has the service, no other
        if runs_verdict:
            fail(f"tests/test.sh runs `og_assets.py verdict` but the task has no {OG_SERVICE} service (main mounts no part of {' / '.join('$' + k for k in KEY_DIRS)})")
        return
    og = services.get(OG_SERVICE)
    if og is None:
        fail(f"main mounts parts of ${{{used[0]}}} but there is no {OG_SERVICE} service to decrypt the assets (embodied_first_exam/og_assets/og_assets.py)"); return
    b = {k: v.strip("'\"") for k, v in og["build"].items()}
    if b.get("context") != "." or b.get("dockerfile") != "Dockerfile":
        fail(f"service {OG_SERVICE}: built from main's own Dockerfile (`context: .`, `dockerfile: Dockerfile`), not {b}")
    for k in og["keys"]:
        if k == "environment":
            raw, cur = [], None                  # the service's raw lines (the generated marks are comments)
            for ln in env_c.read_text().splitlines():
                m = re.match(r"^  ['\"]?([A-Za-z0-9_.-]+)['\"]?\s*:\s*(#.*)?$", ln)
                if m: cur = m.group(1)
                elif ln.strip() and not ln.startswith(" ") and not ln.startswith("#"): cur = None
                elif cur == OG_SERVICE: raw.append(ln)
            env, on = [], False
            for ln in raw:
                if re.match(r"^    environment\s*:", ln): on = True
                elif on and (re.match(r"^ {0,4}\S", ln)): on = False
                if on and ln.strip(): env.append(ln.rstrip())
            if not OG_ENV.fullmatch("\n".join(env)):
                fail(f"service {OG_SERVICE}: `environment` other than the monitor's generated LP_NUM_THREADS line (the service that holds the key runs only its pinned command)")
            continue
        if k not in OG_KEYS:
            fail(f"service {OG_SERVICE}: `{k}` is not allowed (the service that holds the key runs only its pinned command: {', '.join(OG_KEYS)})")
    roots = [(src, rest) for kind, src, rest in og["mounts"] if kind == "bind" and key_dir_of(src) and not key_dir_of(src)[1].strip("/")]
    others = [(kind, src, rest) for kind, src, rest in og["mounts"]
              if (src, rest) not in roots and not (kind == "volume" and src == "rcb_observe")]
    if not roots:
        fail(f"service {OG_SERVICE}: does not mount the data directory whole (it holds the key the service decrypts with)")
    for kind, src, rest in others:
        fail(f"service {OG_SERVICE}: mounts {src}:{rest} (only the data directory, read-only, and the monitor's beacon)")
    if len(roots) > 1:
        fail(f"service {OG_SERVICE}: mounts {len(roots)} data directories (one)")
    target = roots[0][1].split(":")[0] if roots else ""
    if roots and roots[0][1].split(":")[1:] != ["ro"]:
        fail(f"service {OG_SERVICE}: mounts the data directory `{roots[0][1]}` (read-only: `<target>:ro`)")
    url = re.search(rf"^      {OG_URL}:\s*http://127\.0\.0\.1:(\d+)\s*$", service_text(env_c, "main"), re.M)
    if not url:
        fail(f"main: no `{OG_URL}: http://127.0.0.1:<port>` (OmniGibson's decrypt_file() asks the {OG_SERVICE} service there)")
    port = url.group(1) if url else "<port of main's RCB_OG_ASSETS_URL>"
    want = OG_COMMAND.format(root=target, port=port)
    if og["keys"].get("command", "") != want:
        fail(f"service {OG_SERVICE}: command `{og['keys'].get('command', '')}` is not the service's own (`{want}`: --root its data directory's mount, --port main's {OG_URL})")
    og_text = service_text(env_c, OG_SERVICE)
    if OG_HEALTH.format(port=port) not in og_text:
        fail(f"service {OG_SERVICE}: no healthcheck `{OG_HEALTH.format(port=port).strip()}` (main starts once the service answers)")
    if og["keys"].get("restart", "").strip("'\"") != "unless-stopped":
        fail(f"service {OG_SERVICE}: `restart: unless-stopped` (a crashed service comes back; its record counts the restart)")
    if OG_DEPENDS not in service_text(env_c, "main"):
        fail(f"main: no `depends_on: og_assets: condition: service_healthy` (the agent starts once the service answers)")
    if ((d.get("agent") or {}).get("network_mode") or "public") == "public":
        fail(f"[agent] network_mode is public: Harbor then gives each service its own network namespace, where {OG_SERVICE} on 127.0.0.1 is out of main's reach and its port on the compose network within reach of more than main (the allowlist keeps the trial's services in one namespace)")
    if not any(OG_COPY.match(ln) for ln in final) or not any(ln.startswith("RUN ") and OG_INSTALL in ln for ln in final):
        fail(f"environment/Dockerfile: the final stage does not install og_assets (COPY --from=ghcr.io/mll-lab-nu/efe:og-assets-files-<version>@sha256:... /og_assets.py /opt/og_assets/og_assets.py, then RUN python {OG_INSTALL})")
    # the verifier reads the service's record: a restart or a failed request is not the agent's 0 (og_assets.py verdict)
    arts = [a for a in d.get("artifacts") or [] if isinstance(a, dict)]
    if not any(a.get("source") == OG_RECORD and a.get("service") == OG_SERVICE for a in arts):
        fail(f'task.toml: no artifact {{ source = "{OG_RECORD}", service = "{OG_SERVICE}" }} (the service\'s record, for the verifier)')
    tdf = t / "tests/Dockerfile"
    tdl = [ln.strip() for ln in (tdf.read_text().splitlines() if tdf.is_file() else [])]
    if not any(OG_TEST_COPY.match(ln) for ln in tdl):
        fail("tests/Dockerfile: no `COPY --from=ghcr.io/mll-lab-nu/efe:og-assets-files-<version>@sha256:... /og_assets.py /tests/og_assets.py`")
    if not runs_verdict:
        fail("tests/test.sh: does not run `/tests/og_assets.py verdict` after the grader (a restarted or failing og_assets service is not the agent's 0)")


env_c, test_c = t / "environment/docker-compose.yaml", t / "tests/docker-compose.yaml"
# The resource monitor's beacons (docs/protocol/resources.md): written only by the trusted rcb_monitor service, mounted read-only in
# the services it watches (ci_checks/check-monitor.py checks the read-only mounts); no write crosses the boundary.
BEACONS = {"rcb_limits", "rcb_observe"}
# Nothing that widens a container beyond its own namespaces and file system (the generated rcb_monitor service has
# its own rules: ci_checks/check-monitor.py). Sidecars publish no port: the agent reaches the service on localhost only.
WIDEN = ("privileged", "cap_add", "security_opt", "devices", "device_cgroup_rules", "volumes_from", "pid", "ipc", "uts",
         "cgroup", "cgroup_parent", "userns_mode", "extends", "<<",
         "oom_kill_disable", "oom_score_adj", "memswap_limit", "sysctls", "runtime")   # around the declared caps (§6)
# A service with its own network setting is not routed through Harbor's egress control: the task's allowlist would not
# apply to it (harbor 0.23, docker.py _egress_controlled_service_names).
OWN_NETWORK = ("network_mode", "networks")
# Files of the task or the host handed to a container by another road than `volumes:`.
HANDS_FILES = ("secrets", "configs", "env_file")
# `build`: main is built by Harbor from environment/Dockerfile, so its `build` may only add `cache_from` (a prebuilt image
# whose layers the build may take: a base stage the task builds itself when the image cannot be pulled,
# scripts/task_conventions.py normalize_base_stages); a sidecar may be built from a Dockerfile of the task's
# environment/ directory (relative paths, no `..`), with `cache_from`. Each cache_from entry is a registry image
# reference: no `type=local,src=<host path>`, no variable. Nothing else (args, secrets, ssh, additional_contexts,
# network, a context outside the task).
BUILD_KEYS = {"main": ("cache_from",), "*": ("context", "dockerfile", "cache_from")}
IMAGE_REF = re.compile(r"^[a-z0-9.-]+(:\d+)?/[A-Za-z0-9._/-]+(:[A-Za-z0-9._-]+)?(@sha256:[0-9a-f]{64})?$")


def build_problems(svc: str, build: dict) -> list[str]:
    allowed = BUILD_KEYS.get(svc, BUILD_KEYS["*"])
    out = [f"service {svc}: `build` is not allowed beyond {', '.join(allowed)} (`{k}`)" for k in build if k not in allowed]
    for k in ("context", "dockerfile"):
        v = build.get(k, "").strip("'\"")
        if k in build and (not v or v.startswith(("/", "~", "$")) or "$" in v or ".." in pathlib.PurePosixPath(v).parts or ":" in v):
            out.append(f"service {svc}: `build` {k} `{v}` must be a relative path inside environment/ (no `..`, no variable)")
    if "cache_from" in build:
        v = build["cache_from"]
        refs = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()] if v.startswith("[") and v.endswith("]") else None
        if refs is None:
            out.append(f"service {svc}: `build` cache_from `{v}` (an inline list of registry image references)")
        for r in refs or []:
            if not IMAGE_REF.match(r):
                out.append(f"service {svc}: `build` cache_from `{r}` is not a registry image reference (no type=, no host path, no variable)")
    return out
# the mode registry (docs/protocol/tasks.md#modes): RCB_MODES_TABLE from run_all.sh, "<mode> <sidecar 0|1> <twin>" longest first
import os
_table = os.environ.get("RCB_MODES_TABLE", "")
if not _table:
    sys.path.insert(0, str(root / "scripts")); import task_conventions as _tc; _table = _tc.modes_table()
_modes = [l.split() for l in _table.splitlines() if l.strip()]
mode = next((m for m, _s, _t in _modes if t.name.endswith("-" + m)), "")
sidecar_mode = any(m == mode and s == "1" for m, s, _t in _modes)
if env_c.is_file():
    services, bad = compose_services(env_c)
    for b in bad: fail(f"environment/docker-compose.yaml: {b} (ci_checks/check-verifier-isolation.sh reads no YAML: keep to the block form)")
    for svc, info in services.items():
        if svc == "rcb_monitor": continue
        for k in WIDEN:
            if k in info["keys"]: fail(f"service {svc}: `{k}` is not allowed (it widens the container beyond its own namespaces and files)")
        for k in OWN_NETWORK:
            if k in info["keys"]: fail(f"service {svc}: `{k}` is not allowed (Harbor's egress control skips a service with its own network setting: the allowlist would not apply; a sidecar is reached on localhost only, docs/protocol/tasks.md#modes)")
        for k in HANDS_FILES:
            if k in info["keys"]: fail(f"service {svc}: `{k}` is not allowed (it hands the container files of the task or the host outside `volumes:`)")
        if "build" in info["keys"]:
            for b in build_problems(svc, info["build"]): fail(b)
        if svc != "main":
            for k in ("ports", "expose"):
                if k in info["keys"]: fail(f"sidecar {svc}: `{k}` is not allowed (the agent reaches a sidecar on localhost only, docs/protocol/tasks.md#modes)")
        for kind, src, rest in info["mounts"]:
            if kind == "bind":
                if svc == "main" and not src.startswith("$"):
                    fail(f"the agent container bind-mounts {src} (only a directory the runner names through an environment variable; never the task's own files or a socket)")
                continue
            if src in BEACONS:
                if "ro" not in rest.split(":"): fail(f"service {svc}: mounts the beacon volume {src} writable")
                continue
            if svc == "main" and src.endswith("_trusted"): fail(f"the agent container mounts trusted volume {src}")
            if svc != "main" and not src.endswith("_trusted"): fail(f"sidecar {svc} mounts {src}, which is not a *_trusted volume")
    key_dir_problems(services)
    if sidecar_mode:
        # the verifier's evidence comes from a sidecar (a channel the agent cannot write), never from the agent's container
        sidecars = [s for s in services if s not in ("main", "rcb_monitor")]
        for a in d.get("artifacts") or []:
            src = a if isinstance(a, str) else (a.get("source") or "")
            who = "main" if isinstance(a, str) else a.get("service", "main")
            if who == "main" and re.match(r"^/(data|out|var/rcb-monitor)(/|$)", src):
                fail(f"artifact {src} is collected from the agent's container (the evidence must come from a sidecar)")
            if who != "main" and who != "rcb_monitor" and who not in sidecars:
                fail(f"artifact {src}: service {who!r} is not a sidecar of environment/docker-compose.yaml")
        hooks = {h.get("service") for h in (d.get("verifier") or {}).get("collect") or [] if isinstance(h, dict)}
        if sidecars and not (hooks & set(sidecars)):
            fail("no [[verifier.collect]] hook on a sidecar (the sidecar ends the episode and finalizes its own record, docs/protocol/invariants.md H.4)")
if test_c.is_file():
    services, bad = compose_services(test_c)
    for b in bad: fail(f"tests/docker-compose.yaml: {b}")
    for v in named_volumes(services).get("main", []):
        if not v.endswith("_trusted"): fail(f"the verifier mounts {v}, which is not a *_trusted volume")
    for svc, info in services.items():
        for k in WIDEN + HANDS_FILES + ("build",):
            if k in info["keys"]: fail(f"tests/docker-compose.yaml: service {svc}: `{k}` is not allowed")
        # invariants.md H.6: Harbor's deny-all reaches only the services without a network setting of their own (docker.py
        # _egress_controlled_service_names); `network_mode: none` is the one setting that keeps a verifier service offline
        if "networks" in info["keys"]:
            fail(f"tests/docker-compose.yaml: service {svc}: `networks` is not allowed (Harbor's verifier deny-all would skip the service; docs/protocol/invariants.md H.6: the verifier has no network)")
        if "network_mode" in info["keys"] and info["keys"]["network_mode"].strip("'\"") != "none":
            nm = info["keys"]["network_mode"]
            fail(f"tests/docker-compose.yaml: service {svc}: `network_mode: {nm}` is not allowed (only `none`: Harbor's verifier deny-all skips a service with its own network setting; docs/protocol/invariants.md H.6)")
sys.exit(rc)
PY
