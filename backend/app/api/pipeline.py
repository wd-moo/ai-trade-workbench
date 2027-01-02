"""海鱼获客流水线、审核台、事件与导出 API。系统不提供任何发信接口。"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..config import REPO_ROOT, data_dir, db_path
from ..db import get_conn, init_db
from ..services.crm.dedup import filter_items_by_dedup_query, normalize_location_token
from ..services.crm.importers import MAX_IMPORT_FILE_BYTES, parse_tabular_bytes
from ..services.export import CUSTOMER_HEADERS, export_response, lead_export_row
from ..services.jobs import JobStateError, get_contract_job, list_events, transition_job
from ..services.pipeline.llm import llm_available
from ..services.pipeline.channels import (
    ChannelConfigError,
    GOOGLE_MAPS_PENDING,
    channel_label,
    gosom_status_block,
    list_channels,
    list_pluggable_channels,
    normalize_channel,
    resolve_pipeline_channels,
    validate_pipeline_channel,
)
from ..services.pipeline.lead_lifecycle import (
    ai_deep_enrich_leads,
    clean_and_enrich_leads,
    normalize_ai_deep_modules,
    promote_selected_leads,
)
from ..services.pipeline.rpa import RpaNotInstalledError, get_rpa_status
from ..services.pipeline.runner import (
    build_leads_analytics,
    collect_leads,
    collect_stats,
    generate_review_drafts,
    get_latest_run_results,
    get_or_create_quick_profile,
    get_run_progress,
    clamp_limit_per_keyword,
    normalize_cities,
    normalize_countries,
    normalize_keyword_mode,
    normalize_keywords,
    plan_intake_calls,
    run_step,
    current_profile_id,
    decide_draft,
    export_review_csv,
    get_run,
    import_rows,
    list_runs,
    parse_csv,
    resume_pipeline,
    review_queue,
    run_pipeline,
    decide_peer_review,
    peer_review_queue,
)
from ..services.pipeline.similar_buyers import find_similar_buyers
from ..services.pipeline.store import get_lead, list_leads
from ..services.profiles import (
    annotate_record_product,
    filter_records_by_product,
    get_profile,
    get_profiles_product_map,
    group_records_by_product,
    list_profiles,
)
from ..services.settings_store import (
    get_google_maps_config,
    get_provider_quotas,
    get_public_settings,
    get_serper_api_key,
    update_public_settings,
)

router = APIRouter(prefix="/api/v1", tags=["pipeline"])


class ImportRequest(BaseModel):
    profile_id: int | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    csv_text: str | None = None


class RunRequest(BaseModel):
    profile_id: int | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    csv_text: str | None = None
    use_keyword_search: bool = False
    resume_run_id: str | None = None
    keywords: str | list[str] | None = None
    keyword_mode: str = "separate"
    target_market: str | None = None
    country: str | None = None
    countries: list[str] | str | None = None
    city: str | None = None
    cities: list[str] | str | None = None
    channel: str | None = None
    channels: list[str] | str | None = None
    template_id: int | None = None
    collect_only: bool = False
    limit_per_keyword: int | None = None
    grid_coverage: bool = False


class SearchPlanRequest(BaseModel):
    profile_id: int | None = None
    keywords: str | list[str] | None = None
    keyword_mode: str = "separate"
    target_market: str | None = None
    country: str | None = None
    countries: list[str] | str | None = None
    city: str | None = None
    cities: list[str] | str | None = None
    channel: str | None = None
    channels: list[str] | str | None = None
    limit_per_keyword: int | None = None
    grid_coverage: bool = False


class StepRequest(BaseModel):
    profile_id: int | None = None
    keywords: str | list[str] | None = None
    keyword_mode: str = "separate"
    target_market: str | None = None
    country: str | None = None
    countries: list[str] | str | None = None
    city: str | None = None
    cities: list[str] | str | None = None
    urls: list[str] = Field(default_factory=list)
    csv_text: str | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)
    use_keyword_search: bool = False
    channel: str | None = None
    channels: list[str] | str | None = None
    run_id: str | None = None
    lead_ids: list[int] = Field(default_factory=list)
    template_id: int | None = None
    limit_per_keyword: int | None = None
    grid_coverage: bool = False


class GenerateDraftsRequest(BaseModel):
    profile_id: int | None = None
    lead_ids: list[int] = Field(default_factory=list)
    customer_ids: list[int] = Field(default_factory=list)
    template_id: int | None = None


class CleanAndEnrichRequest(BaseModel):
    lead_ids: list[int] = Field(default_factory=list)
    profile_id: int | None = None
    check_mx: bool = True
    enable_ai_deep: bool = False
    modules: list[str] | None = None


class PromoteLeadsRequest(BaseModel):
    lead_ids: list[int] | None = None
    profile_id: int | None = None
    allowed_lifecycles: list[str] | None = None


class ReviewAction(BaseModel):
    subject: str | None = None
    body_en: str | None = None
    body_zh: str | None = None
    confirm_blocked: bool | None = None
    confirm_reason: str | None = None


class JobTransition(BaseModel):
    status: str
    detail: dict[str, Any] | None = None


class PeerReviewAction(BaseModel):
    decision: str
    reason: str | None = None


class SimilarBuyersRequest(BaseModel):
    profile_id: int | None = None
    channels: list[str] | str | None = None
    limit: int | None = 10
    countries: list[str] | str | None = None
    import_selected: bool = Field(default=False, alias="import")
    selected_domains: list[str] | None = None

    model_config = {"populate_by_name": True}


def _profile_id(value: int | None) -> int:
    pid = value or current_profile_id()
    if not pid:
        profiles = list_profiles()
        if not profiles:
            raise HTTPException(status_code=400, detail="请先创建或导入产品档案")
        pid = int(profiles[0]["id"])
        update_public_settings({"current_profile_id": pid})
    if get_profile(int(pid)) is None:
        raise HTTPException(status_code=404, detail="档案不存在")
    return int(pid)


def _ensure_channels_ok(channel: str | None, channels: list[str] | str | None = None) -> list[str]:
    try:
        return resolve_pipeline_channels(channel=channel, channels=channels)
    except RpaNotInstalledError as exc:
        raise HTTPException(status_code=400, detail=exc.install_guide) from exc
    except ChannelConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _resolve_run_profile(profile_id: int | None, keywords: list[str], target_market: str | None) -> int:
    if profile_id:
        return _profile_id(profile_id)
    if keywords:
        pid = int(get_or_create_quick_profile(keywords, target_market)["id"])
        update_public_settings({"current_profile_id": pid})
        return pid
    existing = _optional_profile_id(None)
    if existing:
        return existing
    pid = int(get_or_create_quick_profile(None, target_market)["id"])
    update_public_settings({"current_profile_id": pid})
    return pid


EMPTY_INPUT_MESSAGE = "请至少输入关键词、网址或 CSV 之一，再启动获客"


def _profile_has_keywords(profile: dict[str, Any] | None) -> bool:
    if not profile:
        return False
    for values in (profile.get("keywords") or {}).values():
        if isinstance(values, list) and any(str(v).strip() for v in values):
            return True
        if isinstance(values, str) and values.strip():
            return True
    return False


def _optional_profile_id(value: int | None) -> int | None:
    try:
        return _profile_id(value)
    except HTTPException as exc:
        if exc.status_code == 400:
            return None
        raise


def _annotate_lead_api(lead: dict[str, Any]) -> dict[str, Any]:
    item = dict(lead)
    item["matched_keyword"] = str(item.get("matched_keyword") or item.get("product_keywords") or "")
    research = item.get("research") if isinstance(item.get("research"), dict) else {}
    signals = item.get("purchase_signals")
    if not isinstance(signals, list):
        signals = research.get("purchase_signals") if isinstance(research.get("purchase_signals"), list) else []
    item["purchase_signals"] = [str(x) for x in signals if str(x).strip()]
    try:
        score = int(item.get("purchase_signal_score") if item.get("purchase_signal_score") is not None else research.get("purchase_signal_score") or 0)
    except (TypeError, ValueError):
        score = 0
    item["purchase_signal_score"] = max(0, min(100, score))
    return item


EMPTY_STATS = {
    "lead_count": 0,
    "after_filter": 0,
    "mx_ok": 0,
    "needs_review": 0,
    "failed": 0,
    "review_block": 0,
    "review_flag": 0,
    "review_pass": 0,
    "tiers": {"A": 0, "B": 0, "C": 0},
    "auto_send": False,
}


def _tag(row: dict[str, Any], channel: str, source_type: str) -> dict[str, Any]:
    tagged = dict(row)
    if not tagged.get("acquisition_channel"):
        tagged["acquisition_channel"] = channel
    if not tagged.get("source_type"):
        tagged["source_type"] = source_type
    validate_pipeline_channel(str(tagged.get("acquisition_channel") or ""))
    return tagged


def _rows_from_payload(payload: ImportRequest | RunRequest | StepRequest) -> list[dict[str, Any]]:
    rows = [_tag(r, "csv_import", "csv") for r in (payload.rows or [])]
    if payload.csv_text:
        rows.extend(_tag(r, "csv_import", "csv") for r in parse_csv(payload.csv_text))
    urls = [u for u in (payload.urls or []) if str(u).strip()]
    if len(urls) > 200:
        raise ValueError("一次最多导入 200 条线索")
    for url in urls:
        rows.append({"website": url, "company_name": "", "acquisition_channel": "manual_url", "source_type": "manual_url"})
    if len(rows) > 200:
        raise ValueError("一次最多导入 200 条线索")
    return rows


def _profile_runs(profile_id: int) -> list[dict[str, Any]]:
    return list_runs(limit=50, profile_id=profile_id)


def _resolve_run_scope(profile_id: int, run_id: str | None) -> tuple[str | None, str]:
    if run_id == "all":
        return None, "all"
    if run_id:
        return run_id, "run"
    runs = _profile_runs(profile_id)
    if runs:
        return str(runs[0]["run_id"]), "latest"
    return None, "all"


@router.get("/pipeline/overview")
def api_pipeline_overview(profile_id: int | None = None, run_id: str | None = None) -> dict[str, Any]:
    pid = _optional_profile_id(profile_id)
    if pid is None:
        return {
            "profile": None,
            "stats": dict(EMPTY_STATS),
            "runs": [],
            "run_scope": "all",
            "selected_run_id": None,
            "leads": [],
            "compliance": {
                "auto_send": False,
                "note": "MVP 阶段零自动发信。审核通过只表示草稿可导出，系统不会发送任何邮件。",
            },
            "settings": {
                "ai_mode": get_public_settings().get("ai_mode") or "A",
                "current_profile_id": None,
            },
            "review_label": "规则初审",
            "needs_profile": True,
        }
    profile = get_profile(pid)
    scoped_run_id, scope = _resolve_run_scope(pid, run_id)
    stats = collect_stats(pid, workflow_run_id=scoped_run_id)
    leads = list_leads(pid)
    if scoped_run_id:
        leads = [lead for lead in leads if lead.get("workflow_run_id") == scoped_run_id]
    return {
        "profile": profile,
        "stats": stats,
        "runs": _profile_runs(pid),
        "run_scope": scope,
        "selected_run_id": scoped_run_id,
        "leads": [
            {
                "id": lead["id"],
                "company_name": lead.get("company_name"),
                "website": lead.get("website"),
                "pipeline_status": lead.get("pipeline_status"),
                "last_completed_stage": lead.get("last_completed_stage"),
                "fail_reason": lead.get("fail_reason"),
                "tier": lead.get("tier"),
                "score": lead.get("score"),
                "exclusion_flag": lead.get("exclusion_flag"),
                "workflow_run_id": lead.get("workflow_run_id"),
            }
            for lead in leads
        ],
        "compliance": {
            "auto_send": False,
            "note": "MVP 阶段零自动发信。审核通过只表示草稿可导出，系统不会发送任何邮件。",
        },
        "settings": {
            "ai_mode": get_public_settings().get("ai_mode") or "A",
            "current_profile_id": pid,
        },
        "review_label": "AI 模型初审" if llm_available() else "规则初审",
        "needs_profile": False,
        "completeness": (profile or {}).get("completeness"),
    }


@router.post("/pipeline/import")
def api_import(payload: ImportRequest) -> dict[str, Any]:
    pid = _profile_id(payload.profile_id)
    try:
        rows = _rows_from_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not rows:
        raise HTTPException(status_code=400, detail="请提供 CSV、URL 或线索行")
    try:
        return import_rows(pid, rows, source_type="import")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pipeline/import-file")
async def api_import_file(profile_id: int | None = None, file: UploadFile = File(...)) -> dict[str, Any]:
    pid = _profile_id(profile_id)
    raw = await file.read(512_001)
    if len(raw) > 512_000:
        raise HTTPException(status_code=400, detail="CSV 内容过大，请拆成不超过 200 行的文件后再导入")
    text = raw.decode("utf-8", errors="replace")
    try:
        rows = parse_csv(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not rows:
        raise HTTPException(status_code=400, detail="CSV 中没有可导入的线索")
    try:
        return import_rows(pid, rows, source_type="csv")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pipeline/run")
def api_run(payload: RunRequest) -> dict[str, Any]:
    active_channels = _ensure_channels_ok(payload.channel, payload.channels)
    active_channel = active_channels[0] if len(active_channels) == 1 else None
    eff_market = payload.target_market or payload.country
    try:
        countries = normalize_countries(payload.countries, eff_market)
        cities = normalize_cities(payload.cities, payload.city)
        keywords = normalize_keywords(payload.keywords)
        kw_mode = normalize_keyword_mode(payload.keyword_mode)
        rows = _rows_from_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    has_customs_only = bool(active_channels and "customs_import" in active_channels)
    if not payload.resume_run_id and not rows and not keywords:
        if not payload.use_keyword_search and not has_customs_only:
            raise HTTPException(status_code=400, detail=EMPTY_INPUT_MESSAGE)
        target_pid = _profile_id(payload.profile_id) if payload.profile_id else _optional_profile_id(None)
        if not has_customs_only and (target_pid is None or not _profile_has_keywords(get_profile(target_pid))):
            raise HTTPException(status_code=400, detail=EMPTY_INPUT_MESSAGE)
        pid = target_pid if target_pid is not None else _resolve_run_profile(payload.profile_id, keywords, eff_market)
    else:
        pid = _resolve_run_profile(payload.profile_id, keywords, eff_market)
    try:
        if payload.resume_run_id:
            return resume_pipeline(payload.resume_run_id)
        return run_pipeline(
            pid,
            rows=rows,
            use_keyword_search=payload.use_keyword_search or has_customs_only,
            keywords=keywords or None,
            keyword_mode=kw_mode,
            target_market=eff_market,
            channel=active_channel,
            channels=active_channels or None,
            countries=countries if payload.countries else None,
            cities=cities or None,
            template_id=payload.template_id,
            collect_only=bool(payload.collect_only),
            limit_per_keyword=payload.limit_per_keyword,
            grid_coverage=bool(payload.grid_coverage),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RpaNotInstalledError as exc:
        raise HTTPException(status_code=400, detail=exc.install_guide) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _search_plan_quota() -> dict[str, Any]:
    quotas = get_provider_quotas()
    out: dict[str, Any] = {}
    for name, info in quotas.items():
        if not isinstance(info, dict):
            continue
        out[name] = {
            "configured": bool(info.get("configured")),
            "remaining": info.get("free_quota_remaining"),
            "limit": info.get("free_quota_limit"),
            "is_free_source": bool(info.get("is_free_source")),
        }
    return out


@router.post("/pipeline/search-plan")
def api_search_plan(payload: SearchPlanRequest) -> dict[str, Any]:
    active_channels = _ensure_channels_ok(payload.channel, payload.channels)
    eff_market = payload.target_market or payload.country
    try:
        countries = normalize_countries(payload.countries, eff_market)
        cities = normalize_cities(payload.cities, payload.city)
        keywords = normalize_keywords(payload.keywords)
        kw_mode = normalize_keyword_mode(payload.keyword_mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    profile: dict[str, Any] = {}
    if payload.profile_id is not None:
        loaded = get_profile(int(payload.profile_id))
        if loaded is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        profile = loaded
    elif keywords:
        profile = {}
    else:
        optional_pid = _optional_profile_id(None)
        if optional_pid:
            profile = get_profile(optional_pid) or {}

    clamped = clamp_limit_per_keyword(payload.limit_per_keyword)
    plan = plan_intake_calls(
        profile,
        keywords_override=keywords or None,
        target_market=eff_market,
        channel=active_channels[0] if len(active_channels) == 1 else None,
        channels=active_channels or None,
        countries=countries if payload.countries else None,
        cities=cities or None,
        keyword_mode=kw_mode,
        limit_per_keyword=clamped,
        grid_coverage=bool(payload.grid_coverage),
    )
    display_channels = [ch or "web_search" for ch in (plan.get("channels") or ["web_search"])]
    gosom = gosom_status_block()
    warnings: list[str] = []
    serper_ready = bool(get_serper_api_key().strip())
    if any(ch in {"google_search", "google_maps"} for ch in display_channels) and not serper_ready:
        warnings.append("付费 Google 数据源未配置 serper_api_key，Google 搜索不可用；Google Maps 将优先使用免费 gosom，若不可用则回退 OpenStreetMap。")
    if "google_maps" in display_channels and not gosom.get("ready"):
        warnings.append(str(gosom.get("install_hint") or "尚未检测到 gosom，请将 google-maps-scraper 放到 ~/.local/bin 或 ~/go/bin。"))
    if payload.limit_per_keyword is not None and int(payload.limit_per_keyword) != clamped:
        warnings.append("每关键词结果上限已限制在 1 到 50 之间。")
    if payload.grid_coverage:
        skipped = [row["city"] for row in (plan.get("grid") or {}).get("cities") or [] if row.get("city") and not row.get("major")]
        if skipped:
            warnings.append("网格覆盖仅对大城市名单生效，其余城市仍按单次检索。")

    return {
        "keywords": plan.get("keywords") or [],
        "channels": [{"id": ch, "label": channel_label(ch)} for ch in display_channels],
        "countries": plan.get("countries") or [],
        "cities": plan.get("cities") or [],
        "keyword_mode": plan.get("keyword_mode") or kw_mode,
        "limit_per_keyword": clamped,
        "requests": int(plan.get("requests") or 0),
        "max_results": int(plan.get("max_results") or 0),
        "grid": plan.get("grid") or {},
        "quota": _search_plan_quota(),
        "gosom": gosom,
        "warnings": warnings,
        "auto_send": False,
    }


@router.get("/channels/rpa/status")
def api_rpa_status() -> dict[str, Any]:
    return get_rpa_status()


@router.get("/channels")
def api_pluggable_channels() -> dict[str, Any]:
    rpa_info = get_rpa_status()
    return {
        "items": list_pluggable_channels(),
        "runtime_ready": rpa_info["runtime_ready"],
        "rpa_runtime": rpa_info["runtime"],
        "rpa_status": rpa_info["status"],
        "rpa_enabled": rpa_info["enabled"],
        "install_guide": rpa_info["install_guides"],
        "google_maps_config": get_google_maps_config(),
        "gosom": gosom_status_block(),
    }


@router.get("/pipeline/channels")
def api_channels() -> dict[str, Any]:
    return {"items": list_channels()}


@router.post("/pipeline/step/{step}")
def api_step(step: str, payload: StepRequest) -> dict[str, Any]:
    if step not in {"collect", "clean", "research", "draft"}:
        raise HTTPException(status_code=404, detail="未知步骤，只支持 collect | clean | research | draft")
    active_channels = _ensure_channels_ok(payload.channel, payload.channels)
    active_channel = active_channels[0] if len(active_channels) == 1 else None
    eff_market = payload.target_market or payload.country
    try:
        countries = normalize_countries(payload.countries, eff_market)
        cities = normalize_cities(payload.cities, payload.city)
        keywords = normalize_keywords(payload.keywords)
        kw_mode = normalize_keyword_mode(payload.keyword_mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        if step == "collect":
            rows = _rows_from_payload(payload)
            channel = active_channel or ""
            use_kw = bool(payload.use_keyword_search)
            if len(active_channels) > 1 or channel in {
                "web_search",
                "duckduckgo",
                "bing",
                "google_search",
                "google_maps",
                "google_maps_rpa",
                "google_search_rpa",
                "osm_overpass",
                "customs_import",
            }:
                if len(active_channels) == 1:
                    rows = []
            elif channel == "manual_url":
                rows = [r for r in rows if r.get("acquisition_channel") == "manual_url"]
                keywords = []
                use_kw = False
            elif channel == "csv_import":
                rows = [r for r in rows if r.get("acquisition_channel") == "csv_import"]
                keywords = []
                use_kw = False
            has_customs_source = bool(active_channels and "customs_import" in active_channels)
            if not rows and not keywords:
                if not use_kw and not has_customs_source:
                    raise HTTPException(status_code=400, detail=EMPTY_INPUT_MESSAGE)
                target_pid = _profile_id(payload.profile_id) if payload.profile_id else _optional_profile_id(None)
                if not has_customs_source and (target_pid is None or not _profile_has_keywords(get_profile(target_pid))):
                    raise HTTPException(status_code=400, detail=EMPTY_INPUT_MESSAGE)
                pid = target_pid if target_pid is not None else _resolve_run_profile(payload.profile_id, keywords, eff_market)
            else:
                pid = _resolve_run_profile(payload.profile_id, keywords, eff_market)
            return {
                "step": step,
                **collect_leads(
                    pid,
                    rows=rows,
                    keywords=keywords or None,
                    keyword_mode=kw_mode,
                    target_market=eff_market,
                    use_keyword_search=use_kw or has_customs_source,
                    channel=active_channel,
                    channels=active_channels or None,
                    countries=countries if payload.countries else None,
                    cities=cities or None,
                    limit_per_keyword=payload.limit_per_keyword,
                    grid_coverage=bool(payload.grid_coverage),
                ),
            }
        pid = _optional_profile_id(payload.profile_id) if not payload.profile_id else _profile_id(payload.profile_id)
        if pid is None:
            raise HTTPException(status_code=400, detail="还没有任何线索，请先执行步骤 ① 搜集或导入线索")
        return run_step(
            step,
            pid,
            run_id=payload.run_id,
            lead_ids=payload.lead_ids or None,
            template_id=payload.template_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RpaNotInstalledError as exc:
        raise HTTPException(status_code=400, detail=exc.install_guide) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pipeline/runs/{run_id}/resume")
def api_resume(run_id: str) -> dict[str, Any]:
    try:
        return resume_pipeline(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/pipeline/runs")
def api_runs(profile_id: int | None = None) -> dict[str, Any]:
    return {"items": list_runs(profile_id=profile_id)}


@router.get("/pipeline/runs/latest")
def api_latest_run(
    profile_id: int | None = None,
    dedup_status: str | None = None,
    hide_existing: bool = False,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
    channel: str | None = None,
    country: str | None = None,
) -> dict[str, Any]:
    pid = _optional_profile_id(profile_id) if profile_id is not None else None
    return get_latest_run_results(
        pid,
        dedup_status=dedup_status,
        hide_existing=hide_existing,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
        channel=channel,
        country=country,
    )


@router.get("/pipeline/runs/{run_id}/progress")
def api_run_progress_detail(run_id: str, after_seq: int = 0) -> dict[str, Any]:
    progress = get_run_progress(run_id, after_seq=after_seq)
    if progress is None:
        raise HTTPException(status_code=404, detail="流水线任务不存在")
    return progress


@router.get("/pipeline/runs/{run_id}")
def api_run_detail(run_id: str) -> dict[str, Any]:
    run = get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="流水线任务不存在")
    return run


_COMPLETED_RUN_STATUSES = frozenset({"collected", "cleaned", "researched", "needs_review", "completed"})
_LEAD_TIER_RANK = {"A": 1, "B": 2, "C": 3, "UNRATED": 4, "": 4, "EXCLUDED": 5}
_LEAD_LC_RANK = {"raw": 1, "cleaning": 2, "needs_review": 3, "ready": 4, "promoted": 5, "rejected": 6}
_VALID_LEAD_SORT_BY = frozenset({"tier", "lifecycle_status", "created_at", "score"})
_VALID_LEAD_SORT_ORDER = frozenset({"asc", "desc"})


def _resolve_leads_run_scope(
    query_pid: int | None,
    run_id: str | None,
) -> tuple[str | None, str, set[int]]:
    raw = (run_id or "").strip()
    if not raw or raw.lower() == "all":
        return None, "all", set()
    if raw.lower() == "latest":
        runs = list_runs(limit=50, profile_id=query_pid)
        completed = [r for r in runs if str(r.get("status") or "") in _COMPLETED_RUN_STATUSES]
        if not completed:
            return None, "all", set()
        latest = completed[0]
        touched = {int(x) for x in ((latest.get("stats") or {}).get("touched_lead_ids") or []) if str(x).isdigit()}
        return str(latest["run_id"]), "latest", touched
    run_obj = get_run(raw)
    touched = {int(x) for x in (((run_obj or {}).get("stats") or {}).get("touched_lead_ids") or []) if str(x).isdigit()}
    return raw, "run", touched


def _lead_matches_q(lead: dict[str, Any], q: str) -> bool:
    cleaned = str(q or "").strip().lower()
    if not cleaned:
        return True
    parts: list[str] = [
        str(lead.get("company_name") or ""),
        str(lead.get("domain") or ""),
        str(lead.get("website") or ""),
        str(lead.get("contact_name") or ""),
        str(lead.get("phone") or ""),
        str(lead.get("city") or ""),
        str(lead.get("country") or ""),
        str(lead.get("notes") or ""),
        str(lead.get("product_keywords") or ""),
        str(lead.get("match_reason") or ""),
    ]
    for c in lead.get("contacts") or []:
        if isinstance(c, dict):
            parts.append(str(c.get("email") or ""))
            parts.append(str(c.get("full_name") or ""))
    blob = " ".join(parts).lower()
    return all(tok in blob for tok in cleaned.split() if tok)


def _filter_leads(
    pid: int | None,
    run_id: str | None,
    tier: str | None,
    channel: str | None,
    status: str | None,
    lifecycle_status: str | None = None,
    *,
    touched_ids: set[int] | None = None,
    country: str | None = None,
    city: str | None = None,
    q: str | None = None,
) -> list[dict[str, Any]]:
    items = list_leads(pid)
    if run_id:
        t_ids = touched_ids or set()
        items = [
            lead
            for lead in items
            if lead.get("workflow_run_id") == run_id or int(lead.get("id") or 0) in t_ids
        ]
    if tier:
        wanted_tiers = {t.strip().upper() for t in str(tier).split(",") if t.strip()}
        if wanted_tiers and not ({"ALL", "*"} & wanted_tiers):
            items = [lead for lead in items if str(lead.get("tier") or "unrated").upper() in wanted_tiers]
    if channel:
        key = normalize_channel(channel)
        items = [lead for lead in items if lead.get("acquisition_channel") == key]
    if status:
        items = [lead for lead in items if status in {lead.get("status"), lead.get("pipeline_status")}]
    if lifecycle_status:
        wanted_lc = {p.strip().lower() for p in str(lifecycle_status).split(",") if p.strip()}
        if wanted_lc and not ({"all", "*"} & wanted_lc):
            items = [lead for lead in items if str(lead.get("lifecycle_status") or "raw").lower() in wanted_lc]
    if country:
        ctry_tokens = [c.strip() for c in str(country).split(",") if c.strip()]
        if ctry_tokens and not any(c.lower() in {"all", "*"} for c in ctry_tokens):
            wanted_norm = {normalize_location_token(c, "")[0] for c in ctry_tokens}
            wanted_raw = {c.lower() for c in ctry_tokens}
            items = [
                lead
                for lead in items
                if str(lead.get("country") or "").strip().lower() in wanted_raw
                or (
                    bool(str(lead.get("country") or "").strip())
                    and normalize_location_token(str(lead.get("country") or ""), "")[0] in wanted_norm
                )
            ]
    if city:
        city_tokens = [c.strip().lower() for c in str(city).split(",") if c.strip()]
        if city_tokens and not any(c in {"all", "*"} for c in city_tokens):
            items = [
                lead
                for lead in items
                if any(
                    tok == str(lead.get("city") or "").strip().lower()
                    or tok in str(lead.get("city") or "").strip().lower()
                    for tok in city_tokens
                )
            ]
    if q and str(q).strip():
        items = [lead for lead in items if _lead_matches_q(lead, q)]
    return items


def _sort_leads(items: list[dict[str, Any]], sort_by: str | None, sort_order: str | None) -> list[dict[str, Any]]:
    if not sort_by:
        if sort_order and str(sort_order).strip().lower() not in _VALID_LEAD_SORT_ORDER:
            raise HTTPException(status_code=400, detail="sort_order 只能是 asc 或 desc")
        return items
    sb = str(sort_by).strip().lower()
    if sb not in _VALID_LEAD_SORT_BY:
        raise HTTPException(status_code=400, detail="sort_by 只支持 tier / lifecycle_status / created_at / score")
    so = str(sort_order or "asc").strip().lower()
    if so not in _VALID_LEAD_SORT_ORDER:
        raise HTTPException(status_code=400, detail="sort_order 只能是 asc 或 desc")
    reverse = so == "desc"

    if sb == "tier":
        return sorted(
            items,
            key=lambda x: (_LEAD_TIER_RANK.get(str(x.get("tier") or "unrated").upper(), 4), int(x.get("id") or 0)),
            reverse=reverse,
        )
    if sb == "lifecycle_status":
        return sorted(
            items,
            key=lambda x: (_LEAD_LC_RANK.get(str(x.get("lifecycle_status") or "raw").lower(), 9), int(x.get("id") or 0)),
            reverse=reverse,
        )
    if sb == "score":
        return sorted(
            items,
            key=lambda x: (int(x["score"]) if x.get("score") is not None else -1, int(x.get("id") or 0)),
            reverse=reverse,
        )
    return sorted(
        items,
        key=lambda x: (str(x.get("created_at") or ""), int(x.get("id") or 0)),
        reverse=reverse,
    )


def _query_leads_pool(
    *,
    profile_id: int | str | None = None,
    run_id: str | None = None,
    product: str | None = None,
    group_by_product: bool = False,
    country: str | None = None,
    city: str | None = None,
    tier: str | None = None,
    channel: str | None = None,
    status: str | None = None,
    lifecycle_status: str | None = None,
    q: str | None = None,
    hide_existing: bool = False,
    dedup_status: str | None = None,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
) -> dict[str, Any]:
    explicit_all = (isinstance(profile_id, str) and profile_id.strip().lower() in {"all", "*", "0"}) or profile_id == 0
    explicit_pid_given = not explicit_all and profile_id not in (None, "")
    cross_product_mode = bool((not explicit_pid_given) and ((product and str(product).strip()) or group_by_product))
    pmap = get_profiles_product_map()

    if explicit_all or cross_product_mode:
        scoped_run_id, scope, touched = _resolve_leads_run_scope(None, run_id)
        items = _filter_leads(
            None,
            scoped_run_id,
            tier,
            channel,
            status,
            lifecycle_status,
            touched_ids=touched,
            country=country,
            city=city,
            q=q,
        )
        stats_pid: int | None = 0
        needs_profile = len(pmap) == 0
    else:
        try:
            parsed_pid = int(profile_id) if explicit_pid_given else None  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="无效的 profile_id") from exc
        pid = _optional_profile_id(parsed_pid)
        if pid is None:
            scoped_run_id, scope, touched = _resolve_leads_run_scope(None, run_id)
            items = _filter_leads(
                None,
                scoped_run_id,
                tier,
                channel,
                status,
                lifecycle_status,
                touched_ids=touched,
                country=country,
                city=city,
                q=q,
            )
            stats_pid = None
            needs_profile = True
        else:
            scoped_run_id, scope, touched = _resolve_leads_run_scope(pid, run_id)
            items = _filter_leads(
                pid,
                scoped_run_id,
                tier,
                channel,
                status,
                lifecycle_status,
                touched_ids=touched,
                country=country,
                city=city,
                q=q,
            )
            if not explicit_pid_given:
                known_ids = {int(x["id"]) for x in items}
                for unbound in _filter_leads(
                    None,
                    scoped_run_id,
                    tier,
                    channel,
                    status,
                    lifecycle_status,
                    touched_ids=touched,
                    country=country,
                    city=city,
                    q=q,
                ):
                    if not (unbound.get("profile_ids") or []) and int(unbound["id"]) not in known_ids:
                        items.append(unbound)
                        known_ids.add(int(unbound["id"]))
                items.sort(key=lambda x: int(x["id"]))
            stats_pid = pid
            needs_profile = False

    items = filter_items_by_dedup_query(
        items,
        hide_existing=hide_existing,
        dedup_status=dedup_status,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
    )
    items = [annotate_record_product(x, pmap) for x in items]
    if product and str(product).strip():
        items = filter_records_by_product(items, product, product_map=pmap)
    items = _sort_leads(items, sort_by, sort_order)

    product_groups: list[dict[str, Any]] | None = None
    if group_by_product:
        items, product_groups = group_records_by_product(items, product_map=pmap)
        items = _sort_leads(items, sort_by, sort_order)
    items = [_annotate_lead_api(item) for item in items]

    stats = dict(EMPTY_STATS) if stats_pid is None else collect_stats(stats_pid, workflow_run_id=scoped_run_id)
    result: dict[str, Any] = {
        "items": items,
        "total": len(items),
        "stats": stats,
        "run_scope": scope,
        "selected_run_id": scoped_run_id,
        "needs_profile": needs_profile,
        "auto_send": False,
    }
    if product_groups is not None:
        result["product_groups"] = product_groups
    return result


@router.get("/leads/export")
def api_leads_export(
    format: str = Query("csv"),
    profile_id: int | str | None = None,
    run_id: str | None = None,
    product: str | None = None,
    group_by_product: bool = False,
    country: str | None = None,
    city: str | None = None,
    tier: str | None = None,
    channel: str | None = None,
    status: str | None = None,
    lifecycle_status: str | None = None,
    q: str | None = None,
    hide_existing: bool = False,
    dedup_status: str | None = None,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
):
    queried = _query_leads_pool(
        profile_id=profile_id,
        run_id=run_id,
        product=product,
        group_by_product=group_by_product,
        country=country,
        city=city,
        tier=tier,
        channel=channel,
        status=status,
        lifecycle_status=lifecycle_status,
        q=q,
        hide_existing=hide_existing,
        dedup_status=dedup_status,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return export_response(
        format,
        "haiyu-leads",
        CUSTOMER_HEADERS,
        [lead_export_row(lead) for lead in queried["items"]],
    )


@router.get("/leads/analytics")
def api_leads_analytics(
    profile_id: int | str | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    if profile_id is None or (isinstance(profile_id, str) and profile_id.strip().lower() in {"", "all", "*", "0"}) or profile_id == 0:
        pid = None
    else:
        try:
            parsed = int(profile_id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="无效的 profile_id") from exc
        pid = _profile_id(parsed)
    return build_leads_analytics(pid, limit=limit)


def _normalize_tabular_lead_rows(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in raw_rows:
        if not isinstance(raw, dict):
            continue
        lowered = {str(k).strip().lower(): str(v or "").strip() for k, v in raw.items() if k is not None}
        company_name = (
            lowered.get("company_name")
            or lowered.get("name")
            or lowered.get("company")
            or lowered.get("buyer_name")
            or lowered.get("importer")
            or lowered.get("公司")
            or lowered.get("公司名")
            or lowered.get("公司名称")
            or lowered.get("客户名称")
            or lowered.get("采购商")
            or ""
        )
        website = (
            lowered.get("website")
            or lowered.get("url")
            or lowered.get("domain")
            or lowered.get("官网")
            or lowered.get("网址")
            or ""
        )
        email = lowered.get("email") or lowered.get("e-mail") or lowered.get("邮箱") or lowered.get("联系邮箱") or ""
        phone = lowered.get("phone") or lowered.get("tel") or lowered.get("mobile") or lowered.get("电话") or ""
        country = lowered.get("country") or lowered.get("market") or lowered.get("国家") or lowered.get("国家/地区") or ""
        city = lowered.get("city") or lowered.get("城市") or ""
        contact_name = lowered.get("contact_name") or lowered.get("contact") or lowered.get("联系人") or ""
        address = lowered.get("address") or lowered.get("地址") or ""
        notes = lowered.get("notes") or lowered.get("note") or lowered.get("product_desc") or lowered.get("备注") or ""
        if not company_name and not website and not email:
            continue
        out.append(
            _tag(
                {
                    "company_name": company_name,
                    "website": website,
                    "email": email,
                    "phone": phone,
                    "country": country,
                    "city": city,
                    "contact_name": contact_name,
                    "address": address,
                    "notes": notes,
                },
                "csv_import",
                "csv",
            )
        )
    if len(out) > 200:
        raise ValueError("一次最多导入 200 条线索")
    return out


@router.post("/leads/import-file")
async def api_leads_import_file(
    profile_id: int | None = None,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    if profile_id is not None:
        if int(profile_id) < 0:
            raise HTTPException(status_code=400, detail="无效的 profile_id")
        if int(profile_id) == 0:
            pid = None
        else:
            if get_profile(int(profile_id)) is None:
                raise HTTPException(status_code=404, detail="档案不存在")
            pid = int(profile_id)
    else:
        pid = _optional_profile_id(None)
    raw = await file.read(MAX_IMPORT_FILE_BYTES + 1)
    if len(raw) > MAX_IMPORT_FILE_BYTES:
        raise HTTPException(status_code=400, detail="导入文件过大（上限 2MB）")
    try:
        parsed_rows = parse_tabular_bytes(raw, file.filename or "")
        rows = _normalize_tabular_lead_rows(parsed_rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not rows:
        raise HTTPException(status_code=400, detail="文件中没有可导入的线索（需含公司名、官网或邮箱列）")
    try:
        imported = import_rows(pid, rows, source_type="import")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    items = [_annotate_lead_api(lead) for lid in imported["lead_ids"] if (lead := get_lead(lid)) is not None]
    return {
        **imported,
        "items": items,
        "requires_human_gate": True,
        "auto_send": False,
    }


@router.post("/leads/import")
def api_leads_import(payload: ImportRequest) -> dict[str, Any]:
    if payload.profile_id is not None:
        if int(payload.profile_id) < 0:
            raise HTTPException(status_code=400, detail="无效的 profile_id")
        if int(payload.profile_id) == 0:
            pid = None
        else:
            if get_profile(int(payload.profile_id)) is None:
                raise HTTPException(status_code=404, detail="档案不存在")
            pid = int(payload.profile_id)
    else:
        pid = _optional_profile_id(None)
    try:
        rows = _rows_from_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not rows:
        raise HTTPException(status_code=400, detail="请提供 CSV、URL 或线索行")
    try:
        imported = import_rows(pid, rows, source_type="import")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    items = [_annotate_lead_api(lead) for lid in imported["lead_ids"] if (lead := get_lead(lid)) is not None]
    return {
        **imported,
        "items": items,
        "requires_human_gate": True,
        "auto_send": False,
    }


@router.post("/leads/clean-and-enrich")
def api_leads_clean_and_enrich(payload: CleanAndEnrichRequest) -> dict[str, Any]:
    try:
        return clean_and_enrich_leads(
            payload.lead_ids or None,
            profile_id=payload.profile_id,
            check_mx=payload.check_mx,
            enable_ai_deep=payload.enable_ai_deep,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/leads/ai-deep-enrich")
def api_leads_ai_deep_enrich(payload: CleanAndEnrichRequest) -> dict[str, Any]:
    try:
        if payload.modules is not None:
            normalize_ai_deep_modules(payload.modules)
        res = ai_deep_enrich_leads(
            payload.lead_ids or None,
            profile_id=payload.profile_id,
            check_mx=payload.check_mx,
            modules=payload.modules,
        )
        if payload.modules is not None:
            res["selected_modules"] = list(payload.modules)
        return res
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/leads/promote")
def api_leads_promote(payload: PromoteLeadsRequest) -> dict[str, Any]:
    try:
        return promote_selected_leads(
            payload.lead_ids,
            profile_id=payload.profile_id,
            allowed_lifecycles=payload.allowed_lifecycles,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/leads")
def api_leads(
    profile_id: int | str | None = None,
    run_id: str | None = None,
    product: str | None = None,
    group_by_product: bool = False,
    country: str | None = None,
    city: str | None = None,
    tier: str | None = None,
    channel: str | None = None,
    status: str | None = None,
    lifecycle_status: str | None = None,
    q: str | None = None,
    hide_existing: bool = False,
    dedup_status: str | None = None,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
    sort_by: str | None = None,
    sort_order: str | None = None,
) -> dict[str, Any]:
    return _query_leads_pool(
        profile_id=profile_id,
        run_id=run_id,
        product=product,
        group_by_product=group_by_product,
        country=country,
        city=city,
        tier=tier,
        channel=channel,
        status=status,
        lifecycle_status=lifecycle_status,
        q=q,
        hide_existing=hide_existing,
        dedup_status=dedup_status,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.get("/leads/{lead_id}")
def api_lead_detail(lead_id: int) -> dict[str, Any]:
    lead = get_lead(lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="线索不存在")
    return _annotate_lead_api(lead)


@router.post("/leads/{lead_id}/similar-buyers")
def api_similar_buyers(lead_id: int, payload: SimilarBuyersRequest | None = None) -> dict[str, Any]:
    body = payload or SimilarBuyersRequest()
    try:
        return find_similar_buyers(
            lead_id,
            profile_id=body.profile_id,
            channels=body.channels,
            limit=body.limit,
            countries=body.countries,
            do_import=bool(body.import_selected),
            selected_domains=body.selected_domains,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RpaNotInstalledError as exc:
        raise HTTPException(status_code=400, detail=exc.install_guide) from exc
    except ChannelConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/peer-review-queue")
def api_peer_review_queue(profile_id: int | None = None) -> dict[str, Any]:
    pid = _optional_profile_id(profile_id)
    if pid is None:
        return {"items": [], "auto_send": False, "needs_profile": True}
    return {"items": peer_review_queue(pid), "auto_send": False}


@router.post("/peer-review-queue/{lead_id}")
def api_peer_review_decide(
    lead_id: int,
    payload: PeerReviewAction,
    profile_id: int | None = None,
) -> dict[str, Any]:
    pid = _profile_id(profile_id)
    try:
        return decide_peer_review(
            lead_id,
            payload.decision,
            payload.reason or "",
            profile_id=pid,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/review-queue")
def api_review_queue(profile_id: int | None = None) -> dict[str, Any]:
    pid = _optional_profile_id(profile_id)
    if pid is None:
        return {
            "items": [],
            "auto_send": False,
            "review_label": "规则初审",
            "needs_profile": True,
            "needs_signature_before_send": True,
            "signature_hint": "请先新建品类。发信前请补全公司名或发件署名。",
        }
    profile = get_profile(pid) or {}
    completeness = profile.get("completeness") or {}
    items = review_queue(pid)
    labels = {item.get("review_label") or "规则初审" for item in items}
    review_label = "AI 模型初审" if labels == {"AI 模型初审"} else "规则初审"
    needs_signature = bool(completeness.get("needs_signature_before_send"))
    return {
        "items": items,
        "auto_send": False,
        "review_label": review_label,
        "needs_profile": False,
        "completeness": completeness,
        "needs_signature_before_send": needs_signature,
        "signature_hint": "发信前请补全公司名或发件署名" if needs_signature else "",
    }


@router.post("/review-queue/generate")
def api_review_queue_generate(payload: GenerateDraftsRequest) -> dict[str, Any]:
    """基于开发信模板（指定 template_id 或默认 is_default 模板）生成待人工审核草稿，零自动发信。"""
    pid = _optional_profile_id(payload.profile_id) if payload.profile_id is None else _profile_id(payload.profile_id)
    try:
        return generate_review_drafts(
            profile_id=pid,
            lead_ids=payload.lead_ids or None,
            customer_ids=payload.customer_ids or None,
            template_id=payload.template_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/review-queue/export.csv")
def api_export_csv(profile_id: int | None = None) -> Response:
    pid = _profile_id(profile_id)
    content = export_review_csv(pid)
    return Response(
        content=content.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="haiyu-review-queue.csv"'},
    )


@router.post("/review-queue/{draft_id}/save")
def api_review_save(draft_id: int, payload: ReviewAction) -> dict[str, Any]:
    try:
        return decide_draft(draft_id, "save", payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/review-queue/{draft_id}/approve")
def api_review_approve(draft_id: int, payload: ReviewAction | None = None) -> dict[str, Any]:
    try:
        edits = payload.model_dump(exclude_unset=True) if payload else None
        return decide_draft(draft_id, "approve", edits)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/review-queue/{draft_id}/reject")
def api_review_reject(draft_id: int) -> dict[str, Any]:
    try:
        return decide_draft(draft_id, "reject")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/job-events")
def api_job_events(workflow_run_id: str | None = None, job_id: int | None = None) -> dict[str, Any]:
    return {
        "items": list_events(workflow_run_id=workflow_run_id, job_id=job_id),
        "webhook": {"status": "reserved", "note": "webhook_url 与 webhook_status 已预留，MVP 不向外推送。"},
    }


@router.get("/jobs/{job_id}")
def api_job(job_id: int) -> dict[str, Any]:
    job = get_contract_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@router.post("/jobs/{job_id}/transition")
def api_job_transition(job_id: int, payload: JobTransition) -> dict[str, Any]:
    try:
        return transition_job(job_id, payload.status, detail=payload.detail)
    except JobStateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pipeline/load-trial")
def api_load_trial() -> dict[str, Any]:
    snapshot = REPO_ROOT / "seed" / "haiyu-trial.db"
    if not snapshot.exists():
        raise HTTPException(status_code=404, detail="尚未生成试跑数据库 seed/haiyu-trial.db")
    target = db_path()
    data_dir()
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(target) + suffix) if suffix else target
        if path.exists() and suffix:
            path.unlink()
    shutil.copy2(snapshot, target)
    init_db()
    with get_conn() as conn:
        conn.execute(
            "UPDATE leads SET acquisition_channel = 'trial' WHERE acquisition_channel IS NULL OR acquisition_channel IN ('', 'unknown')"
        )
    return {"ok": True, "loaded": str(snapshot), "db": str(target)}
