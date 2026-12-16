#!/bin/bash
# Reference solution (realtime): plan the reference rows (solution/rows.npz) into the attempt from step 0.
# The rows: a model-recorded positive, the sim rows of a successful trial's episode, as the client's typed rows.
set -e
python /solution/oracle_plan.py
