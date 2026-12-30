#!/usr/bin/env bash
# Unit tests of the repository's shared tooling, in two tiers.
#  1. Standard library only: the runner's helpers (scripts/tests/), the usage gateway's raw log and budget stop, the
#     runner's lane stop and infra rules (account_failure_check.py --selftest), and the EmbodiedSWE grader's rollout limit
#     (a request outlasting it is a graded timeout, not infra; needs Landlock, skipped with a note otherwise), and the
#     EmbodiedSWE and Embodied Olympics - Match privileged verifiers' isolation where uid 65534 is not mapped (issue
#     #619: detection, the unchanged uid drop, fail closed, and the Landlock fallback for real where Landlock exists).
#  2. numpy + requests (no simulator, no image, no GPU): the shared and the operations layers' selftests on a stub
#     simulator (embodied_first_exam/standard/), the sidecar service's first-attempt record on a toy simulator (sidecar/), and
#     the per-call image budget of the sidecar, shared and realtime layers (frames_selftest.py), the agent-ended episodes of
#     the shared layer and of the sidecar service and realtime layer (agent_end/), and the robot's MCP tools on toy shared /
#     realtime / operations services and a match seat
#     (standard/mcp/tests/: the API path and the MCP path leave the same episode), and three graders' offline regression
#     tests (MyoSuite table_tennis' lost rally, RoboWits' replay at the step cap, RoboPaint's stroke cap, RoboLab's simulator divergence guard and graders), and the
#     privileged graders' zip-bomb refusal (test_npz_member_size.py), and the shared simulator services (attach, broker, sessions, the
#     RoboDojo plugin's refused seed reset, and shared_sim/selftest.py without namespaces). Run when both modules can be imported, skipped with
#     a note otherwise; `--all` makes a missing module a failure.
# A benchmark's other tests live with its tasks (their tests/), not here. The resource monitor's tests are run by
# check-monitor.py.
# Usage: check-unit-tests.sh [--all] [--only <path prefix>...]   (repo-level; run_all.sh calls it once)
#   --only: just the tests whose repository path starts with one of the prefixes (ci_checks/ci_scope.py RCB_SCOPE_PATHS).
#   The tests run concurrently (ci_checks/parallel.py); the ones that start a service run one at a time (lane `port`).
set -uo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"; rc=0
if [ "${1:-}" = "--one" ]; then   # --one <timeout s> <test path in the repository> [arguments of the test]
  limit="$2" t="$3"; shift 3
  [ -f "$root/$t" ] || { echo "FAIL $t: listed in check-unit-tests.sh but missing"; exit 1; }
  if out=$(cd "${TMPDIR:-/tmp}" && PYTHONDONTWRITEBYTECODE=1 timeout "$limit" python3 "$root/$t" "$@" 2>&1); then
    echo "ok $t${*:+ $*}: ${out##*$'\n'}"; exit 0
  else echo "FAIL $t${*:+ $*}:"; echo "$out" | tail -n 40; exit 1; fi
