"""Refuse to run destructive test fixtures against anything but a local database.

Fixtures here wipe the whole graph (MATCH (n) DETACH DELETE n) and drop schema, so one exported
production or shared-dev NEO4J_URI would be a data-loss accident. Opt in explicitly to use a
remote test database: NEO4J_ALLOW_WIPE=1.
"""

import os
from urllib.parse import urlparse

import pytest

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def require_wipeable_db(uri: str) -> None:
    host = (urlparse(uri).hostname or "").lower()
    if host in _LOCAL_HOSTS or os.environ.get("NEO4J_ALLOW_WIPE") == "1":
        return
    pytest.fail(
        f"Refusing to run tests that wipe the graph against {host or uri!r}. "
        "Point NEO4J_URI at a local test database, or set NEO4J_ALLOW_WIPE=1 if this one is "
        "really disposable."
    )
