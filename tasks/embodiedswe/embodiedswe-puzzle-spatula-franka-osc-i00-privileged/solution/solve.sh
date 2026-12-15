#!/bin/bash
# Oracle: a recorded positive policy (solution/policy/, never in the agent image; provenance in the task's
# oracle_evidence) is the deliverable; the verifier runs it like any agent's /app/output/solution/.
set -e
mkdir -p /app/output/solution
cp -r /solution/policy/. /app/output/solution/
