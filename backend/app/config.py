from dataclasses import dataclass
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Env-driven settings; thresholds (REJECT_GAP, ...) are added here by later tasks."""

    model_config = SettingsConfigDict(extra="ignore")

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "testpassword"
    use_fakes: bool = False  # USE_FAKES=1: offline fakes instead of the LLM (tests, CI, demos)
    workers: int = 1  # WORKERS: stage-B consumers; one keeps replays deterministic


@lru_cache
def get_settings() -> Settings:
    return Settings()


@dataclass(frozen=True)
class Thresholds:
    """Every tunable number of the conflict engine (spec 2D); tune on the seed only."""

    REJECT_GAP: float = 0.30  # R6: how much stronger an existing fact must be to reject a claim
    RESOLVE_GAP: float = 0.10  # R13: lead needed to settle a dispute
    JUDGE_MIN_CONF: float = 0.70  # below this the judge's relation counts as unclear (R7)
    DEP_FACTOR: float = 0.50  # confidence multiplier for dependents
    DEP_DEPTH: int = 3  # max DEPENDS_ON hops
    STALE_FLOOR: float = 0.30  # a dependent below this becomes stale
    GAP_EPS: float = 1e-9  # float slack so 0.85 - 0.55 still counts as a 0.30 gap
    EXTRACT_CONF_MIN: float = 0.50  # clamp on the extractor's self-reported confidence
    EXTRACT_CONF_MAX: float = 1.00
    ADD_WAIT_TIMEOUT_S: float = 30.0  # how long POST /memory/add?wait=true blocks
    WAIT_POLL_S: float = 0.05  # how often wait_done re-reads an episode's status


THRESHOLDS = Thresholds()
