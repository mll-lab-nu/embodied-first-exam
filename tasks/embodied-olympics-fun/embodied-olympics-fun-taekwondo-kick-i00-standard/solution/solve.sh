#!/bin/bash
# Reference solution (standard): stream the reference rows (solution/rows.npz) through the client.
# The rows: a model-recorded positive, the sim rows of a successful trial's episode, as the client's typed rows.
set -e
python /solution/oracle_replay.py
