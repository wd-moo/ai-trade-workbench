"""客户漏斗：获客线索转入、阶段推进、转化统计与沟通时间线。"""

from __future__ import annotations

from typing import Any

from ...timeutil import today_iso
from ..pipeline.channels import channel_label, normalize_channel
from ..pipeline.store import get_lead, infer_country, list_leads
from ..pipeline.textutil import normalize_domain
from ..profile_links import merge_profile_ids, safe_optional_profile_id
from ..profiles import (
    annotate_record_product,
    filter_records_by_product,
    get_profile,
    get_profiles_product_map,
)
from .dedup import (
    build_nondestructive_merge_patch,
    filter_items_by_dedup_query,
    find_matching_record,
    normalize_location_token,
    prepare_candidate,
)
from .store import (
    NEXT_STAGE,
    STAGE_LABELS,
    STAGES,
    add_activity,
    find_customer_by_domain,
    get_customer,
    insert_customer,
    list_activities,
    list_customers,
    list_followup_drafts,
    list_samples,
    update_customer,
)

ELIGIBLE_PIPELINE = {"needs_review", "approved", "completed"}
FUNNEL_ORDER = ("lead", "contacted", "replied", "sampling", "quoting", "won")


def _mx_email(lead: dict[str, Any]) -> tuple[str, str]:
    contacts = lead.get("contacts") or []
    for contact in contacts:
        email = str(contact.get("email") or "").strip()
        if email and contact.get("mx_status") == "ok":
            return email, "ok"
    return "", ""


def _eligible_lead(lead: dict[str, Any]) -> bool:
    if (lead.get("exclusion_flag") or "none") != "none":
        return False
    pipeline_status = lead.get("pipeline_status") or ""
    status = lead.get("status") or ""
    return pipeline_status in ELIGIBLE_PIPELINE or status == "approved"


def import_eligible_leads(
    profile_id: int | None,
    workspace_id: str = "default",
    *,
    include_all: bool = False,
) -> dict[str, Any]:
    created = 0
    skipped = 0
    ineligible = 0
    customer_ids: list[int] = []
    lead_ids: list[int] = []
    all_existing = list_customers(None, workspace_id=workspace_id)
    for lead in list_leads(profile_id, workspace_id=workspace_id):
        if include_all:
            if (lead.get("exclusion_flag") or "none") != "none" or lead.get("status") == "suppressed":
                ineligible += 1
                continue
        elif not _eligible_lead(lead):
            ineligible += 1
            continue
        domain = normalize_domain(lead.get("domain") or lead.get("website") or "")
        email, mx_status = _mx_email(lead)
        if not email:
            for contact in lead.get("contacts") or []:
                if contact.get("email"):
                    email = str(contact["email"]).strip()
                    mx_status = str(contact.get("mx_status") or "")
                    break
        cand = prepare_candidate(
            {
                "company_name": lead.get("company_name") or domain,
                "website": lead.get("website") or "",
                "domain": domain,
                "email": email,
                "phone": lead.get("phone") or "",
                "city": lead.get("city") or "",
                "country": lead.get("country") or "",
                "address": lead.get("address") or "",
                "contact_name": lead.get("contact_name") or "",
                "social_links": lead.get("social_links") or [],
                "acquisition_channel": lead.get("acquisition_channel") or "web_search",
            },
            default_channel=str(lead.get("acquisition_channel") or "web_search"),
        )
        prioritized_pool = sorted(
            all_existing,
            key=lambda c: 0 if (profile_id and int(profile_id) in (c.get("profile_ids") or [])) else 1,
        )
        existing = find_customer_by_domain(profile_id, domain, workspace_id=workspace_id) if (domain and profile_id) else None
        if existing is None:
            existing, _ = find_matching_record(cand, prioritized_pool)

        new_pids = merge_profile_ids(profile_id, lead.get("profile_ids"), lead.get("profile_id"))
        if existing:
            merge_patch, _, _ = build_nondestructive_merge_patch(existing, cand, is_customer=True)
            updated = update_customer(
                int(existing["id"]),
                **merge_patch,
                lead_id=existing.get("lead_id") or lead["id"],
                add_profile_ids=new_pids,
            )
            all_existing = [updated if int(x["id"]) == int(updated["id"]) else x for x in all_existing]
            skipped += 1
            customer_ids.append(int(updated["id"]))
            lead_ids.append(int(lead["id"]))
            continue

        customer = insert_customer(
            {
                "workspace_id": workspace_id,
                "profile_id": profile_id,
                "profile_ids": new_pids,
                "lead_id": lead["id"],
                "company_name": lead.get("company_name") or domain or "未命名客户",
                "domain": domain,
                "website": lead.get("website") or "",
                "country": lead.get("country") or "",
                "city": lead.get("city") or "",
                "phone": lead.get("phone") or "",
                "address": lead.get("address") or "",
                "contact_name": lead.get("contact_name") or "",
                "social_links": lead.get("social_links") or [],
                "acquisition_channel": lead.get("acquisition_channel") or "",
                "sources": lead.get("sources") or [],
                "tier": lead.get("tier") or "",
                "email": email,
                "mx_status": mx_status,
                "stage": "lead",
            }
        )
        all_existing.append(customer)
        add_activity(
            profile_id=profile_id,
            customer_id=int(customer["id"]),
            activity_type="import",
            title="从获客线索转入客户库",
            content=f"保留官网、国家、分级 {customer.get('tier') or '未分级'} 与客户画像关联。",
            related_type="lead",
            related_id=int(lead["id"]),
            workspace_id=workspace_id,
        )
        created += 1
        customer_ids.append(int(customer["id"]))
        lead_ids.append(int(lead["id"]))
    return {
        "created": created,
        "skipped": skipped,
        "ineligible": ineligible,
        "customer_ids": customer_ids,
        "lead_ids": lead_ids,
        "cleaning_recommended": True,
        "auto_send": False,
    }


