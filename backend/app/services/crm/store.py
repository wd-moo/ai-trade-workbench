"""CRM 客户、沟通纪要、样品单与回访草稿读写。"""

from __future__ import annotations

from typing import Any

from ...db import dumps, get_conn, loads, row_to_dict
from ...timeutil import now_iso
from ..profile_links import (
    get_profile_name_map,
    load_customer_links_map,
    merge_profile_ids,
    resolve_record_profiles,
    safe_optional_profile_id,
    sync_customer_profile_links,
)

WORKSPACE_ID = "default"

STAGES = ("lead", "contacted", "replied", "sampling", "quoting", "won", "dormant")
STAGE_LABELS = {
    "lead": "潜在买家",
    "contacted": "已首触",
    "replied": "已回复询盘",
    "sampling": "打样/寄样中",
    "quoting": "报价谈判",
    "won": "成交",
    "dormant": "沉睡",
}
NEXT_STAGE = {
    "lead": "contacted",
    "contacted": "replied",
    "replied": "sampling",
    "sampling": "quoting",
    "quoting": "won",
}

SAMPLE_STATUSES = ("preparing", "shipped", "delivered", "feedback_received", "closed")
SAMPLE_STATUS_LABELS = {
    "preparing": "备样中",
    "shipped": "已寄出",
    "delivered": "已签收",
    "feedback_received": "已收到反馈",
    "closed": "已关闭",
}
CARRIERS = ("DHL", "FedEx", "UPS", "顺丰国际", "其他")
PAYERS = ("卖方承担", "买方承担", "双方分担", "待确认")


def _decode_customer(
    row: dict[str, Any] | None,
    *,
    table_links: list[int] | None = None,
    name_map: dict[int, str] | None = None,
) -> dict[str, Any] | None:
    if not row:
        return None
    item = dict(row)
    exp_val = item.get("expected_amount_usd")
    est_val = item.get("estimated_value")
    if exp_val is not None:
        item["expected_amount_usd"] = float(exp_val)
    elif est_val is not None:
        item["expected_amount_usd"] = float(est_val)
    if est_val is not None:
        item["estimated_value"] = float(est_val)
    elif exp_val is not None:
        item["estimated_value"] = float(exp_val)
    else:
        item["estimated_value"] = None
    nfa = str(item.get("next_followup_at") or "").strip()
    nad = str(item.get("next_action_due") or "").strip()
    item["next_followup_at"] = nfa or nad
    item["next_action_due"] = nad or nfa
    item["contact_title"] = str(item.get("contact_title") or "")
    item["whatsapp"] = str(item.get("whatsapp") or "")
    item["product_interest"] = str(item.get("product_interest") or "")
    item["needs_cleaning_override"] = bool(int(item.get("needs_cleaning_override") or 0))
    item["hs_codes"] = loads(item.get("hs_codes_json"), [])
    item["customs_summary"] = loads(item.get("customs_summary_json"), [])
    item["social_links"] = loads(item.get("social_links_json"), [])
    item["extra_contacts"] = loads(item.get("extra_contacts_json"), [])
    item["sources"] = loads(item.get("sources_json"), [])
    item["enriched_fields"] = loads(item.get("enriched_fields_json"), [])
    item["dedup_status"] = item.get("dedup_status") or "new"
    item["multi_source_verified"] = bool(item.get("multi_source_verified") or len(item["sources"]) >= 2)
    item["low_completeness"] = bool(item.get("low_completeness"))
    primary_pid, pids, pnames = resolve_record_profiles(item, table_links=table_links, name_map=name_map)
    item["profile_id"] = primary_pid
    item["profile_ids"] = pids
    item["profile_names"] = pnames
    return item


