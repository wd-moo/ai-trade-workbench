"""北京时间 ISO 8601 时间戳。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(BEIJING).isoformat(timespec="seconds")


def today_iso() -> str:
    return datetime.now(BEIJING).date().isoformat()
