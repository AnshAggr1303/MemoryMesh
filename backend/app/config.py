from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/config.py -> repo root. Keys live in <root>/.env (see .env.example), never in code.
REPO_ROOT = Path(__file__).resolve().parents[2]
# Verified against the live API on 2026-12-02: gemini-2.5-flash is retired for new keys, and the
# larger 3.x flash models were overloaded (503 / timeouts); this one answered JSON-schema output
# in ~1 s. Task 3.2 should confirm extraction quality on the seed; LLM_MODEL overrides it.
SEED_CACHE_PATH = REPO_ROOT / "seed" / "llm_cache.jsonl"
DEFAULT_LLM_MODEL = "gemini-3.5-flash-lite"
DEFAULT_EMBED_MODEL = "gemini-embedding-001"
# EmbeddingGemma (google/embeddinggemma-300m) is gated on Hugging Face: it needs a login, so a clean
# clone could not start. bge-base is open, 768-d; set EMBED_LOCAL_MODEL to switch once licensed.
DEFAULT_LOCAL_EMBED_MODEL = "BAAI/bge-base-en-v1.5"
DEFAULT_CONTEXT = "prod"  # an unqualified service claim is about prod, so it supersedes prod facts
DEFAULT_WORKSPACE = "default"  # scripts and tests use it; API keys pick the real one


class Settings(BaseSettings):
    """Env-driven settings; thresholds (REJECT_GAP, ...) are added here by later tasks."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    gemini_api_key: str | None = None  # GEMINI_API_KEY; empty means not set
    llm_model: str = DEFAULT_LLM_MODEL  # LLM_MODEL
    embed_model: str = DEFAULT_EMBED_MODEL  # EMBED_MODEL (Gemini provider only)
    # EMBED_PROVIDER: an unknown value fails when settings load, i.e. at startup.
    embed_provider: Literal["local", "gemini"] = "local"
    embed_local_model: str = DEFAULT_LOCAL_EMBED_MODEL  # EMBED_LOCAL_MODEL
    # LLM_MAX_RPM: generate calls per minute the client allows itself (free tier: 15); 0 = off.
    llm_max_rpm: int = 12
    llm_cache_path: Path = SEED_CACHE_PATH  # the committed recording; read-only unless RECORD=1
    # Live calls land here (gitignored), read after the seed recording.
    llm_runtime_cache_path: Path = REPO_ROOT / ".cache" / "llm_cache.runtime.jsonl"
    record: bool = False  # RECORD=1: only scripts/record_seed_replay.py may write the seed file

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def _blank_key_is_none(cls, v: Any) -> Any:
        # .env.example ships `GEMINI_API_KEY=` empty, which must mean "no key", not a key of "".
        return None if v is None or not str(v).strip() else v

    @field_validator("llm_model", "embed_model", mode="before")
    @classmethod
    def _blank_model_is_default(cls, v: Any, info: Any) -> Any:
        if v is None or not str(v).strip():
            return DEFAULT_LLM_MODEL if info.field_name == "llm_model" else DEFAULT_EMBED_MODEL
        return v

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "testpassword"
    use_fakes: bool = False  # USE_FAKES=1: offline fakes instead of the LLM (tests, CI, demos)
    cors_origins: str = "http://localhost:3000"  # CORS_ORIGINS, comma-separated: the console
    default_workspace: str = DEFAULT_WORKSPACE  # DEFAULT_WORKSPACE: where scripts write
    # MEMORYMESH_API_KEYS="key:workspace,key:workspace"; empty means every request is refused.
    memorymesh_api_keys: str = ""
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
    ENTITY_MATCH: float = 0.85  # cosine at or above which a name is an existing entity
    GAP_EPS: float = 1e-9  # float slack so 0.85 - 0.55 still counts as a 0.30 gap
    EXTRACT_CONF_MIN: float = 0.50  # clamp on the extractor's self-reported confidence
    EXTRACT_CONF_MAX: float = 1.00
    ADD_WAIT_TIMEOUT_S: float = 30.0  # how long POST /memory/add?wait=true blocks
    LLM_TEMPERATURE: float = 0.0  # deterministic as far as the model allows (spec 1.8)
    LLM_MAX_ATTEMPTS: int = 3  # total tries for a transient LLM failure
    LLM_BACKOFF_S: float = 0.5  # first wait between tries; doubles each time
    LLM_TIMEOUT_S: float = 60.0  # per request
    # Rate limits (429) are per-minute quotas, so they wait longer than other transient errors.
    LLM_RATE_LIMIT_ATTEMPTS: int = 6  # total tries when the last failure was a 429
    LLM_RATE_LIMIT_BASE_S: float = 2.0  # first wait; doubles each time, then jittered
    LLM_RATE_LIMIT_CAP_S: float = 30.0  # longest single computed wait
    LLM_RATE_LIMIT_BUDGET_S: float = (
        65.0  # total waiting; a hint past it gives up (a per-minute quota says <=60)
    )
    EMBED_DIM: int = 768  # must match the vector indexes in schema.cypher
    RRF_K: int = 60  # reciprocal-rank-fusion constant (spec 2F)
    RANK_EXPANSION_R: float = 0.3  # relevance of a fact reached only by DEPENDS_ON expansion
    RANK_DISPUTED_FACTOR: float = 0.9  # a disputed fact ranks a little lower, never disappears
    RANK_CONF_FLOOR: float = 0.5  # a relevant low-confidence fact is ranked lower, not erased
    EXPAND_HOPS: int = 2  # DEPENDS_ON hops followed from the direct hits
    RETRIEVE_K: int = 50  # per list; time filtering happens afterwards, so leave room (spec 2C)
    EVENT_BUFFER: int = 2000  # events kept for Last-Event-ID replay (spec 2G)
    SSE_KEEPALIVE_S: float = 15.0  # idle gap before a keepalive comment, so proxies stay open
    LOOKUP_K_GROWTH: int = 4  # a workspace-filtered index lookup asks for this many times more
    LOOKUP_K_MAX: int = 20_000  # ...until it has enough matches, the index is exhausted, or this
    WAIT_POLL_S: float = 0.05  # how often wait_done re-reads an episode's status


THRESHOLDS = Thresholds()