def _decode_draft(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    item = dict(row)
    item["review_result"] = loads(item.get("review_result_json"), None)
    item["requires_human_gate"] = bool(item.get("requires_human_gate"))
    return item


def list_customers(profile_id: int | None = None, workspace_id: str = WORKSPACE_ID) -> list[dict[str, Any]]:
    wanted_pid = safe_optional_profile_id(profile_id)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM crm_customers
            WHERE workspace_id = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (workspace_id,),
        ).fetchall()
        links_map = load_customer_links_map(conn, workspace_id=workspace_id)
        name_map = get_profile_name_map(conn)
    out: list[dict[str, Any]] = []
    for row in rows:
        raw = row_to_dict(row) or {}
        cid = int(raw.get("id") or 0)
        decoded = _decode_customer(raw, table_links=links_map.get(cid), name_map=name_map)
        if not decoded:
            continue
        if wanted_pid is not None and wanted_pid not in (decoded.get("profile_ids") or []):
            continue
        out.append(decoded)
    return out


def get_customer(customer_id: int, profile_id: int | None = None, workspace_id: str = WORKSPACE_ID) -> dict[str, Any] | None:
    wanted_pid = safe_optional_profile_id(profile_id)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM crm_customers WHERE id = ? AND workspace_id = ?",
            (customer_id, workspace_id),
        ).fetchone()
        raw = row_to_dict(row)
        if not raw:
            return None
        links = load_customer_links_map(conn, workspace_id=workspace_id, customer_id=int(customer_id)).get(int(customer_id))
        name_map = get_profile_name_map(conn)
    decoded = _decode_customer(raw, table_links=links, name_map=name_map)
    if not decoded:
        return None
    if wanted_pid is not None and wanted_pid not in (decoded.get("profile_ids") or []):
        return None
    return decoded


def find_customer_by_domain(
    profile_id: int | None,
    domain: str,
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any] | None:
    if not domain:
        return None
    wanted_pid = safe_optional_profile_id(profile_id)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM crm_customers
            WHERE workspace_id = ? AND domain = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (workspace_id, domain),
        ).fetchall()
        links_map = load_customer_links_map(conn, workspace_id=workspace_id)
        name_map = get_profile_name_map(conn)
    candidates: list[dict[str, Any]] = []
    for row in rows:
        raw = row_to_dict(row) or {}
        cid = int(raw.get("id") or 0)
        decoded = _decode_customer(raw, table_links=links_map.get(cid), name_map=name_map)
        if decoded:
            candidates.append(decoded)
    if wanted_pid is not None:
        for item in candidates:
            if wanted_pid in (item.get("profile_ids") or []):
                return item
        return None
    return candidates[0] if candidates else None


def find_customer_by_name(
    profile_id: int | None,
    company_name: str,
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any] | None:
    from ..pipeline.textutil import normalize_name

    wanted = normalize_name(company_name)
    if not wanted:
        return None
    for item in list_customers(profile_id, workspace_id=workspace_id):
        if normalize_name(item.get("company_name") or "") == wanted:
            return item
    return None


