"""Disk cache of LLM answers: JSON Lines keyed by a hash of the request (spec 1.8).

Recorded answers make tests, CI and the demo work offline, and keep a replay deterministic.
"""

import fcntl
import json
import os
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
        line = (json.dumps(row, sort_keys=True) + "\n").encode()
        with self._path.open("a+b") as f:  # append mode: every write goes to the end
            fcntl.flock(f, fcntl.LOCK_EX)  # several processes may share the file
            try:
                size = f.seek(0, os.SEEK_END)
                if size:
                    f.seek(size - 1)
                    # A crash can leave a half-written last line; start a fresh line so the new
                    # row is not glued onto it (and lost on every later load).
                    if f.read(1) != b"\n":
                        line = b"\n" + line
                f.write(line)
                f.flush()
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


class LayeredCache:
    """Reads the committed seed recording first, then the runtime file; writes only to runtime.

    A live call during a manual session or a test must never dirty the committed recording."""

    def __init__(self, seed: DiskCache, runtime: DiskCache) -> None:
        self._seed, self._runtime = seed, runtime

    def get(self, key: str) -> Any:
        hit = self._seed.get(key)
        return hit if hit is not MISSING else self._runtime.get(key)

    def put(self, key: str, kind: str, model: str, response: Any) -> None:
        self._runtime.put(key, kind, model, response)
