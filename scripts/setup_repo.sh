#!/usr/bin/env bash
# One-time GitHub repo setup: squash-only merges, auto-merge, branch protection on main.
# Usage: bash scripts/setup_repo.sh            (run inside the repo, gh logged in)
set -euo pipefail

REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)
echo "Configuring $REPO"

# Squash merges only, delete branches after merge, allow auto-merge.
gh api -X PATCH "repos/$REPO" \
  -F allow_auto_merge=true -F delete_branch_on_merge=true \
  -F allow_squash_merge=true -F allow_merge_commit=false -F allow_rebase_merge=false >/dev/null

# main: CI must pass and the branch must be up to date. No required approvals (solo project;
# the reviewer subagent + Claude PR review + your own read of risk:high PRs fill that role).
gh api -X PUT "repos/$REPO/branches/main/protection" --input - >/dev/null <<'JSON'
{
  "required_status_checks": { "strict": true, "contexts": ["lint", "unit", "integration", "cases"] },
  "enforce_admins": false,
  "required_pull_request_reviews": null,
  "restrictions": null,
  "allow_force_pushes": false,
  "allow_deletions": false
}
JSON

echo "Done. main now needs green lint, unit, integration and cases checks."
echo "Note: protection takes effect once those checks have run at least once (push the CI workflow first)."
