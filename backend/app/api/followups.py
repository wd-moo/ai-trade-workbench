"""跟进工作台、人工发信批次与抑制名单 API。系统不提供任何发信接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..services.followups.suppression import (
    SuppressionConfirmRequired,
    SuppressionForbidden,
    add_entry,
    import_csv,
    list_entries,
    remove_entry,
)
from ..services.followups.workbench import (
    FollowupConflict,
    export_due_csv,
    get_workbench,
    mark_first_sent,
    mark_followup_sent,
    mark_replied,
    save_followup_draft,
    skip_followup,
)
from ..services.pipeline.runner import current_profile_id
from ..services.profiles import get_profile, list_profiles
from ..services.settings_store import update_public_settings

router = APIRouter(prefix="/api/v1", tags=["followups"])


class SuppressionCreate(BaseModel):
    workspace_id: str = "default"
    profile_id: int | None = None
    email: str | None = None
    domain: str | None = None
    match_type: str | None = None
    match_value: str | None = None
    reason: str = "manual_block"
    note: str | None = None


class SuppressionImport(BaseModel):
    workspace_id: str = "default"
    profile_id: int | None = None
    csv_text: str


class FirstSentRequest(BaseModel):
    draft_ids: list[int] = Field(default_factory=list)
    draft_id: int | None = None
    sent_at: str | None = None
    channel_note: str | None = None
    workspace_id: str = "default"


class FollowupEdit(BaseModel):
    subject: str | None = None
    body_en: str | None = None
    body_zh: str | None = None
    sent_at: str | None = None
    channel_note: str | None = None
    workspace_id: str = "default"


class SkipRequest(BaseModel):
    reason: str | None = None


class RepliedRequest(BaseModel):
    add_suppression: bool = True
    note: str | None = None
    workspace_id: str = "default"


def _profile_id(value: int | None) -> int | None:
    pid = value or current_profile_id()
    if not pid:
        profiles = list_profiles()
        if profiles:
            pid = int(profiles[0]["id"])
            update_public_settings({"current_profile_id": pid})
    if pid and get_profile(int(pid)) is None:
        raise HTTPException(status_code=404, detail="档案不存在")
    return int(pid) if pid else None


@router.get("/followups/workbench")
def api_workbench(profile_id: int | None = None, workspace_id: str = "default") -> dict[str, Any]:
    try:
        return get_workbench(_profile_id(profile_id), workspace_id=workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/followups/due.csv")
def api_due_csv(profile_id: int | None = None, workspace_id: str = "default") -> Response:
    try:
        content = export_due_csv(_profile_id(profile_id), workspace_id=workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=content.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="haiyu-followups-due.csv"'},
    )


@router.post("/followups/mark-first-sent")
def api_mark_first_sent(payload: FirstSentRequest) -> dict[str, Any]:
    draft_ids = list(payload.draft_ids or [])
    if payload.draft_id:
        draft_ids.append(int(payload.draft_id))
    try:
        return mark_first_sent(
            draft_ids,
            sent_at=payload.sent_at,
            channel_note=payload.channel_note,
            workspace_id=payload.workspace_id,
        )
    except FollowupConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/followups/tasks/{task_id}/save")
def api_save_followup(task_id: int, payload: FollowupEdit) -> dict[str, Any]:
    try:
        return save_followup_draft(task_id, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/followups/tasks/{task_id}/mark-sent")
def api_mark_followup_sent(task_id: int, payload: FollowupEdit | None = None) -> dict[str, Any]:
    data = payload.model_dump(exclude_unset=True) if payload else {}
    try:
        return mark_followup_sent(
            task_id,
            edits=data,
            sent_at=data.get("sent_at"),
            channel_note=data.get("channel_note"),
            workspace_id=data.get("workspace_id") or "default",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/followups/tasks/{task_id}/skip")
def api_skip_followup(task_id: int, payload: SkipRequest | None = None) -> dict[str, Any]:
    try:
        return skip_followup(task_id, reason=(payload.reason if payload else None))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/followups/leads/{lead_id}/mark-replied")
def api_mark_replied(lead_id: int, payload: RepliedRequest | None = None) -> dict[str, Any]:
    data = payload or RepliedRequest()
    try:
        return mark_replied(
            lead_id,
            add_suppression=data.add_suppression,
            workspace_id=data.workspace_id,
            note=data.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/suppression")
def api_list_suppression(
    workspace_id: str = "default",
    q: str | None = None,
    profile_id: int | None = None,
) -> dict[str, Any]:
    return {
        "items": list_entries(workspace_id, query=q, profile_id=_profile_id(profile_id)),
        "reasons": [
            {"id": "unsubscribed", "label": "退订"},
            {"id": "bounced", "label": "退信"},
            {"id": "replied", "label": "已回复不再自动跟进"},
            {"id": "competitor", "label": "同行"},
            {"id": "manual_block", "label": "人工屏蔽"},
        ],
        "auto_send": False,
    }


@router.post("/suppression")
def api_add_suppression(payload: SuppressionCreate) -> dict[str, Any]:
    try:
        item = add_entry(
            workspace_id=payload.workspace_id,
            profile_id=_profile_id(payload.profile_id),
            email=payload.email,
            domain=payload.domain,
            match_type=payload.match_type,
            match_value=payload.match_value,
            reason=payload.reason,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": item, "auto_send": False}


@router.post("/suppression/import")
def api_import_suppression(payload: SuppressionImport) -> dict[str, Any]:
    try:
        return import_csv(
            payload.csv_text,
            workspace_id=payload.workspace_id,
            profile_id=_profile_id(payload.profile_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/suppression/import-file")
async def api_import_suppression_file(
    workspace_id: str = "default",
    profile_id: int | None = None,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    raw = await file.read(512_001)
    if len(raw) > 512_000:
        raise HTTPException(status_code=400, detail="CSV 内容过大")
    try:
        return import_csv(
            raw.decode("utf-8", errors="replace"),
            workspace_id=workspace_id,
            profile_id=_profile_id(profile_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/suppression/{entry_id}")
def api_remove_suppression(
    entry_id: int,
    workspace_id: str = "default",
    profile_id: int | None = None,
    confirm_shared: bool = False,
) -> dict[str, Any]:
    try:
        return remove_entry(
            entry_id,
            workspace_id=workspace_id,
            profile_id=_profile_id(profile_id),
            confirm_shared=confirm_shared,
        )
    except SuppressionForbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SuppressionConfirmRequired as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
