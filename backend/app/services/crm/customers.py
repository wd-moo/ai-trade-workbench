"""客户漏斗：获客线索转入、阶段推进、转化统计与沟通时间线。"""

from __future__ import annotations

from typing import Any

from ...timeutil import today_iso
from ..pipeline.store import get_lead, list_leads
from ..pipeline.textutil import normalize_domain
from ..profile_links import merge_profile_ids, safe_optional_profile_id
from ..profiles import get_profile
from .dedup import build_nondestructive_merge_patch, find_matching_record, prepare_candidate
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
    return {
        "created": created,
        "skipped": skipped,
        "ineligible": ineligible,
        "customer_ids": customer_ids,
        "auto_send": False,
    }


def create_manual_customer(profile_id: int, payload: dict[str, Any], workspace_id: str = "default") -> dict[str, Any]:
    name = str(payload.get("company_name") or "").strip()
    if not name:
        raise ValueError("请填写客户公司名称")
    website = str(payload.get("website") or "").strip()
    domain = normalize_domain(payload.get("domain") or website)
    if domain:
        existing = find_customer_by_domain(profile_id, domain, workspace_id=workspace_id)
        if existing:
            raise ValueError("同一企业档案下该域名客户已存在")
    stage = payload.get("stage") or "lead"
    if stage not in STAGES:
        raise ValueError("未知漏斗阶段")
    customer = insert_customer(
        {
            "workspace_id": workspace_id,
            "profile_id": profile_id,
            "company_name": name,
            "domain": domain,
            "website": website,
            "country": payload.get("country") or "",
            "tier": payload.get("tier") or "",
            "email": payload.get("email") or "",
            "mx_status": payload.get("mx_status") or "",
            "stage": stage,
            "expected_amount_usd": payload.get("expected_amount_usd"),
            "next_action": payload.get("next_action") or "",
            "next_action_due": payload.get("next_action_due") or "",
            "notes": payload.get("notes") or "",
        }
    )
    add_activity(
        profile_id=profile_id,
        customer_id=int(customer["id"]),
        activity_type="create",
        title="手动新建客户",
        content=name,
        workspace_id=workspace_id,
    )
    return customer


def change_stage(
    customer_id: int,
    stage: str,
    *,
    profile_id: int | None = None,
    next_action: str | None = None,
    next_action_due: str | None = None,
    expected_amount_usd: float | None = None,
) -> dict[str, Any]:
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
    customer = get_customer(customer_id, profile_id=profile_id)
    if customer is None:
        raise ValueError("客户不存在")
    fields = {
        key: payload[key]
        for key in (
            "company_name",
            "website",
            "country",
            "tier",
            "email",
            "expected_amount_usd",
            "next_action",
            "next_action_due",
            "notes",
        )
        if key in payload
    }
    if "website" in fields:
        fields["domain"] = normalize_domain(fields.get("website") or customer.get("domain") or "")
    if payload.get("stage"):
        return change_stage(
            customer_id,
            str(payload["stage"]),
            profile_id=profile_id,
            next_action=fields.get("next_action"),
            next_action_due=fields.get("next_action_due"),
            expected_amount_usd=fields.get("expected_amount_usd"),
        )
    return update_customer(customer_id, **fields)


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
    return {
        "customer": customer,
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
