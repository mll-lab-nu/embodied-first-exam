#!/bin/bash
# Oracle: deploy a recorded positive's sealed policy (task.toml oracle_evidence) for one round, then
# seal it; the evaluator grades it on the held-out cases.
set -euo pipefail
cd /app
mkdir -p /app/output
cp /solution/deploy_policy.py /app/output/gen.py
python /solution/deploy_policy.py