def create_manual_customer(
    profile_id: int | None,
    payload: dict[str, Any],
    workspace_id: str = "default",
    *,
    country_explicit: bool = False,
) -> dict[str, Any]:
    name = str(payload.get("company_name") or "").strip()
    if not name:
        raise ValueError("请填写客户公司名称")
    website = str(payload.get("website") or "").strip()
    domain = normalize_domain(payload.get("domain") or website)
    raw_country = str(payload.get("country") or "").strip()
    if country_explicit and not raw_country:
        raise ValueError("请填写客户所属国家/地区")
    if not raw_country:
        if website or domain:
            # 兼容历史旧接口/旧单测仅传 company_name + website 的调用；若新调用未提供国家且无历史官网上下文则严格要求必填国家
            raw_country = infer_country(domain) if domain else ""
        else:
            raise ValueError("请填写客户所属国家/地区")

    eff_pid = safe_optional_profile_id(payload.get("profile_id")) or safe_optional_profile_id(profile_id)
    if eff_pid is not None and get_profile(eff_pid) is None:
        raise LookupError("档案不存在")
    if domain:
        existing = find_customer_by_domain(eff_pid, domain, workspace_id=workspace_id)
        if existing:
            raise ValueError("同一企业档案下该域名客户已存在")
    stage = payload.get("stage") or "lead"
    if stage not in STAGES:
        raise ValueError("未知漏斗阶段")
    raw_channel = str(payload.get("source_channel") or payload.get("acquisition_channel") or "").strip()
    acq_channel = normalize_channel(raw_channel) if raw_channel else ""
    if acq_channel == "unknown" and raw_channel:
        acq_channel = raw_channel
    est_val = (
        payload.get("estimated_value")
        if payload.get("estimated_value") is not None
        else payload.get("expected_amount_usd")
    )
    next_fu = str(payload.get("next_followup_at") or payload.get("next_action_due") or "").strip()
    customer = insert_customer(
        {
            "workspace_id": workspace_id,
            "profile_id": eff_pid,
            "company_name": name,
            "domain": domain,
            "website": website,
            "country": raw_country,
            "city": payload.get("city") or "",
            "phone": payload.get("phone") or "",
            "whatsapp": payload.get("whatsapp") or "",
            "address": payload.get("address") or "",
            "contact_name": payload.get("contact_name") or "",
            "contact_title": payload.get("contact_title") or "",
            "product_interest": payload.get("product_interest") or "",
            "acquisition_channel": acq_channel,
            "source_label": payload.get("source_label") or "",
            "tier": payload.get("tier") or "",
            "email": payload.get("email") or "",
            "mx_status": payload.get("mx_status") or "",
            "stage": stage,
            "expected_amount_usd": est_val,
            "estimated_value": est_val,
            "next_action": payload.get("next_action") or "",
            "next_action_due": next_fu,
            "next_followup_at": next_fu,
            "notes": payload.get("notes") or "",
        }
    )
    add_activity(
        profile_id=eff_pid,
        customer_id=int(customer["id"]),
        activity_type="create",
        title="手动新建客户",
        content=name,
        workspace_id=workspace_id,
    )
    return strip_private_customer_fields(enrich_customers([customer]))[0]


