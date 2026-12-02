#!/usr/bin/env bash
# Run /ship-task on ready issues one after another, headless.
#
#   bash scripts/autopilot.sh            # asks before each task (recommended)
#   bash scripts/autopilot.sh --yes 3    # up to 3 tasks without asking
#
# Stops when: no ready task or a task fails. A risk:high task gets its PR labelled needs-human
# (PR and issue) and the loop carries on with the next ready task.
set -uo pipefail

ASK=1; MAX=99
[[ "${1:-}" == "--yes" ]] && { ASK=0; MAX=${2:-99}; }

mkdir -p .autopilot
for ((i = 1; i <= MAX; i++)); do
  N=$(python3 scripts/next_task.py)
  if [[ -z "$N" ]]; then echo "No ready task. Done."; exit 0; fi

  TITLE=$(gh issue view "$N" --json title -q .title)
  echo "Next: #$N  $TITLE"
  if [[ $ASK == 1 ]]; then
    read -r -p "Ship it? [y/N] " ok; [[ "$ok" == "y" ]] || { echo "Stopped."; exit 0; }
  fi

  LOG=".autopilot/issue-$N.json"
  # acceptEdits + the allow list in .claude/settings.json; hooks still guard pushes and merges.
  claude -p "/ship-task $N" --permission-mode acceptEdits --output-format json > "$LOG"
  STATUS=$?
  jq -r '.result' "$LOG" | tail -n 30

  if [[ $STATUS -ne 0 ]]; then echo "Task #$N failed (exit $STATUS). See $LOG"; exit 1; fi
  STATE=$(gh issue view "$N" --json state -q .state)
  if [[ "$STATE" != "CLOSED" ]]; then
    PR=$(gh pr list --state open --search "Closes #$N in:body" --json number -q '.[0].number')
    if [[ -n "$PR" ]] && gh issue view "$N" --json labels -q '.labels[].name' | grep -qx 'risk:high'; then
      gh label create needs-human --color D93F0B --description "Waiting for a human review" 2>/dev/null || true
      gh pr edit "$PR" --add-label needs-human
      gh issue edit "$N" --add-label needs-human
      echo "Issue #$N (risk:high): PR #$PR labelled needs-human. Moving on."
      continue
    fi
    echo "Issue #$N is still open and has no review-waiting PR (hit a STOP). See $LOG"
    exit 1
  fi
done
