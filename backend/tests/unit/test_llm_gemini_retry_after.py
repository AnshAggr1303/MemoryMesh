"""Retry-After extraction and the 429 mapping in the Gemini transport (no network)."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from google.genai import errors

from app.llm.client import RateLimitError, TransientLLMError
from app.llm.gemini import GeminiTransport, parse_retry_after

SCHEMA = {"type": "object"}
NOW = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
RETRY_INFO = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}


def api_429(
    header: str | None = None, details: list[Any] | None = None, message: str = "quota"
) -> errors.APIError:
    headers = {"Retry-After": header} if header is not None else {}
    response = httpx.Response(429, headers=headers)
    body = {"error": {"code": 429, "message": message, "details": details or []}}
    return errors.APIError(429, body, response)


async def raised(exc: Exception, key: str = "k") -> RateLimitError:
    class Models:
        async def generate_content(self, **_: Any) -> Any:
            raise exc

    sdk = SimpleNamespace(aio=SimpleNamespace(models=Models()))
    t = GeminiTransport(key, sdk_client=sdk)
    with pytest.raises(RateLimitError) as ei:
        await t.generate(model="m", system="s", user="u", schema=SCHEMA, temperature=0.0)
    return ei.value


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
async def test_retry_after_header_in_seconds_becomes_retry_after_on_the_error():
    err = await raised(api_429(header="12"))
    assert err.retry_after == 12.0
    assert isinstance(err, TransientLLMError), "a 429 stays transient"


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
async def test_retry_info_detail_is_used_when_there_is_no_header():
    assert (await raised(api_429(details=[RETRY_INFO]))).retry_after == 34.0


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
async def test_header_wins_over_retry_info_when_both_are_present():
    assert (await raised(api_429(header="12", details=[RETRY_INFO]))).retry_after == 12.0


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
async def test_429_without_any_hint_has_retry_after_none():
    assert (await raised(api_429())).retry_after is None


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
async def test_api_key_is_redacted_from_a_rate_limit_error_message():
    key = "SECRET-KEY-123"
    err = await raised(api_429(message=f"quota for key={key}"), key=key)
    assert key not in str(err), "the key must never reach an error string"


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
def test_header_in_seconds_parses_to_float():
    assert parse_retry_after({"Retry-After": "12"}, None) == 12.0


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
def test_header_name_is_matched_case_insensitively():
    assert parse_retry_after({"retry-after": "12"}, None) == 12.0


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
def test_future_http_date_header_parses_to_non_negative_seconds():
    when = format_datetime(NOW + timedelta(seconds=30), usegmt=True)
    got = parse_retry_after({"Retry-After": when}, None, now=NOW)
    assert got == pytest.approx(30.0, abs=1.0)
    assert got is not None and got >= 0


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
def test_past_http_date_header_is_never_negative():
    when = format_datetime(NOW - timedelta(seconds=30), usegmt=True)
    got = parse_retry_after({"Retry-After": when}, None, now=NOW)
    assert got is None or got >= 0, "a past date must not give a negative wait"


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
@pytest.mark.parametrize(
    ("delay", "expected"), [("34s", 34.0), ("1.5s", 1.5)], ids=["whole", "fraction"]
)
def test_retry_info_retry_delay_string_parses_to_seconds(delay, expected):
    detail = {**RETRY_INFO, "retryDelay": delay}
    assert parse_retry_after(None, [detail]) == expected


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
def test_header_wins_over_retry_info_in_the_parser():
    assert parse_retry_after({"Retry-After": "12"}, [RETRY_INFO]) == 12.0


@pytest.mark.case("LLM-429-GEMINI-RETRY-AFTER")
@pytest.mark.parametrize(
    ("headers", "details"),
    [
        (None, None),
        ({}, []),
        ({"Retry-After": "soon"}, None),
        ({"Retry-After": "-5"}, None),
        (None, [{**RETRY_INFO, "retryDelay": "-3s"}]),
        (None, [{**RETRY_INFO, "retryDelay": "later"}]),
        (None, [{"@type": "type.googleapis.com/google.rpc.Help", "retryDelay": "9s"}]),
        (None, "not-a-list"),
    ],
    ids=[
        "none",
        "empty",
        "garbage-header",
        "negative-header",
        "negative-delay",
        "garbage-delay",
        "other-detail-type",
        "garbage-details",
    ],
)
def test_missing_garbage_or_negative_hints_give_none(headers, details):
    assert parse_retry_after(headers, details, now=NOW) is None