def change_stage(
    customer_id: int,
    stage: str,
    *,
    profile_id: int | None = None,
    next_action: str | None = None,
    next_action_due: str | None = None,
    expected_amount_usd: float | None = None,
) -> dict[str, Any]:
    """直接将客户跳到任意合法漏斗阶段（lead/contacted/replied/sampling/quoting/won/dormant），无需线性推进。"""
    if stage not in STAGES:
        raise ValueError("未知漏斗阶段")
    customer = get_customer(customer_id, profile_id=profile_id)
    if customer is None:
        raise ValueError("客户不存在")
    eff_pid = safe_optional_profile_id(profile_id) or safe_optional_profile_id(customer.get("profile_id"))
    fields: dict[str, Any] = {"stage": stage}
    if next_action is not None:
        fields["next_action"] = next_action
    if next_action_due is not None:
        fields["next_action_due"] = next_action_due
    if expected_amount_usd is not None:
        fields["expected_amount_usd"] = expected_amount_usd
    updated = update_customer(customer_id, **fields)
    if customer.get("stage") != stage:
        add_activity(
            profile_id=eff_pid,
            customer_id=customer_id,
            activity_type="stage_change",
            title=f"阶段推进：{STAGE_LABELS.get(customer.get('stage') or '', customer.get('stage'))} → {STAGE_LABELS.get(stage, stage)}",
            content=stage,
        )
    return updated


def advance_stage(customer_id: int, profile_id: int | None = None) -> dict[str, Any]:
    customer = get_customer(customer_id, profile_id=profile_id)
    if customer is None:
        raise ValueError("客户不存在")
    current = customer.get("stage") or "lead"
    nxt = NEXT_STAGE.get(current)
    if not nxt:
        raise ValueError("当前阶段无法继续一键推进，可手动改为沉睡或保持成交")
    return change_stage(customer_id, nxt, profile_id=profile_id)


