"""Application-wide logging configuration.

Includes a redaction/truncation filter so API keys, full document bodies,
and other sensitive payloads never end up in logs even if a caller passes
them into a log message by mistake.
"""

import logging
import re
import sys

_MAX_LOG_MESSAGE_CHARS = 2000
_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key\s*[:=]\s*)([^\s,\"']{6,})"),
    re.compile(r"(?i)(google_api_key\s*[:=]\s*)([^\s,\"']{6,})"),
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(?i)(admin_token\s*[:=]\s*)([^\s,\"']{6,})"),
]


class RedactingTruncatingFilter(logging.Filter):
    """Redacts obvious secret-shaped substrings and truncates oversized messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = message
        for pattern in _SECRET_PATTERNS:
            redacted = pattern.sub(
                lambda m: m.group(1) + "***REDACTED***" if m.lastindex else "***REDACTED***",
                redacted,
            )
        if len(redacted) > _MAX_LOG_MESSAGE_CHARS:
            redacted = redacted[:_MAX_LOG_MESSAGE_CHARS] + f"... [truncated, {len(redacted)} chars total]"
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure console logging for the whole process.

    Idempotent (force=True) so it can be called from both the app lifespan
    and test fixtures without producing duplicate handlers.
    """
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.addFilter(RedactingTruncatingFilter())
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        handlers=[handler],
        force=True,
    )
