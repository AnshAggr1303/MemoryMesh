"""The PreToolUse shell guard: blocks pushes to main and force-pushes, not look-alikes."""

import json
import subprocess
import sys

import pytest

from app.config import REPO_ROOT

HOOK = REPO_ROOT / ".claude" / "hooks" / "guard_bash.py"


def blocked(cmd: str) -> bool:
    r = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps({"tool_input": {"command": cmd}}),
        capture_output=True,
        text=True,
    )
    return r.returncode == 2


@pytest.mark.case("INFRA-GUARD-BLOCKS-MAIN-AND-FORCE")
@pytest.mark.parametrize(
    "cmd",
    [
        "git push origin main",
        "git push origin HEAD:main",
        "git push origin HEAD:refs/heads/main",
        "git push --force origin task/x",
        "git push -f",
        "gh pr merge 5 --admin --auto",
        "gh pr merge 5",
    ],
)
def test_dangerous_commands_are_blocked(cmd: str) -> None:
    assert blocked(cmd)


@pytest.mark.case("INFRA-GUARD-ALLOWS-BRANCH-NAMES")
@pytest.mark.parametrize(
    "cmd",
    [
        "git push -u origin task/7.3-embedder",
        "git push -u origin chore/main-fix",
        "git push origin task/domain",
        "git commit -m 'x' && git push\necho main",
        'git commit -m "never use --admin"',
        "gh pr merge 5 --auto --squash",
    ],
)
def test_look_alikes_are_allowed(cmd: str) -> None:
    assert not blocked(cmd)
