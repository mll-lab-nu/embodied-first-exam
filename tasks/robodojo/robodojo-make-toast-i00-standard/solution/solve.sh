#!/bin/bash
# Oracle (standard mode): replays a recorded positive episode's joint targets, one row per control step, as
# `joint_position` chunks through the client, then sends /finish. Uses no privileged information at run time (only the
# pre-recorded targets; provenance in oracle_meta.json).
set -e
mkdir -p /app/output
cp /solution/oracle_replay.py /app/output/gen.py
python /solution/oracle_replay.py
