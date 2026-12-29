"""日志配置：强制脱敏 API Key 等敏感字段。"""

from __future__ import annotations

import logging
import re
from typing import Iterable

_SECRET_PATTERNS = [
    re.compile(
        r"(?i)(api[_-]?key|serper[_-]?api[_-]?key|serper[_-]?key|serpapi[_-]?api[_-]?key|serpapi[_-]?key|"
        r"dataforseo[_-]?password|dataforseo[_-]?login|smtp[_-]?password|app[_-]?password|sender[_-]?password|"
        r"x-api-key|authorization|bearer|hunter[_-]?key)"
        r"\s*[:=]\s*['\"]?([^\s'\"]+)"
    ),
    re.compile(r"(?i)(sk-[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)(Basic\s+)[A-Za-z0-9+/=]{8,}"),
]


class RedactingFilter(logging.Filter):
    """把日志记录中的密钥替换为掩码，避免明文落盘。"""

    def __init__(self, extra_secrets: Iterable[str] | None = None) -> None:
        super().__init__()
        self._extra = [s for s in (extra_secrets or []) if s]

    def add_secret(self, secret: str | None) -> None:
        if secret and secret not in self._extra:
            self._extra.append(secret)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = redact_text(message, self._extra)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


_FILTER = RedactingFilter()


def redact_text(text: str, extra_secrets: Iterable[str] | None = None) -> str:
    if not text:
        return text
    result = text
    combined_secrets: list[str] = []
    for s in extra_secrets or ():
        if s and s not in combined_secrets:
            combined_secrets.append(s)
    for s in _FILTER._extra:
        if s and s not in combined_secrets:
            combined_secrets.append(s)
    for secret in combined_secrets:
        result = result.replace(secret, mask_secret(secret))
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub(_replace_match, result)
    return result


def _replace_match(match: re.Match[str]) -> str:
    raw = match.group(0)
    if raw.lower().startswith("bearer "):
        return "Bearer ****"
    if raw.lower().startswith("basic "):
        return "Basic ****"
    if ":" in raw or "=" in raw:
        sep = ":" if ":" in raw.split("=")[0] else "="
        key = raw.split(sep, 1)[0]
        return f"{key}{sep} ****"
    return mask_secret(raw)


def mask_secret(secret: str | None) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "****"
    return f"{secret[:3]}****{secret[-4:]}"


def get_redacting_filter() -> RedactingFilter:
    return _FILTER


def setup_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
        )
        root.addHandler(handler)
        root.setLevel(logging.INFO)
    for handler in root.handlers:
        if _FILTER not in handler.filters:
            handler.addFilter(_FILTER)
    if _FILTER not in root.filters:
        root.addFilter(_FILTER)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
