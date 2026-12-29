"""开发信模板（outreach-templates）CRUD 与默认模板设置 API。系统不提供任何自动发信接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services.pipeline.outreach_templates import (
    OUTREACH_TEMPLATE_VARIABLES,
    create_outreach_template,
    delete_outreach_template,
    list_outreach_templates,
    set_default_outreach_template,
    update_outreach_template,
)
from ..services.pipeline.runner import current_profile_id, generate_review_drafts
from ..services.profiles import get_profile

router = APIRouter(prefix="/api/v1/outreach-templates", tags=["outreach-templates"])


class OutreachTemplateCreate(BaseModel):
    name: str
    subject_template: str
    body_en_template: str
    body_zh_template: str = ""
    is_default: bool = False


class OutreachTemplateUpdate(BaseModel):
    name: str | None = None
    subject_template: str | None = None
    body_en_template: str | None = None
    body_zh_template: str | None = None
    is_default: bool | None = None


class OutreachGenerateRequest(BaseModel):
    profile_id: int | None = None
    lead_ids: list[int] = Field(default_factory=list)
    customer_ids: list[int] = Field(default_factory=list)
    template_id: int | None = None


@router.get("")
def api_list_outreach_templates() -> dict[str, Any]:
    return {
        "items": list_outreach_templates(),
        "variables": OUTREACH_TEMPLATE_VARIABLES,
        "requires_human_gate": True,
        "auto_send": False,
    }


@router.post("")
def api_create_outreach_template(payload: OutreachTemplateCreate) -> dict[str, Any]:
    try:
        created = create_outreach_template(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        **created,
        "requires_human_gate": True,
        "auto_send": False,
    }


@router.put("/{template_id}")
def api_update_outreach_template(template_id: int, payload: OutreachTemplateUpdate) -> dict[str, Any]:
    try:
        updated = update_outreach_template(template_id, payload.model_dump(exclude_unset=True))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        **updated,
        "requires_human_gate": True,
        "auto_send": False,
    }


@router.post("/{template_id}/set-default")
def api_set_default_outreach_template(template_id: int) -> dict[str, Any]:
    try:
        updated = set_default_outreach_template(template_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        **updated,
        "requires_human_gate": True,
        "auto_send": False,
    }


@router.post("/generate")
def api_generate_from_outreach_template(payload: OutreachGenerateRequest) -> dict[str, Any]:
    """按指定 template_id（缺省使用 is_default）生成待人工审核开发信草稿，严格 auto_send=False。"""
    pid = payload.profile_id if payload.profile_id is not None else current_profile_id()
    if payload.profile_id is not None and get_profile(int(payload.profile_id)) is None:
        raise HTTPException(status_code=404, detail="档案不存在")
    try:
        return generate_review_drafts(
            profile_id=int(pid) if pid else None,
            lead_ids=payload.lead_ids or None,
            customer_ids=payload.customer_ids or None,
            template_id=payload.template_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{template_id}")
def api_delete_outreach_template(template_id: int) -> dict[str, Any]:
    try:
        return delete_outreach_template(template_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
