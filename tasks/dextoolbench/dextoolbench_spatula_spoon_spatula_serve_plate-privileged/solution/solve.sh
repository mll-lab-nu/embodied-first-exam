#!/bin/bash
# Oracle: hand in a recorded positive (task.toml oracle_evidence): the trajectory it wrote, unchanged.
set -e
mkdir -p /app/output
cp /solution/trajectory.npz /app/output/trajectory.npz
cp /solution/solve.sh /app/output/gen.py
