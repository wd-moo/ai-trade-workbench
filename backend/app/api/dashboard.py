"""工作台总览。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..config import APP_NAME, APP_VERSION, data_dir_ephemeral
from ..services.followups.workbench import due_followup_counts
from ..services.profiles import get_profile, list_profiles
from ..services.settings_store import get_public_settings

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
    profile_id = int(current["id"]) if current and current.get("id") else None
    due = due_followup_counts(profile_id=profile_id)
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "current_profile": current,
        "profile_count": len(profiles),
        "follow_up_due_today": due["due_total"],
        "follow_up_overdue": due["overdue"],
        "follow_up_due_on_today": due["due_today"],
        "follow_up_upcoming": due["upcoming"],
        "ai_mode": settings.get("ai_mode") or "A",
        "ai_mode_code": settings.get("ai_mode_code") or "A",
        "data_dir_ephemeral": data_dir_ephemeral(),
        "compliance": {
            "auto_send": False,
            "note": "系统不提供任何自动发邮件或发消息功能，对外内容须由用户本人审核后自行发出。",
        },
        "needs_profile": current is None,
        "completeness": (current or {}).get("completeness"),
    }
