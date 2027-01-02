"""线索、联系人、背调卡与开发信草稿的读写。"""

from __future__ import annotations

from typing import Any

from ...db import dumps, get_conn, loads, row_to_dict
from ...timeutil import now_iso
from ..profile_links import (
    get_profile_name_map,
    load_lead_links_map,
    merge_profile_ids,
    resolve_record_profiles,
    safe_optional_profile_id,
    sync_lead_profile_links,
)
from .channels import channel_label, normalize_channel
from .textutil import normalize_domain, normalize_name


def _load_crm_customer_map(conn, workspace_id: str = "default", customer_ids: set[int] | None = None) -> dict[int, dict[str, Any]]:
    if customer_ids is not None and not customer_ids:
        return {}
    if customer_ids:
        placeholders = ",".join("?" for _ in customer_ids)
        rows = conn.execute(
            f"SELECT id, company_name, stage FROM crm_customers WHERE workspace_id = ? AND id IN ({placeholders})",
            (workspace_id, *sorted(customer_ids)),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, company_name, stage FROM crm_customers WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
    return {
        int(r["id"]): {
            "id": int(r["id"]),
            "company_name": str(r["company_name"] or ""),
            "stage": str(r["stage"] or "lead"),
        }
        for r in rows
    }


def list_leads(profile_id: int | None = None, workspace_id: str = "default") -> list[dict[str, Any]]:
    wanted_pid = safe_optional_profile_id(profile_id)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM leads WHERE workspace_id = ? ORDER BY id ASC",
            (workspace_id,),
        ).fetchall()
        links_map = load_lead_links_map(conn, workspace_id=workspace_id)
        name_map = get_profile_name_map(conn)
        crm_map = _load_crm_customer_map(conn, workspace_id=workspace_id)
    out: list[dict[str, Any]] = []
    for r in rows:
        raw = row_to_dict(r) or {}
        lid = int(raw.get("id") or 0)
        item = serialize_lead(raw, table_links=links_map.get(lid), name_map=name_map, crm_map=crm_map)
        if wanted_pid is not None and wanted_pid not in (item.get("profile_ids") or []):
            continue
        out.append(item)
    return out


