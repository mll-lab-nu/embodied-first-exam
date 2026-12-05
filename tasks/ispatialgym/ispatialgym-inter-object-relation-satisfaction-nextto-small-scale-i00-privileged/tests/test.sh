#!/bin/bash
# Verifier: replay /app/output/trajectory.npz once from the frozen instance (tests/, with its goal) in a fresh process.
rm -rf /logs/verifier/*   # verdicts from an earlier run never survive (docs/protocol/invariants.md H.1)
trap 'p=$(command -v python3 || command -v python); "$p" /tests/rcb_limits.py verify' EXIT   # resources, after the grader (docs/protocol/resources.md)
p=$(command -v python3 || command -v python); "$p" /tests/rcb_limits.py sanitize /app/output || true   # untrusted agent files (docs/protocol/invariants.md H.1)
mkdir -p /logs/verifier
python /tests/grade.py 2> /logs/verifier/grade.log
rc=$?
# The og_assets service (embodied_first_exam/og_assets/og_assets.py): a restart or a failed request during the trial
# makes an episode that did not succeed not a result (infra_error=1); a success stands.
p=$(command -v python3 || command -v python); "$p" /tests/og_assets.py verdict
exit $rc