def patch_customer(customer_id: int, profile_id: int | None, payload: dict[str, Any]) -> dict[str, Any]:
    """局部更新客户字段，支持同时或单独将 stage 直接跳至任意合法阶段。"""
    customer = get_customer(customer_id, profile_id=profile_id)
    if customer is None:
        raise ValueError("客户不存在")
    if "company_name" in payload and not str(payload.get("company_name") or "").strip():
        raise ValueError("客户公司名称不能为空")
    if "country" in payload and not str(payload.get("country") or "").strip():
        raise ValueError("客户所属国家/地区不能为空")
    fields = {
        key: payload[key]
        for key in (
            "company_name",
            "website",
            "country",
            "city",
            "phone",
            "whatsapp",
            "address",
            "contact_name",
            "contact_title",
            "product_interest",
            "tier",
            "email",
            "estimated_value",
            "expected_amount_usd",
            "next_action",
            "next_action_due",
            "next_followup_at",
            "notes",
        )
        if key in payload
    }
    if "company_name" in fields:
        fields["company_name"] = str(fields["company_name"]).strip()
    if "country" in fields:
        fields["country"] = str(fields["country"]).strip()
    if "profile_id" in payload and payload["profile_id"] is not None:
        new_pid = safe_optional_profile_id(payload["profile_id"])
        if new_pid is not None:
            if get_profile(new_pid) is None:
                raise LookupError("档案不存在")
            fields["profile_id"] = new_pid
            fields["add_profile_ids"] = [new_pid]
    if "source_channel" in payload or "acquisition_channel" in payload:
        raw_ch = str(payload.get("source_channel") or payload.get("acquisition_channel") or "").strip()
        norm_ch = normalize_channel(raw_ch) if raw_ch else ""
        fields["acquisition_channel"] = raw_ch if (norm_ch == "unknown" and raw_ch) else norm_ch
    if "website" in fields:
        fields["domain"] = normalize_domain(fields.get("website") or customer.get("domain") or "")
    eff_tier_after = str(fields.get("tier", customer.get("tier")) or "").strip().upper()
    eff_email_after = str(fields.get("email", customer.get("email")) or "").strip()
    eff_site_after = str(fields.get("website", customer.get("website")) or fields.get("domain", customer.get("domain")) or "").strip()
    if customer.get("needs_cleaning_override") and eff_tier_after in {"A", "B", "C"} and eff_email_after and eff_site_after:
        fields["needs_cleaning_override"] = 0

    if payload.get("stage"):
        target_stage = str(payload["stage"]).strip()
        if target_stage not in STAGES:
            raise ValueError("未知漏斗阶段")
        eff_due = fields.get("next_followup_at") if "next_followup_at" in fields else fields.get("next_action_due")
        eff_amt = fields.get("estimated_value") if "estimated_value" in fields else fields.get("expected_amount_usd")
        non_stage_fields = {
            k: v
            for k, v in fields.items()
            if k not in {"next_action", "next_action_due", "next_followup_at", "expected_amount_usd", "estimated_value"}
        }
        if non_stage_fields:
            update_customer(customer_id, **non_stage_fields)
        updated_cust = change_stage(
            customer_id,
            target_stage,
            profile_id=profile_id,
            next_action=fields.get("next_action"),
            next_action_due=eff_due,
            expected_amount_usd=eff_amt,
        )
        return strip_private_customer_fields(enrich_customers([updated_cust]))[0]
    updated_cust = update_customer(customer_id, **fields)
    return strip_private_customer_fields(enrich_customers([updated_cust]))[0]


def _compute_customer_has_email(item: dict[str, Any], lead: dict[str, Any] | None) -> bool:
    if str(item.get("email") or "").strip():
        return True
    for extra in item.get("extra_contacts") or []:
        if isinstance(extra, dict) and str(extra.get("email") or "").strip():
            return True
    if lead:
        for contact in lead.get("contacts") or []:
            if isinstance(contact, dict) and str(contact.get("email") or "").strip():
                return True
    return False


def _compute_customer_outreach_status(item: dict[str, Any], lead: dict[str, Any] | None) -> tuple[str, str]:
    """返回 (主触达状态 outreach_status, 首触草稿原始状态 draft_status)。"""
    stage = str(item.get("stage") or "lead").strip().lower()
    if stage == "replied":
        return "replied", ""
    drafts = list((lead or {}).get("drafts") or [])
    round0 = next((d for d in drafts if int(d.get("round") or 0) == 0), None) or (drafts[0] if drafts else None)
    if any(d.get("marked_sent_at") for d in drafts):
        return "sent", str((round0 or {}).get("status") or "")
    if round0 is not None:
        d_status = str(round0.get("status") or "draft").strip().lower()
        if d_status == "approved":
            if stage in {"contacted", "sampling", "quoting", "won"}:
                return "sent", d_status
            return "approved", d_status
        if d_status == "rejected":
            return "rejected", d_status
        if d_status in {"draft", "needs_review"}:
            return "draft", d_status
    if stage in {"contacted", "sampling", "quoting", "won"}:
        return "sent", ""
    return "none", ""


