#!/bin/bash
# Oracle: upstream's reference demonstration (solution/oracle_trajectory.npz, never in the agent image; provenance in the
# task's oracle_evidence) is the deliverable; the verifier replays it like any agent's.
set -e
mkdir -p /app/output
cp /solution/oracle_trajectory.npz /app/output/trajectory.npz
