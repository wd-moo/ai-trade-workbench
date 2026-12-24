"""工作台总览。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..config import APP_NAME, APP_VERSION, data_dir_ephemeral
from ..db import get_conn
from ..services.profiles import get_profile, list_profiles
from ..services.settings_store import get_public_settings
from ..timeutil import today_iso

router = APIRouter(prefix="/api/v1", tags=["dashboard"])


@router.get("/health")
def api_health() -> dict[str, Any]:
    return {
        "ok": True,
        "app": APP_NAME,
        "version": APP_VERSION,
        "data_dir_ephemeral": data_dir_ephemeral(),
    }


@router.get("/dashboard")
def api_dashboard() -> dict[str, Any]:
    settings = get_public_settings()
    profiles = list_profiles()
    current_id = settings.get("current_profile_id")
    current = get_profile(int(current_id)) if current_id else (profiles[0] if profiles else None)
    due_count = 0
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS n FROM follow_up_tasks
            WHERE status IN ('pending', 'due') AND due_date IS NOT NULL AND due_date <= ?
            """,
            (today_iso(),),
        ).fetchone()
        due_count = int(row["n"] if row else 0)
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "current_profile": current,
        "profile_count": len(profiles),
        "follow_up_due_today": due_count,
        "ai_mode": settings.get("ai_mode") or "A",
        "data_dir_ephemeral": data_dir_ephemeral(),
        "compliance": {
            "auto_send": False,
            "note": "系统不提供任何自动发邮件或发消息功能，对外内容须由用户本人审核后自行发出。",
        },
    }
