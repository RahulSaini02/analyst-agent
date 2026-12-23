#!/bin/bash
# PreToolUse hook — guards the BIRD holdout split
#
# CLAUDE.md rule: tune on 8 databases, hold out 3.
# Never read held-out questions' failures or tune against them before T19.
#
# This hook blocks any Bash command that references a holdout database name.
# Update HOLDOUT_DBS once the split is fixed in the config file (T3.5).

HOLDOUT_DBS=("HOLDOUT_1" "HOLDOUT_2" "HOLDOUT_3")   # replace with real names after T3.5

INPUT="$*"

for db in "${HOLDOUT_DBS[@]}"; do
  if echo "$INPUT" | grep -qi "$db"; then
    echo "BLOCKED: command references holdout database '$db'." >&2
    echo "Holdout databases must not be read until the final eval run (T19)." >&2
    echo "If this is the final run, remove the name from HOLDOUT_DBS in guard-holdout.sh." >&2
    exit 1
  fi
done

exit 0
