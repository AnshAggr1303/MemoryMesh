"""The FactKey lock key: conflicts only happen within one (workspace, scope, owner) bucket."""


def fact_key(workspace_id: str, scope: str, user_id: str, entity_id: str, predicate: str) -> str:
    owner = f"user:{user_id}" if scope == "user" else "workspace"
    return f"{workspace_id}|{owner}|{entity_id}|{predicate}"
