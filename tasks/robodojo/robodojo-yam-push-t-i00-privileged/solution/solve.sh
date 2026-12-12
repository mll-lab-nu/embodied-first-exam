#!/bin/bash
# Oracle: replay the reference rows (solution/oracle_actions.npy: a scripted rollout of this instance that read the
# simulator's true object poses, recorded and replay-checked) through the agent's own tooling and save the trajectory.
# The rows live in solution/ only (never in the agent image).
set -e
mkdir -p /app/output
cp /solution/oracle.py /app/output/gen.py
python /solution/oracle.py
