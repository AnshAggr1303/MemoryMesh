"""One client for every LLM call: cached on disk, retried, and usable offline (spec 1.8, 2A).

Callers get JSON objects and 768-dim vectors; whether the answer came from the cache or the
network is invisible to them. The cache needs no key, so recorded prompts replay offline.
"""

import asyncio
import copy
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from app.config import THRESHOLDS, Settings, Thresholds
from app.llm.cache import MISSING, DiskCache


class LLMError(Exception):
    """Anything that went wrong talking to the model."""


class LLMKeyMissingError(LLMError):
    """An uncached request needs a key and none is configured."""


class LLMResponseError(LLMError):
    """The model answered, but the answer is unusable (bad JSON, wrong vector length)."""


class TransientLLMError(LLMError):
    """A failure worth retrying: rate limit, server error, timeout."""


class Transport(Protocol):
    async def generate(
        self, *, model: str, system: str, user: str, schema: dict[str, Any], temperature: float
    ) -> str: ...

    async def embed(self, *, model: str, text: str, dim: int) -> list[float]: ...


def redact(text: str, secret: str | None) -> str:
    """Hide the API key if an SDK or transport error message happens to contain it."""
    return text.replace(secret, "<redacted>") if secret else text


def _mark_retrieved(future: "asyncio.Future[Any]") -> None:
    # A failed request with no follower would log "exception was never retrieved"; reading it
    # here marks it handled (the leader re-raises its own copy).
    if not future.cancelled():
        future.exception()


def _cache_key(request: dict[str, Any]) -> str:
    canonical = json.dumps(request, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class LLMClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: Transport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        cfg: Thresholds = THRESHOLDS,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._sleep = sleep
        self._cfg = cfg
        self._cache = DiskCache(settings.llm_cache_path)
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self.network_calls = 0  # transport attempts, retries included

    async def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        model = self._settings.llm_model
        key = _cache_key(
            {
                "kind": "generate",
                "model": model,
                "system": system,
                "user": user,
                "schema": schema,
                "temperature": self._cfg.LLM_TEMPERATURE,
            }
        )

        async def fetch(t: Transport) -> dict[str, Any]:
            text = await t.generate(
                model=model,
                system=system,
                user=user,
                schema=schema,
                temperature=self._cfg.LLM_TEMPERATURE,
            )
            try:
                data = json.loads(text)
            except ValueError as exc:
                raise LLMResponseError(f"model did not return valid JSON: {exc}") from exc
            if not isinstance(data, dict):
                raise LLMResponseError(f"model returned {type(data).__name__}, not a JSON object")
            return data

        result: dict[str, Any] = await self._cached(key, "generate", model, fetch)
        return result

    async def embed(self, text: str) -> list[float]:
        model, dim = self._settings.embed_model, self._cfg.EMBED_DIM
        key = _cache_key({"kind": "embed", "model": model, "text": text, "dim": dim})

        async def fetch(t: Transport) -> list[float]:
            vector = await t.embed(model=model, text=text, dim=dim)
            if len(vector) != dim:
                raise LLMResponseError(f"expected a {dim}-dim embedding, got {len(vector)}")
            return [float(x) for x in vector]

        result: list[float] = await self._cached(key, "embed", model, fetch)
        return result

    async def _cached(
        self, key: str, kind: str, model: str, fetch: Callable[[Transport], Awaitable[Any]]
    ) -> Any:
        while True:
            hit = self._cache.get(key)
            if hit is not MISSING:
                return copy.deepcopy(hit)  # callers may mutate what they get
            pending = self._inflight.get(key)
            if pending is None:
                break
            # Single flight: identical in-flight calls share one request. The shield keeps a
            # cancelled follower from cancelling the leader's future.
            try:
                return copy.deepcopy(await asyncio.shield(pending))
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    raise  # this caller was cancelled
                # The leader was cancelled, not us: loop and take over as the new leader.

        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        future.add_done_callback(_mark_retrieved)
        self._inflight[key] = future
        try:
            value = await self._with_retry(fetch)
            self._cache.put(key, kind, model, value)
            if not future.done():
                future.set_result(value)
            return copy.deepcopy(value)
        except asyncio.CancelledError:
            if not future.done():
                future.cancel()  # followers see this and take over; they are not cancelled
            raise
        except BaseException as exc:
            if not future.done():
                future.set_exception(exc)
            raise
        finally:
            if self._inflight.get(key) is future:
                del self._inflight[key]

    async def _with_retry(self, fetch: Callable[[Transport], Awaitable[Any]]) -> Any:
        last: TransientLLMError | None = None
        for attempt in range(self._cfg.LLM_MAX_ATTEMPTS):
            if attempt:
                await self._sleep(self._cfg.LLM_BACKOFF_S * 2 ** (attempt - 1))
            transport = self._require_transport()  # before any network attempt is counted
            self.network_calls += 1
            try:
                return await fetch(transport)
            except TransientLLMError as exc:
                last = exc
            except LLMError:
                raise
            except Exception as exc:  # an unknown failure is not worth retrying blindly
                message = redact(f"{type(exc).__name__}: {exc}", self._settings.gemini_api_key)
                raise LLMError(f"LLM request failed: {message}") from None
        raise LLMError(
            f"LLM request failed after {self._cfg.LLM_MAX_ATTEMPTS} attempts: {last}"
        ) from last

    def _require_transport(self) -> Transport:
        if self._transport is None:
            key = self._settings.gemini_api_key
            if not key:
                raise LLMKeyMissingError(
                    "GEMINI_API_KEY is not set and this prompt is not in the offline cache; "
                    "set it in the environment or the repo-root .env file "
                    "(prompts already cached keep working without it)."
                )
            from app.llm.gemini import GeminiTransport  # imported late: the SDK is heavy

            self._transport = GeminiTransport(key)
        return self._transport
