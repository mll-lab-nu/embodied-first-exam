#!/bin/bash
# With sim access: solution/practice_probe.py checks the practice copy first; then the realtime oracle.
# Oracle (realtime mode, reset-retry): plays the privileged oracle's joint targets from step 0 through the realtime
# client, then uses the episode's three resets (/reset and the same rows again); the last episode is graded.
# Uses no privileged information and no success signal at run time (only the pre-recorded targets).
set -e
mkdir -p /app/output
cp /solution/oracle_plan.py /app/output/gen.py
python /solution/practice_probe.py
python /solution/oracle_plan.py
