"""Which workspace a request belongs to: the API key decides it, never the request body."""

import hmac
import os
from collections.abc import Mapping

from fastapi import HTTPException, Request

from app.config import DEFAULT_WORKSPACE, get_settings


def parse_api_keys(raw: str) -> dict[str, str]:
    """`key:workspace,key:workspace` -> {key: workspace}. A bad entry stops startup."""
    keys: dict[str, str] = {}
    for entry in raw.split(","):
        if not entry.strip():
            continue
        key, sep, workspace = entry.strip().rpartition(":")
        if not sep or not key.strip() or not workspace.strip():
            raise ValueError("MEMORYMESH_API_KEYS entries must look like key:workspace")
        keys[key.strip()] = workspace.strip()
    return keys


def workspace_for_key(key: str | None, keys: Mapping[str, str]) -> str | None:
    """Compare against every key without stopping early, so timing does not reveal a prefix."""
    if not key:
        return None
    found: str | None = None
    for known, workspace in keys.items():
        if hmac.compare_digest(known.encode(), key.encode()):
            found = workspace
    return found


def require_key(request: Request) -> None:
    """Router dependency: 401 unless X-API-Key is a configured key; stores the workspace."""
    keys = parse_api_keys(get_settings().memorymesh_api_keys)
    workspace = workspace_for_key(request.headers.get("x-api-key"), keys)
    if workspace is None:
        raise HTTPException(401, "A valid X-API-Key header is required")
    request.state.workspace = workspace


def workspace_of(request: Request) -> str:
    return str(request.state.workspace)  # set by require_key


def client_key(env: Mapping[str, str] | None = None, workspace: str = DEFAULT_WORKSPACE) -> str:
    """The key a script or the console sends: MEMORYMESH_API_KEY, else a key of `workspace`."""
    env = os.environ if env is None else env
    if env.get("MEMORYMESH_API_KEY"):
        return env["MEMORYMESH_API_KEY"]
    for key, ws in parse_api_keys(env.get("MEMORYMESH_API_KEYS", "")).items():
        if ws == workspace:
            return key
    raise RuntimeError(f"Set MEMORYMESH_API_KEY (no key for workspace {workspace!r} found)")


def in_process_key() -> str:
    """For scripts that drive the app in-process: the key from env, or a throwaway one that the
    app is configured with, so a script never needs a real secret to seed a local database."""
    try:
        return client_key()
    except RuntimeError:
        key = "script-in-process"
        os.environ["MEMORYMESH_API_KEYS"] = f"{key}:{DEFAULT_WORKSPACE}"
        get_settings.cache_clear()
        return key
