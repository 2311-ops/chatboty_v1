"""Small process-local pacing wrapper for provider quota limits.

Gemini's free tier can be as low as 15 generate requests per minute. The
compliance workflow is intentionally synchronous and model-call heavy, so
without pacing it can trip 429s and force conservative fallbacks.
"""

import logging
import re
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from app.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

_LOCK = threading.Lock()
_NEXT_CALL_AT = 0.0
_RETRY_DURATION_RE = re.compile(
    r"(?:retry-after[\"':\s]+|retry in|try again in|Please retry in|Please try again in)\s*"
    r"(?:(?P<minutes>[0-9.]+)m)?(?P<seconds>[0-9.]+)?s?",
    re.IGNORECASE,
)
_MAX_RETRY_SECONDS = 900.0


def _bounded_retry(seconds: float) -> float:
    return min(_MAX_RETRY_SECONDS, max(1.0, seconds + 1.0))


def _parse_retry_duration(text: str) -> float | None:
    match = _RETRY_DURATION_RE.search(text)
    if not match:
        return None
    minutes = float(match.group("minutes") or 0.0)
    seconds = float(match.group("seconds") or 0.0)
    total = minutes * 60.0 + seconds
    return _bounded_retry(total) if total > 0 else None


def _pace_next_call() -> None:
    global _NEXT_CALL_AT
    spacing = get_settings().llm_min_seconds_between_calls
    if spacing <= 0:
        return
    with _LOCK:
        now = time.monotonic()
        wait_seconds = max(0.0, _NEXT_CALL_AT - now)
        if wait_seconds:
            logger.info("Pacing LLM call for %.1fs to stay under provider quota", wait_seconds)
            time.sleep(wait_seconds)
        _NEXT_CALL_AT = time.monotonic() + spacing


def _push_quota_window(seconds: float) -> None:
    global _NEXT_CALL_AT
    with _LOCK:
        _NEXT_CALL_AT = max(_NEXT_CALL_AT, time.monotonic() + seconds)


def _quota_retry_seconds(exc: Exception) -> float | None:
    text = str(exc)
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    is_quota_error = status_code == 429 or any(
        marker in text for marker in ("RESOURCE_EXHAUSTED", "rate_limit", "Rate limit")
    )
    if not is_quota_error:
        return None

    headers = getattr(response, "headers", None)
    if headers:
        retry_after = headers.get("retry-after")
        if retry_after:
            try:
                return _bounded_retry(float(retry_after))
            except ValueError:
                logger.debug("Ignoring non-numeric retry-after header: %s", retry_after)
        reset_tokens = headers.get("x-ratelimit-reset-tokens")
        if reset_tokens:
            retry_seconds = _parse_retry_duration(f"retry in {reset_tokens}")
            if retry_seconds is not None:
                return retry_seconds

    retry_seconds = _parse_retry_duration(text)
    if retry_seconds is not None:
        return retry_seconds
    return max(10.0, get_settings().llm_min_seconds_between_calls)


def invoke_with_quota_pacing(call: Callable[[], T]) -> T:
    attempts = get_settings().llm_quota_max_attempts
    for attempt in range(1, attempts + 1):
        _pace_next_call()
        try:
            return call()
        except Exception as exc:
            retry_seconds = _quota_retry_seconds(exc)
            if retry_seconds is None or attempt >= attempts:
                raise
            _push_quota_window(retry_seconds)
            logger.warning(
                "LLM quota reached; retrying in %.1fs (attempt %d/%d)",
                retry_seconds,
                attempt + 1,
                attempts,
            )
            time.sleep(retry_seconds)
    raise RuntimeError("unreachable LLM quota pacing state")
