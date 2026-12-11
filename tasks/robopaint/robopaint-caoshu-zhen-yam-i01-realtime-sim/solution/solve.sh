#!/bin/bash
# With sim access: solution/practice_probe.py checks the practice copy first; then the realtime oracle.
# Oracle (realtime mode): plans the privileged reference's joint targets, one row per control step, into the episode
# from step 0 through the realtime client, then finishes it. Uses no privileged information at run time (only the
# pre-recorded targets).
set -e
mkdir -p /app/output
cp /solution/oracle_plan.py /app/output/gen.py
python /solution/practice_probe.py
python /solution/oracle_plan.py