def get_lead(lead_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        data = row_to_dict(row)
        if not data:
            return None
        ws = str(data.get("workspace_id") or "default")
        links = load_lead_links_map(conn, workspace_id=ws, lead_id=int(lead_id)).get(int(lead_id))
        name_map = get_profile_name_map(conn)
        cids = {
            int(x)
            for x in (data.get("crm_customer_id"), data.get("matched_customer_id"))
            if x is not None and str(x).isdigit() and int(x) > 0
        }
        crm_map = _load_crm_customer_map(conn, workspace_id=ws, customer_ids=cids)
    return serialize_lead(data, table_links=links, name_map=name_map, crm_map=crm_map)


def serialize_lead(
    data: dict[str, Any],
    *,
    table_links: list[int] | None = None,
    name_map: dict[int, str] | None = None,
    crm_map: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from ..crm.dedup import compute_low_completeness

    item = dict(data)
    if name_map is None:
        name_map = get_profile_name_map()
    primary_pid, pids, pnames = resolve_record_profiles(item, table_links=table_links, name_map=name_map)
    item["profile_id"] = primary_pid
    item["profile_ids"] = pids
    item["profile_names"] = pnames
    item["city"] = str(item.get("city") or "")
    item["contacts"] = list_contacts(int(item["id"])) if item.get("id") else []
    item["research"] = get_research(int(item["id"])) if item.get("id") else None
    item["drafts"] = list_drafts(int(item["id"])) if item.get("id") else []
    item["pages"] = loads(item.get("pages_json"), [])
    item["demand_hits"] = loads(item.get("demand_hits_json"), [])
    item["supply_hits"] = loads(item.get("supply_hits_json"), [])
    item["role_evidence"] = loads(item.get("role_evidence_json"), [])
    item["social_links"] = loads(item.get("social_links_json"), [])
    item["extra_contacts"] = loads(item.get("extra_contacts_json"), [])
    item["enriched_fields"] = loads(item.get("enriched_fields_json"), [])
    item["lifecycle_status"] = str(item.get("lifecycle_status") or "raw")
    item["enrichment_json"] = item.get("enrichment_json") or "{}"
    item["clean_stage_json"] = item.get("clean_stage_json") or "{}"
    item["enrichment"] = loads(item.get("enrichment_json"), {})
    item["clean_stage"] = loads(item.get("clean_stage_json"), {})
    if not item.get("match_reason") and isinstance(item["research"], dict):
        item["match_reason"] = item["research"].get("match_reason")
    crm_cid = safe_optional_profile_id(item.get("crm_customer_id"))
    matched_cid = safe_optional_profile_id(item.get("matched_customer_id"))
    linked_cid = crm_cid or matched_cid
    crm_info = (crm_map or {}).get(linked_cid) if linked_cid else None
    item["crm_customer_id"] = crm_cid
    item["promoted_at"] = item.get("promoted_at")
    item["in_crm"] = bool(linked_cid)
    item["crm_stage"] = crm_info.get("stage") if crm_info else None
    item["crm_customer_name"] = crm_info.get("company_name") if crm_info else None
    channel = normalize_channel(item.get("acquisition_channel"))
    item["acquisition_channel"] = channel
    item["acquisition_channel_label"] = channel_label(channel)
    raw_sources = loads(item.get("sources_json"), [])
    if not raw_sources and channel and channel != "unknown":
        raw_sources = [channel]
    item["sources"] = raw_sources
    item["dedup_status"] = item.get("dedup_status") or "new"
    item["multi_source_verified"] = bool(item.get("multi_source_verified") or len(raw_sources) >= 2)
    if item.get("low_completeness") is None:
        item["low_completeness"] = compute_low_completeness(
            website=item.get("website"),
            domain=item.get("domain"),
            phone=item.get("phone"),
            contacts=item["contacts"],
            extra_contacts=item["extra_contacts"],
        )
    else:
        item["low_completeness"] = bool(item.get("low_completeness"))
    item["source_note"] = _source_note(int(item["id"])) if item.get("id") else ""
    item["matched_keyword"] = str(item.get("product_keywords") or "")
    research = item.get("research") if isinstance(item.get("research"), dict) else None
    signals, signal_score = _purchase_signals_from_research(research)
    item["purchase_signals"] = signals
    item["purchase_signal_score"] = signal_score
    if research is not None:
        research["purchase_signals"] = signals
        research["purchase_signal_score"] = signal_score
        item["research"] = research
    return item


def _purchase_signals_from_research(research: dict[str, Any] | None) -> tuple[list[str], int]:
    if not isinstance(research, dict):
        return [], 0
    raw = research.get("purchase_signals")
    score_raw = research.get("purchase_signal_score")
    if isinstance(raw, dict):
        signals = [str(x) for x in (raw.get("signals") or raw.get("purchase_signals") or []) if str(x).strip()]
        score_raw = raw.get("score", raw.get("purchase_signal_score", score_raw))
    elif isinstance(raw, list):
        signals = [str(x) for x in raw if str(x).strip()]
    else:
        signals = []
    try:
        score = max(0, min(100, int(score_raw or 0)))
    except (TypeError, ValueError):
        score = 0
    return signals, score


def _source_note(lead_id: int) -> str:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT source_name, source_url FROM source_records WHERE lead_id = ? ORDER BY id ASC LIMIT 1",
            (lead_id,),
        ).fetchone()
    if not row:
        return ""
    return str(row["source_name"] or row["source_url"] or "")


def find_duplicate(profile_id: int | None, domain: str, normalized_name: str) -> dict[str, Any] | None:
    wanted_pid = safe_optional_profile_id(profile_id)
    with get_conn() as conn:
        if domain:
            if wanted_pid is not None:
                row = conn.execute(
                    "SELECT * FROM leads WHERE profile_id = ? AND domain = ? LIMIT 1",
                    (wanted_pid, domain),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM leads WHERE domain = ? LIMIT 1", (domain,)).fetchone()
            if row:
                return row_to_dict(row)
        if normalized_name:
            if wanted_pid is not None:
                row = conn.execute(
                    "SELECT * FROM leads WHERE profile_id = ? AND normalized_name = ? LIMIT 1",
                    (wanted_pid, normalized_name),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM leads WHERE normalized_name = ? LIMIT 1", (normalized_name,)).fetchone()
            if row:
                return row_to_dict(row)
    return None


def insert_lead(profile_id: int | None, payload: dict[str, Any], workflow_run_id: str | None = None) -> dict[str, Any]:
    from ..crm.dedup import compute_low_completeness

    stamp = now_iso()
    eff_pid = safe_optional_profile_id(profile_id)
    pids = merge_profile_ids(eff_pid, payload.get("profile_ids"), payload.get("profile_ids_json"))
    primary_pid = eff_pid if eff_pid is not None else (pids[0] if pids else None)
    website = (payload.get("website") or "").strip()
    domain = normalize_domain(payload.get("domain") or website)
    name = (payload.get("company_name") or domain or "未命名公司").strip()
    channel = normalize_channel(payload.get("acquisition_channel") or payload.get("source_type"))
    source_tag = str(payload.get("source_tag") or payload.get("acquisition_channel") or channel).strip() or channel
    sources = list(payload.get("sources") or ([source_tag] if source_tag != "unknown" else []))
    social_links = list(payload.get("social_links") or [])
    extra_contacts = list(payload.get("extra_contacts") or [])
    enriched_fields = list(payload.get("enriched_fields") or [])
    phone = (payload.get("phone") or "").strip()
    email = (payload.get("email") or "").strip()
    low_comp = payload.get("low_completeness")
    if low_comp is None:
        low_comp = compute_low_completeness(
            website=website,
            domain=domain,
            phone=phone,
            email=email,
            extra_contacts=extra_contacts,
        )
    multi_verified = bool(payload.get("multi_source_verified") or len(sources) >= 2)
    dedup_status = str(payload.get("dedup_status") or "new")
    lifecycle_status = str(payload.get("lifecycle_status") or "raw")
    enrichment_obj = payload.get("enrichment")
    enrichment_raw = (
        dumps(enrichment_obj)
        if isinstance(enrichment_obj, dict)
        else str(payload.get("enrichment_json") or "{}")
    )
    clean_stage_obj = payload.get("clean_stage")
    clean_stage_raw = (
        dumps(clean_stage_obj)
        if isinstance(clean_stage_obj, dict)
        else str(payload.get("clean_stage_json") or "{}")
    )
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO leads (
                profile_id, profile_ids_json, company_name, normalized_name, domain, website, country, buyer_type,
                product_keywords, source_count, exclusion_flag, status, notes,
                workspace_id, pipeline_status, workflow_run_id, last_completed_stage,
                acquisition_channel, phone, city, address, rating, contact_name,
                social_links_json, extra_contacts_json, sources_json, dedup_status,
                enriched_fields_json, multi_source_verified, low_completeness, matched_customer_id,
                lifecycle_status, crm_customer_id, promoted_at, ai_review_decision,
                enrichment_json, clean_stage_json, match_reason,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'none', 'new', ?, 'default', 'queued', ?, 'intake', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                primary_pid,
                dumps(pids),
                name,
                normalize_name(name),
                domain,
                website,
                payload.get("country") or infer_country(domain),
                payload.get("buyer_type") or "unknown",
                payload.get("product_keywords") or "",
                max(1, len(sources)),
                payload.get("notes") or "",
                workflow_run_id,
                channel,
                phone,
                payload.get("city") or "",
                payload.get("address") or "",
                payload.get("rating"),
                payload.get("contact_name") or "",
                dumps(social_links),
                dumps(extra_contacts),
                dumps(sources),
                dedup_status,
                dumps(enriched_fields),
                1 if multi_verified else 0,
                1 if low_comp else 0,
                payload.get("matched_customer_id"),
                lifecycle_status,
                payload.get("crm_customer_id"),
                payload.get("promoted_at"),
                payload.get("ai_review_decision"),
                enrichment_raw,
                clean_stage_raw,
                payload.get("match_reason"),
                stamp,
                stamp,
            ),
        )
        lead_id = int(cur.lastrowid)
        if pids:
            sync_lead_profile_links(conn, lead_id, pids, workspace_id="default")
        if email:
            conn.execute(
                """
                INSERT INTO contacts (
                    lead_id, full_name, title, email, is_generic, syntax_ok, mx_status,
                    verify_status, verify_reason, verified_at, created_at, workspace_id
                ) VALUES (?, ?, '导入邮箱', ?, 0, 1, 'unchecked', 'pending_mx', '待校验', ?, ?, 'default')
                """,
                (lead_id, payload.get("contact_name") or "", email, stamp, stamp),
            )
        conn.execute(
            """
            INSERT INTO source_records (
                lead_id, source_type, source_url, source_name, raw_payload_json, import_batch_id, checked_at, created_at, workspace_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'default')
            """,
            (
                lead_id,
                payload.get("source_type") or "manual",
                website,
                payload.get("source_name") or "",
                dumps(payload),
                payload.get("import_batch_id"),
                stamp,
                stamp,
            ),
        )
    lead = get_lead(lead_id)
    assert lead is not None
    return lead


def update_lead(lead_id: int, **fields: Any) -> dict[str, Any]:
    add_pids_raw = fields.pop("add_profile_ids", None)
    explicit_pids_raw = fields.pop("profile_ids", None)
    allowed = {
        "profile_id",
        "profile_ids_json",
        "company_name",
        "normalized_name",
        "domain",
        "website",
        "country",
        "buyer_type",
        "exclusion_flag",
        "exclusion_reason",
        "tier",
        "tier_auto",
        "status",
        "notes",
        "pipeline_status",
        "fail_reason",
        "score",
        "website_title",
        "website_excerpt",
        "workflow_run_id",
        "last_completed_stage",
        "cross_verified",
        "site_status",
        "source_type",
        "business_role",
        "role_confidence",
        "demand_hits_json",
        "supply_hits_json",
        "role_evidence_json",
        "pages_json",
        "peer_review_status",
        "veto_reason",
        "role_reason",
        "acquisition_channel",
        "source_count",
        "phone",
        "city",
        "address",
        "rating",
        "contact_name",
        "social_links_json",
        "extra_contacts_json",
        "sources_json",
        "dedup_status",
        "enriched_fields_json",
        "multi_source_verified",
        "low_completeness",
        "matched_customer_id",
        "lifecycle_status",
        "crm_customer_id",
        "promoted_at",
        "ai_review_decision",
        "enrichment_json",
        "clean_stage_json",
        "match_reason",
        "product_keywords",
    }
    list_json_fields = {
        "profile_ids_json",
        "demand_hits_json",
        "supply_hits_json",
        "role_evidence_json",
        "pages_json",
        "demand_hits",
        "supply_hits",
        "role_evidence",
        "pages",
        "social_links_json",
        "extra_contacts_json",
        "sources_json",
        "enriched_fields_json",
        "social_links",
        "extra_contacts",
        "sources",
        "enriched_fields",
    }
    dict_json_fields = {
        "enrichment_json",
        "clean_stage_json",
        "enrichment",
        "clean_stage",
    }
    extra_links_to_sync: list[int] = []
    extra_ws = "default"
    if add_pids_raw is not None or explicit_pids_raw is not None:
        current = get_lead(lead_id)
        if current is not None:
            extra_ws = str(current.get("workspace_id") or "default")
            merged_pids = merge_profile_ids(
                current.get("profile_id"),
                current.get("profile_ids"),
                explicit_pids_raw,
                add_pids_raw,
            )
            fields["profile_ids_json"] = merged_pids
            if current.get("profile_id") is None and merged_pids and "profile_id" not in fields:
                fields["profile_id"] = merged_pids[0]
            extra_links_to_sync = merged_pids

    sets = []
    values: list[Any] = []
    for key, value in fields.items():
        mapped = {
            "demand_hits": "demand_hits_json",
            "supply_hits": "supply_hits_json",
            "role_evidence": "role_evidence_json",
            "pages": "pages_json",
            "social_links": "social_links_json",
            "extra_contacts": "extra_contacts_json",
            "sources": "sources_json",
            "enriched_fields": "enriched_fields_json",
            "enrichment": "enrichment_json",
            "clean_stage": "clean_stage_json",
        }.get(key, key)
        if mapped not in allowed:
            continue
        if mapped in list_json_fields or key in list_json_fields:
            value = value if isinstance(value, str) else dumps(value if value is not None else [])
        elif mapped in dict_json_fields or key in dict_json_fields:
            value = value if isinstance(value, str) else dumps(value if value is not None else {})
        sets.append(f"{mapped} = ?")
        values.append(value)
    if not sets and not extra_links_to_sync:
        lead = get_lead(lead_id)
        assert lead is not None
        return lead
    with get_conn() as conn:
        if sets:
            sets.append("updated_at = ?")
            values.append(now_iso())
            values.append(lead_id)
            conn.execute(f"UPDATE leads SET {', '.join(sets)} WHERE id = ?", values)
        if extra_links_to_sync:
            sync_lead_profile_links(conn, lead_id, extra_links_to_sync, workspace_id=extra_ws)
    lead = get_lead(lead_id)
    assert lead is not None
    return lead


def list_contacts(lead_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM contacts WHERE lead_id = ? ORDER BY id ASC", (lead_id,)
        ).fetchall()
    return [row_to_dict(r) or {} for r in rows]


def replace_contacts(lead_id: int, contacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute("DELETE FROM contacts WHERE lead_id = ?", (lead_id,))
        for item in contacts:
            conn.execute(
                """
                INSERT INTO contacts (
                    lead_id, full_name, title, email, is_generic, syntax_ok, mx_status,
                    verify_status, verify_reason, verified_at, created_at, workspace_id,
                    is_disposable, role_type, same_domain, email_source_url, is_free_mail,
                    deliverability_tier, smtp_checked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'default', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id,
                    item.get("full_name"),
                    item.get("title") or "公开邮箱",
                    item.get("email"),
                    int(item.get("is_generic") or 0),
                    item.get("syntax_ok"),
                    item.get("mx_status") or "unchecked",
                    item.get("verify_status") or "not_found",
                    item.get("reason") or item.get("verify_reason") or "",
                    stamp,
                    stamp,
                    int(item.get("is_disposable") or 0),
                    item.get("role_type") or "",
                    int(item.get("same_domain") or 0),
                    item.get("email_source_url") or "",
                    int(item.get("is_free_mail") or 0),
                    item.get("deliverability_tier") or "",
                    int(item.get("smtp_checked") or 0),
                ),
            )
    return list_contacts(lead_id)


def save_research(lead_id: int, research: dict[str, Any], generated_by: str) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM research_cards WHERE lead_id = ? ORDER BY id DESC LIMIT 1",
            (lead_id,),
        ).fetchone()
        purchase_payload = {
            "signals": list(research.get("purchase_signals") or []),
            "score": int(research.get("purchase_signal_score") or 0),
        }
        values = (
            research.get("summary"),
            research.get("main_business"),
            research.get("sells_similar_products"),
            dumps(research.get("facts") or []),
            dumps([research.get("hook")] if research.get("hook") else []),
            research.get("score"),
            research.get("match_reason"),
            research.get("followup_check"),
            generated_by,
            dumps(purchase_payload),
            stamp,
        )
        if existing:
            conn.execute(
                """
                UPDATE research_cards SET
                    summary=?, main_business=?, sells_similar_products=?, facts_json=?,
                    hook_candidates_json=?, score=?, match_reason=?, followup_check=?, generated_by=?,
                    purchase_signals_json=?, updated_at=?
                WHERE id=?
                """,
                values + (existing["id"],),
            )
        else:
            conn.execute(
                """
                INSERT INTO research_cards (
                    lead_id, summary, main_business, sells_similar_products, facts_json,
                    hook_candidates_json, score, match_reason, followup_check, generated_by,
                    purchase_signals_json, workspace_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'default', ?, ?)
                """,
                (lead_id,) + values[:-1] + (stamp, stamp),
            )
    card = get_research(lead_id)
    assert card is not None
    return card


def get_research(lead_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM research_cards WHERE lead_id = ? ORDER BY id DESC LIMIT 1",
            (lead_id,),
        ).fetchone()
    data = row_to_dict(row)
    if not data:
        return None
    data["facts"] = loads(data.get("facts_json"), [])
    data["hook_candidates"] = loads(data.get("hook_candidates_json"), [])
    raw_signals = loads(data.get("purchase_signals_json"), [])
    signals, signal_score = _purchase_signals_from_research(
        {
            "purchase_signals": raw_signals,
            "purchase_signal_score": raw_signals.get("score") if isinstance(raw_signals, dict) else 0,
        }
    )
    data["purchase_signals"] = signals
    data["purchase_signal_score"] = signal_score
    return data


def save_drafts(lead_id: int, contact_id: int | None, draft: dict[str, Any], generated_by: str) -> list[dict[str, Any]]:
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute("DELETE FROM follow_up_tasks WHERE lead_id = ?", (lead_id,))
        conn.execute("DELETE FROM email_drafts WHERE lead_id = ?", (lead_id,))
        cur = conn.execute(
            """
            INSERT INTO email_drafts (
                lead_id, contact_id, round, subject, body_en, body_zh, hook_text, hook_source_url,
                word_count, status, generated_by, requires_human_gate, workspace_id, template_id, created_at, updated_at
            ) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, 'draft', ?, 1, 'default', ?, ?, ?)
            """,
            (
                lead_id,
                contact_id,
                draft.get("subject"),
                draft.get("body_en"),
                draft.get("body_zh"),
                draft.get("hook_text"),
                draft.get("hook_source_url"),
                draft.get("word_count"),
                generated_by,
                draft.get("template_id"),
                stamp,
                stamp,
            ),
        )
        base_id = int(cur.lastrowid)
        for index, item in enumerate(draft.get("follow_ups") or [], start=1):
            round_no = item.get("round")
            try:
                round_no = int(round_no)
            except (TypeError, ValueError):
                round_no = index
            if round_no not in {1, 2, 3}:
                round_no = index
            offset_days = item.get("offset_days") or {1: 3, 2: 7, 3: 14}[round_no]
            follow = conn.execute(
                """
                INSERT INTO email_drafts (
                    lead_id, contact_id, round, subject, body_en, body_zh, status,
                    generated_by, requires_human_gate, workspace_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, 1, 'default', ?, ?)
                """,
                (
                    lead_id,
                    contact_id,
                    round_no,
                    item.get("subject"),
                    item.get("body_en"),
                    item.get("body_zh"),
                    generated_by,
                    stamp,
                    stamp,
                ),
            )
            conn.execute(
                """
                INSERT INTO follow_up_tasks (
                    lead_id, base_draft_id, round, offset_days, status, draft_id, created_at, workspace_id
                ) VALUES (?, ?, ?, ?, 'pending', ?, ?, 'default')
                """,
                (
                    lead_id,
                    base_id,
                    round_no,
                    offset_days,
                    int(follow.lastrowid),
                    stamp,
                ),
            )
    return list_drafts(lead_id)


def list_drafts(lead_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM email_drafts WHERE lead_id = ? ORDER BY round ASC, id ASC",
            (lead_id,),
        ).fetchall()
    items = []
    for row in rows:
        item = row_to_dict(row) or {}
        item["review_result"] = loads(item.get("review_result_json"), None)
        item["requires_human_gate"] = bool(item.get("requires_human_gate"))
        items.append(item)
    return items


def get_draft(draft_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
    data = row_to_dict(row)
    if not data:
        return None
    data["review_result"] = loads(data.get("review_result_json"), None)
    data["requires_human_gate"] = bool(data.get("requires_human_gate"))
    return data


def update_draft(draft_id: int, **fields: Any) -> dict[str, Any]:
    allowed = {
        "subject",
        "body_en",
        "body_zh",
        "status",
        "review_result_json",
        "requires_human_gate",
        "check_result_json",
        "word_count",
        "template_id",
    }
    sets = []
    values: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key in {"review_result_json", "check_result_json"} and not isinstance(value, str):
            value = dumps(value)
        sets.append(f"{key} = ?")
        values.append(value)
    sets.append("updated_at = ?")
    values.append(now_iso())
    values.append(draft_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE email_drafts SET {', '.join(sets)} WHERE id = ?", values)
    draft = get_draft(draft_id)
    assert draft is not None
    return draft


def infer_country(domain: str) -> str:
    mapping = {
        ".co.uk": "United Kingdom",
        ".uk": "United Kingdom",
        ".com.au": "Australia",
        ".au": "Australia",
        ".ca": "Canada",
        ".de": "Germany",
        ".fr": "France",
        ".in": "India",
        ".co.za": "South Africa",
        ".nz": "New Zealand",
    }
    for suffix, country in mapping.items():
        if domain.endswith(suffix):
            return country
    if domain.endswith(".com"):
        return ""
    return ""