def _compute_customer_needs_cleaning(
    item: dict[str, Any],
    lead: dict[str, Any] | None,
    *,
    has_email: bool,
    effective_tier: str,
) -> bool:
    if bool(item.get("needs_cleaning_override")):
        if lead is not None:
            completed_stages = (lead.get("clean_stage") or {}).get("completed_stages") or []
            if completed_stages and has_email and effective_tier in {"A", "B", "C"} and not item.get("low_completeness"):
                return False
        return True
    if lead is not None:
        lc = str(lead.get("lifecycle_status") or "").strip().lower()
        if lc in {"raw", "cleaning"}:
            return True
        completed_stages = (lead.get("clean_stage") or {}).get("completed_stages") or []
        if completed_stages and has_email and effective_tier in {"A", "B", "C"} and not item.get("low_completeness"):
            return False
    if bool(item.get("low_completeness")):
        return True
    if not has_email:
        return True
    if not str(item.get("domain") or item.get("website") or "").strip():
        return True
    if effective_tier not in {"A", "B", "C"}:
        return True
    return False


def _split_filter_tokens(raw: str | None) -> list[str]:
    if not raw:
        return []
    tokens = [part.strip() for part in str(raw).split(",") if part.strip()]
    if any(t.lower() in {"all", "*"} for t in tokens):
        return []
    return tokens


def _matches_outreach_filter(item: dict[str, Any], wanted_tokens: list[str]) -> bool:
    status = str(item.get("outreach_status") or "none").lower()
    draft_status = str(item.get("_outreach_draft_status") or "").lower()
    for raw_tok in wanted_tokens:
        tok = raw_tok.lower()
        if tok in {"none", "not_started", "uncontacted", "no_draft"} and status == "none":
            return True
        if tok in {"draft", "needs_review", "pending_review"} and (
            status == "draft" or draft_status in {"draft", "needs_review"}
        ):
            return True
        if tok == "has_draft" and status in {"draft", "approved"}:
            return True
        if tok == "approved" and status == "approved":
            return True
        if tok in {"sent", "contacted"} and status == "sent":
            return True
        if tok == "replied" and status == "replied":
            return True
        if tok == "rejected" and status == "rejected":
            return True
        if tok == status:
            return True
    return False


def _matches_keyword_query(item: dict[str, Any], query: str) -> bool:
    cleaned = str(query or "").strip().lower()
    if not cleaned:
        return True
    lead = item.get("_lead") or {}
    parts: list[str] = [
        str(item.get("company_name") or ""),
        str(item.get("contact_name") or ""),
        str(item.get("contact_title") or ""),
        str(item.get("email") or ""),
        str(item.get("whatsapp") or ""),
        str(item.get("product_interest") or ""),
        str(item.get("city") or ""),
        str(item.get("notes") or ""),
    ]
    for extra in item.get("extra_contacts") or []:
        if isinstance(extra, dict):
            parts.append(str(extra.get("name") or extra.get("contact_name") or ""))
            parts.append(str(extra.get("email") or ""))
    for contact in lead.get("contacts") or []:
        if isinstance(contact, dict):
            parts.append(str(contact.get("full_name") or ""))
            parts.append(str(contact.get("email") or ""))
    blob = " ".join(parts).lower()
    tokens = [tok for tok in cleaned.split() if tok]
    return all(tok in blob for tok in tokens)