def insert_customer(payload: dict[str, Any]) -> dict[str, Any]:
    from .dedup import compute_low_completeness

    stamp = now_iso()
    ws = payload.get("workspace_id") or WORKSPACE_ID
    raw_pid = safe_optional_profile_id(payload.get("profile_id"))
    pids = merge_profile_ids(raw_pid, payload.get("profile_ids"), payload.get("profile_ids_json"))
    primary_pid = raw_pid if raw_pid is not None else (pids[0] if pids else None)

    hs_json = dumps(payload["hs_codes"]) if "hs_codes" in payload and payload["hs_codes"] is not None else payload.get("hs_codes_json")
    customs_json = (
        dumps(payload["customs_summary"])
        if "customs_summary" in payload and payload["customs_summary"] is not None
        else payload.get("customs_summary_json")
    )
    socials = list(payload.get("social_links") or [])
    extra_contacts = list(payload.get("extra_contacts") or [])
    acq = payload.get("acquisition_channel") or ""
    sources = list(payload.get("sources") or ([acq] if acq and acq != "unknown" else []))
    enriched_fields = list(payload.get("enriched_fields") or [])
    multi_verified = bool(payload.get("multi_source_verified") or len(sources) >= 2)
    low_comp = payload.get("low_completeness")
    if low_comp is None:
        low_comp = compute_low_completeness(
            website=payload.get("website"),
            domain=payload.get("domain"),
            phone=payload.get("phone"),
            email=payload.get("email"),
            extra_contacts=extra_contacts,
        )
    est_amount = (
        payload.get("estimated_value")
        if payload.get("estimated_value") is not None
        else payload.get("expected_amount_usd")
    )
    exp_amount = (
        payload.get("expected_amount_usd")
        if payload.get("expected_amount_usd") is not None
        else payload.get("estimated_value")
    )
    next_due = str(payload.get("next_action_due") or payload.get("next_followup_at") or "").strip()
    next_fu = str(payload.get("next_followup_at") or payload.get("next_action_due") or "").strip()
    needs_clean_flag = 1 if payload.get("needs_cleaning_override") else 0
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO crm_customers (
                workspace_id, profile_id, profile_ids_json, lead_id, company_name, domain, website, country,
                tier, email, mx_status, stage, expected_amount_usd, next_action, next_action_due,
                notes, acquisition_channel, source_label, hs_codes_json, customs_summary_json,
                phone, city, address, contact_name, contact_title, whatsapp, product_interest,
                estimated_value, next_followup_at, needs_cleaning_override,
                social_links_json, extra_contacts_json,
                sources_json, dedup_status, enriched_fields_json, multi_source_verified, low_completeness,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ws,
                primary_pid,
                dumps(pids),
                payload.get("lead_id"),
                payload["company_name"],
                payload.get("domain") or "",
                payload.get("website") or "",
                payload.get("country") or "",
                payload.get("tier") or "",
                payload.get("email") or "",
                payload.get("mx_status") or "",
                payload.get("stage") or "lead",
                exp_amount,
                payload.get("next_action") or "",
                next_due,
                payload.get("notes") or "",
                acq,
                payload.get("source_label") or "",
                hs_json,
                customs_json,
                payload.get("phone") or "",
                payload.get("city") or "",
                payload.get("address") or "",
                payload.get("contact_name") or "",
                payload.get("contact_title") or "",
                payload.get("whatsapp") or "",
                payload.get("product_interest") or "",
                est_amount,
                next_fu,
                needs_clean_flag,
                dumps(socials),
                dumps(extra_contacts),
                dumps(sources),
                payload.get("dedup_status") or "new",
                dumps(enriched_fields),
                1 if multi_verified else 0,
                1 if low_comp else 0,
                stamp,
                stamp,
            ),
        )
        customer_id = int(cur.lastrowid)
        if pids:
            sync_customer_profile_links(conn, customer_id, pids, workspace_id=ws)
    customer = get_customer(customer_id)
    assert customer is not None
    return customer


