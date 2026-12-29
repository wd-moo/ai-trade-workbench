"""设置、提示词模板与备份 API。"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from ..services.ai.local_cli import CLI_IDS, clamp_timeout, local_cli_disabled, scan_local_clis, probe_cli, sanitize_custom_paths
from ..services.ai.providers import normalize_mode, normalize_stored_ai_mode
from ..services.ai.templates import get_template, list_templates, seed_prompt_templates, update_template
from ..services.backup import build_backup_zip
from ..services.modules import get_modules_config, normalize_stored_toggles, update_modules_config, validate_module_patch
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
    serper_api_key: str | None = None
    cli_name: str | None = None
    cli_path: str | None = None
    local_cli_provider: str | None = None
    local_cli_model: str | None = None
    local_cli_timeout_sec: int | None = None
    local_cli_custom_paths: dict[str, str] | None = None
    follow_up_schedule_days: list[int] | None = None
    generic_email_prefixes: list[str] | None = None
    exclusion_keywords: list[str] | None = None
    current_profile_id: int | None = None
    module_toggles: dict[str, Any] | None = None
    noise_filter_domains: list[str] | None = None
    gmaps_scraper_cli_path: str | None = None


class TemplateUpdate(BaseModel):
    body: str | None = None
    json_schema: dict[str, Any] | str | None = None


@router.get("/settings")
def api_get_settings() -> dict[str, Any]:
    return get_public_settings()


@router.put("/settings")
def api_put_settings(payload: SettingsUpdate) -> dict[str, Any]:
    data = payload.model_dump(exclude_unset=True)
    if local_cli_disabled() and (
        normalize_mode(data.get("ai_mode")) == "C" or data.get("local_cli_custom_paths")
    ):
        raise HTTPException(status_code=400, detail="发布环境已禁用模式 C（local_cli）")
    if data.get("ai_mode") and normalize_mode(data["ai_mode"]) not in {"A", "B", "C"}:
        raise HTTPException(status_code=400, detail="ai_mode 只能是 A / B / C（兼容 local_cli）")
    if data.get("ai_mode"):
        data["ai_mode"] = normalize_stored_ai_mode(data["ai_mode"])
    if "local_cli_provider" in data and data["local_cli_provider"] not in CLI_IDS:
        raise HTTPException(status_code=400, detail="local_cli_provider 不受支持")
    if "local_cli_timeout_sec" in data:
        data["local_cli_timeout_sec"] = clamp_timeout(data["local_cli_timeout_sec"])
    if "local_cli_model" in data:
        data["local_cli_model"] = (data["local_cli_model"] or "").strip()
        if data["local_cli_model"] and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/\-]{0,99}", data["local_cli_model"]):
            raise HTTPException(status_code=400, detail="模型名含有非法字符")
    if "local_cli_custom_paths" in data:
        try:
            data["local_cli_custom_paths"] = sanitize_custom_paths(data["local_cli_custom_paths"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "module_toggles" in data and data["module_toggles"] is not None:
        try:
            patch = validate_module_patch(data["module_toggles"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        merged = normalize_stored_toggles(get_public_settings().get("module_toggles"))
        merged.update(patch)
        data["module_toggles"] = normalize_stored_toggles(merged)
    if "gmaps_scraper_cli_path" in data:
        raw_cli = (data.get("gmaps_scraper_cli_path") or "").strip()
        if raw_cli:
            from ..services.pipeline.rpa import validate_gmaps_scraper_path

            try:
                data["gmaps_scraper_cli_path"] = validate_gmaps_scraper_path(raw_cli)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            data["gmaps_scraper_cli_path"] = ""
    if "noise_filter_domains" in data and data["noise_filter_domains"] is not None:
        from ..services.crm.dedup import normalize_dedup_domain

        data["noise_filter_domains"] = [
            d for d in (normalize_dedup_domain(x) for x in data["noise_filter_domains"]) if d
        ][:200]
    # 空字符串表示清除/更新；前端用 "__UNCHANGED__" 表示未改。
    if data.get("api_key") == "__UNCHANGED__":
        data.pop("api_key")
    if data.get("hunter_key") == "__UNCHANGED__":
        data.pop("hunter_key")
    if data.get("serper_api_key") == "__UNCHANGED__":
        data.pop("serper_api_key")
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


@router.get("/settings/modules")
def api_get_modules() -> dict[str, Any]:
    return get_modules_config()


@router.put("/settings/modules")
def api_put_modules(payload: Any = Body(...)) -> dict[str, Any]:
    try:
        return update_modules_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class LocalCliTest(BaseModel):
    cli: str
    model: str | None = None


@router.get("/settings/local-clis")
def api_local_clis(refresh: bool = False) -> dict[str, Any]:
    if local_cli_disabled():
        raise HTTPException(status_code=400, detail="发布环境已禁用 local_cli 模式")
    custom = get_public_settings().get("local_cli_custom_paths") or {}
    return scan_local_clis(custom, hydrate=True, refresh=refresh)


@router.post("/settings/local-clis/test")
def api_test_local_cli(payload: LocalCliTest) -> dict[str, Any]:
    if local_cli_disabled():
        raise HTTPException(status_code=400, detail="发布环境已禁用 local_cli 模式")
    if payload.cli not in CLI_IDS:
        raise HTTPException(status_code=400, detail="不支持的 CLI")
    st = get_public_settings()
    return probe_cli(
        payload.cli,
        model=payload.model if payload.model is not None else st.get("local_cli_model"),
        timeout_sec=st.get("local_cli_timeout_sec"),
        custom_paths=st.get("local_cli_custom_paths") or {},
    )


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
