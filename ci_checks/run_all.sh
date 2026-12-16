#!/usr/bin/env bash
# Every check, in two tiers (docs/protocol/README.md: only the invariants of invariants.md bind):
#   1. the invariants: ci_checks/run_invariants.sh (the required CI job `invariants`); a failure fails this run (exit 1);
#   2. the advisory checks (the CI job `advisories`): ci_checks/parallel.py --advisory, findings are warnings (exit 3).
# Exit 0: everything clean; 1: an invariant failed (or the invariant run was incomplete); 3: advisory findings only.
#   run_all.sh [--tier invariants|advisory] [task dirs]   one tier only (default: both)
#   run_all.sh [task dirs]       the per-task checks (check-task.sh, scripts/task_conventions.py --check) on the given
#                                tasks (default: all), and every repo-level check
#   run_all.sh --changed [REV]   a pull request's scope (ci_checks/ci_scope.py; REV: diff REV..HEAD, default: the merge base
#                                with origin/main). Shared code changed -> the full suite (as with no arguments). Only
#                                some benchmarks' own paths changed -> the per-task checks on those benchmarks' tasks
#                                and the cheap repo-level checks on everything; the CI
#                                mutation self-test runs in the full suite only (it tests the shared checks and the
#                                benchmarks' invariant hooks, and a change to either is shared code: ci_scope.py). Nothing
#                                a scoped run skips goes unchecked: pushes to main run the full suite.
# Everything runs concurrently (ci_checks/parallel.py; RCB_CI_JOBS=N caps it, default: the CPUs), each command's output
# printed in one piece when it ends. RCB_SKIP_UNIT_TESTS=1: leave out check-unit-tests.sh (the CI workflow runs it, with
# --all, in a job of its own). Benchmark-specific checks are each benchmark's own hooks, ci_checks/benchmarks/<bench>/advisory-*
# (here) and ci_checks/benchmarks/<bench>/invariant-* (run_invariants.sh); nothing in ci_checks/ names a benchmark.
set -uo pipefail
tier=all
if [ "${1:-}" = --tier ]; then tier="${2:-}"; shift 2; fi
case "$tier" in invariants|advisory|all) ;; *) echo "FAIL run_all.sh: --tier invariants|advisory"; exit 1 ;; esac
inv_rc=0
if [ "$tier" != advisory ]; then
  bash "$(dirname "$0")/run_invariants.sh" "$@" || inv_rc=1
  [ "$tier" = invariants ] && exit $inv_rc
fi
# The checks compare file modes, which depend on the caller's umask: they run with the umask the repository is
# written with (022); the checkout itself must be made with umask 022 too.
umask 022
root="$(cd "$(dirname "$0")/.." && pwd)"
if [ "${1:-}" != "--changed" ]; then   # task dirs given relative to the caller's directory: made absolute first
  args=(); for a in "$@"; do if [ -d "$a" ]; then args+=("$(cd "$a" && pwd)"); else args+=("$a"); fi; done; set -- ${args[@]+"${args[@]}"}
fi
cd "$root" || exit 1
q() { printf %q "$1"; }
# the mode registry (docs/protocol/tasks.md#modes, scripts/task_conventions.py MODE_REGISTRY), read once for the per-task shell checks
RCB_MODES_TABLE="$(python3 "$root/scripts/task_conventions.py" modes)" || { echo "FAIL scripts/task_conventions.py modes"; exit 1; }
export RCB_MODES_TABLE

scope=full; only=(); explicit=0
if [ "${1:-}" = "--changed" ]; then
  out="$(python3 "$root/ci_checks/ci_scope.py" ${2:+--diff-from "$2"})" || { echo "FAIL ci_checks/ci_scope.py"; exit 1; }
  eval "$out"
  scope="$RCB_SCOPE"
  echo "scope: $RCB_SCOPE ($RCB_SCOPE_REASON)${RCB_SCOPE_BENCHES:+ -- benchmarks: $RCB_SCOPE_BENCHES}"
  case "$scope" in
    full) tasks=(tasks/*/*/) ;;
    benchmarks) read -ra tasks <<<"$RCB_SCOPE_TASKS"; read -ra only <<<"$RCB_SCOPE_PATHS" ;;
    none) tasks=() ;;
    *) echo "FAIL ci_checks/ci_scope.py: unknown scope $scope"; exit 1 ;;
  esac