def enrich_customers(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pmap = get_profiles_product_map()
    out: list[dict[str, Any]] = []
    for item in items:
        lead = get_lead(int(item["lead_id"])) if item.get("lead_id") else None
        raw_channel = item.get("acquisition_channel") or (lead.get("acquisition_channel") if lead else "") or "unknown"
        norm_ch = normalize_channel(raw_channel)
        eff_channel = str(raw_channel).strip().lower() if (norm_ch == "unknown" and raw_channel and raw_channel != "unknown") else norm_ch
        eff_tier = str(item.get("tier") or (lead.get("tier") if lead else "") or "").strip()
        if eff_tier.upper() in {"A", "B", "C"}:
            eff_tier_upper = eff_tier.upper()
        else:
            eff_tier_upper = ""
        has_email = _compute_customer_has_email(item, lead)
        outreach_status, draft_status = _compute_customer_outreach_status(item, lead)
        needs_cleaning = _compute_customer_needs_cleaning(
            item,
            lead,
            has_email=has_email,
            effective_tier=eff_tier_upper,
        )
        enriched = dict(item)
        enriched["acquisition_channel"] = eff_channel
        enriched["source_channel"] = eff_channel
        enriched["acquisition_channel_label"] = channel_label(raw_channel)
        enriched["source_note"] = item.get("source_label") or (lead or {}).get("source_note") or ""
        enriched["has_email"] = has_email
        enriched["outreach_status"] = outreach_status
        enriched["needs_cleaning"] = needs_cleaning
        enriched["_outreach_draft_status"] = draft_status
        enriched["_effective_tier"] = eff_tier_upper or "unrated"
        enriched["_lead"] = lead
        enriched = annotate_record_product(enriched, pmap)
        out.append(enriched)
    return out


def filter_enriched_customers(
    items: list[dict[str, Any]],
    *,
    country: str | None = None,
    city: str | None = None,
    product: str | None = None,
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
) -> list[dict[str, Any]]:
    filtered = list(items)

    if product and str(product).strip():
        filtered = filter_records_by_product(filtered, product)

    city_tokens = [t.lower() for t in _split_filter_tokens(city)]
    if city_tokens:
        filtered = [
            item
            for item in filtered
            if any(
                tok == str(item.get("city") or "").strip().lower()
                or tok in str(item.get("city") or "").strip().lower()
                for tok in city_tokens
            )
        ]

    country_tokens = _split_filter_tokens(country)
    if country_tokens:
        wanted_norm_countries = {normalize_location_token(c, "")[0] for c in country_tokens}
        wanted_raw_countries = {c.lower() for c in country_tokens}
        filtered = [
            item
            for item in filtered
            if (
                str(item.get("country") or "").strip().lower() in wanted_raw_countries
                or (
                    normalize_location_token(str(item.get("country") or ""), "")[0] in wanted_norm_countries
                    and bool(str(item.get("country") or "").strip())
                )
            )
        ]

    stage_tokens = [t.lower() for t in _split_filter_tokens(stage)]
    if stage_tokens:
        wanted_stages = set(stage_tokens)
        filtered = [item for item in filtered if str(item.get("stage") or "lead").lower() in wanted_stages]

    tier_tokens = [t.upper() for t in _split_filter_tokens(tier)]
    if tier_tokens:
        wanted_tiers = {"UNRATED" if t in {"UNRATED", "NONE"} else t for t in tier_tokens}
        filtered = [
            item
            for item in filtered
            if str(item.get("_effective_tier") or "unrated").upper() in wanted_tiers
        ]

    raw_ch_filter = source_channel if (source_channel is not None and str(source_channel).strip()) else channel
    ch_tokens = _split_filter_tokens(raw_ch_filter)
    if ch_tokens:
        wanted_channels = set()
        for ch_tok in ch_tokens:
            norm_tok = normalize_channel(ch_tok)
            wanted_channels.add(ch_tok.lower() if norm_tok == "unknown" else norm_tok)
            wanted_channels.add(ch_tok.lower())
        filtered = [
            item
            for item in filtered
            if str(item.get("acquisition_channel") or "").lower() in wanted_channels
            or str(item.get("source_channel") or "").lower() in wanted_channels
        ]

    if has_email is not None:
        filtered = [item for item in filtered if bool(item.get("has_email")) is bool(has_email)]

    outreach_tokens = _split_filter_tokens(outreach_status)
    if outreach_tokens:
        filtered = [item for item in filtered if _matches_outreach_filter(item, outreach_tokens)]

    if needs_cleaning is not None:
        filtered = [item for item in filtered if bool(item.get("needs_cleaning")) is bool(needs_cleaning)]

    if q is not None and str(q).strip():
        filtered = [item for item in filtered if _matches_keyword_query(item, q)]

    filtered = filter_items_by_dedup_query(
        filtered,
        hide_existing=hide_existing,
        dedup_status=dedup_status,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
    )
    return filtered


def strip_private_customer_fields(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in item.items() if not k.startswith("_")} for item in items]


