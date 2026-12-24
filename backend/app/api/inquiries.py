"""询盘解读、成本核算与报价审核 API。系统不提供任何发信接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from ..services.inquiries.costing import CostCalcError, spec_example_inputs
from ..services.inquiries.workflow import (
    calculate_for_profile,
    decide_quote,
    export_quote_csv,
    export_quote_html,
    generate_quote,
    overview,
    parse_and_store,
    require_draft_for_profile,
    resolve_profile_id,
    update_settings,
)
from ..services.profiles import list_profiles
from ..services.settings_store import update_public_settings

router = APIRouter(prefix="/api/v1/inquiries", tags=["inquiries"])


class ParseRequest(BaseModel):
    profile_id: int | None = None
    text: str
    inquiry_id: int | None = None


class CalcRequest(BaseModel):
    profile_id: int | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)


class SettingsRequest(BaseModel):
    profile_id: int | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


class GenerateRequest(BaseModel):
    profile_id: int | None = None
    inquiry_id: int | None = None
    text: str | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)


class DraftAction(BaseModel):
    reply_subject: str | None = None
    reply_body_en: str | None = None
    reply_body_zh: str | None = None
    payment_terms: str | None = None
    notes: str | None = None
    lead_time: str | None = None
    moq: str | None = None
    incoterm: str | None = None
    unit_price_usd: float | None = None
    confirm_blocked: bool | None = None
    confirm_reason: str | None = None


def _profile_id(value: int | None) -> int:
    try:
        pid = resolve_profile_id(value)
    except ValueError as exc:
        profiles = list_profiles()
        if not profiles:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        pid = int(profiles[0]["id"])
        update_public_settings({"current_profile_id": pid})
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="档案不存在") from exc
    return pid


@router.get("/overview")
def api_overview(profile_id: int | None = None) -> dict[str, Any]:
    pid = _profile_id(profile_id)
    return overview(pid)


@router.get("/settings")
def api_get_settings(profile_id: int | None = None) -> dict[str, Any]:
    from ..services.inquiries.settings import get_quote_settings

    pid = _profile_id(profile_id)
    return get_quote_settings(pid)


@router.put("/settings")
def api_put_settings(payload: SettingsRequest) -> dict[str, Any]:
    pid = _profile_id(payload.profile_id)
    return update_settings(pid, payload.settings)


@router.get("/sample")
def api_sample(profile_id: int | None = None) -> dict[str, Any]:
    data = overview(_profile_id(profile_id))
    return {"text": data["sample_inquiry"], "auto_send": False}


@router.post("/parse")
def api_parse(payload: ParseRequest) -> dict[str, Any]:
    pid = _profile_id(payload.profile_id)
    try:
        return parse_and_store(pid, payload.text, payload.inquiry_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/cost/calculate")
def api_calculate(payload: CalcRequest) -> dict[str, Any]:
    pid = _profile_id(payload.profile_id)
    try:
        return calculate_for_profile(pid, payload.inputs)
    except CostCalcError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "errors": exc.errors, "hints": exc.hints}) from exc


@router.get("/cost/spec-example")
def api_spec_example() -> dict[str, Any]:
    return {"inputs": spec_example_inputs(), "note": "全部为示例值，用于核对公式。"}


@router.post("/quotes/generate")
def api_generate(payload: GenerateRequest) -> dict[str, Any]:
    pid = _profile_id(payload.profile_id)
    try:
        return generate_quote(pid, inquiry_id=payload.inquiry_id, text=payload.text, calc_payload=payload.inputs)
    except CostCalcError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "errors": exc.errors}) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/quotes")
def api_quotes(profile_id: int | None = None) -> dict[str, Any]:
    data = overview(_profile_id(profile_id))
    return {"items": data["drafts"], "auto_send": False, "review_label": data["review_label"]}


def _owned_draft(draft_id: int, profile_id: int | None) -> dict[str, Any]:
    pid = _profile_id(profile_id)
    try:
        return require_draft_for_profile(draft_id, pid)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="报价草稿不存在") from exc


@router.get("/quotes/{draft_id}")
def api_quote_detail(draft_id: int, profile_id: int | None = None) -> dict[str, Any]:
    return _owned_draft(draft_id, profile_id)


@router.post("/quotes/{draft_id}/save")
def api_quote_save(draft_id: int, payload: DraftAction, profile_id: int | None = None) -> dict[str, Any]:
    _owned_draft(draft_id, profile_id)
    try:
        return decide_quote(draft_id, "save", payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/quotes/{draft_id}/approve")
def api_quote_approve(draft_id: int, payload: DraftAction | None = None, profile_id: int | None = None) -> dict[str, Any]:
    _owned_draft(draft_id, profile_id)
    try:
        edits = payload.model_dump(exclude_unset=True) if payload else {}
        return decide_quote(draft_id, "approve", edits)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/quotes/{draft_id}/reject")
def api_quote_reject(draft_id: int, profile_id: int | None = None) -> dict[str, Any]:
    _owned_draft(draft_id, profile_id)
    try:
        return decide_quote(draft_id, "reject")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/quotes/{draft_id}/export.html")
def api_export_html(draft_id: int, profile_id: int | None = None, internal: bool = False) -> HTMLResponse:
    _owned_draft(draft_id, profile_id)
    try:
        return HTMLResponse(export_quote_html(draft_id, internal=internal))
    except PermissionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/quotes/{draft_id}/export.csv")
def api_export_csv(draft_id: int, profile_id: int | None = None, internal: bool = False) -> Response:
    _owned_draft(draft_id, profile_id)
    try:
        content = export_quote_csv(draft_id, internal=internal)
    except PermissionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=content.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="quotation-{draft_id}.csv"'},
    )
