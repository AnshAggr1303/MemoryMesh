from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Env-driven settings; thresholds (REJECT_GAP, ...) are added here by later tasks."""

    model_config = SettingsConfigDict(extra="ignore")

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "testpassword"


@lru_cache
def get_settings() -> Settings:
    return Settings()