def add_note(customer_id: int, profile_id: int | None, content: str) -> dict[str, Any]:
    customer = get_customer(customer_id, profile_id=profile_id)
    if customer is None:
        raise ValueError("客户不存在")
    text = (content or "").strip()
    if not text:
        raise ValueError("请填写沟通纪要")
    eff_pid = safe_optional_profile_id(profile_id) or safe_optional_profile_id(customer.get("profile_id"))
    return add_activity(
        profile_id=eff_pid,
        customer_id=customer_id,
        activity_type="note",
        title="沟通纪要",
        content=text,
    )


def customer_detail(customer_id: int, profile_id: int | None = None) -> dict[str, Any]:
    customer = get_customer(customer_id, profile_id=profile_id)
    if customer is None:
        raise ValueError("客户不存在")
    eff_pid = safe_optional_profile_id(profile_id) or safe_optional_profile_id(customer.get("profile_id"))
    activities = list_activities(customer_id)
    samples = [item for item in (list_samples(eff_pid) if eff_pid else []) if int(item.get("customer_id") or 0) == customer_id]
    drafts = list_followup_drafts(eff_pid, customer_id=customer_id) if eff_pid else []
    outreach: list[dict[str, Any]] = []
    if customer.get("lead_id"):
        lead = get_lead(int(customer["lead_id"]))
        if lead and (eff_pid is None or eff_pid in (lead.get("profile_ids") or []) or safe_optional_profile_id(lead.get("profile_id")) == eff_pid):
            outreach = [
                {
                    "id": item.get("id"),
                    "round": item.get("round"),
                    "subject": item.get("subject"),
                    "status": item.get("status"),
                    "requires_human_gate": item.get("requires_human_gate"),
                }
                for item in lead.get("drafts") or []
            ]
    timeline = list(activities)
    for draft in outreach:
        timeline.append(
            {
                "id": f"draft-{draft['id']}",
                "activity_type": "outreach_draft",
                "title": f"开发信草稿 · 第 {int(draft.get('round') or 0)} 封",
                "content": draft.get("subject") or "",
                "related_type": "email_draft",
                "related_id": draft.get("id"),
                "created_at": "",
            }
        )
    for sample in samples:
        timeline.append(
            {
                "id": f"sample-{sample['id']}",
                "activity_type": "sample",
                "title": f"样品单 · {sample.get('sample_name')}",
                "content": f"{sample.get('status')} {sample.get('carrier') or ''} {sample.get('tracking_no') or ''}".strip(),
                "related_type": "sample_order",
                "related_id": sample.get("id"),
                "created_at": sample.get("created_at") or "",
            }
        )
    enriched_customer = strip_private_customer_fields(enrich_customers([customer]))[0]
    return {
        "customer": enriched_customer,
        "activities": activities,
        "timeline": timeline,
        "samples": samples,
        "followup_drafts": drafts,
        "outreach_drafts": outreach,
        "auto_send": False,
    }


