#!/bin/bash
# Oracle (standard mode): streams a recorded positive's per-step action rows (a recorded model positive)
# as `joint_position` chunks through the client. Uses no privileged information at run time.
set -e
mkdir -p /app/output
cp /solution/oracle_replay.py /app/output/gen.py
python /solution/oracle_replay.py