else
  tasks=("$@"); [ ${#tasks[@]} -eq 0 ] && tasks=(tasks/*/*/) || explicit=1
fi
real=(); for t in ${tasks[@]+"${tasks[@]}"}; do t="${t%/}"; [ -f "$t/task.toml" ] && real+=("$t"); done; tasks=(${real[@]+"${real[@]}"})
echo "per-task checks on ${#tasks[@]} task(s)"

cmds=""
add() { cmds+="$*"$'\n'; }
# the slow ones first
if [ "$scope" = full ]; then
  add python3 ci_checks/check-ci-selftest.py --tier advisory   # the advisory rules still fire (the invariant ones: run_invariants.sh)
  [ "${RCB_SKIP_UNIT_TESTS:-0}" = 1 ] || add bash ci_checks/check-unit-tests.sh   # graders / collect hooks: the tests that need only the standard library
elif [ "$scope" = benchmarks ]; then
  [ "${RCB_SKIP_UNIT_TESTS:-0}" = 1 ] || add bash ci_checks/check-unit-tests.sh --only "${only[@]}"
fi
# the per-task checks, in chunks: check-task.sh (the shell checks) and the normal form
# (scripts/task_conventions.py --check: README, task.toml, test.sh are what normalize writes)
chunk=24
for ((i = 0; i < ${#tasks[@]}; i += chunk)); do
  part=""; for t in "${tasks[@]:i:chunk}"; do part+=" $(q "$t")"; done
  add bash ci_checks/check-task.sh --tier advisory"$part"
  add python3 scripts/task_conventions.py --check"$part"
done
# per-task Python checks over the tasks in scope: the given ones, else all (a scoped run: its benchmarks' tasks)
targs=""; if [ $explicit -eq 1 ] || [ "$scope" = benchmarks ]; then for t in ${tasks[@]+"${tasks[@]}"}; do targs+=" $(q "$t")"; done; fi
[ ${#targs} -le 100000 ] || targs=""   # longer than one `bash -c` argument may be (128 KiB): the checks' default, every task (a superset)
# the benchmarks' own advisory hooks: every ci_checks/benchmarks/*/advisory-*, given the tasks in scope as arguments, through
# xargs from a list file (every task's path in one command line is longer than a single argument may be, 128 KiB)
if [ ${#tasks[@]} -gt 0 ]; then
  hlist="$(mktemp)"; trap 'rm -f "$hlist"' EXIT
  printf '%s\n' "${tasks[@]}" > "$hlist"
  for h in ci_checks/benchmarks/*/advisory-*; do
    [ -f "$h" ] || continue
    case "$h" in *.py) add xargs python3 "$(q "$h") < $(q "$hlist")" ;; *) add xargs bash "$(q "$h") < $(q "$hlist")" ;; esac
  done
  # docs/protocol/tasks.md#instructionmd: the standard texts of the benchmarks that give no world coordinates (task_conventions.NO_WORLD_FRAME_TEXTS)
  add xargs bash ci_checks/check-world-frame-texts.sh "< $(q "$hlist")"
fi
# repo-level, cheap: always on everything, or on the given task dirs as before
pargs=""; [ $explicit -eq 1 ] && pargs="$targs"
add bash ci_checks/check-tooling-identity.sh                # shared sources (docs/protocol/tasks.md); the shared layer = embodied_first_exam/standard/
add bash ci_checks/check-standard-client.sh                 # standard agent + verifier images: the pinned client base and pins
add python3 ci_checks/check-recipe-copies.py               # base-image recipes inside other images' recipes: byte-identical to their source
# docs/protocol/resources.md: the caps of every container ([environment], the compose files, x-gpu-memory-gb), the rules of
# scripts/task_resources.toml applied, and the Resources line of the instruction's `## Limits` and the README's
# `## Resource requirements` rendered from them
add python3 ci_checks/check-resources.py"$pargs"
# docs/protocol/tasks.md: the agent's time cutoff, each task's own `[agent] timeout_sec` (no table): at most 14400 s, the Time line
# of instruction.md's `## Limits`, the README row and the standard modes' sim service say it, nothing else states
# the limit (the twins' equal number is an invariant: check-twins.py). Per task: a scoped run checks its benchmarks' tasks only
add python3 ci_checks/check-cutoffs.py"$targs"
add python3 ci_checks/check-seeds.py"$pargs"
# docs/protocol/tasks.md: a realtime task states its slowdown S (its sim service's default, the instruction) and allows resets
add python3 ci_checks/check-realtime.py"$pargs"
# docs/protocol/eai-standard.md "MCP tools": every standard / realtime task has the robot's MCP tools (or a stated
# exception), and every agent-facing endpoint the layers and adapters serve has a tool
add python3 ci_checks/check-mcp-tools.py"$pargs"
# docs/protocol/eai-standard.md: the reference services of every layer answer as
# docs/protocol/eai-standard.openapi.yaml says (paths, status codes, bodies against the schemas); in CI the
# unit-tests job runs it with its modules installed (RCB_SKIP_UNIT_TESTS=1 here)
[ "${RCB_SKIP_UNIT_TESTS:-0}" = 1 ] || add python3 ci_checks/check-openapi-contract.py
# the same document against the benchmarks' own servers (their own HTTP layer, no shared layer), read from
# their source: the keys /status, every answer meta and /spec must carry (static: no simulator)
add python3 ci_checks/check-own-servers.py
# docs/protocol/eai-standard.md "Never provided" (the blind rule): every service sends through blind.public(), no served
# error carries an exception's text, and nothing the agent's container gets names the simulator, the benchmark or the task
add python3 ci_checks/check-blind-spec.py
# docs/protocol/tasks.md#grading: every task renders a video and the runner can collect it; a declared video time bound is not
# shorter than the verdict replay's (privileged)
add python3 ci_checks/check-video.py"$targs"
# docs/protocol/invariants.md H.4: the standard modes' graders transcribe the live episode's verdict (graded_by_live), no replay
# decides, and agent-caused ends are never infrastructure failures (synthetic records through each distinct grade.py)
add python3 ci_checks/check-live-verdict.py"$targs"
# docs/protocol/tasks.md#modes: an agent-ended task's Goal says how its episode is judged and ends (the environment and the Finish line
# are invariants: run_invariants.sh)
add python3 ci_checks/check-agent-end.py --tier advisory"$targs"
# The task protocol (docs/protocol/README.md): the protocol version per mode, oracle fields, the image registry, no results/, no personal paths, internal names or host /data/ paths
add python3 ci_checks/check-protocol.py"$pargs"
# docs/protocol/tasks.md: the per-task README format (each README names no other task and no retired wording;
# readme.toml and the benchmark README in shape)
add python3 ci_checks/check-readmes.py"$targs"
# docs/protocol/resources.md: the resource monitor sidecar's copies and the verifier step (its isolation: run_invariants.sh)
add python3 ci_checks/check-monitor.py --tier advisory"$pargs"
# issue #258: every script or workflow that builds images builds from a stamped copy (scripts/stamp_mtimes.py)
add python3 ci_checks/check-build-stamps.py
# docs/protocol/tasks.md#grading: the core set (docs/core_set.toml) names existing task dirs, with their base, benchmark label and mode
add python3 scripts/task_conventions.py core-set --check
# every task dir has its benchmark label and sits in its benchmark's folder, tasks/<folder>/<task>/ (BENCHMARK_TABLE)
add python3 scripts/task_conventions.py benchmarks --check
# the CI scope's table (ci_checks/ci_scope.py UNITS) names the benchmarks of BENCHMARK_TABLE and owns every images/ directory
add python3 ci_checks/ci_scope.py --check
# README.md's quick start is the one task_conventions.readme_quick_start() renders
add python3 scripts/task_conventions.py readme --check
# docs/TAXONOMY.md's protocol row is the one task_conventions.taxonomy_protocol_row() renders from the tasks
add python3 scripts/task_conventions.py taxonomy --check
# every files-only image's sources still hash to its FILES.json (the checks read the sources for what the pinned image holds)
add python3 scripts/files_image.py check
# every tracked .py file compiles (compile() only: no import); the CI job unit-tests runs it as a failing step too
add python3 ci_checks/check-py-compile.py

t0=$SECONDS
printf %s "$cmds" | python3 "$root/ci_checks/parallel.py" --advisory; rc=$?
echo "run_all.sh: advisories $(( SECONDS - t0 )) s, scope $scope, ${#tasks[@]} task(s)"
if [ $inv_rc -ne 0 ]; then echo "FAIL run_all.sh: an invariant failed (ci_checks/run_invariants.sh)"; exit 1; fi
case $rc in
  0) echo "all checks passed" ; exit 0 ;;
  3) echo "invariants hold; advisory findings above (not blocking)"; exit 3 ;;
  *) echo "FAIL run_all.sh: the advisory run itself failed (parallel.py exit $rc)"; exit 1 ;;
esac