def funnel_stats(
    profile_id: int | None = None,
    workspace_id: str = "default",
    *,
    customers_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    customers = customers_override if customers_override is not None else list_customers(profile_id, workspace_id=workspace_id)
    counts = {stage: 0 for stage in STAGES}
    amounts = {stage: 0.0 for stage in STAGES}
    overdue: list[dict[str, Any]] = []
    today = today_iso()
    expected_total = 0.0
    for item in customers:
        stage = item.get("stage") if item.get("stage") in STAGES else "lead"
        counts[stage] += 1
        amount = float(item.get("expected_amount_usd") or 0)
        amounts[stage] += amount
        if stage != "dormant":
            expected_total += amount
        due = str(item.get("next_action_due") or "")[:10]
        if due and due < today and stage not in {"won", "dormant"}:
            overdue.append(
                {
                    "id": item["id"],
                    "company_name": item.get("company_name"),
                    "stage": stage,
                    "next_action": item.get("next_action"),
                    "next_action_due": due,
                }
            )
    reached = {}
    running = 0
    for stage in reversed(FUNNEL_ORDER):
        running += counts[stage]
        reached[stage] = running
    conversions = []
    for index, stage in enumerate(FUNNEL_ORDER[:-1]):
        nxt = FUNNEL_ORDER[index + 1]
        base = reached[stage]
        rate = round((reached[nxt] / base) * 100, 1) if base else 0.0
        conversions.append(
            {
                "from": stage,
                "to": nxt,
                "from_label": STAGE_LABELS[stage],
                "to_label": STAGE_LABELS[nxt],
                "rate": rate,
            }
        )
    total = len(customers)
    won_rate = round((counts["won"] / total) * 100, 1) if total else 0.0
    return {
        "total": total,
        "counts": counts,
        "amounts": amounts,
        "stages": [
            {"stage": stage, "label": STAGE_LABELS[stage], "count": counts[stage], "amount_usd": amounts[stage]}
            for stage in STAGES
        ],
        "conversions": conversions,
        "won_rate": won_rate,
        "expected_amount_usd": round(expected_total, 2),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "auto_send": False,
    }


def empty_funnel_stats() -> dict[str, Any]:
    counts = {stage: 0 for stage in STAGES}
    amounts = {stage: 0.0 for stage in STAGES}
    conversions = [
        {
            "from": stage,
            "to": FUNNEL_ORDER[index + 1],
            "from_label": STAGE_LABELS[stage],
            "to_label": STAGE_LABELS[FUNNEL_ORDER[index + 1]],
            "rate": 0.0,
        }
        for index, stage in enumerate(FUNNEL_ORDER[:-1])
    ]
    return {
        "total": 0,
        "counts": counts,
        "amounts": amounts,
        "stages": [
            {"stage": stage, "label": STAGE_LABELS[stage], "count": 0, "amount_usd": 0.0}
            for stage in STAGES
        ],
        "conversions": conversions,
        "won_rate": 0.0,
        "expected_amount_usd": 0.0,
        "overdue": [],
        "overdue_count": 0,
        "auto_send": False,
    }


def empty_overview() -> dict[str, Any]:
    return {
        "profile": None,
        "customers": [],
        "funnel": empty_funnel_stats(),
        "needs_profile": True,
        "compliance": {
            "auto_send": False,
            "note": "客户跟单只记录阶段与草稿，系统不会发送任何邮件。",
        },
    }


def overview(profile_id: int | None = None) -> dict[str, Any]:
    profile = get_profile(profile_id) if profile_id is not None else None
    customers = list_customers(profile_id)
    return {
        "profile": profile,
        "customers": customers,
        "funnel": funnel_stats(profile_id, customers_override=customers),
        "compliance": {
            "auto_send": False,
            "note": "客户跟单只记录阶段与草稿，系统不会发送任何邮件。",
        },
    }
