#!/bin/bash
# Oracle (realtime mode): a recorded positive's rows (converted from its privileged-mode trajectory; task.toml oracle_evidence), one per
# control step, planned into the episode from step 0 through the realtime client. Uses no privileged information at
# run time.
set -e
mkdir -p /app/output
cp /solution/oracle_plan.py /app/output/gen.py
python /solution/oracle_plan.py