def update_customer(customer_id: int, **fields: Any) -> dict[str, Any]:
    add_pids_raw = fields.pop("add_profile_ids", None)
    explicit_pids_raw = fields.pop("profile_ids", None)
    allowed = {
        "profile_id",
        "profile_ids_json",
        "company_name",
        "domain",
        "website",
        "country",
        "tier",
        "email",
        "mx_status",
        "stage",
        "expected_amount_usd",
        "next_action",
        "next_action_due",
        "notes",
        "lead_id",
        "acquisition_channel",
        "source_label",
        "hs_codes_json",
        "customs_summary_json",
        "phone",
        "city",
        "address",
        "contact_name",
        "contact_title",
        "whatsapp",
        "product_interest",
        "estimated_value",
        "next_followup_at",
        "needs_cleaning_override",
        "social_links_json",
        "extra_contacts_json",
        "sources_json",
        "dedup_status",
        "enriched_fields_json",
        "multi_source_verified",
        "low_completeness",
    }
    for alias, db_col in (
        ("hs_codes", "hs_codes_json"),
        ("customs_summary", "customs_summary_json"),
        ("social_links", "social_links_json"),
        ("extra_contacts", "extra_contacts_json"),
        ("sources", "sources_json"),
        ("enriched_fields", "enriched_fields_json"),
    ):
        if alias in fields:
            fields[db_col] = dumps(fields.pop(alias))

    extra_links_to_sync: list[int] = []
    extra_ws = WORKSPACE_ID
    if add_pids_raw is not None or explicit_pids_raw is not None:
        current = get_customer(customer_id)
        if current is not None:
            extra_ws = str(current.get("workspace_id") or WORKSPACE_ID)
            merged_pids = merge_profile_ids(
                current.get("profile_id"),
                current.get("profile_ids"),
                explicit_pids_raw,
                add_pids_raw,
            )
            fields["profile_ids_json"] = dumps(merged_pids)
            if current.get("profile_id") is None and merged_pids and "profile_id" not in fields:
                fields["profile_id"] = merged_pids[0]
            extra_links_to_sync = merged_pids

    if "estimated_value" in fields and "expected_amount_usd" not in fields:
        fields["expected_amount_usd"] = fields["estimated_value"]
    elif "expected_amount_usd" in fields and "estimated_value" not in fields:
        fields["estimated_value"] = fields["expected_amount_usd"]
    if "next_followup_at" in fields and "next_action_due" not in fields:
        fields["next_action_due"] = fields["next_followup_at"]
    elif "next_action_due" in fields and "next_followup_at" not in fields:
        fields["next_followup_at"] = fields["next_action_due"]
    if "needs_cleaning_override" in fields:
        fields["needs_cleaning_override"] = 1 if fields["needs_cleaning_override"] else 0

    sets = []
    values: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = ?")
        values.append(value)
    if not sets and not extra_links_to_sync:
        customer = get_customer(customer_id)
        assert customer is not None
        return customer
    with get_conn() as conn:
        if sets:
            sets.append("updated_at = ?")
            values.append(now_iso())
            values.append(customer_id)
            conn.execute(f"UPDATE crm_customers SET {', '.join(sets)} WHERE id = ?", values)
        if extra_links_to_sync:
            sync_customer_profile_links(conn, customer_id, extra_links_to_sync, workspace_id=extra_ws)
    customer = get_customer(customer_id)
    assert customer is not None
    return customer


def add_activity(
    *,
    profile_id: int | None,
    customer_id: int,
    activity_type: str,
    title: str,
    content: str = "",
    related_type: str | None = None,
    related_id: int | None = None,
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any]:
    stamp = now_iso()
    eff_pid = safe_optional_profile_id(profile_id)
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO crm_activities (
                workspace_id, profile_id, customer_id, activity_type, title, content,
                related_type, related_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                eff_pid,
                customer_id,
                activity_type,
                title,
                content,
                related_type,
                related_id,
                stamp,
            ),
        )
        activity_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM crm_activities WHERE id = ?", (activity_id,)).fetchone()
    return row_to_dict(row) or {}


def list_activities(customer_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM crm_activities WHERE customer_id = ? ORDER BY id DESC",
            (customer_id,),
        ).fetchall()
    return [row_to_dict(row) or {} for row in rows]


