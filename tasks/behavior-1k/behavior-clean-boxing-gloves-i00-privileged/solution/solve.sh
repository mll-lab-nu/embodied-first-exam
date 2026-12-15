#!/bin/bash
# Oracle: hand in a recorded positive trajectory (a recorded model positive), replayed by the verifier.
set -e
mkdir -p /app/output
cp /solution/trajectory.npz /app/output/trajectory.npz
