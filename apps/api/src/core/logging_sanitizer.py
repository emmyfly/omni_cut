import io
import re
import logging
import traceback
from typing import Any, Dict, Tuple, Union

# Regex patterns for sensitive credentials and tokens
BEARER_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.]{8,}", re.IGNORECASE)
RUNWAY_KEY_PATTERN = re.compile(r"rw_[A-Za-z0-9_\-]{8,}")
GOOGLE_KEY_PATTERN = re.compile(r"AIza[0-9A-Za-z_\-]{16,}")
AUTHORIZATION_HEADER_PATTERN = re.compile(
    r"((?:[Aa]uthorization|[Xx]-[Aa]pi-[Kk]ey)\s*[:=]\s*['\"]?(?:Bearer\s+)?)([A-Za-z0-9_\-\.]{8,})(['\"]?)",
    re.IGNORECASE
)
KEY_VALUE_SECRET_PATTERN = re.compile(
    r"((?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret)\s*[:=]\s*['\"]?)([A-Za-z0-9_\-\.]{8,})(['\"]?)",
    re.IGNORECASE
)


def redact_secrets(text: Any) -> Any:
    """
    Scans a string, dictionary, or sequence and redacts known API keys,
    Bearer tokens, and authorization credentials.
    """
    if isinstance(text, str):
        redacted = BEARER_PATTERN.sub(r"\1[REDACTED]", text)
        redacted = RUNWAY_KEY_PATTERN.sub("rw_[REDACTED]", redacted)
        redacted = GOOGLE_KEY_PATTERN.sub("AIzaSy[REDACTED]", redacted)
        redacted = AUTHORIZATION_HEADER_PATTERN.sub(r"\1[REDACTED]\3", redacted)
        redacted = KEY_VALUE_SECRET_PATTERN.sub(r"\1[REDACTED]\3", redacted)
        return redacted
    elif isinstance(text, dict):
        return {k: redact_secrets(v) for k, v in text.items()}
    elif isinstance(text, (list, tuple)):
        sanitized = [redact_secrets(item) for item in text]
        return tuple(sanitized) if isinstance(text, tuple) else sanitized
    return text


class SecretRedactionFilter(logging.Filter):
    """
    Logging filter that intercepts log records and sanitizes sensitive credentials,
    including Bearer tokens, Runway API keys, and Google API keys.
    Sanitizes standard messages, args, and formatted exception tracebacks (AI-V6 Phase 4.1.1 F-11).
    Prevents accidental leakage of authorization secrets in standard and structured logs.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        elif hasattr(record, "msg") and record.msg is not None:
            record.msg = redact_secrets(str(record.msg))

        if record.args:
            if isinstance(record.args, dict):
                record.args = {k: redact_secrets(v) for k, v in record.args.items()}
            elif isinstance(record.args, (list, tuple)):
                record.args = tuple(redact_secrets(a) for a in record.args)

        # F-11: Formatted exception traceback sanitization
        if record.exc_text:
            record.exc_text = redact_secrets(record.exc_text)
        elif record.exc_info:
            try:
                formatted = "".join(traceback.format_exception(*record.exc_info))
                if formatted.endswith("\n"):
                    formatted = formatted[:-1]
                record.exc_text = redact_secrets(formatted)
            except Exception:
                pass

        return True