def list_samples(profile_id: int, workspace_id: str = WORKSPACE_ID) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM sample_orders
            WHERE workspace_id = ? AND profile_id = ?
            ORDER BY id DESC
            """,
            (workspace_id, profile_id),
        ).fetchall()
    return [row_to_dict(row) or {} for row in rows]


def get_sample(sample_id: int, profile_id: int | None = None, workspace_id: str = WORKSPACE_ID) -> dict[str, Any] | None:
    sql = "SELECT * FROM sample_orders WHERE id = ? AND workspace_id = ?"
    params: list[Any] = [sample_id, workspace_id]
    if profile_id is not None:
        sql += " AND profile_id = ?"
        params.append(profile_id)
    with get_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    return row_to_dict(row)


def insert_sample(payload: dict[str, Any]) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO sample_orders (
                workspace_id, profile_id, customer_id, sample_name, spec, quantity,
                sample_fee_payer, freight_payer, carrier, tracking_no, shipped_at,
                delivered_at, status, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.get("workspace_id") or WORKSPACE_ID,
                payload["profile_id"],
                payload["customer_id"],
                payload["sample_name"],
                payload.get("spec") or "",
                int(payload.get("quantity") or 1),
                payload.get("sample_fee_payer") or "",
                payload.get("freight_payer") or "",
                payload.get("carrier") or "",
                payload.get("tracking_no") or "",
                payload.get("shipped_at") or "",
                payload.get("delivered_at") or "",
                payload.get("status") or "preparing",
                payload.get("notes") or "",
                stamp,
                stamp,
            ),
        )
        sample_id = int(cur.lastrowid)
    sample = get_sample(sample_id)
    assert sample is not None
    return sample


def update_sample(sample_id: int, **fields: Any) -> dict[str, Any]:
    allowed = {
        "sample_name",
        "spec",
        "quantity",
        "sample_fee_payer",
        "freight_payer",
        "carrier",
        "tracking_no",
        "shipped_at",
        "delivered_at",
        "status",
        "notes",
        "customer_id",
    }
    sets = []
    values: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = ?")
        values.append(value)
    if not sets:
        sample = get_sample(sample_id)
        assert sample is not None
        return sample
    sets.append("updated_at = ?")
    values.append(now_iso())
    values.append(sample_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE sample_orders SET {', '.join(sets)} WHERE id = ?", values)
    sample = get_sample(sample_id)
    assert sample is not None
    return sample


def insert_followup_draft(payload: dict[str, Any]) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO sample_followup_drafts (
                workspace_id, profile_id, customer_id, sample_order_id, job_id, offset_days,
                due_date, subject, body_en, body_zh, review_result_json, requires_human_gate,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                payload.get("workspace_id") or WORKSPACE_ID,
                payload["profile_id"],
                payload["customer_id"],
                payload["sample_order_id"],
                payload.get("job_id"),
                payload["offset_days"],
                payload.get("due_date") or "",
                payload.get("subject") or "",
                payload.get("body_en") or "",
                payload.get("body_zh") or "",
                dumps(payload.get("review_result")) if payload.get("review_result") is not None else None,
                payload.get("status") or "needs_review",
                stamp,
                stamp,
            ),
        )
        draft_id = int(cur.lastrowid)
    draft = get_followup_draft(draft_id)
    assert draft is not None
    return draft


def get_followup_draft(draft_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM sample_followup_drafts WHERE id = ?", (draft_id,)).fetchone()
    return _decode_draft(row_to_dict(row))


def list_followup_drafts(
    profile_id: int,
    *,
    sample_order_id: int | None = None,
    customer_id: int | None = None,
    workspace_id: str = WORKSPACE_ID,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM sample_followup_drafts WHERE workspace_id = ? AND profile_id = ?"
    params: list[Any] = [workspace_id, profile_id]
    if sample_order_id is not None:
        sql += " AND sample_order_id = ?"
        params.append(sample_order_id)
    if customer_id is not None:
        sql += " AND customer_id = ?"
        params.append(customer_id)
    sql += " ORDER BY due_date ASC, id ASC"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_decode_draft(row_to_dict(row) or {}) or {} for row in rows]


def update_followup_draft(draft_id: int, **fields: Any) -> dict[str, Any]:
    allowed = {
        "subject",
        "body_en",
        "body_zh",
        "status",
        "review_result_json",
        "job_id",
        "customer_id",
        "confirm_reason",
    }
    sets = []
    values: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "review_result_json" and not isinstance(value, str):
            value = dumps(value)
        sets.append(f"{key} = ?")
        values.append(value)
    sets.append("updated_at = ?")
    values.append(now_iso())
    values.append(draft_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE sample_followup_drafts SET {', '.join(sets)} WHERE id = ?", values)
    draft = get_followup_draft(draft_id)
    assert draft is not None
    return draft
