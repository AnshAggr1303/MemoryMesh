"""Which workspace a request belongs to. API keys decide it in task 7.5; until then, the default."""

from fastapi import Request

from app.config import get_settings


def workspace_of(request: Request) -> str:
    return get_settings().default_workspace
