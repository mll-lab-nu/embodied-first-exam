#!/bin/bash
# Oracle (standard mode): a recorded positive's rows (converted from its privileged-mode trajectory; task.toml oracle_evidence), one per
# control step, submitted through the client from the episode's start. Uses no privileged information at run time.
set -e
mkdir -p /app/output
cp /solution/oracle_replay.py /app/output/gen.py
python /solution/oracle_replay.py
