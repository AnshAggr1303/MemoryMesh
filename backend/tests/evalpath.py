"""Puts <repo>/eval on sys.path so tests can import scoring, harness, ... (eval is not in app).

Import this module first in every eval test.
"""

import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
REPO_ROOT = EVAL_DIR.parent
QUESTIONS_FILE = EVAL_DIR / "questions" / "seed_questions.yaml"

if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))
