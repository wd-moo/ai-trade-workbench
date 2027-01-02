"""外贸客户漏斗 CRM 与样品寄送/回访 API。系统不提供任何发信接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from .followups import (
    SuppressionCreate,
    SuppressionImport,
    api_add_suppression,
    api_import_suppression,
    api_import_suppression_file,
    api_list_suppression,
    api_remove_suppression,
)

from ..services.crm.analytics import build_crm_analytics
from ..services.crm.customers import (
    add_note,
    advance_stage,
    change_stage,
    create_manual_customer,
    customer_detail,
    empty_overview,
    enrich_customers,
    filter_enriched_customers,
    import_eligible_leads,
    overview,
    patch_customer,
    strip_private_customer_fields,
)
from ..services.crm.importers import (
    MAX_IMPORT_FILE_BYTES,
    import_customer_directory,
    import_customs_records,
    parse_tabular_bytes,
    parse_tabular_text,
    resolve_import_target,
)
from ..services.crm.samples import (
    apply_draft_action,
    create_sample,
    empty_sample_board,
    export_followup_csv,
    list_sample_board,
    mark_sample_status,
    patch_sample,
    review_queue,
)
from ..services.crm.store import STAGE_LABELS
from ..services.export import CUSTOMER_HEADERS, export_response
from ..services.pipeline.channels import normalize_channel
from ..services.pipeline.runner import current_profile_id
from ..services.profile_links import safe_optional_profile_id
from ..services.profiles import get_profile, group_records_by_product, list_profiles
from ..services.settings_store import update_public_settings

router = APIRouter(prefix="/api/v1/crm", tags=["crm"])


class CustomerCreate(BaseModel):
    company_name: str
    website: str | None = None
    domain: str | None = None
    country: str | None = None
    city: str | None = None
    phone: str | None = None
    whatsapp: str | None = None
    address: str | None = None
    contact_name: str | None = None
    contact_title: str | None = None
    product_interest: str | None = None
    source_channel: str | None = None
    acquisition_channel: str | None = None
    source_label: str | None = None
    tier: str | None = None
    email: str | None = None
    stage: str | None = None
    estimated_value: float | None = None
    expected_amount_usd: float | None = None
    next_followup_at: str | None = None
    next_action: str | None = None
    next_action_due: str | None = None
    notes: str | None = None
    profile_id: int | None = None


class CustomerPatch(BaseModel):
    profile_id: int | None = None
    company_name: str | None = None
    website: str | None = None
    country: str | None = None
    city: str | None = None
    phone: str | None = None
    whatsapp: str | None = None
    address: str | None = None
    contact_name: str | None = None
    contact_title: str | None = None
    product_interest: str | None = None
    source_channel: str | None = None
    acquisition_channel: str | None = None
    tier: str | None = None
    email: str | None = None
    stage: str | None = None
    estimated_value: float | None = None
    expected_amount_usd: float | None = None
    next_followup_at: str | None = None
    next_action: str | None = None
    next_action_due: str | None = None
    notes: str | None = None


class StageChange(BaseModel):
    stage: str | None = None
    advance: bool = False
    next_action: str | None = None
    next_action_due: str | None = None
    expected_amount_usd: float | None = None


class NoteCreate(BaseModel):
    content: str


class SampleCreate(BaseModel):
    customer_id: int
    sample_name: str
    spec: str | None = None
    quantity: int = 1
    sample_fee_payer: str | None = None
    freight_payer: str | None = None
    carrier: str | None = None
    tracking_no: str | None = None
    shipped_at: str | None = None
    status: str | None = None
    notes: str | None = None
    profile_id: int | None = None


class SamplePatch(BaseModel):
    customer_id: int | None = None
    sample_name: str | None = None
    spec: str | None = None
    quantity: int | None = None
    sample_fee_payer: str | None = None
    freight_payer: str | None = None
    carrier: str | None = None
    tracking_no: str | None = None
    shipped_at: str | None = None
    status: str | None = None
    notes: str | None = None


class SampleStatus(BaseModel):
    status: str


class DraftAction(BaseModel):
    subject: str | None = None
    body_en: str | None = None
    body_zh: str | None = None
    confirm_blocked: bool | None = None
    confirm_reason: str | None = None


def _profile_id(value: int | None = None) -> int:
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


def _optional_profile_id(value: int | None = None) -> int | None:
    try:
        return _profile_id(value)
    except HTTPException as exc:
        if exc.status_code == 400:
            return None
        raise


def _resolve_customer_filter_profile_id(
    profile_id: int | str | None = None,
    *,
    scope: str | None = None,
    default_all: bool = True,
) -> tuple[int | None, str]:
    """解析客户列表/概览的客户画像筛选范围：
    - profile_id 为 'all' / '0' / 0 或 scope='all' -> (None, 'all') 返回全部客户画像下的客户（兼容历史空 profile_id）
    - scope='current' 且未显式指定 profile_id -> (_optional_profile_id(None), 'current') 向后兼容按当前激活画像查询
    - profile_id 为具体正整数 -> 校验存在后返回 (pid, 'profile')
    - 未传 profile_id 且 default_all=True -> (None, 'all') 默认返回全部客户画像下的客户（按最近更新排序）
    """
    sc = (scope or "").strip().lower()
    if isinstance(profile_id, str):
        raw = profile_id.strip().lower()
        if not raw or raw in {"all", "*", "0", "any"}:
            if sc == "current" and not raw:
                return _optional_profile_id(None), "current"
            return None, "all"
        pid_val = safe_optional_profile_id(raw)
        if pid_val is None:
            raise HTTPException(status_code=400, detail="profile_id 必须是正整数或 all")
        if get_profile(pid_val) is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        return pid_val, "profile"

    if profile_id is not None:
        if int(profile_id) <= 0:
            return None, "all"
        pid_val = int(profile_id)
        if get_profile(pid_val) is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        return pid_val, "profile"

    if sc == "all":
        return None, "all"
    if sc == "current" or not default_all:
        return _optional_profile_id(None), "current"
    return None, "all"


def _current_write_profile_id(explicit: int | None = None) -> int:
    current = _profile_id(None)
    if explicit is not None and int(explicit) != int(current):
        raise HTTPException(status_code=400, detail="profile_id 与当前档案不一致")
    return current


def _resolve_customer_mutation_profile_id(explicit: int | str | None = None) -> int | None:
    """单条客户详情/修改/推进阶段/写纪要的 profile_id 解析：
    显式传入正整数时按该画像校验隔离；未传或传 all 时不强制拦截多画像/历史无画像客户。
    """
    if explicit is None:
        return None
    if isinstance(explicit, str):
        raw = explicit.strip().lower()
        if not raw or raw in {"all", "*", "0"}:
            return None
        pid_val = safe_optional_profile_id(raw)
        if pid_val is None:
            raise HTTPException(status_code=400, detail="profile_id 必须是正整数")
        if get_profile(pid_val) is None:
            raise HTTPException(status_code=404, detail="档案不存在")
        return pid_val
    if int(explicit) <= 0:
        return None
    if get_profile(int(explicit)) is None:
        raise HTTPException(status_code=404, detail="档案不存在")
    return int(explicit)


def _enrich_customers(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return enrich_customers(items)


def _public(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return strip_private_customer_fields(items)


@router.get("/overview")
def api_crm_overview(
    profile_id: int | str | None = None,
    scope: str | None = None,
    product: str | None = None,
    group_by_product: bool = False,
    country: str | None = None,
    city: str | None = None,
    stage: str | None = None,
    tier: str | None = None,
    source_channel: str | None = None,
    channel: str | None = None,
    has_email: bool | None = None,
    outreach_status: str | None = None,
    needs_cleaning: bool | None = None,
    q: str | None = None,
    hide_existing: bool = False,
    dedup_status: str | None = None,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
) -> dict[str, Any]:
    pid, resolved_scope = _resolve_customer_filter_profile_id(profile_id, scope=scope, default_all=True)
    data = overview(pid)
    if pid is None and not data.get("profile"):
        active_pid = _optional_profile_id(None)
        if active_pid is not None:
            data["profile"] = get_profile(active_pid)
    enriched = _enrich_customers(data.get("customers") or [])
    enriched = filter_enriched_customers(
        enriched,
        country=country,
        city=city,
        product=product,
        stage=stage,
        tier=tier,
        source_channel=source_channel,
        channel=channel,
        has_email=has_email,
        outreach_status=outreach_status,
        needs_cleaning=needs_cleaning,
        q=q,
        hide_existing=hide_existing,
        dedup_status=dedup_status,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
    )
    public_items = _public(enriched)
    if group_by_product:
        public_items, product_groups = group_records_by_product(public_items)
        data["product_groups"] = product_groups
    data["customers"] = public_items
    data["profile_scope"] = resolved_scope
    data["selected_profile_id"] = pid
    data["needs_profile"] = len(list_profiles()) == 0
    return data


@router.get("/analytics")
def api_crm_analytics(
    profile_id: int | str | None = None,
    scope: str | None = None,
    days: int = Query(30, ge=1, le=365),
) -> dict[str, Any]:
    """CRM 多维真实聚合分析（国家分布、阶段漏斗与转化率、A/B/C 分级、来源渠道转化、画像对比、近期待办/动态趋势）。"""
    pid, resolved_scope = _resolve_customer_filter_profile_id(profile_id, scope=scope, default_all=True)
    return build_crm_analytics(pid, profile_scope=resolved_scope, trend_days=days)


def _parse_bool_flag(raw: Any, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    return default


def _parse_optional_bool(raw: Any) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


async def _extract_import_payload(
    request: Request,
    query_profile_id: int | None,
    query_source_label: str | None = None,
    query_source_channel: str | None = None,
    query_direct_import: bool | None = None,
    query_target: str | None = None,
    query_into_lead_pool: bool | None = None,
) -> tuple[int | None, list[dict[str, Any]], str, str, bool, str]:
    content_type = (request.headers.get("content-type") or "").lower()
    explicit_pid = query_profile_id
    source_label = query_source_label or ""
    source_channel = query_source_channel or ""
    direct_flag = bool(query_direct_import) if query_direct_import is not None else False
    target_raw = query_target
    into_lead_pool = query_into_lead_pool
    rows: list[dict[str, Any]] = []

    if "multipart/form-data" in content_type:
        form = await request.form()
        if explicit_pid is None and form.get("profile_id"):
            try:
                explicit_pid = int(str(form.get("profile_id")))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="profile_id 必须是整数") from exc
        if not source_label and form.get("source_label"):
            source_label = str(form.get("source_label"))
        if not source_channel and form.get("source_channel"):
            source_channel = str(form.get("source_channel"))
        if query_direct_import is None and form.get("direct_import") is not None:
            direct_flag = _parse_bool_flag(form.get("direct_import"))
        if target_raw is None and form.get("target") is not None:
            target_raw = str(form.get("target"))
        if into_lead_pool is None and form.get("into_lead_pool") is not None:
            into_lead_pool = _parse_optional_bool(form.get("into_lead_pool"))
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=400, detail="请通过 file 字段上传 CSV 或 .xlsx 文件")
        raw = await upload.read(MAX_IMPORT_FILE_BYTES + 1)
        if len(raw) > MAX_IMPORT_FILE_BYTES:
            raise HTTPException(status_code=400, detail="导入文件过大（上限 2MB）")
        try:
            rows = parse_tabular_bytes(raw, getattr(upload, "filename", "") or "")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="请上传文件或提供有效的 JSON 导入数据") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
        if explicit_pid is None and body.get("profile_id") is not None:
            try:
                explicit_pid = int(body["profile_id"])
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="profile_id 必须是整数") from exc
        source_label = source_label or str(body.get("source_label") or body.get("source") or "")
        source_channel = source_channel or str(body.get("source_channel") or body.get("channel") or "")
        if query_direct_import is None and "direct_import" in body:
            direct_flag = _parse_bool_flag(body.get("direct_import"))
        if target_raw is None and body.get("target") is not None:
            target_raw = str(body.get("target"))
        if into_lead_pool is None and "into_lead_pool" in body:
            into_lead_pool = _parse_optional_bool(body.get("into_lead_pool"))
            if into_lead_pool is None:
                into_lead_pool = _parse_bool_flag(body.get("into_lead_pool"))
        if isinstance(body.get("rows"), list):
            rows.extend(r for r in body["rows"] if isinstance(r, dict))
        if body.get("csv_text"):
            try:
                rows.extend(parse_tabular_text(str(body["csv_text"])))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        resolved_target = resolve_import_target(
            target=target_raw,
            into_lead_pool=into_lead_pool,
            direct_import=direct_flag,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pid = _optional_profile_id(explicit_pid) if (direct_flag and explicit_pid is None) else _profile_id(explicit_pid)
    return pid, rows, source_label, source_channel, direct_flag, resolved_target


@router.post("/import/customs")
async def api_import_customs(
    request: Request,
    profile_id: int | None = None,
    source_label: str | None = None,
    direct_import: bool | None = None,
    target: str | None = None,
    into_lead_pool: bool | None = None,
) -> dict[str, Any]:
    pid, rows, label, _, direct_flag, resolved_target = await _extract_import_payload(
        request,
        profile_id,
        source_label,
        query_direct_import=direct_import,
        query_target=target,
        query_into_lead_pool=into_lead_pool,
    )
    try:
        return import_customs_records(
            pid,
            rows,
            source_label=label or "海关提单数据",
            direct_import=direct_flag,
            target=resolved_target,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import/customers")
async def api_import_customers_directory(
    request: Request,
    profile_id: int | None = None,
    source_label: str | None = None,
    source_channel: str | None = None,
    direct_import: bool | None = None,
    target: str | None = None,
    into_lead_pool: bool | None = None,
) -> dict[str, Any]:
    pid, rows, label, channel, direct_flag, resolved_target = await _extract_import_payload(
        request,
        profile_id,
        source_label,
        source_channel,
        query_direct_import=direct_import,
        query_target=target,
        query_into_lead_pool=into_lead_pool,
    )
    try:
        return import_customer_directory(
            pid,
            rows,
            source_label=label or "客户名单导入",
            source_channel=channel or "customer_import",
            direct_import=direct_flag,
            target=resolved_target,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import-leads")
def api_import_leads(profile_id: int | str | None = None, include_all: bool = False) -> dict[str, Any]:
    if isinstance(profile_id, str) and profile_id.strip().lower() in {"all", "*", "0"}:
        return import_eligible_leads(None, include_all=include_all)
    eff_pid = _optional_profile_id(int(profile_id) if profile_id not in (None, "") else None)
    return import_eligible_leads(eff_pid, include_all=include_all)


@router.get("/customers")
def api_list_customers(
    profile_id: int | str | None = None,
    scope: str | None = None,
    product: str | None = None,
    group_by_product: bool = False,
    country: str | None = None,
    city: str | None = None,
    stage: str | None = None,
    tier: str | None = None,
    source_channel: str | None = None,
    channel: str | None = None,
    has_email: bool | None = None,
    outreach_status: str | None = None,
    needs_cleaning: bool | None = None,
    q: str | None = None,
    hide_existing: bool = False,
    dedup_status: str | None = None,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
) -> dict[str, Any]:
    pid, resolved_scope = _resolve_customer_filter_profile_id(profile_id, scope=scope, default_all=True)
    data = overview(pid)
    enriched = _enrich_customers(data.get("customers") or [])
    enriched = filter_enriched_customers(
        enriched,
        country=country,
        city=city,
        product=product,
        stage=stage,
        tier=tier,
        source_channel=source_channel,
        channel=channel,
        has_email=has_email,
        outreach_status=outreach_status,
        needs_cleaning=needs_cleaning,
        q=q,
        hide_existing=hide_existing,
        dedup_status=dedup_status,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
    )
    public_items = _public(enriched)
    product_groups: list[dict[str, Any]] | None = None
    if group_by_product:
        public_items, product_groups = group_records_by_product(public_items)
    data["customers"] = public_items
    resp: dict[str, Any] = {
        "items": data["customers"],
        "total": len(data["customers"]),
        "funnel": data["funnel"],
        "profile_scope": resolved_scope,
        "selected_profile_id": pid,
        "needs_profile": len(list_profiles()) == 0,
        "auto_send": False,
    }
    if product_groups is not None:
        resp["product_groups"] = product_groups
    return resp


@router.get("/customers/export")
def api_export_customers(
    format: str = Query("csv"),
    profile_id: int | str | None = None,
    scope: str | None = None,
    product: str | None = None,
    country: str | None = None,
    city: str | None = None,
    tier: str | None = None,
    source_channel: str | None = None,
    channel: str | None = None,
    has_email: bool | None = None,
    outreach_status: str | None = None,
    needs_cleaning: bool | None = None,
    q: str | None = None,
    status: str | None = None,
    stage: str | None = None,
    run_id: str | None = None,
):
    pid, _ = _resolve_customer_filter_profile_id(profile_id, scope=scope, default_all=True)
    items = _enrich_customers(overview(pid).get("customers") or [])
    wanted_stage = stage or status
    items = filter_enriched_customers(
        items,
        country=country,
        city=city,
        product=product,
        stage=wanted_stage,
        tier=tier,
        source_channel=source_channel,
        channel=channel,
        has_email=has_email,
        outreach_status=outreach_status,
        needs_cleaning=needs_cleaning,
        q=q,
    )
    rows = []
    for item in items:
        lead = item.get("_lead") or {}
        if run_id and lead.get("workflow_run_id") != run_id:
            continue
        contacts = lead.get("contacts") or []
        contact = next((c for c in contacts if c.get("email") == item.get("email")), None) or (contacts[0] if contacts else {})
        rows.append(
            [
                item.get("company_name"),
                item.get("website"),
                item.get("country"),
                contact.get("full_name") or "",
                item.get("email") or "",
                item.get("mx_status") or "",
                item.get("tier") or "",
                STAGE_LABELS.get(item.get("stage") or "", item.get("stage") or ""),
                item.get("acquisition_channel_label"),
                item.get("source_note"),
                item.get("created_at"),
            ]
        )
    return export_response(format, "haiyu-customers", CUSTOMER_HEADERS, rows)


@router.post("/customers")
def api_create_customer(payload: CustomerCreate) -> dict[str, Any]:
    country_explicit = "country" in payload.model_fields_set
    if payload.profile_id is None and len(list_profiles()) == 0:
        write_pid = None
    else:
        write_pid = _current_write_profile_id(payload.profile_id)
    try:
        return create_manual_customer(
            write_pid,
            payload.model_dump(exclude_unset=True),
            country_explicit=country_explicit,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/customers/{customer_id}")
def api_customer_detail(customer_id: int, profile_id: int | str | None = None) -> dict[str, Any]:
    try:
        return customer_detail(customer_id, _resolve_customer_mutation_profile_id(profile_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/customers/{customer_id}")
def api_patch_customer(customer_id: int, payload: CustomerPatch, profile_id: int | str | None = None) -> dict[str, Any]:
    """修改客户信息；若传入 stage 则可直接跳至任意合法阶段（无需线性推进），并记录阶段变更活动。"""
    try:
        return patch_customer(
            customer_id,
            _resolve_customer_mutation_profile_id(profile_id),
            payload.model_dump(exclude_unset=True),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/customers/{customer_id}/stage")
def api_change_stage(customer_id: int, payload: StageChange, profile_id: int | str | None = None) -> dict[str, Any]:
    """修改客户漏斗阶段：支持指定任意合法 stage 直接跳转，也保留 advance=true 顺延下一阶段。"""
    pid = _resolve_customer_mutation_profile_id(profile_id)
    try:
        if payload.advance:
            return advance_stage(customer_id, pid)
        if not payload.stage:
            raise ValueError("请指定目标阶段")
        return change_stage(
            customer_id,
            payload.stage,
            profile_id=pid,
            next_action=payload.next_action,
            next_action_due=payload.next_action_due,
            expected_amount_usd=payload.expected_amount_usd,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/customers/{customer_id}/notes")
def api_add_note(customer_id: int, payload: NoteCreate, profile_id: int | str | None = None) -> dict[str, Any]:
    try:
        return add_note(customer_id, _resolve_customer_mutation_profile_id(profile_id), payload.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/samples")
def api_list_samples(profile_id: int | None = None) -> dict[str, Any]:
    pid = _optional_profile_id(profile_id)
    if pid is None:
        return empty_sample_board()
    return list_sample_board(pid)


@router.post("/samples")
def api_create_sample(payload: SampleCreate) -> dict[str, Any]:
    try:
        return create_sample(_current_write_profile_id(payload.profile_id), payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/samples/{sample_id}")
def api_patch_sample(sample_id: int, payload: SamplePatch, profile_id: int | None = None) -> dict[str, Any]:
    try:
        return patch_sample(sample_id, _profile_id(profile_id), payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/samples/{sample_id}/status")
def api_sample_status(sample_id: int, payload: SampleStatus, profile_id: int | None = None) -> dict[str, Any]:
    try:
        return mark_sample_status(sample_id, _profile_id(profile_id), payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sample-drafts")
def api_sample_drafts(profile_id: int | None = None) -> dict[str, Any]:
    pid = _optional_profile_id(profile_id)
    if pid is None:
        return {"items": [], "auto_send": False, "review_label": "规则初审", "needs_profile": True}
    return review_queue(pid)


@router.get("/sample-drafts/export.csv")
def api_export_sample_drafts(profile_id: int | None = None, scope: str = "approved") -> Response:
    if scope not in {"approved", "all"}:
        raise HTTPException(status_code=400, detail="导出范围仅支持 approved 或 all")
    content = export_followup_csv(_profile_id(profile_id), scope=scope)
    filename = "haiyu-sample-followups.csv" if scope == "approved" else "haiyu-sample-followups-all.csv"
    return Response(
        content=content.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/sample-drafts/{draft_id}/save")
def api_save_sample_draft(draft_id: int, payload: DraftAction, profile_id: int | None = None) -> dict[str, Any]:
    try:
        return apply_draft_action(draft_id, _profile_id(profile_id), "save", payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sample-drafts/{draft_id}/approve")
def api_approve_sample_draft(
    draft_id: int, payload: DraftAction | None = None, profile_id: int | None = None
) -> dict[str, Any]:
    try:
        edits = payload.model_dump(exclude_unset=True) if payload else None
        return apply_draft_action(draft_id, _profile_id(profile_id), "approve", edits)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sample-drafts/{draft_id}/reject")
def api_reject_sample_draft(draft_id: int, profile_id: int | None = None) -> dict[str, Any]:
    try:
        return apply_draft_action(draft_id, _profile_id(profile_id), "reject")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- 退订与黑名单（作为 CRM 子功能的向后兼容挂载点 /api/v1/crm/suppression*） ----------


@router.get("/suppression")
def api_crm_list_suppression(workspace_id: str = "default", q: str | None = None, profile_id: int | None = None) -> dict[str, Any]:
    return api_list_suppression(workspace_id=workspace_id, q=q, profile_id=profile_id)


@router.post("/suppression")
def api_crm_add_suppression(payload: SuppressionCreate) -> dict[str, Any]:
    return api_add_suppression(payload)


@router.post("/suppression/import")
def api_crm_import_suppression(payload: SuppressionImport) -> dict[str, Any]:
    return api_import_suppression(payload)


@router.post("/suppression/import-file")
async def api_crm_import_suppression_file(
    workspace_id: str = "default",
    profile_id: int | None = None,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    return await api_import_suppression_file(workspace_id=workspace_id, profile_id=profile_id, file=file)


@router.delete("/suppression/{entry_id}")
def api_crm_remove_suppression(
    entry_id: int,
    workspace_id: str = "default",
    profile_id: int | None = None,
    confirm_shared: bool = False,
) -> dict[str, Any]:
    return api_remove_suppression(
        entry_id=entry_id,
        workspace_id=workspace_id,
        profile_id=profile_id,
        confirm_shared=confirm_shared,
    )
