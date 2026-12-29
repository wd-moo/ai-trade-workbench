"""产品档案与 seed 导入 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services.profile_skill import run_profile_assistant_chat
from ..services.profiles import (
    create_profile,
    delete_profile,
    get_profile,
    list_profiles,
    update_profile,
)
from ..services.seed import import_baoyang_seed, import_tumbler_seed
from ..services.settings_store import get_public_settings, update_public_settings

router = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])


class ProfilePayload(BaseModel):
    name: str | None = None
    target_product: str | None = None
    company_name: str | None = None
    website: str | None = None
    marketplace_url: str | None = None
    location: str | None = None
    positioning: str | None = None
    product_lines: list[Any] | None = None
    selling_points: list[Any] | None = None
    certifications: list[Any] | None = None
    moq: str | None = None
    lead_time: str | None = None
    price_range: str | None = None
    trade_terms: str | None = None
    target_markets: list[Any] | None = None
    buyer_types: list[Any] | None = None
    keywords: dict[str, Any] | None = None
    hs_codes: list[Any] | None = None
    exclusion_rules: dict[str, Any] | None = None
    pending_fields: list[Any] | None = None
    sender_signature: str | None = None
    extra: dict[str, Any] | None = None
    is_seed: int | None = None
    supplier_country_tlds: list[Any] | None = None
    b2c_only_action: str | None = None
    demand_terms: list[Any] | None = None
    supply_terms: list[Any] | None = None
    role_lexicon_langs: list[Any] | None = None


class SeedImportRequest(BaseModel):
    overwrite: bool = True


class ProfileAssistantChatRequest(BaseModel):
    session_id: str | None = None
    message: str | None = None
    messages: list[dict[str, Any]] | None = None
    current_profile: dict[str, Any] | None = None
    draft_profile: dict[str, Any] | None = None
    profile_id: int | None = None
    mode: str | None = None


@router.get("")
def api_list_profiles() -> dict[str, Any]:
    items = list_profiles()
    current_id = get_public_settings().get("current_profile_id")
    return {"items": items, "current_profile_id": current_id}


@router.post("")
def api_create_profile(payload: ProfilePayload) -> dict[str, Any]:
    try:
        profile = create_profile(payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    update_public_settings({"current_profile_id": profile["id"]})
    return profile


@router.post("/import-seed/baoyang")
def api_import_baoyang(body: SeedImportRequest | None = None) -> dict[str, Any]:
    overwrite = True if body is None else body.overwrite
    try:
        return import_baoyang_seed(overwrite=overwrite)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import-seed/tumbler")
def api_import_tumbler(body: SeedImportRequest | None = None) -> dict[str, Any]:
    overwrite = True if body is None else body.overwrite
    try:
        return import_tumbler_seed(overwrite=overwrite)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ai-assistant/chat")
def api_profile_ai_assistant_chat(payload: ProfileAssistantChatRequest) -> dict[str, Any]:
    current = payload.current_profile if payload.current_profile is not None else payload.draft_profile
    try:
        return run_profile_assistant_chat(
            session_id=payload.session_id,
            message=payload.message,
            messages=payload.messages,
            current_profile=current,
            profile_id=payload.profile_id,
            mode=payload.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{profile_id}")
def api_get_profile(profile_id: int) -> dict[str, Any]:
    profile = get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="档案不存在")
    return profile


@router.put("/{profile_id}")
def api_update_profile(profile_id: int, payload: ProfilePayload) -> dict[str, Any]:
    try:
        return update_profile(profile_id, payload.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="档案不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{profile_id}")
def api_delete_profile(profile_id: int) -> dict[str, Any]:
    try:
        delete_profile(profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="档案不存在") from exc
    settings = get_public_settings()
    if settings.get("current_profile_id") == profile_id:
        remaining = list_profiles()
        update_public_settings(
            {"current_profile_id": remaining[0]["id"] if remaining else None}
        )
    return {"ok": True, "deleted_id": profile_id}


@router.post("/{profile_id}/activate")
def api_activate_profile(profile_id: int) -> dict[str, Any]:
    profile = get_profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="档案不存在")
    update_public_settings({"current_profile_id": profile_id})
    return {"ok": True, "current_profile_id": profile_id, "profile": profile}
