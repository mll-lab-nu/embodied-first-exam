#!/bin/bash
# With sim access: solution/practice_probe.py checks the practice copy first; then the realtime oracle.
# Oracle (realtime mode): plans the standard reference's control steps (solution/oracle_actions.npz `ctrl`, one row per
# control step, within the joint-speed rule) into the episode from step 0 through the realtime client, then ends it
# with /finish (solution/oracle_ikea.py: the rows as RoboARC's oracle_plan.py reads them, then oracle_plan.py). Uses no
# privileged information at run time (only the pre-recorded rows).
set -e
mkdir -p /app/output
cp /solution/oracle_plan.py /app/output/gen.py
python /solution/practice_probe.py
python /solution/oracle_ikea.py