fi
all=0; [ "${1:-}" = "--all" ] && { all=1; shift; }
only=(); if [ "${1:-}" = "--only" ]; then shift; only=("$@"); fi
self=ci_checks/check-unit-tests.sh; cmds=""   # the commands run from the repository root
want() {   # want <path>: in the --only scope (or no --only)
  [ ${#only[@]} -eq 0 ] && return 0
  local p; for p in "${only[@]}"; do [[ "$1" == "$p"* ]] && return 0; done; return 1
}
lane() { grep -qE 'socket|free_port|_PORT|Popen|serve|import test_' "$root/$1" 2>/dev/null && printf '@lane:port '; }
run() {   # run <timeout s> <test path in the repository> [arguments of the test]: queue it when in scope
  want "$2" && cmds+="$(lane "$2")bash $self --one $*"$'\n'
}
for t in scripts/usage_gateway/tests/test_rawlog.py scripts/usage_gateway/tests/test_paths.py \
         scripts/usage_gateway/tests/test_budget_stop.py scripts/usage_gateway/tests/test_scan.py scripts/usage_gateway/tests/test_retry_400.py scripts/usage_gateway/tests/test_gemini.py scripts/tests/test_check_sharerua.py scripts/tests/test_codex_tools_off.py scripts/tests/test_task_seed.py \
         scripts/tests/test_runner_results.py scripts/tests/test_retry_policy.py scripts/tests/test_stamp_mtimes.py \
         scripts/tests/test_files_image.py scripts/tests/test_efe.py scripts/tests/test_og_assets.py; do
  run 300 "$t"
done
run 120 scripts/account_failure_check.py --selftest
run 60 ci_checks/benchmarks/embodied-olympics-match/invariant-match-instance.py --selftest
run 120 embodied_first_exam/benchmarks/embodiedswe/rollout_limit_selftest.py
run 600 embodied_first_exam/benchmarks/embodiedswe/uid_fallback_selftest.py
run 120 embodied_first_exam/benchmarks/embodied-olympics-match/uid_fallback_selftest.py
if python3 -c "import numpy, requests" 2>/dev/null; then
  export PATH="$(dirname "$(command -v python3)"):$PATH"   # run.sh starts `python`: the same interpreter
  for t in embodied_first_exam/standard/selftest.py embodied_first_exam/standard/operations/selftest.py \
           embodied_first_exam/standard/sidecar/selftest.py embodied_first_exam/standard/sidecar/test_rcb_video.py \
           embodied_first_exam/standard/frames_selftest.py \
           embodied_first_exam/standard/agent_end/agent_end_selftest.py \
           embodied_first_exam/standard/agent_end/agent_end_sidecar_selftest.py \
           embodied_first_exam/standard/blind_selftest.py \
           embodied_first_exam/standard/mcp/tests/test_toy.py embodied_first_exam/standard/mcp/tests/test_oracle_shim.py \
           embodied_first_exam/standard/mcp/tests/test_realtime.py embodied_first_exam/standard/mcp/tests/test_eo_match.py; do run 900 "$t"; done
  for t in embodied_first_exam/benchmarks/myosuite/privileged/environment/test_rcb_myosuite_table_tennis.py \
           embodied_first_exam/benchmarks/robowits/privileged/tests/test_rcb_robowits_step_cap.py \
           embodied_first_exam/benchmarks/robopaint/test_rcb_brush_strict.py \
           embodied_first_exam/benchmarks/robolab/test_divergence.py \
           embodied_first_exam/benchmarks/robolab/test_divergence_service.py; do run 300 "$t"; done
  run 300 scripts/tests/test_npz_member_size.py
  if python3 -c "import yaml" 2>/dev/null; then run 300 scripts/tests/test_shared_sim.py; run 300 scripts/tests/test_shared_sim_any.py; run 120 scripts/tests/test_shared_sim_client.py
  elif [ $all -eq 1 ]; then echo "FAIL check-unit-tests.sh --all: scripts/tests/test_shared_sim.py needs PyYAML (pip install pyyaml)"; rc=1
  else echo "note check-unit-tests.sh: PyYAML not installed, scripts/tests/test_shared_sim.py was not run"; fi
  run 120 scripts/tests/test_shared_sim_robodojo.py
  run 600 embodied_first_exam/shared_sim/selftest.py --ns off
elif [ $all -eq 1 ]; then
  echo "FAIL check-unit-tests.sh --all: numpy and requests are needed for the second tier (pip install numpy requests)"; rc=1
else
  echo "note check-unit-tests.sh: numpy / requests not installed, the service-layer tests were not run (pip install numpy requests, then check-unit-tests.sh --all)"
fi
if [ -z "$cmds" ]; then echo "ok check-unit-tests.sh: no test in scope (${only[*]})"
else (cd "$root" && printf %s "$cmds" | python3 ci_checks/parallel.py) || rc=1; fi
exit $rc
