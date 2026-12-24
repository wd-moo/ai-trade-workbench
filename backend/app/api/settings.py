"""设置、提示词模板与备份 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from ..services.ai.templates import get_template, list_templates, seed_prompt_templates, update_template
from ..services.backup import build_backup_zip
from ..services.pipeline.safe_url import UnsafeURL, assert_optional_http_url, normalize_llm_base_url
from ..services.settings_store import get_public_settings, update_public_settings

router = APIRouter(prefix="/api/v1", tags=["settings"])


class SettingsUpdate(BaseModel):
    ai_mode: str | None = None
    web_ai_targets: list[dict[str, Any]] | None = None
    default_web_ai_id: str | None = None
    api_provider: str | None = None
    api_base_url: str | None = None
    api_model: str | None = None
    api_key: str | None = None
    hunter_key: str | None = None
    cli_name: str | None = None
    cli_path: str | None = None
    follow_up_schedule_days: list[int] | None = None
    generic_email_prefixes: list[str] | None = None
    exclusion_keywords: list[str] | None = None
    current_profile_id: int | None = None


class TemplateUpdate(BaseModel):
    body: str | None = None
    json_schema: dict[str, Any] | str | None = None


@router.get("/settings")
def api_get_settings() -> dict[str, Any]:
    return get_public_settings()


@router.put("/settings")
def api_put_settings(payload: SettingsUpdate) -> dict[str, Any]:
    data = payload.model_dump(exclude_unset=True)
    if data.get("ai_mode") and data["ai_mode"].upper() not in {"A", "B", "C"}:
        raise HTTPException(status_code=400, detail="ai_mode 只能是 A / B / C")
    if data.get("ai_mode"):
        data["ai_mode"] = data["ai_mode"].upper()
    # 空字符串表示不改 Key；显式传入才更新。前端用 "__UNCHANGED__" 表示未改。
    if data.get("api_key") == "__UNCHANGED__":
        data.pop("api_key")
    if data.get("hunter_key") == "__UNCHANGED__":
        data.pop("hunter_key")
    try:
        if "api_base_url" in data and data.get("api_base_url"):
            data["api_base_url"] = normalize_llm_base_url(str(data["api_base_url"]))
        if data.get("web_ai_targets"):
            cleaned = []
            for item in data["web_ai_targets"]:
                target = dict(item)
                if target.get("url"):
                    target["url"] = assert_optional_http_url(str(target.get("url")))
                cleaned.append(target)
            data["web_ai_targets"] = cleaned
    except (UnsafeURL, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return update_public_settings(data)


@router.get("/prompt-templates")
def api_list_templates() -> dict[str, Any]:
    seed_prompt_templates()
    return {"items": list_templates()}


@router.get("/prompt-templates/{code}")
def api_get_template(code: str) -> dict[str, Any]:
    item = get_template(code.upper())
    if item is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    return item


@router.put("/prompt-templates/{code}")
def api_update_template(code: str, payload: TemplateUpdate) -> dict[str, Any]:
    schema_text = None
    if payload.json_schema is not None:
        if isinstance(payload.json_schema, str):
            schema_text = payload.json_schema
        else:
            import json

            schema_text = json.dumps(payload.json_schema, ensure_ascii=False)
    try:
        return update_template(code.upper(), body=payload.body, json_schema=schema_text)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="模板不存在") from exc


@router.post("/prompt-templates/reset")
def api_reset_templates() -> dict[str, Any]:
    seed_prompt_templates(force=True)
    return {"ok": True, "items": list_templates()}


@router.get("/backup/export")
def api_export_backup() -> Response:
    payload, filename = build_backup_zip()
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
