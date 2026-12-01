"""Disk cache of LLM answers: JSON Lines keyed by a hash of the request (spec 1.8).

Recorded answers make tests, CI and the demo work offline, and keep a replay deterministic.
"""

import json
from pathlib import Path
from typing import Any

MISSING: Any = object()  # sentinel: None can be a cached answer


class DiskCache:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._data: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        if self._data is None:
            self._data = {}
            if self._path.exists():
                for line in self._path.read_text().splitlines():
                    try:
                        row = json.loads(line)
                        self._data[row["key"]] = row["response"]
                    except (ValueError, KeyError, TypeError):
                        continue  # blank or corrupt line: skip it, never fail the run
        return self._data

    def get(self, key: str) -> Any:
        return self._load().get(key, MISSING)

    def put(self, key: str, kind: str, model: str, response: Any) -> None:
        self._load()[key] = response
        self._path.parent.mkdir(parents=True, exist_ok=True)
        row = {"key": key, "kind": kind, "model": model, "response": response}
        with self._path.open("a") as f:  # append: one line per answered request
            f.write(json.dumps(row, sort_keys=True) + "\n")
