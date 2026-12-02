"""The Gemini transport: the only module that talks to the google-genai SDK."""

import asyncio
from collections.abc import Awaitable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

from google import genai
from google.genai import errors, types

from app.config import THRESHOLDS
from app.llm.client import LLMError, LLMResponseError, RateLimitError, TransientLLMError, redact

T = TypeVar("T")
_RATE_LIMITED = 429
_SERVER_ERROR = 500  # 5xx and above


_RETRY_INFO = "type.googleapis.com/google.rpc.RetryInfo"


def _seconds(text: str) -> float | None:
    try:
        value = float(text.strip().removesuffix("s"))
    except ValueError:
        return None
    return value if value >= 0 and value != float("inf") else None


def parse_retry_after(
    headers: Mapping[str, str] | None, details: Any, now: datetime | None = None
) -> float | None:
    """The server's wait hint in seconds: Retry-After (seconds or HTTP-date), else RetryInfo."""
    for key, value in (headers or {}).items():
        if key.lower() == "retry-after" and isinstance(value, str):
            if (secs := _seconds(value)) is not None:
                return secs
            try:
                when = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                return None
            when = when if when.tzinfo else when.replace(tzinfo=UTC)
            return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())
    for item in details if isinstance(details, list) else []:
        if isinstance(item, dict) and item.get("@type") == _RETRY_INFO:
            delay = item.get("retryDelay")
            return _seconds(delay) if isinstance(delay, str) else None
    return None


class GeminiTransport:
    def __init__(
        self,
        api_key: str,
        *,
        sdk_client: Any = None,
        timeout: float = THRESHOLDS.LLM_TIMEOUT_S,
    ) -> None:
        self._api_key = api_key
        self._client = sdk_client or genai.Client(api_key=api_key)
        self._timeout = timeout

    async def generate(
        self, *, model: str, system: str, user: str, schema: dict[str, Any], temperature: float
    ) -> str:
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=schema,
            temperature=temperature,
        )
        response = await self._call(
            self._client.aio.models.generate_content(model=model, contents=user, config=config)
        )
        if not response.text:
            raise LLMResponseError("Gemini returned an empty answer")
        return str(response.text)

    async def embed(self, *, model: str, text: str, dim: int) -> list[float]:
        config = types.EmbedContentConfig(output_dimensionality=dim)
        response = await self._call(
            self._client.aio.models.embed_content(model=model, contents=text, config=config)
        )
        if not response.embeddings:
            raise LLMResponseError("Gemini returned no embedding")
        return [float(x) for x in response.embeddings[0].values]

    def _msg(self, text: str) -> str:
        return redact(text, self._api_key)

    @staticmethod
    def _retry_hint(exc: errors.APIError) -> float | None:
        body = exc.details if isinstance(exc.details, dict) else {}
        error = body.get("error")
        details = error.get("details") if isinstance(error, dict) else None
        response = getattr(exc, "response", None)
        return parse_retry_after(getattr(response, "headers", None), details)

    async def _call(self, request: Awaitable[T]) -> T:
        """Run one SDK call, sorting its failures into retryable and not."""
        try:
            return await asyncio.wait_for(request, self._timeout)
        except errors.APIError as exc:
            code = int(getattr(exc, "code", 0) or 0)
            if code == _RATE_LIMITED:
                raise RateLimitError(
                    self._msg(f"Gemini API error {code}: {exc}"), self._retry_hint(exc)
                ) from None
            if code >= _SERVER_ERROR:
                raise TransientLLMError(self._msg(f"Gemini API error {code}: {exc}")) from None
            raise LLMError(self._msg(f"Gemini API error {code}: {exc}")) from None
        except TimeoutError as exc:  # also asyncio.TimeoutError
            raise TransientLLMError(f"Gemini request timed out after {self._timeout}s") from exc
