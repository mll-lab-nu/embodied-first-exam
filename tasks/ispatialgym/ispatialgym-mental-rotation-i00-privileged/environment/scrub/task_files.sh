#!/bin/sh
# The task's own files in /app and /opt/tools of a privileged iSpatialGym task (tasks/ispatialgym/README.md): makes its start-only BDDL
# problem and checks that no file states a target, a role, the variant, the eval data or a URL. Runs after scrub.sh, in a build stage.
#   task_files.sh <directory with the image's own problem0.bddl and eval/instances.py, from before scrub.sh>
set -eu
fail() { echo "task_files.sh: $1" >&2; exit 1; }
HFID=$(sed -n 's/^HF_REPO_ID = "\([^"]*\)".*/\1/p' "$1/instances.py")
[ -n "$HFID" ] || fail "no HF_REPO_ID in eval/instances.py: upstream changed, review this layer"
OWNER=${HFID%%/*}; DATA_NAME=${HFID#*/}; PREFIX=${DATA_NAME%-*}-     # the eval data's owner; its datasets' common prefix
python "$(dirname "$0")/neutral_bddl.py" "$1/problem0.bddl" /opt/tools/activity_definitions
! grep -rlqF '(:domain ispatialgym)' /app 2>/dev/null || fail "an iSpatialGym BDDL problem is left"
[ -z "$(find /app /opt/tools -xdev \( -name '*.oracle.json' -o -name '*-tro_state.json' -o -name '*goal_rgb*' \
        -o -name 'instances.jsonl' -o -name 'episodes.jsonl' \) 2>/dev/null)" ] || fail "an eval-data or expert file is in the task's files"
! grep -rIlqE "https?://|$OWNER|$PREFIX" /app /opt/tools || fail "a URL or the eval data's name is left"
! grep -rlqE '"(pose_targets|articulation_targets|goal_observation|task_variant)"' /app /opt/tools || fail "a target field is in the agent's files"
! grep -rlqE '"(target|targets|partner|distractors|source|destination|obstacles)_[a-z0-9_]+_[0-9]+"' /app /opt/tools || fail "a role name is in the agent's files"
! grep -rlqiE 'target|partner|distractor|obstacle|variant|;' /opt/tools/activity_definitions || fail "the start-only problem states a role or the variant"
cd /tmp && PYTHONPATH=/opt/tools python -c "import rcb_ispatialgym, ispatialgym.eval.loader" || fail "the tooling does not import"
