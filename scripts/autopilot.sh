#!/usr/bin/env bash
# Run /ship-task on ready issues one after another, headless.
#
#   bash scripts/autopilot.sh            # asks before each task (recommended)
#   bash scripts/autopilot.sh --yes 3    # up to 3 tasks without asking
#
# Stops when: no ready task or a task fails. A risk:high task gets its PR labelled needs-human
# (PR and issue) and the loop carries on with the next ready task.
set -uo pipefail

# A headless `claude -p` session ends as soon as its last turn does; do not let it wait on (and
# then lose) a background subagent. ship-task runs test-designer and reviewer in the foreground.
export CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0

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
  # auto mode + the allow list in .claude/settings.json; hooks still guard pushes and merges.
  claude -p "/ship-task $N" --permission-mode auto --output-format json > "$LOG"
  STATUS=$?
  jq -r '.result' "$LOG" | tail -n 30

  if [[ $STATUS -ne 0 ]]; then echo "Task #$N failed (exit $STATUS). See $LOG"; exit 1; fi
  # Match the body ourselves: the search index lags, and "#1" must not match "#10".
  PR=$(gh pr list --state all --limit 100 --json number,body \
    -q "[.[] | select(.body | test(\"(?i)closes #$N([^0-9]|$)\"))][0].number // empty")
  RISK=0
  gh issue view "$N" --json labels -q '.labels[].name' | grep -qx 'risk:high' && RISK=1
  # A PR already labelled needs-human (any risk, e.g. a UI task without a screenshot) waits for a
  # person: do not poll it for 45 min, carry on with the next task.
  HUMAN=0
  if [[ -n "$PR" ]] && gh pr view "$PR" --json labels -q '.labels[].name' | grep -qx 'needs-human'; then
    HUMAN=1
  fi

  if [[ -n "$PR" && $RISK == 0 && $HUMAN == 0 ]]; then
    # Claude only requests auto-merge; CI is polled here, in bash (max 45 min).
    PSTATE=OPEN
    for ((t = 0; t < 90; t++)); do
      PSTATE=$(gh pr view "$PR" --json state -q .state)
      [[ "$PSTATE" != OPEN ]] && break
      # A PR that fell behind main cannot auto-merge: bring it up to date; CI then re-runs.
      if [[ "$(gh pr view "$PR" --json mergeStateStatus -q .mergeStateStatus)" == BEHIND ]]; then
        gh pr update-branch "$PR" >/dev/null 2>&1 || true
      fi
      FAILED=$(gh pr checks "$PR" 2>/dev/null | awk -F'\t' '$2=="fail"{print $1}' | paste -sd, -)
      if [[ -n "$FAILED" ]]; then echo "PR #$PR: required check failed ($FAILED). Stopping."; exit 1; fi
      sleep 30
    done
    if [[ "$PSTATE" == MERGED ]]; then
      git switch -q main && git pull --ff-only -q
      echo "PR #$PR merged."
      continue
    fi
    echo "PR #$PR ended as $PSTATE (not merged within 45 min, or closed). Stopping."
    exit 1
  fi

  STATE=$(gh issue view "$N" --json state -q .state)
  if [[ "$STATE" != "CLOSED" ]]; then
    if [[ -n "$PR" && ( $RISK == 1 || $HUMAN == 1 ) ]]; then
      gh label create needs-human --color D93F0B --description "Waiting for a human review" 2>/dev/null || true
      gh pr edit "$PR" --add-label needs-human
      gh issue edit "$N" --add-label needs-human
      echo "Issue #$N: PR #$PR labelled needs-human. Moving on."
      continue
    fi
    echo "Issue #$N is still open and has no review-waiting PR (hit a STOP). See $LOG"
    exit 1
  fi
done
