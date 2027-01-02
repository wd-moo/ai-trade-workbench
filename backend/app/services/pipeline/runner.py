"""海鱼 6 步获客流水线：单条失败隔离，支持断点续跑。"""

from __future__ import annotations

import csv
import io
import logging
import re
import uuid
from typing import Any, Callable

from ...db import dumps, get_conn, loads, row_to_dict
from ...timeutil import now_iso
from ..crm.dedup import (
    build_nondestructive_merge_patch,
    check_suppression_hit,
    filter_items_by_dedup_query,
    find_matching_record,
    is_noise_platform_domain,
    prepare_candidate,
    summarize_dedup_counts,
)
from ..crm.importers import search_imported_customs_db
from ..crm.store import list_customers, update_customer
from ..jobs import create_contract_job, transition_job
from ..export import safe_cell
from ..profile_links import merge_profile_ids, safe_optional_profile_id
from ..profiles import get_profile
from ..settings_store import get_public_settings, get_serper_api_key
from .channels import ChannelConfigError
from .crawl import crawl_site
from .emails import verify_email
from .fetch import fetch_url
from .safe_url import normalize_public_website
from .filters import classify_lead
from .roles import classify_role
from .veto import apply_final_veto, collect_veto
from .llm import complete_json, llm_available, outreach_prompt, research_prompt, review_prompt
from .outreach import build_drafts, conflict_hits
from .profile_terms import followup_product_match_terms, product_label
from .review import review_draft
from .rpa import HumanInterventionRequired, RpaNotInstalledError, search_google_maps_rpa, search_google_search_rpa
from .scoring import research_and_score
from .search import (
    GRID_SUBQUERY_CAP,
    SearchProviderError,
    city_grid_subqueries,
    is_major_grid_city,
    search_bing_public_web,
    search_google_maps_routed,
    search_google_maps_serper,
    search_google_serper,
    search_osm_overpass,
    search_public_web,
)
from .store import (
    find_duplicate,
    get_draft,
    get_lead,
    insert_lead,
    list_contacts,
    list_drafts,
    list_leads,
    replace_contacts,
    save_drafts,
    save_research,
    update_draft,
    update_lead,
)
from .textutil import normalize_domain, normalize_name

logger = logging.getLogger(__name__)

FetchFn = Callable[[str], dict]


def create_run(
    profile_id: int,
    *,
    channels: list[str] | None = None,
    countries: list[str] | None = None,
    cities: list[str] | None = None,
    keywords: list[str] | None = None,
    keyword_mode: str = "separate",
) -> dict[str, Any]:
    run_id = uuid.uuid4().hex[:12]
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO workflow_runs (
                run_id, workspace_id, profile_id, status, stats_json,
                channels_json, countries_json, cities_json, keywords_json, keyword_mode,
                progress_pct, needs_human_intervention,
                created_at, updated_at
            )
            VALUES (?, 'default', ?, 'queued', '{}', ?, ?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (
                run_id,
                profile_id,
                dumps(channels or []),
                dumps(countries or []),
                dumps(cities or []),
                dumps(keywords or []),
                keyword_mode or "separate",
                stamp,
                stamp,
            ),
        )
    return get_run(run_id) or {"run_id": run_id}


def _decode_run(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if not data:
        return None
    item = dict(data)
    item["stats"] = loads(item.get("stats_json"), {})
    item["channels"] = loads(item.get("channels_json"), [])
    item["countries"] = loads(item.get("countries_json"), [])
    item["cities"] = loads(item.get("cities_json"), [])
    item["keywords"] = loads(item.get("keywords_json"), [])
    item["keyword_mode"] = str(item.get("keyword_mode") or "separate")
    item["progress_pct"] = int(item.get("progress_pct") or 0)
    item["needs_human_intervention"] = bool(item.get("needs_human_intervention"))
    return item


def get_run(run_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)).fetchone()
    return _decode_run(row_to_dict(row))


def list_runs(limit: int = 20, profile_id: int | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if profile_id is None:
            rows = conn.execute(
                "SELECT * FROM workflow_runs ORDER BY created_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE profile_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (profile_id, limit),
            ).fetchall()
    return [_decode_run(row_to_dict(row) or {}) or {} for row in rows]


def update_run(run_id: str, **fields: Any) -> dict[str, Any]:
    sets = []
    values: list[Any] = []
    for key, value in fields.items():
        if key == "stats":
            sets.append("stats_json = ?")
            values.append(dumps(value))
        elif key == "channels":
            sets.append("channels_json = ?")
            values.append(dumps(value))
        elif key == "countries":
            sets.append("countries_json = ?")
            values.append(dumps(value))
        elif key == "cities":
            sets.append("cities_json = ?")
            values.append(dumps(value))
        elif key == "keywords":
            sets.append("keywords_json = ?")
            values.append(dumps(value))
        elif key == "needs_human_intervention":
            sets.append("needs_human_intervention = ?")
            values.append(1 if value else 0)
        elif key in {
            "status",
            "error_message",
            "progress_pct",
            "current_channel",
            "current_country",
            "current_city",
            "keyword_mode",
            "intervention_id",
        }:
            sets.append(f"{key} = ?")
            values.append(value)
    sets.append("updated_at = ?")
    values.append(now_iso())
    values.append(run_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE workflow_runs SET {', '.join(sets)} WHERE run_id = ?", values)
    run = get_run(run_id)
    assert run is not None
    return run


def append_run_progress(
    run_id: str,
    message: str,
    *,
    stage: str = "intake",
    channel: str = "",
    country: str = "",
    progress_pct: int = 0,
    found_count: int = 0,
    level: str = "info",
    detail: dict[str, Any] | None = None,
    needs_human_intervention: bool = False,
    workspace_id: str = "default",
) -> dict[str, Any]:
    stamp = now_iso()
    pct = max(0, min(100, int(progress_pct)))
    with get_conn() as conn:
        seq_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM run_progress_events WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        next_seq = int(seq_row["max_seq"] or 0) + 1
        cur = conn.execute(
            """
            INSERT INTO run_progress_events (
                workspace_id, run_id, seq, level, stage, channel, country,
                progress_pct, found_count, message, detail_json, needs_human_intervention, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                run_id,
                next_seq,
                level,
                stage,
                channel,
                country,
                pct,
                int(found_count),
                str(message)[:400],
                dumps(detail) if detail is not None else None,
                1 if needs_human_intervention else 0,
                stamp,
            ),
        )
        ev_id = int(cur.lastrowid)
        conn.execute(
            """
            UPDATE workflow_runs
            SET progress_pct = ?,
                current_channel = CASE WHEN ? != '' THEN ? ELSE current_channel END,
                current_country = CASE WHEN ? != '' THEN ? ELSE current_country END,
                needs_human_intervention = CASE WHEN ? = 1 THEN 1 ELSE needs_human_intervention END,
                updated_at = ?
            WHERE run_id = ?
            """,
            (pct, channel, channel, country, country, 1 if needs_human_intervention else 0, stamp, run_id),
        )
        ev_row = conn.execute("SELECT * FROM run_progress_events WHERE id = ?", (ev_id,)).fetchone()
    try:
        from ..robot import append_robot_log

        append_robot_log(
            message,
            level="alert" if needs_human_intervention else level,
            category="discovery",
            run_id=run_id,
            detail={"channel": channel, "country": country, "progress_pct": pct, "found_count": found_count},
            workspace_id=workspace_id,
        )
    except Exception:
        pass
    ev = row_to_dict(ev_row) or {}
    ev["detail"] = loads(ev.pop("detail_json", None), None)
    ev["needs_human_intervention"] = bool(ev.get("needs_human_intervention"))
    return ev


def get_run_progress(run_id: str, *, after_seq: int = 0) -> dict[str, Any] | None:
    run = get_run(run_id)
    if run is None:
        return None
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM run_progress_events
            WHERE run_id = ? AND seq > ?
            ORDER BY seq ASC, id ASC
            """,
            (run_id, max(0, int(after_seq or 0))),
        ).fetchall()
    events = []
    for row in rows:
        item = row_to_dict(row) or {}
        item["detail"] = loads(item.pop("detail_json", None), None)
        item["needs_human_intervention"] = bool(item.get("needs_human_intervention"))
        events.append(item)
    stats = run.get("stats") or {}
    pct = int(run.get("progress_pct") or 0)
    if run.get("status") in {"collected", "cleaned", "researched", "needs_review", "completed"} and pct < 100:
        pct = 100
    found_count = int(stats.get("fetched") or stats.get("lead_count") or (events[-1]["found_count"] if events else 0))
    return {
        "run_id": run_id,
        "status": run.get("status"),
        "progress_pct": pct,
        "current_channel": run.get("current_channel") or "",
        "current_country": run.get("current_country") or "",
        "channels": run.get("channels") or [],
        "countries": run.get("countries") or [],
        "found_count": found_count,
        "needs_human_intervention": bool(run.get("needs_human_intervention")),
        "intervention_id": run.get("intervention_id"),
        "stats": stats,
        "events": events,
        "latest_seq": events[-1]["seq"] if events else int(after_seq or 0),
        "auto_send": False,
    }


def get_latest_run_results(
    profile_id: int | None = None,
    *,
    dedup_status: str | None = None,
    hide_existing: bool = False,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
    channel: str | None = None,
    country: str | None = None,
) -> dict[str, Any]:
    from .channels import normalize_channel

    runs = list_runs(limit=1, profile_id=profile_id)
    if not runs:
        empty_counts = summarize_dedup_counts([])
        return {
            "run": None,
            "run_id": None,
            "items": [],
            "total": 0,
            "dedup_counts": empty_counts,
            "needs_human_intervention": False,
            "auto_send": False,
        }

    latest = runs[0]
    rid = str(latest["run_id"])
    r_stats = latest.get("stats") or {}
    touched_ids = {int(x) for x in (r_stats.get("touched_lead_ids") or []) if str(x).isdigit()}
    all_leads = list_leads(None)
    run_items = [
        lead
        for lead in all_leads
        if lead.get("workflow_run_id") == rid or int(lead["id"]) in touched_ids
    ]

    counts = summarize_dedup_counts(
        run_items,
        suppressed_skipped=int(r_stats.get("suppressed_skipped") or 0),
        noise_filtered=int(r_stats.get("noise_filtered") or 0),
    )

    filtered = filter_items_by_dedup_query(
        run_items,
        hide_existing=hide_existing,
        dedup_status=dedup_status,
        multi_source_verified=multi_source_verified,
        low_completeness=low_completeness,
    )
    if channel:
        wanted_ch = normalize_channel(channel)
        filtered = [
            item
            for item in filtered
            if item.get("acquisition_channel") == wanted_ch or wanted_ch in (item.get("sources") or [])
        ]
    if country:
        c_low = country.strip().lower()
        filtered = [item for item in filtered if c_low in str(item.get("country") or "").lower()]

    return {
        "run": latest,
        "run_id": rid,
        "status": latest.get("status"),
        "channels": latest.get("channels") or [],
        "countries": latest.get("countries") or [],
        "needs_human_intervention": bool(latest.get("needs_human_intervention")),
        "intervention_id": latest.get("intervention_id"),
        "dedup_counts": counts,
        "items": filtered,
        "total": len(filtered),
        "skipped_records": r_stats.get("skipped_records") or [],
        "auto_send": False,
    }


def import_rows(
    profile_id: int | None,
    rows: list[dict[str, Any]],
    *,
    workflow_run_id: str | None = None,
    source_type: str = "csv",
    filter_noise: bool = False,
) -> dict[str, Any]:
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValueError("一次最多导入 200 条线索")
    created = 0
    duplicates = 0
    merged_enriched = 0
    duplicate_unchanged = 0
    suppressed_skipped = 0
    noise_filtered = 0
    multi_verified_count = 0
    lead_ids: list[int] = []
    touched_lead_ids: list[int] = []
    newly_linked_lead_ids: list[int] = []
    skipped_records: list[dict[str, Any]] = []
    created_in_batch_ids: set[int] = set()
    batch_enriched_by_lead: dict[int, list[str]] = {}

    custom_noise = set(get_public_settings().get("noise_filter_domains") or [])
    eff_pid = safe_optional_profile_id(profile_id)
    existing_leads = sorted(
        list_leads(None),
        key=lambda x: 0 if (eff_pid and eff_pid in (x.get("profile_ids") or [])) else 1,
    )
    existing_customers = sorted(
        list_customers(None),
        key=lambda x: 0 if (eff_pid and eff_pid in (x.get("profile_ids") or [])) else 1,
    )

    for raw in rows:
        raw_website = (raw.get("website") or raw.get("url") or "").strip()
        raw_name = (raw.get("company_name") or raw.get("name") or "").strip()
        raw_email = (raw.get("email") or "").strip()
        raw_phone = (raw.get("phone") or "").strip()
        if not raw_website and not raw_name and not raw_email:
            continue

        from_discovery = bool(filter_noise or raw.get("_from_discovery"))
        if raw_website and not from_discovery:
            # 保持既有手动导入非法 URL 抛 ValueError 的安全校验语义
            raw_website = normalize_public_website(raw_website)

        cand = prepare_candidate(
            {**raw, "website": raw_website or raw.get("website") or ""},
            default_channel=str(raw.get("acquisition_channel") or raw.get("source_type") or source_type),
        )

        # 四层过滤第 2 层：自动检索噪音平台域名过滤（或命中用户自定义噪音域名）
        raw_dom_hint = normalize_domain(raw_website or raw.get("domain") or "")
        hit_custom_noise = bool(raw_dom_hint and any(raw_dom_hint == h or raw_dom_hint.endswith("." + h) for h in custom_noise))
        if (from_discovery and cand["noise_filtered"]) or hit_custom_noise or (from_discovery and raw_dom_hint and is_noise_platform_domain(raw_dom_hint)):
            noise_filtered += 1
            continue

        if not cand["website"] and raw_website and not from_discovery:
            cand["website"] = raw_website
            cand["domain"] = normalize_domain(raw_website)
            if not cand["company_name"]:
                cand["company_name"] = cand["domain"]

        if not cand["company_name"] and not cand["domain"]:
            continue

        # 四层过滤第 1 层：命中黑名单/退订直接跳过，标记 suppressed_skipped
        sup_hit = check_suppression_hit(
            profile_id=profile_id,
            domain=cand["domain"],
            emails=[cand["email"]] if cand["email"] else [],
        )
        if sup_hit is not None:
            suppressed_skipped += 1
            skipped_records.append(
                {
                    "company_name": cand["company_name"],
                    "website": cand["website"],
                    "email": cand["email"],
                    "dedup_status": "suppressed_skipped",
                    "reason": sup_hit.get("reason") or "manual_block",
                    "match_value": sup_hit.get("match_value") or "",
                }
            )
            continue

        # 三级主键去重匹配：同时核对 CRM 客户库与线索池
        matched_customer, _ = find_matching_record(cand, existing_customers)
        matched_lead, _ = find_matching_record(cand, existing_leads)
        if matched_lead is None and (cand["domain"] or cand["company_name"]):
            legacy_dup = find_duplicate(profile_id, cand["domain"], normalize_name(cand["company_name"] or cand["domain"]))
            if legacy_dup is not None:
                matched_lead = next((x for x in existing_leads if int(x["id"]) == int(legacy_dup["id"])), None) or get_lead(int(legacy_dup["id"]))

        cust_enriched: list[str] = []
        cust_multi = False
        if matched_customer is not None:
            c_patch, cust_enriched, _ = build_nondestructive_merge_patch(matched_customer, cand, is_customer=True)
            updated_cust = update_customer(
                int(matched_customer["id"]),
                **c_patch,
                add_profile_ids=merge_profile_ids(eff_pid),
            )
            cust_multi = bool(updated_cust.get("multi_source_verified"))
            existing_customers = [updated_cust if int(x["id"]) == int(updated_cust["id"]) else x for x in existing_customers]
            matched_customer = updated_cust

        if matched_lead is not None:
            duplicates += 1
            lid_existing = int(matched_lead["id"])
            prev_pids = set(merge_profile_ids(matched_lead.get("profile_id"), matched_lead.get("profile_ids")))
            l_patch, lead_enriched, l_status = build_nondestructive_merge_patch(matched_lead, cand, is_customer=False)
            new_primary_email = l_patch.pop("_new_primary_email", "")
            prev_enriched = batch_enriched_by_lead.get(lid_existing, [])
            combined_enriched = list(dict.fromkeys(prev_enriched + lead_enriched + cust_enriched))
            if combined_enriched:
                batch_enriched_by_lead[lid_existing] = combined_enriched
            if lid_existing in created_in_batch_ids:
                final_status = "new"
            else:
                final_status = "merged_enriched" if combined_enriched else l_status
            l_patch["dedup_status"] = final_status
            l_patch["enriched_fields"] = combined_enriched
            l_patch["add_profile_ids"] = merge_profile_ids(
                eff_pid,
                matched_customer.get("profile_ids") if matched_customer else None,
            )
            if matched_customer is not None:
                l_patch["matched_customer_id"] = int(matched_customer["id"])
                if cust_multi:
                    l_patch["multi_source_verified"] = 1
                    l_patch["cross_verified"] = 1
            l_patch["source_count"] = max(int(matched_lead.get("source_count") or 1), len(l_patch.get("sources") or []))
            cand_kw = str(cand.get("product_keywords") or "").strip()
            if cand_kw and not str(matched_lead.get("product_keywords") or "").strip():
                l_patch["product_keywords"] = cand_kw
            updated_l = update_lead(lid_existing, **l_patch)
            if new_primary_email:
                stamp = now_iso()
                with get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO contacts (
                            lead_id, full_name, title, email, is_generic, syntax_ok, mx_status,
                            verify_status, verify_reason, verified_at, created_at, workspace_id
                        ) VALUES (?, ?, '补全邮箱', ?, 0, 1, 'unchecked', 'pending_mx', '待校验', ?, ?, 'default')
                        """,
                        (int(updated_l["id"]), cand.get("contact_name") or "", new_primary_email, stamp, stamp),
                    )
                updated_l = get_lead(int(updated_l["id"])) or updated_l
            existing_leads = [updated_l if int(x["id"]) == int(updated_l["id"]) else x for x in existing_leads]
            lid = int(updated_l["id"])
            lead_ids.append(lid)
            if lid not in touched_lead_ids:
                touched_lead_ids.append(lid)
            if eff_pid is not None and eff_pid not in prev_pids and lid not in newly_linked_lead_ids:
                newly_linked_lead_ids.append(lid)
            if final_status == "merged_enriched":
                merged_enriched += 1
            elif final_status != "new":
                duplicate_unchanged += 1
            if updated_l.get("multi_source_verified"):
                multi_verified_count += 1
            continue

        if matched_customer is not None:
            # 命中已有 CRM 客户（此前是通过海关/名录直接建档而无线索池记录）：同步标记去重结果，不重复新建空白客户
            duplicates += 1
            c_status = "merged_enriched" if cust_enriched else "duplicate_unchanged"
            shadow_sources = list(matched_customer.get("sources") or [cand["source_tag"]])
            lead = insert_lead(
                eff_pid,
                {
                    "profile_ids": merge_profile_ids(eff_pid, matched_customer.get("profile_ids")),
                    "company_name": matched_customer.get("company_name") or cand["company_name"],
                    "website": matched_customer.get("website") or cand["website"],
                    "domain": matched_customer.get("domain") or cand["domain"],
                    "country": matched_customer.get("country") or cand["country"],
                    "city": matched_customer.get("city") or cand["city"],
                    "phone": matched_customer.get("phone") or cand["phone"],
                    "address": matched_customer.get("address") or cand["address"],
                    "email": matched_customer.get("email") or cand["email"],
                    "contact_name": matched_customer.get("contact_name") or cand["contact_name"],
                    "rating": cand["rating"],
                    "social_links": matched_customer.get("social_links") or cand["social_links"],
                    "extra_contacts": matched_customer.get("extra_contacts") or [],
                    "sources": shadow_sources,
                    "dedup_status": c_status,
                    "enriched_fields": cust_enriched,
                    "multi_source_verified": bool(matched_customer.get("multi_source_verified")),
                    "low_completeness": bool(matched_customer.get("low_completeness")),
                    "matched_customer_id": int(matched_customer["id"]),
                    "buyer_type": raw.get("buyer_type") or "unknown",
                    "notes": cand["notes"],
                    "source_type": cand["source_type"],
                    "source_name": cand["source_name"] or source_type,
                    "acquisition_channel": cand["acquisition_channel"],
                    "source_tag": cand["source_tag"],
                    "product_keywords": cand["product_keywords"],
                },
                workflow_run_id=workflow_run_id,
            )
            existing_leads.append(lead)
            lid = int(lead["id"])
            if cust_enriched:
                batch_enriched_by_lead[lid] = list(cust_enriched)
            lead_ids.append(lid)
            touched_lead_ids.append(lid)
            if c_status == "merged_enriched":
                merged_enriched += 1
            else:
                duplicate_unchanged += 1
            if lead.get("multi_source_verified"):
                multi_verified_count += 1
            continue

        lead = insert_lead(
            eff_pid,
            {
                "profile_ids": merge_profile_ids(eff_pid),
                "company_name": cand["company_name"] or cand["domain"],
                "website": cand["website"],
                "domain": cand["domain"],
                "country": cand["country"],
                "city": cand["city"],
                "phone": cand["phone"] or raw_phone,
                "address": cand["address"],
                "rating": cand["rating"],
                "email": cand["email"],
                "contact_name": cand["contact_name"],
                "social_links": cand["social_links"],
                "sources": [cand["source_tag"]] if cand["source_tag"] and cand["source_tag"] != "unknown" else [],
                "dedup_status": "new",
                "low_completeness": cand["low_completeness"],
                "buyer_type": raw.get("buyer_type") or "unknown",
                "notes": cand["notes"],
                "source_type": cand["source_type"] or source_type,
                "source_name": cand["source_name"] or source_type,
                "acquisition_channel": raw.get("acquisition_channel") or cand["acquisition_channel"],
                "source_tag": cand["source_tag"],
                "product_keywords": cand["product_keywords"],
            },
            workflow_run_id=workflow_run_id,
        )
        existing_leads.append(lead)
        created += 1
        lid = int(lead["id"])
        created_in_batch_ids.add(lid)
        lead_ids.append(lid)
        touched_lead_ids.append(lid)

    return {
        "created": created,
        "duplicates": duplicates,
        "merged_enriched": merged_enriched,
        "duplicate_unchanged": duplicate_unchanged,
        "suppressed_skipped": suppressed_skipped,
        "noise_filtered": noise_filtered,
        "multi_source_verified": multi_verified_count,
        "lead_ids": lead_ids,
        "touched_lead_ids": touched_lead_ids,
        "newly_linked_lead_ids": newly_linked_lead_ids,
        "skipped_records": skipped_records,
        "input_count": len(rows),
    }


MAX_CSV_CHARS = 512_000
MAX_IMPORT_ROWS = 200


def parse_csv(text: str) -> list[dict[str, Any]]:
    sample = text.lstrip("\ufeff")
    if len(sample) > MAX_CSV_CHARS:
        raise ValueError("CSV 内容过大，请拆成不超过 200 行的文件后再导入")
    reader = csv.DictReader(io.StringIO(sample))
    known_headers = {
        "company_name",
        "name",
        "公司",
        "公司名",
        "公司名称",
        "website",
        "url",
        "官网",
        "网址",
        "country",
        "国家",
        "email",
        "邮箱",
        "phone",
        "电话",
        "city",
        "城市",
        "address",
        "地址",
        "contact_name",
        "联系人",
        "buyer_type",
        "notes",
        "备注",
    }
    raw_fields = [str(f).strip().lower() for f in (reader.fieldnames or []) if f]
    has_known_header = any(f in known_headers for f in raw_fields)
    rows = []
    if has_known_header:
        for row in reader:
            if len(rows) >= MAX_IMPORT_ROWS:
                raise ValueError("一次最多导入 200 条线索")
            mapped = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
            rows.append(
                {
                    "company_name": mapped.get("company_name") or mapped.get("name") or mapped.get("公司") or mapped.get("公司名") or mapped.get("公司名称") or "",
                    "website": mapped.get("website") or mapped.get("url") or mapped.get("官网") or mapped.get("网址") or "",
                    "country": mapped.get("country") or mapped.get("国家") or "",
                    "email": mapped.get("email") or mapped.get("邮箱") or "",
                    "phone": mapped.get("phone") or mapped.get("电话") or "",
                    "city": mapped.get("city") or mapped.get("城市") or "",
                    "address": mapped.get("address") or mapped.get("地址") or "",
                    "contact_name": mapped.get("contact_name") or mapped.get("联系人") or "",
                    "buyer_type": mapped.get("buyer_type") or "",
                    "notes": mapped.get("notes") or mapped.get("备注") or "",
                }
            )
    if rows:
        return rows
    # 无表头时按 URL 列表处理
    plain = []
    for line in sample.splitlines():
        value = line.strip()
        if value and not value.lower().startswith("company"):
            plain.append({"company_name": "", "website": value})
            if len(plain) > MAX_IMPORT_ROWS:
                raise ValueError("一次最多导入 200 条线索")
    return plain


def normalize_keyword_mode(value: Any) -> str:
    if value is None or value == "":
        return "separate"
    if not isinstance(value, str):
        raise ValueError("keyword_mode 只能是 separate 或 combined")
    cleaned = value.strip().lower()
    if cleaned not in {"separate", "combined"}:
        raise ValueError("keyword_mode 只能是 separate 或 combined")
    return cleaned


def normalize_keywords(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[,，;；\n]+", value)
    elif isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("keywords 列表元素必须是字符串")
            parts.append(item)
    else:
        raise ValueError("keywords 参数必须是字符串或字符串列表")
    seen: list[str] = []
    for part in parts:
        text = part.strip()
        if text and text not in seen:
            seen.append(text)
    return seen[:10]


def normalize_countries(countries: Any, target_market: str | None = None) -> list[str]:
    out: list[str] = []
    if countries is None:
        parts = []
    elif isinstance(countries, str):
        parts = re.split(r"[,，;；\n]+", countries)
    elif isinstance(countries, (list, tuple)):
        parts = []
        for item in countries:
            if not isinstance(item, str):
                raise ValueError("countries 列表元素必须是字符串")
            parts.append(item)
    else:
        raise ValueError("countries 参数必须是字符串或字符串列表")
    if target_market is not None:
        if not isinstance(target_market, str):
            raise ValueError("target_market/country 参数必须是字符串")
        if target_market.strip():
            parts.append(target_market.strip())
    for p in parts:
        cleaned = p.strip()
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out[:20]


def normalize_cities(cities: Any, single_city: str | None = None) -> list[str]:
    out: list[str] = []
    if cities is None:
        parts: list[str] = []
    elif isinstance(cities, str):
        parts = re.split(r"[,，;；\n]+", cities)
    elif isinstance(cities, (list, tuple)):
        parts = []
        for item in cities:
            if not isinstance(item, str):
                raise ValueError("cities 列表元素必须是字符串")
            parts.append(item)
    else:
        raise ValueError("cities 参数必须是字符串或字符串列表")
    if single_city is not None:
        if not isinstance(single_city, str):
            raise ValueError("city 参数必须是字符串")
        if single_city.strip():
            parts.append(single_city.strip())
    for p in parts:
        cleaned = " ".join(p.strip().split())
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out[:30]


def build_search_query_with_location(query: str, *, city: str = "", country: str = "") -> str:
    base = " ".join((query or "").strip().split())
    clean_city = " ".join((city or "").strip().split())
    clean_country = " ".join((country or "").strip().split())
    parts = [p for p in [base] if p]
    if clean_city:
        parts.append(clean_city)
    if clean_country and clean_country.lower() != clean_city.lower():
        parts.append(clean_country)
    return " ".join(parts)


DEFAULT_LIMIT_PER_KEYWORD = 20
MAX_LIMIT_PER_KEYWORD = 50
COMBINED_KEYWORD_LIMIT_CAP = 20


def clamp_limit_per_keyword(value: Any, default: int = DEFAULT_LIMIT_PER_KEYWORD) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_LIMIT_PER_KEYWORD, parsed))


def resolve_intake_queries(
    profile: dict[str, Any],
    *,
    keywords_override: list[str] | None = None,
    keyword_mode: str = "separate",
    limit_per_keyword: Any = None,
) -> tuple[str, list[str], int, int]:
    mode = normalize_keyword_mode(keyword_mode)
    clamped = clamp_limit_per_keyword(limit_per_keyword)
    keywords = profile.get("keywords") or {}
    raw_queries: list[str] = list(keywords_override or [])
    for values in ({} if raw_queries else keywords).values():
        if isinstance(values, list):
            raw_queries.extend(str(v) for v in values[:2] if str(v).strip())
        elif values and str(values).strip():
            raw_queries.append(str(values).strip())
        if len(raw_queries) >= 6:
            break
    if not raw_queries:
        for line in profile.get("product_lines") or []:
            name = str(line.get("name") if isinstance(line, dict) else line).strip()
            if name:
                raw_queries.append(name)
            if len(raw_queries) >= 6:
                break
    if not raw_queries:
        fallback = str(profile.get("name") or "").strip()
        if fallback:
            raw_queries.append(fallback)

    dedup_raw: list[str] = []
    for q in raw_queries:
        cleaned_q = str(q).strip()
        if cleaned_q and cleaned_q not in dedup_raw:
            dedup_raw.append(cleaned_q)

    if mode == "combined" and len(dedup_raw) > 1:
        queries = [" ".join(dedup_raw)]
        effective_limit = min(
            COMBINED_KEYWORD_LIMIT_CAP,
            max(clamped, clamped * min(len(dedup_raw), 3)),
        )
    else:
        queries = dedup_raw
        effective_limit = clamped
    return mode, queries, effective_limit, clamped


def plan_intake_calls(
    profile: dict[str, Any] | None = None,
    *,
    keywords_override: list[str] | None = None,
    target_market: str | None = None,
    channel: str | None = None,
    channels: list[str] | None = None,
    countries: list[str] | None = None,
    cities: list[str] | None = None,
    keyword_mode: str = "separate",
    limit_per_keyword: Any = None,
    grid_coverage: bool = False,
) -> dict[str, Any]:
    """Estimate and execution share this planner so request counts stay identical."""
    profile = profile or {}
    mode, queries, effective_limit, clamped = resolve_intake_queries(
        profile,
        keywords_override=keywords_override,
        keyword_mode=keyword_mode,
        limit_per_keyword=limit_per_keyword,
    )
    market_names = normalize_countries(countries, target_market)
    if not market_names:
        for item in (profile.get("target_markets") or [])[:3]:
            if isinstance(item, dict) and item.get("market"):
                market_names.append(str(item["market"]))
            elif item:
                market_names.append(str(item))

    channel_list = [c.strip().lower() for c in (channels or []) if c and str(c).strip()]
    if not channel_list:
        channel_list = [(channel or "").strip().lower()]

    country_slots = list(countries) if (countries and len(countries) > 0) else ([market_names[0]] if market_names else [""])
    norm_cities = normalize_cities(cities)
    city_slots = list(norm_cities) if norm_cities else [""]

    grid_cities: list[dict[str, Any]] = []
    city_subquery_total = 0
    for city_slot in city_slots:
        slots = city_grid_subqueries(city_slot, grid_coverage=bool(grid_coverage and city_slot))
        city_subquery_total += len(slots)
        grid_cities.append(
            {
                "city": city_slot,
                "subqueries": len(slots),
                "major": bool(city_slot and is_major_grid_city(city_slot)),
                "capped": bool(grid_coverage and city_slot and is_major_grid_city(city_slot)),
            }
        )

    calls: list[dict[str, Any]] = []
    for active_channel in channel_list:
        for country_slot in country_slots:
            for city_slot in city_slots:
                for geo in city_grid_subqueries(city_slot, grid_coverage=bool(grid_coverage and city_slot)):
                    for query in queries:
                        calls.append(
                            {
                                "channel": active_channel,
                                "country": country_slot,
                                "city": city_slot,
                                "query": query,
                                "lat": geo.get("lat"),
                                "lon": geo.get("lon"),
                                "quadrant": geo.get("quadrant") or "",
                                "grid": bool(geo.get("grid")),
                            }
                        )

    requests = len(calls)
    max_results = min(MAX_IMPORT_ROWS, requests * max(1, int(effective_limit or 1))) if requests else 0
    return {
        "keyword_mode": mode,
        "keywords": queries,
        "limit_per_keyword": clamped,
        "effective_limit": effective_limit,
        "channels": channel_list,
        "countries": [c for c in country_slots if c],
        "country_slots": country_slots,
        "cities": [c for c in city_slots if c],
        "city_slots": city_slots,
        "calls": calls,
        "requests": requests,
        "max_results": max_results,
        "grid": {
            "enabled": bool(grid_coverage),
            "cap": GRID_SUBQUERY_CAP,
            "cities": grid_cities,
            "total_subqueries": city_subquery_total,
        },
    }


def _search_single_channel_query(
    active_channel: str,
    *,
    query: str,
    country: str,
    city: str = "",
    profile_id: int | None,
    serper_key: str,
    limit: int,
    lat: float | None = None,
    lon: float | None = None,
    quadrant: str = "",
) -> list[dict[str, Any]]:
    search_city = f"{city} {quadrant}".strip() if quadrant else city
    full = build_search_query_with_location(query, city=search_city, country=country)
    if active_channel == "google_search":
        return search_google_serper(full, api_key=serper_key, limit=limit)
    if active_channel == "google_maps":
        return search_google_maps_routed(
            full,
            country=country,
            serper_key=serper_key,
            limit=limit,
            city=city,
            lat=lat,
            lon=lon,
        )
    if active_channel == "google_maps_rpa":
        return search_google_maps_rpa(full, limit=limit)
    if active_channel == "google_search_rpa":
        return search_google_search_rpa(full, limit=limit)
    if active_channel == "osm_overpass":
        osm_kw = build_search_query_with_location(query, city=city, country="")
        return search_osm_overpass(osm_kw, country=country, limit=limit, city=city, lat=lat, lon=lon)
    if active_channel == "customs_import":
        return search_imported_customs_db(
            profile_id,
            keywords=[query],
            countries=[country] if country else None,
            limit=limit * 3,
        )
    if active_channel == "bing":
        try:
            return search_bing_public_web(full, limit=limit)
        except Exception as exc:
            logger.warning("Bing 公开搜索失败 query=%s err=%s", full, exc.__class__.__name__)
            return []
    if active_channel in {"", "web_search", "duckduckgo"}:
        try:
            return search_public_web(full, limit=limit)
        except SearchProviderError:
            raise
        except Exception as exc:
            logger.warning("公开搜索失败 query=%s err=%s", full, exc)
            return []
    raise ChannelConfigError(f"获客渠道未就绪或暂不支持在线检索：{active_channel}")


def intake_from_keywords(
    profile: dict[str, Any],
    limit_per_keyword: int = DEFAULT_LIMIT_PER_KEYWORD,
    keywords_override: list[str] | None = None,
    target_market: str | None = None,
    channel: str | None = None,
    *,
    channels: list[str] | None = None,
    countries: list[str] | None = None,
    cities: list[str] | None = None,
    keyword_mode: str = "separate",
    run_id: str | None = None,
    grid_coverage: bool = False,
) -> list[dict[str, Any]]:
    plan = plan_intake_calls(
        profile,
        keywords_override=keywords_override,
        target_market=target_market,
        channel=channel,
        channels=channels,
        countries=countries,
        cities=cities,
        keyword_mode=keyword_mode,
        limit_per_keyword=limit_per_keyword,
        grid_coverage=grid_coverage,
    )
    channel_list = list(plan["channels"])
    profile_id = int(profile["id"]) if profile.get("id") else None
    serper_key = (
        get_serper_api_key().strip()
        if any(ch in {"google_search", "google_maps"} for ch in channel_list)
        else ""
    )
    effective_limit = int(plan["effective_limit"])
    calls = list(plan["calls"])

    found: list[dict[str, Any]] = []
    seen_per_channel: set[tuple[str, str]] = set()
    total_steps = max(1, len(calls))
    done_steps = 0
    last_progress_key = ""

    if run_id:
        grid = plan["grid"]
        append_run_progress(
            run_id,
            (
                f"检索计划：预计 {plan['requests']} 次数据源请求"
                + (f"，大城市网格每城最多 {grid['cap']} 个子查询" if grid.get("enabled") else "")
            ),
            stage="intake",
            progress_pct=6,
            detail={"requests": plan["requests"], "grid": grid, "limit_per_keyword": plan["limit_per_keyword"]},
        )

    for call in calls:
        active_channel = str(call.get("channel") or "")
        country_slot = str(call.get("country") or "")
        city_slot = str(call.get("city") or "")
        query = str(call.get("query") or "")
        ch_display = active_channel or "web_search"
        loc_label = " / ".join(p for p in (country_slot, city_slot, str(call.get("quadrant") or "")) if p)
        progress_key = f"{ch_display}|{country_slot}|{city_slot}|{call.get('quadrant') or ''}"
        if run_id and progress_key != last_progress_key:
            append_run_progress(
                run_id,
                f"正在检索数据源 [{ch_display}]" + (f" · 地区 [{loc_label}]" if loc_label else ""),
                stage="intake",
                channel=ch_display,
                country=country_slot,
                progress_pct=min(85, int(done_steps / total_steps * 80) + 5),
                found_count=len(found),
                detail={"grid": plan["grid"]},
            )
            last_progress_key = progress_key
        results = _search_single_channel_query(
            active_channel,
            query=query,
            country=country_slot,
            city=city_slot,
            profile_id=profile_id,
            serper_key=serper_key,
            limit=effective_limit,
            lat=call.get("lat"),
            lon=call.get("lon"),
            quadrant=str(call.get("quadrant") or ""),
        )
        done_steps += 1
        if (
            run_id
            and active_channel == "google_maps"
            and any(
                item.get("maps_fallback") == "osm_overpass"
                or "OpenStreetMap" in str(item.get("source_name") or "")
                for item in results
            )
        ):
            append_run_progress(
                run_id,
                "Google Maps 未使用 gosom/付费源，已改用 OpenStreetMap 免费兜底",
                stage="intake",
                channel="google_maps",
                country=country_slot,
                progress_pct=min(85, int(done_steps / total_steps * 80) + 5),
                found_count=len(found),
            )
        for item in results:
            row = dict(item)
            row["_from_discovery"] = True
            if active_channel in {
                "duckduckgo",
                "bing",
                "google_search",
                "google_maps",
                "google_maps_rpa",
                "google_search_rpa",
                "osm_overpass",
                "customs_import",
            }:
                row["acquisition_channel"] = active_channel
            if country_slot and not row.get("country"):
                row["country"] = country_slot
            if city_slot and not row.get("city"):
                row["city"] = city_slot
            domain = row.get("domain") or normalize_domain(row.get("website"))
            base_key = domain or f"name:{normalize_name(row.get('company_name') or '')}:{city_slot.lower()}:{country_slot.lower()}"
            ch_dedup_key = (ch_display, base_key)
            if not base_key or base_key.startswith("name::") or ch_dedup_key in seen_per_channel:
                continue
            seen_per_channel.add(ch_dedup_key)
            row["product_keywords"] = query
            found.append(row)
            if len(found) >= MAX_IMPORT_ROWS:
                break
        if run_id and progress_key == last_progress_key:
            # Keep the previous per-location completion note after the last query of that slot.
            pass
        if len(found) >= MAX_IMPORT_ROWS:
            break
    return found


def _handle_human_intervention(
    run_id: str,
    job_id: int,
    exc: HumanInterventionRequired,
    *,
    profile_id: int,
    partial_imported: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from ..robot import trigger_human_intervention

    intervention = trigger_human_intervention(
        kind=exc.kind,
        title=exc.title,
        detail=exc.detail,
        run_id=run_id,
        channel=exc.channel,
    )
    append_run_progress(
        run_id,
        f"需人工介入（{exc.channel}）：{exc.title}",
        stage="intake",
        channel=exc.channel,
        progress_pct=int((get_run(run_id) or {}).get("progress_pct") or 30),
        found_count=int((partial_imported or {}).get("input_count") or 0),
        level="warn",
        detail={"intervention_id": intervention.get("id"), "kind": exc.kind, "detail": exc.detail},
        needs_human_intervention=True,
    )
    transition_job(
        job_id,
        "needs_review",
        detail={"needs_human_intervention": True, "intervention_id": intervention.get("id")},
    )
    stats = collect_stats(profile_id, partial_imported, 0, workflow_run_id=run_id)
    update_run(
        run_id,
        status="needs_human_intervention",
        needs_human_intervention=True,
        intervention_id=intervention.get("id"),
        stats=stats,
        error_message=str(exc),
    )
    return {
        "status": "needs_human_intervention",
        "needs_human_intervention": True,
        "intervention": intervention,
        "intervention_id": intervention.get("id"),
        "run": get_run(run_id),
        "run_id": run_id,
        "stats": stats,
        "imported": partial_imported or {"created": 0, "duplicates": 0, "lead_ids": [], "input_count": 0},
        "lead_ids": (partial_imported or {}).get("lead_ids") or [],
        "auto_send": False,
    }


def run_pipeline(
    profile_id: int,
    *,
    rows: list[dict[str, Any]] | None = None,
    use_keyword_search: bool = False,
    resume_run_id: str | None = None,
    fetch_fn: FetchFn | None = None,
    check_mx: bool = True,
    keywords: list[str] | None = None,
    keyword_mode: str = "separate",
    target_market: str | None = None,
    channel: str | None = None,
    channels: list[str] | None = None,
    countries: list[str] | None = None,
    cities: list[str] | None = None,
    template_id: int | None = None,
    collect_only: bool = False,
    limit_per_keyword: int | None = None,
    grid_coverage: bool = False,
) -> dict[str, Any]:
    profile = get_profile(profile_id)
    if profile is None:
        raise ValueError("档案不存在")
    if template_id is not None:
        from .outreach_templates import get_outreach_template

        if get_outreach_template(int(template_id)) is None:
            raise LookupError("开发信模板不存在")
    mode = normalize_keyword_mode(keyword_mode)
    clamped_limit = clamp_limit_per_keyword(limit_per_keyword)
    fetch = fetch_fn or fetch_url
    norm_countries = normalize_countries(countries, target_market)
    norm_cities = normalize_cities(cities)
    eff_channels = list(channels or ([channel] if channel else []))
    search_plan = plan_intake_calls(
        profile,
        keywords_override=keywords,
        target_market=target_market,
        channel=channel,
        channels=channels,
        countries=norm_countries or None,
        cities=norm_cities or None,
        keyword_mode=mode,
        limit_per_keyword=clamped_limit,
        grid_coverage=grid_coverage,
    )
    if resume_run_id:
        run = get_run(resume_run_id)
        if run is None:
            raise ValueError("流水线任务不存在")
        run_id = resume_run_id
    else:
        run = create_run(
            profile_id,
            channels=eff_channels or ["web_search"],
            countries=norm_countries,
            cities=norm_cities,
            keywords=list(keywords or []),
            keyword_mode=mode,
        )
        run_id = run["run_id"]
    update_run(run_id, status="running")
    append_run_progress(
        run_id,
        "启动多源获客与清洗全链路任务",
        stage="intake",
        progress_pct=5,
    )
    intake_job = create_contract_job(
        node="sourcing",
        profile_id=profile_id,
        workflow_run_id=run_id,
        role_id="intake_clerk",
        step_stage="intake",
        executor_type="browser_rpa",
        input_json={
            "use_keyword_search": bool(use_keyword_search or keywords),
            "keywords": list(keywords or []),
            "keyword_mode": mode,
            "row_count": len(rows or []),
            "channels": eff_channels,
            "countries": norm_countries,
            "cities": norm_cities,
            "limit_per_keyword": clamped_limit,
            "grid_coverage": bool(grid_coverage),
            "grid": search_plan.get("grid"),
            "requests": search_plan.get("requests"),
            "collect_only": bool(collect_only),
        },
    )
    transition_job(intake_job["id"], "running")
    imported: dict[str, Any] = {"created": 0, "duplicates": 0, "lead_ids": [], "input_count": 0}
    try:
        incoming = list(rows or [])
        if (use_keyword_search or keywords) and not resume_run_id:
            incoming.extend(
                intake_from_keywords(
                    profile,
                    limit_per_keyword=clamped_limit,
                    keywords_override=keywords,
                    target_market=target_market,
                    channel=channel,
                    channels=channels,
                    countries=norm_countries or None,
                    cities=norm_cities or None,
                    keyword_mode=mode,
                    run_id=run_id,
                    grid_coverage=grid_coverage,
                )
            )
        if incoming:
            imported = import_rows(profile_id, incoming, workflow_run_id=run_id, source_type="pipeline")
            if not resume_run_id:
                for nl_id in imported.get("newly_linked_lead_ids") or []:
                    nl_lead = get_lead(int(nl_id))
                    if nl_lead and nl_lead.get("status") != "suppressed" and nl_lead.get("pipeline_status") != "suppressed":
                        update_lead(
                            int(nl_id),
                            workflow_run_id=run_id,
                            pipeline_status="queued",
                            last_completed_stage="intake",
                            fail_reason=None,
                        )
        intake_job = transition_job(
            intake_job["id"],
            "completed",
            artifacts={"imported": imported, "engine": "deterministic+public_fetch"},
        )
    except HumanInterventionRequired as exc:
        return _handle_human_intervention(run_id, int(intake_job["id"]), exc, profile_id=profile_id, partial_imported=imported)
    except Exception as exc:
        transition_job(intake_job["id"], "failed", error_message=str(exc))
        update_run(run_id, status="failed", error_message=str(exc))
        append_run_progress(run_id, f"任务异常终止：{exc}", stage="intake", level="error", progress_pct=100)
        raise

    if collect_only:
        stats = collect_stats(profile_id, imported, 0, workflow_run_id=run_id)
        stats["grid"] = search_plan.get("grid")
        stats["requests"] = search_plan.get("requests")
        stats["limit_per_keyword"] = clamped_limit
        stats["auto_send"] = False
        update_run(run_id, status="collected", progress_pct=100, stats=stats)
        append_run_progress(
            run_id,
            f"搜集完成：新增 {imported.get('created', 0)} 条，补全 {imported.get('merged_enriched', 0)} 条（仅搜集，未清洗评分）",
            stage="intake",
            progress_pct=100,
            found_count=int(imported.get("input_count") or 0),
            detail={"grid": search_plan.get("grid"), "collect_only": True, "auto_send": False},
        )
        return {
            "run": get_run(run_id),
            "stats": stats,
            "imported": imported,
            "lead_ids": imported.get("lead_ids") or [],
            "auto_send": False,
        }

    leads = list_leads(profile_id)
    if resume_run_id:
        leads = [
            lead
            for lead in leads
            if lead.get("workflow_run_id") == run_id
            and (
                lead.get("pipeline_status") in {"failed", "queued", "running"}
                or (
                    lead.get("last_completed_stage") not in {"review", "deliver"}
                    and lead.get("pipeline_status") not in {"needs_review", "approved", "rejected", "completed"}
                )
            )
        ]
    else:
        leads = [
            lead
            for lead in leads
            if (
                lead.get("workflow_run_id") == run_id
                and (
                    lead.get("pipeline_status") in {"queued", "failed", "running", None, ""}
                    or lead.get("last_completed_stage") in {None, "", "intake"}
                )
            )
            or (
                lead.get("workflow_run_id") in {None, ""}
                and (lead.get("pipeline_status") or "queued") in {"queued", ""}
                and lead.get("last_completed_stage") in {None, "", "intake"}
            )
        ]

    isolated_failures = 0
    intake_job_id = int(intake_job["id"])
    for lead in leads:
        try:
            process_lead(
                lead["id"],
                profile,
                run_id,
                fetch,
                check_mx=check_mx,
                upstream_job_id=intake_job_id,
                template_id=template_id,
            )
        except Exception as exc:
            isolated_failures += 1
            logger.exception("线索处理失败 lead_id=%s", lead["id"])
            update_lead(
                lead["id"],
                pipeline_status="failed",
                fail_reason=str(exc)[:500],
                status="failed",
            )

    stats = collect_stats(profile_id, imported, isolated_failures, workflow_run_id=run_id)
    stats["grid"] = search_plan.get("grid")
    stats["requests"] = search_plan.get("requests")
    stats["limit_per_keyword"] = clamped_limit
    update_run(run_id, status="needs_review", progress_pct=100, stats=stats)
    append_run_progress(
        run_id,
        f"全链路完成：新增 {imported.get('created', 0)} 条，补全 {imported.get('merged_enriched', 0)} 条，待确认草稿 {stats.get('needs_review', 0)} 封（零自动发信）",
        stage="deliver",
        progress_pct=100,
        found_count=int(stats.get("lead_count") or 0),
        detail={"grid": search_plan.get("grid")},
    )
    return {"run": get_run(run_id), "stats": stats, "imported": imported}


_PIPELINE_INTAKE_STAGES = {None, "", "intake"}
_PIPELINE_SCORED_STAGES = {"research", "execute", "review", "deliver"}


def lifecycle_after_pipeline(lead: dict[str, Any]) -> str:
    """Map pipeline outcome onto lead lifecycle_status.

    Draft human-gate pipeline_status=needs_review is not lead lifecycle needs_review.
    Never overwrite promoted.
    """
    current = str(lead.get("lifecycle_status") or "raw")
    if current == "promoted":
        return "promoted"
    status = str(lead.get("status") or "")
    flag = str(lead.get("exclusion_flag") or "none")
    if (
        status in {"excluded", "suppressed"}
        or str(lead.get("tier") or "") == "excluded"
        or flag not in {"none", "", "b2c_only"}
        or str(lead.get("pipeline_status") or "") == "suppressed"
    ):
        return "rejected"
    if str(lead.get("peer_review_status") or "") == "pending" or str(lead.get("business_role") or "") == "peer_suspected":
        return "needs_review"
    stage = lead.get("last_completed_stage")
    if stage in _PIPELINE_INTAKE_STAGES:
        return current if current else "raw"
    scored = lead.get("score") is not None or str(lead.get("tier") or "") in {"A", "B", "C"}
    if stage in _PIPELINE_SCORED_STAGES or scored:
        return "ready"
    return current if current else "raw"


def _sync_pipeline_lifecycle(lead_id: int) -> dict[str, Any]:
    lead = get_lead(lead_id) or {}
    next_lc = lifecycle_after_pipeline(lead)
    if next_lc != str(lead.get("lifecycle_status") or "raw"):
        return update_lead(lead_id, lifecycle_status=next_lc)
    return lead


def process_lead(
    lead_id: int,
    profile: dict[str, Any],
    run_id: str,
    fetch: FetchFn,
    *,
    check_mx: bool = True,
    upstream_job_id: int | None = None,
    stop_after: str | None = None,
    template_id: int | None = None,
) -> dict[str, Any]:
    lead = get_lead(lead_id)
    if lead is None:
        raise ValueError("线索不存在")
    update_lead(lead_id, pipeline_status="running", workflow_run_id=run_id, fail_reason=None)
    stage = lead.get("last_completed_stage") or "intake"
    last_job_id = upstream_job_id or _latest_job_id(run_id, lead_id) or _latest_job_id(run_id, None, "intake")

    if stage in {None, "", "intake"}:
        plan_job = _stage_job(
            profile["id"],
            lead_id,
            run_id,
            "cleaning",
            "plan_clerk",
            "plan",
            "browser_rpa",
            upstream_job_id=last_job_id,
        )
        try:
            lead = _run_plan(lead, profile, fetch, check_mx=check_mx)
            plan_job = transition_job(plan_job["id"], "completed", artifacts={"lead_id": lead_id, "exclusion": lead.get("exclusion_flag")})
            last_job_id = int(plan_job["id"])
        except Exception as exc:
            transition_job(plan_job["id"], "failed", error_message=str(exc))
            raise
        stage = "plan"
        if stop_after == "plan":
            update_lead(lead_id, pipeline_status="queued")
            return _sync_pipeline_lifecycle(lead_id)

    if stage == "plan":
        exec_job = _stage_job(
            profile["id"],
            lead_id,
            run_id,
            "research",
            "research_writer",
            "execute",
            "api_ai",
            upstream_job_id=last_job_id or _latest_job_id(run_id, lead_id, "plan"),
        )
        try:
            lead = _run_execute(lead, profile, fetch, with_drafts=stop_after != "research", template_id=template_id)
            exec_job = transition_job(exec_job["id"], "completed", artifacts={"lead_id": lead_id, "score": lead.get("score"), "tier": lead.get("tier")})
            last_job_id = int(exec_job["id"])
        except Exception as exc:
            transition_job(exec_job["id"], "failed", error_message=str(exc))
            raise
        stage = "research" if stop_after == "research" and lead.get("last_completed_stage") == "research" else "execute"

    if stage == "research":
        if stop_after == "research":
            update_lead(lead_id, pipeline_status="queued")
            return _sync_pipeline_lifecycle(lead_id)
        draft_job = _stage_job(
            profile["id"],
            lead_id,
            run_id,
            "research",
            "research_writer",
            "execute",
            "api_ai",
            upstream_job_id=last_job_id or _latest_job_id(run_id, lead_id, "plan"),
        )
        try:
            lead = _run_drafts(lead, profile, template_id=template_id)
            draft_job = transition_job(draft_job["id"], "completed", artifacts={"lead_id": lead_id, "step": "draft"})
            last_job_id = int(draft_job["id"])
        except Exception as exc:
            transition_job(draft_job["id"], "failed", error_message=str(exc))
            raise
        stage = "execute"

    lead = get_lead(lead_id) or lead
    if lead.get("status") == "suppressed" or lead.get("pipeline_status") == "suppressed":
        return _sync_pipeline_lifecycle(lead_id)

    if stop_after == "research" and stage != "research":
        return _sync_pipeline_lifecycle(lead_id)

    if collect_veto(lead, profile):
        veto = collect_veto(lead, profile) or {}
        update_lead(
            lead_id,
            pipeline_status="completed",
            last_completed_stage="execute",
            status="excluded",
            tier="excluded",
            exclusion_flag=veto.get("flag") or lead.get("exclusion_flag"),
            exclusion_reason=veto.get("reason") or lead.get("exclusion_reason"),
            veto_reason=veto.get("reason") or "",
        )
        return _sync_pipeline_lifecycle(lead_id)

    if stage == "execute":
        review_job = _stage_job(
            profile["id"],
            lead_id,
            run_id,
            "review",
            "reviewer",
            "review",
            "api_ai",
            requires_human_gate=True,
            upstream_job_id=last_job_id or _latest_job_id(run_id, lead_id, "execute"),
        )
        try:
            result = _run_review(lead_id, profile)
            review_job = transition_job(
                review_job["id"],
                "needs_review",
                artifacts={"lead_id": lead_id},
                review_result=result,
                requires_human_gate=True,
            )
            last_job_id = int(review_job["id"])
        except Exception as exc:
            transition_job(review_job["id"], "failed", error_message=str(exc))
            raise
        deliver_job = _stage_job(
            profile["id"],
            lead_id,
            run_id,
            "deliver",
            "human_reviewer",
            "deliver",
            "api_ai",
            requires_human_gate=True,
            upstream_job_id=last_job_id,
        )
        transition_job(
            deliver_job["id"],
            "needs_review",
            artifacts={"lead_id": lead_id, "gate": "human_confirm"},
            review_result=result,
            requires_human_gate=True,
        )
    return _sync_pipeline_lifecycle(lead_id)


def resume_pipeline(run_id: str, fetch_fn: FetchFn | None = None, check_mx: bool = True) -> dict[str, Any]:
    run = get_run(run_id)
    if run is None:
        raise ValueError("流水线任务不存在")
    return run_pipeline(
        int(run["profile_id"]),
        resume_run_id=run_id,
        fetch_fn=fetch_fn,
        check_mx=check_mx,
    )


def _stage_job(
    profile_id: int,
    lead_id: int,
    run_id: str,
    node: str,
    role_id: str,
    stage: str,
    executor: str,
    requires_human_gate: bool = False,
    upstream_job_id: int | None = None,
) -> dict[str, Any]:
    job = create_contract_job(
        node=node,
        profile_id=profile_id,
        lead_id=lead_id,
        workflow_run_id=run_id,
        upstream_job_id=upstream_job_id,
        role_id=role_id,
        step_stage=stage,
        executor_type=executor,
        requires_human_gate=requires_human_gate,
    )
    return transition_job(job["id"], "running")


def _latest_job_id(run_id: str, lead_id: int | None, stage: str | None = None) -> int | None:
    sql = "SELECT id FROM ai_jobs WHERE workflow_run_id = ?"
    params: list[Any] = [run_id]
    if lead_id is None:
        sql += " AND lead_id IS NULL"
    else:
        sql += " AND lead_id = ?"
        params.append(lead_id)
    if stage:
        sql += " AND step_stage = ?"
        params.append(stage)
    sql += " ORDER BY id DESC LIMIT 1"
    with get_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    return int(row["id"]) if row else None


def _run_plan(lead: dict[str, Any], profile: dict[str, Any], fetch: FetchFn, check_mx: bool) -> dict[str, Any]:
    page = _fetch_public_pages(lead, fetch)
    classified = classify_lead({**lead, **page, "html": page.get("html"), "pages": page.get("pages")}, profile)
    role = classify_role({**lead, **page}, profile, page.get("pages") or [])
    flag = classified["flag"]
    reason = classified["reason"]
    peer_review_status = ""
    if role["business_role"] == "peer_confirmed" and flag in {"none", ""}:
        flag = "peer_confirmed"
        reason = role.get("role_reason") or "确认同行"
    elif role["business_role"] == "peer_suspected" and flag in {"none", "", "b2c_only"}:
        peer_review_status = "pending"
        if flag in {"none", ""}:
            reason = role.get("role_reason") or "疑似同行，待人工复核"
    contacts = []
    lead_domain = normalize_domain(lead.get("website") or lead.get("domain") or "")
    extracted = list(page.get("emails") or [])
    sources = page.get("email_sources") or {}
    same_domain = [
        email
        for email in extracted
        if lead_domain and (email.endswith("@" + lead_domain) or email.split("@")[-1].endswith("." + lead_domain))
    ]
    free_mail = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "qq.com", "163.com", "126.com"}
    chosen = same_domain or [email for email in extracted if email.split("@")[-1].lower() not in free_mail]
    for email in chosen:
        verified = verify_email(
            email,
            check_mx=check_mx,
            website=lead.get("website") or "",
            source_url=sources.get(email) or page.get("url") or lead.get("website") or "",
        )
        email_domain = email.split("@", 1)[-1].lower()
        if lead_domain and email_domain != lead_domain and not email_domain.endswith("." + lead_domain):
            verified["verify_status"] = "caution"
            verified["reason"] = (verified.get("reason") or "") + "；邮箱域名与官网不一致，需人工核对"
        contacts.append(verified)
    contacts.sort(
        key=lambda item: (
            0 if item.get("role_type") == "purchasing" else 1,
            0 if lead_domain and str(item.get("email") or "").endswith("@" + lead_domain) else 1,
            0 if item.get("role_type") == "personal" else 1,
        )
    )
    if not contacts:
        contacts = [
            {
                "email": None,
                "syntax_ok": 0,
                "mx_status": "unchecked",
                "is_generic": 0,
                "verify_status": "not_found",
                "reason": "官网公开页面未发现可提取邮箱",
            }
        ]
    replace_contacts(int(lead["id"]), contacts)
    role_fields = {
        "site_status": classified.get("site_status") or ("dead" if not page.get("ok") else "alive"),
        "source_type": classified.get("source_type") or "company",
        "business_role": role.get("business_role"),
        "role_confidence": role.get("role_confidence"),
        "demand_hits": role.get("demand_hits") or [],
        "supply_hits": role.get("supply_hits") or [],
        "role_evidence": role.get("role_evidence") or [],
        "pages": page.get("pages") or [],
        "peer_review_status": peer_review_status,
        "role_reason": role.get("role_reason") or "",
    }
    if not page.get("ok"):
        update_lead(
            int(lead["id"]),
            website_title=page.get("title") or "",
            website_excerpt=page.get("excerpt") or "",
            exclusion_flag=classified["flag"] if classified.get("flag") not in {None, "", "none"} else "dead_site",
            exclusion_reason=classified["reason"] or (page.get("error") or "官网抓取失败"),
            last_completed_stage="intake",
            pipeline_status="failed",
            fail_reason=(page.get("error") or "官网抓取失败").splitlines()[0][:300],
            status="failed",
            **role_fields,
        )
        raise RuntimeError((page.get("error") or "官网抓取失败").splitlines()[0][:300])
    return update_lead(
        int(lead["id"]),
        website_title=page.get("title") or "",
        website_excerpt=page.get("excerpt") or "",
        exclusion_flag=flag,
        exclusion_reason=reason,
        last_completed_stage="plan",
        pipeline_status="running",
        fail_reason=None,
        **role_fields,
    )


def _run_execute(
    lead: dict[str, Any],
    profile: dict[str, Any],
    fetch: FetchFn,
    with_drafts: bool = True,
    *,
    template_id: int | None = None,
) -> dict[str, Any]:
    page = {
        "url": lead.get("website"),
        "title": lead.get("website_title") or "",
        "excerpt": lead.get("website_excerpt") or "",
        "description": lead.get("website_excerpt") or "",
        "text": lead.get("website_excerpt") or "",
        "emails": [],
        "pages": lead.get("pages") or [],
    }
    if lead.get("pages"):
        merged_text = " ".join(str(item.get("text") or "") for item in lead.get("pages") or [])
        if merged_text:
            page["text"] = merged_text[:8000]
            page["excerpt"] = page.get("excerpt") or merged_text[:800]
    if not page["excerpt"] and lead.get("website"):
        fetched = _fetch_public_pages(lead, fetch)
        page.update(fetched)
        update_lead(
            int(lead["id"]),
            website_title=page.get("title") or lead.get("website_title"),
            website_excerpt=page.get("excerpt") or lead.get("website_excerpt"),
            pages=page.get("pages") or lead.get("pages") or [],
        )
    from ..followups.suppression import apply_suppression_for_lead

    if apply_suppression_for_lead(int(lead["id"])):
        return update_lead(
            int(lead["id"]),
            last_completed_stage="execute",
            pipeline_status="suppressed",
            status="suppressed",
        )
    research = research_and_score(lead, profile, page)
    generated_by = "rules"
    if llm_available():
        try:
            model = complete_json(research_prompt(lead, profile, page))
            research = _merge_research(research, model, page)
            generated_by = "api_ai"
        except Exception as exc:
            logger.warning("背调模型失败，回退规则引擎 lead=%s err=%s", lead.get("id"), exc)
            research["match_reason"] = (research.get("match_reason") or "") + f" 模型失败已回退规则引擎：{exc}"
    research = apply_final_veto(lead, research, profile)
    if research.get("tier") == "excluded":
        save_research(int(lead["id"]), research, generated_by)
        return update_lead(
            int(lead["id"]),
            exclusion_flag=research.get("veto_flag") or lead.get("exclusion_flag") or "none",
            exclusion_reason=research.get("veto_reason") or lead.get("exclusion_reason") or "",
            veto_reason=research.get("veto_reason") or "",
            score=research.get("score"),
            tier="excluded",
            tier_auto="excluded",
            last_completed_stage="execute",
            pipeline_status="completed",
            status="excluded",
        )
    save_research(int(lead["id"]), research, generated_by)
    if not with_drafts:
        return update_lead(
            int(lead["id"]),
            score=research.get("score"),
            tier=research.get("tier") or "C",
            tier_auto=research.get("tier") or "C",
            last_completed_stage="research",
            pipeline_status="running",
        )
    return _finish_drafts(lead, profile, research, generated_by, template_id=template_id)


def _run_drafts(
    lead: dict[str, Any],
    profile: dict[str, Any],
    *,
    template_id: int | None = None,
) -> dict[str, Any]:
    card = lead.get("research") or {}
    hooks = card.get("hook_candidates") or []
    research = {
        **card,
        "hook": hooks[0] if hooks else None,
        "tier": lead.get("tier") or "C",
        "score": lead.get("score"),
    }
    return _finish_drafts(lead, profile, research, card.get("generated_by") or "rules", template_id=template_id)


def _finish_drafts(
    lead: dict[str, Any],
    profile: dict[str, Any],
    research: dict[str, Any],
    generated_by: str,
    *,
    template_id: int | None = None,
) -> dict[str, Any]:
    draft = build_drafts(lead, profile, research, template_id=template_id)
    if template_id is None and llm_available():
        try:
            model_draft = complete_json(outreach_prompt(lead, profile, research))
            draft = _merge_draft(draft, model_draft)
            generated_by = "api_ai"
        except Exception as exc:
            logger.warning("开发信模型失败，回退规则引擎 lead=%s err=%s", lead.get("id"), exc)
    draft, followup_note = _ensure_followups_match_profile(draft, lead, profile, research)
    research["followup_check"] = followup_note or "跟进信与当前产品档案一致"
    if followup_note:
        research["match_reason"] = ((research.get("match_reason") or "") + " " + followup_note).strip()
    save_research(int(lead["id"]), research, generated_by)
    if conflict_hits(" ".join([draft.get("subject") or "", draft.get("body_en") or "", draft.get("body_zh") or ""]), profile):
        fallback = build_drafts(lead, profile, research)
        fallback["template_id"] = draft.get("template_id")
        draft = fallback
        generated_by = "rules"
    contacts = [c for c in list_contacts(int(lead["id"])) if c.get("email")]
    contact_id = contacts[0]["id"] if contacts else None
    save_drafts(int(lead["id"]), contact_id, draft, generated_by)
    return update_lead(
        int(lead["id"]),
        score=research.get("score"),
        tier=research.get("tier") or "C",
        tier_auto=research.get("tier") or "C",
        last_completed_stage="execute",
        pipeline_status="running",
    )


def _review_payload(lead: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
    drafts = list_drafts(int(lead["id"]))
    first = next((d for d in drafts if int(d.get("round") or 0) == 0), None)
    if first is None:
        raise ValueError("缺少开发信草稿，无法初审")
    contacts = [c for c in list_contacts(int(lead["id"])) if c.get("email")]
    research = lead.get("research") or {}
    hook = research.get("hook") or ((research.get("hook_candidates") or [None])[0])
    research_payload = {
        "summary": research.get("summary"),
        "match_reason": research.get("match_reason"),
        "tier": lead.get("tier"),
        "hook": hook,
    }
    return first, contacts[0] if contacts else None, research_payload


def refresh_review(lead_id: int, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    lead = get_lead(lead_id)
    if lead is None:
        raise ValueError("线索不存在")
    if profile is None and lead.get("profile_id"):
        profile = get_profile(int(lead["profile_id"]))
    first, contact, research_payload = _review_payload(lead)
    engine = "rules"
    model_note = ""
    model_payload: dict[str, Any] | None = None
    if llm_available():
        try:
            model_payload = complete_json(review_prompt(lead, first, research_payload))
            engine = "api_ai"
        except Exception as exc:
            logger.warning("模型初审失败，回退规则初审 lead=%s err=%s", lead_id, exc)
            model_note = f"模型初审失败，已回退规则初审：{exc}"
    result = review_draft(
        lead=lead,
        draft=first,
        research=research_payload,
        contact=contact,
        profile=profile,
        review_engine=engine,
    )
    if model_payload is not None:
        result = _merge_model_review(result, model_payload)
    if model_note:
        result["summary"] = f"{result['summary']}。{model_note}"
        result["review_engine"] = "rules"
        result["review_label"] = "规则初审"
    update_draft(
        int(first["id"]),
        review_result_json=result,
        requires_human_gate=1,
        check_result_json=result,
    )
    return result


_REVIEW_RANK = {"pass": 0, "flag": 1, "block": 2}


def _merge_model_review(rules: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    merged = dict(rules)
    decision = str(model.get("decision") or "").strip().lower()
    if decision not in _REVIEW_RANK:
        merged["summary"] = f"{rules.get('summary') or ''}。模型初审返回无效，已保留规则结论".strip("。")
        merged["review_engine"] = "rules"
        merged["review_label"] = "规则初审"
        return merged
    flags = list(rules.get("flags") or [])
    flags.append(
        {
            "code": "model_review",
            "label": "模型初审意见",
            "detail": str(model.get("summary") or decision),
        }
    )
    for item in model.get("flags") or []:
        if isinstance(item, dict) and (item.get("code") or item.get("label")):
            flags.append(
                {
                    "code": str(item.get("code") or "model_flag"),
                    "label": str(item.get("label") or item.get("code") or "模型标记"),
                    "detail": str(item.get("detail") or ""),
                }
            )
    rules_decision = str(rules.get("decision") or "flag")
    stricter = decision if _REVIEW_RANK[decision] > _REVIEW_RANK.get(rules_decision, 1) else rules_decision
    merged["flags"] = flags
    merged["decision"] = stricter
    merged["review_status"] = stricter
    merged["blocked"] = stricter == "block"
    merged["review_engine"] = "api_ai"
    merged["review_label"] = "AI 模型初审"
    merged["model_review"] = {
        "decision": decision,
        "summary": model.get("summary"),
        "flags": model.get("flags") or [],
    }
    if model.get("summary"):
        merged["summary"] = f"{rules.get('summary') or '初审完成'}；模型意见：{model.get('summary')}"
    return merged


def _run_review(lead_id: int, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    result = refresh_review(lead_id, profile)
    lead = get_lead(lead_id)
    assert lead is not None
    drafts = list_drafts(lead_id)
    first = next((d for d in drafts if int(d.get("round") or 0) == 0), None)
    if first is None:
        raise ValueError("缺少开发信草稿，无法初审")
    update_draft(
        int(first["id"]),
        review_result_json=result,
        requires_human_gate=1,
        status="needs_review",
        check_result_json=result,
    )
    for draft in drafts:
        if int(draft["id"]) != int(first["id"]):
            update_draft(int(draft["id"]), requires_human_gate=1, status="needs_review")
    update_lead(
        lead_id,
        last_completed_stage="review",
        pipeline_status="needs_review",
        status="needs_review",
    )
    _sync_pipeline_lifecycle(lead_id)
    return result


def _fetch_public_pages(lead: dict[str, Any], fetch: FetchFn) -> dict[str, Any]:
    website = lead.get("website") or ""
    if not website:
        return {"ok": False, "error": "缺少官网 URL", "emails": [], "title": "", "excerpt": "", "pages": []}
    delay = 0.0 if fetch is not fetch_url else None
    return crawl_site(website, fetch=fetch, delay_seconds=delay)


def apply_research_backfill(lead_id: int, model: dict[str, Any]) -> dict[str, Any]:
    """模式 A 回填：合并模型结果后再执行一票否决。"""
    lead = get_lead(lead_id)
    if lead is None:
        raise ValueError("线索不存在")
    profile = get_profile(int(lead["profile_id"])) if lead.get("profile_id") else {}
    page = {
        "url": lead.get("website"),
        "title": lead.get("website_title") or "",
        "excerpt": lead.get("website_excerpt") or "",
        "description": lead.get("website_excerpt") or "",
        "text": lead.get("website_excerpt") or "",
    }
    base = lead.get("research") or research_and_score(lead, profile or {}, page)
    merged = _merge_research(dict(base), model, page)
    merged = apply_final_veto(lead, merged, profile or {})
    save_research(lead_id, merged, "web_ai")
    fields = {
        "score": merged.get("score"),
        "tier": merged.get("tier") or "C",
        "tier_auto": merged.get("tier") or "C",
    }
    if merged.get("tier") == "excluded":
        fields.update(
            {
                "status": "excluded",
                "exclusion_flag": merged.get("veto_flag") or lead.get("exclusion_flag"),
                "exclusion_reason": merged.get("veto_reason") or lead.get("exclusion_reason"),
                "veto_reason": merged.get("veto_reason") or "",
            }
        )
    update_lead(lead_id, **fields)
    return _sync_pipeline_lifecycle(lead_id)


def _merge_research(base: dict[str, Any], model: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key in ("summary", "main_business", "sells_similar_products", "match_reason"):
        if model.get(key):
            merged[key] = model[key]
    if isinstance(model.get("score"), (int, float)):
        merged["score"] = max(0, min(100, int(model["score"])))
    if model.get("tier") in {"A", "B", "C", "excluded"}:
        merged["tier"] = model["tier"]
    if isinstance(model.get("facts"), list) and model["facts"]:
        merged["facts"] = model["facts"]
    if isinstance(model.get("hook"), dict) and model["hook"].get("text"):
        merged["hook"] = model["hook"]
    if not merged.get("facts"):
        merged["facts"] = base.get("facts")
    if not (merged.get("hook") or {}).get("source_url"):
        merged["hook"] = base.get("hook")
    merged.setdefault("hook", {"text": page.get("title") or "", "source_url": page.get("url") or ""})
    merged["purchase_signals"] = list(base.get("purchase_signals") or [])
    merged["purchase_signal_score"] = int(base.get("purchase_signal_score") or 0)
    return merged


def _merge_draft(base: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key in ("subject", "body_en", "body_zh", "hook_text", "hook_source_url"):
        if model.get(key):
            merged[key] = model[key]
    if isinstance(model.get("follow_ups"), list) and len(model["follow_ups"]) >= 3:
        normalized = _normalize_follow_ups(model["follow_ups"])
        merged["follow_ups"] = normalized if normalized else base.get("follow_ups")
    return merged


def _normalize_follow_ups(items: list[Any]) -> list[dict[str, Any]]:
    offsets = {1: 3, 2: 7, 3: 14}
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(items[:3], start=1):
        if not isinstance(item, dict):
            return []
        row = dict(item)
        try:
            round_no = int(row.get("round"))
        except (TypeError, ValueError):
            round_no = index
        if round_no not in {1, 2, 3}:
            round_no = index
        row["round"] = round_no
        try:
            offset = int(row.get("offset_days"))
        except (TypeError, ValueError):
            offset = offsets[round_no]
        row["offset_days"] = offset or offsets[round_no]
        normalized.append(row)
    rounds = [int(item["round"]) for item in normalized]
    if sorted(rounds) != [1, 2, 3]:
        for index, item in enumerate(normalized, start=1):
            item["round"] = index
            item["offset_days"] = offsets[index]
    return normalized


def _followup_blob(item: dict[str, Any]) -> str:
    return " ".join(
        [
            str(item.get("subject") or ""),
            str(item.get("body_en") or ""),
            str(item.get("body_zh") or ""),
        ]
    )


def _followups_match_profile(draft: dict[str, Any], profile: dict[str, Any]) -> tuple[bool, str]:
    follow_ups = list(draft.get("follow_ups") or [])
    if len(follow_ups) < 3:
        return False, "回退模板：模型跟进信不足 3 封"
    product = product_label(profile).lower()
    terms = followup_product_match_terms(profile)
    mentioned_product = False
    for item in follow_ups:
        blob = _followup_blob(item)
        hits = conflict_hits(blob, profile)
        if hits:
            return False, f"回退模板：跟进信命中档案待确认冲突词 {', '.join(hits)}"
        lowered = blob.lower()
        if (product and product in lowered) or any(term in lowered for term in terms):
            mentioned_product = True
    if not mentioned_product:
        return False, "标注并回退模板：跟进信偏离当前产品档案"
    return True, ""


def _ensure_followups_match_profile(
    draft: dict[str, Any],
    lead: dict[str, Any],
    profile: dict[str, Any],
    research: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    ok, note = _followups_match_profile(draft, profile)
    if ok:
        return draft, ""
    template = build_drafts(lead, profile, research)
    repaired = dict(draft)
    repaired["follow_ups"] = template["follow_ups"]
    return repaired, note


def collect_stats(
    profile_id: int,
    imported: dict[str, Any] | None = None,
    isolated_failures: int = 0,
    workflow_run_id: str | None = None,
) -> dict[str, Any]:
    leads = list_leads(profile_id)
    if workflow_run_id:
        leads = [lead for lead in leads if lead.get("workflow_run_id") == workflow_run_id]
    contacts = []
    for lead in leads:
        contacts.extend([c for c in lead.get("contacts") or [] if c.get("email")])
    mx_ok = [c for c in contacts if c.get("mx_status") == "ok"]
    mx_ok_leads = 0
    for lead in leads:
        if any(c.get("email") and c.get("mx_status") == "ok" for c in lead.get("contacts") or []):
            mx_ok_leads += 1
    tiers = {"A": 0, "B": 0, "C": 0, "excluded": 0, "unrated": 0}
    review_block = 0
    review_flag = 0
    review_pass = 0
    failed = 0
    needs_review = 0
    for lead in leads:
        tier = lead.get("tier") or "unrated"
        tiers[tier] = tiers.get(tier, 0) + 1
        if lead.get("pipeline_status") == "failed":
            failed += 1
        if lead.get("pipeline_status") == "needs_review":
            needs_review += 1
        drafts = [d for d in lead.get("drafts") or [] if int(d.get("round") or 0) == 0]
        if drafts and drafts[0].get("review_result"):
            decision = drafts[0]["review_result"].get("decision")
            if decision == "block":
                review_block += 1
            elif decision == "flag":
                review_flag += 1
            elif decision == "pass":
                review_pass += 1
    kept = [lead for lead in leads if (lead.get("exclusion_flag") or "none") == "none"]
    return {
        "fetched": (imported or {}).get("input_count") or len(leads),
        "created": (imported or {}).get("created"),
        "duplicates": (imported or {}).get("duplicates") or 0,
        "merged_enriched": (imported or {}).get("merged_enriched") or 0,
        "duplicate_unchanged": (imported or {}).get("duplicate_unchanged") or 0,
        "suppressed_skipped": (imported or {}).get("suppressed_skipped") or 0,
        "noise_filtered": (imported or {}).get("noise_filtered") or 0,
        "multi_source_verified": (imported or {}).get("multi_source_verified") or 0,
        "touched_lead_ids": (imported or {}).get("touched_lead_ids") or [],
        "skipped_records": (imported or {}).get("skipped_records") or [],
        "lead_count": len(leads),
        "after_filter": len(kept),
        "excluded": len(leads) - len(kept),
        "emails_found": len(contacts),
        "mx_ok": len(mx_ok),
        "mx_ok_leads": mx_ok_leads,
        "tiers": tiers,
        "review_block": review_block,
        "review_flag": review_flag,
        "review_pass": review_pass,
        "failed": failed,
        "needs_review": needs_review,
        "isolated_failures": isolated_failures,
        "auto_send": False,
        "workflow_run_id": workflow_run_id,
        "scope": "run" if workflow_run_id else "all",
    }


def review_queue(profile_id: int | None = None) -> list[dict[str, Any]]:
    from ..followups.suppression import scan_profile

    scan_profile(profile_id)
    items = []
    for lead in list_leads(profile_id):
        if lead.get("status") == "suppressed" or lead.get("pipeline_status") == "suppressed":
            continue
        drafts = [d for d in lead.get("drafts") or [] if int(d.get("round") or 0) == 0]
        if not drafts:
            continue
        draft = drafts[0]
        if draft.get("status") not in {"needs_review", "draft", "approved", "rejected"}:
            continue
        if lead.get("pipeline_status") not in {"needs_review", "approved", "rejected", "completed"}:
            if draft.get("status") != "needs_review":
                continue
        items.append(_review_item(lead, draft))
    return items


def compute_outreach_progress(lead: dict[str, Any], draft: dict[str, Any] | None = None) -> dict[str, Any]:
    """计算开发信轮次进度元数据：round (1-based)、total_rounds、progress_label。"""
    lid = int(lead.get("id") or 0)
    all_drafts = sorted(
        list(lead.get("drafts") or ([draft] if draft else [])),
        key=lambda d: int(d.get("round") or 0),
    )
    schedule_days = get_public_settings().get("follow_up_schedule_days") or [3, 7, 14]
    total_rounds = max(len(all_drafts), 1 + len(schedule_days), 1)

    is_replied = str(lead.get("crm_stage") or "").strip().lower() == "replied" or (
        "客户已回复" in str(lead.get("notes") or "")
    )
    task_map: dict[int, dict[str, Any]] = {}
    if lid > 0:
        with get_conn() as conn:
            t_rows = conn.execute(
                "SELECT round, status, paused_reason FROM follow_up_tasks WHERE lead_id = ? ORDER BY round ASC, id ASC",
                (lid,),
            ).fetchall()
            for tr in t_rows:
                r_no = int(tr["round"] or 0)
                task_map[r_no] = {"status": str(tr["status"] or ""), "paused_reason": str(tr["paused_reason"] or "")}
                if str(tr["paused_reason"] or "") == "customer_replied":
                    is_replied = True
            if not is_replied and lead.get("crm_customer_id"):
                c_row = conn.execute(
                    "SELECT stage FROM crm_customers WHERE id = ?",
                    (int(lead["crm_customer_id"]),),
                ).fetchone()
                if c_row and str(c_row["stage"] or "").strip().lower() == "replied":
                    is_replied = True

    round0 = next((d for d in all_drafts if int(d.get("round") or 0) == 0), draft or {})
    sent_count = sum(1 for d in all_drafts if d.get("marked_sent_at"))

    if is_replied:
        current_round = max(1, min(total_rounds, sent_count if sent_count > 0 else 1))
        return {
            "round": current_round,
            "total_rounds": total_rounds,
            "progress_label": "已回复",
        }

    if not (round0 or {}).get("marked_sent_at"):
        return {
            "round": 1,
            "total_rounds": total_rounds,
            "progress_label": "第 1 轮 · 首封开发信",
        }

    draft_by_round = {int(d.get("round") or 0): d for d in all_drafts}
    for fu_idx in range(1, total_rounds):
        fu_draft = draft_by_round.get(fu_idx) or {}
        fu_task = task_map.get(fu_idx) or {}
        if fu_draft.get("marked_sent_at") or fu_task.get("status") in {"sent", "skipped"}:
            continue
        disp_round = fu_idx + 1
        return {
            "round": disp_round,
            "total_rounds": total_rounds,
            "progress_label": f"第 {disp_round} 轮 · 跟进",
        }

    return {
        "round": total_rounds,
        "total_rounds": total_rounds,
        "progress_label": f"第 {total_rounds} 轮 · 跟进已完成",
    }


def _review_item(lead: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
    contacts = [c for c in lead.get("contacts") or [] if c.get("email")]
    follow_ups = [d for d in lead.get("drafts") or [] if int(d.get("round") or 0) > 0]
    progress = compute_outreach_progress(lead, draft)
    return {
        "lead_id": lead["id"],
        "draft_id": draft["id"],
        "round": progress["round"],
        "total_rounds": progress["total_rounds"],
        "progress_label": progress["progress_label"],
        "company_name": lead.get("company_name"),
        "website": lead.get("website"),
        "country": lead.get("country"),
        "summary": (lead.get("research") or {}).get("summary") or lead.get("website_excerpt"),
        "research": lead.get("research"),
        "match_reason": (lead.get("research") or {}).get("match_reason"),
        "score": lead.get("score"),
        "tier": lead.get("tier"),
        "contacts": contacts,
        "mx_status": contacts[0].get("mx_status") if contacts else "unchecked",
        "verify_status": contacts[0].get("verify_status") if contacts else "not_found",
        "verify_reason": (contacts[0].get("verify_reason") or contacts[0].get("reason")) if contacts else "未找到公开邮箱",
        "email": contacts[0].get("email") if contacts else None,
        "review_result": draft.get("review_result"),
        "review_label": (draft.get("review_result") or {}).get("review_label") or "规则初审",
        "requires_human_gate": True,
        "auto_send": False,
        "template_id": draft.get("template_id"),
        "status": draft.get("status"),
        "pipeline_status": lead.get("pipeline_status"),
        "fail_reason": lead.get("fail_reason"),
        "subject": draft.get("subject"),
        "body_en": draft.get("body_en"),
        "body_zh": draft.get("body_zh"),
        "follow_ups": follow_ups,
        "website_title": lead.get("website_title"),
        "website_excerpt": lead.get("website_excerpt"),
        "business_role": lead.get("business_role"),
        "role_evidence": lead.get("role_evidence") or [],
        "deliverability_tier": contacts[0].get("deliverability_tier") if contacts else None,
        "role_type": contacts[0].get("role_type") if contacts else None,
        "smtp_checked": False,
    }


def decide_draft(draft_id: int, action: str, edits: dict[str, Any] | None = None) -> dict[str, Any]:
    draft = get_draft(draft_id)
    if draft is None:
        raise ValueError("草稿不存在")
    edits = edits or {}
    content_edits = {key: edits[key] for key in ("subject", "body_en", "body_zh") if key in edits and edits[key] is not None}
    if content_edits:
        draft = update_draft(
            draft_id,
            subject=content_edits.get("subject", draft.get("subject")),
            body_en=content_edits.get("body_en", draft.get("body_en")),
            body_zh=content_edits.get("body_zh", draft.get("body_zh")),
        )
    lead_id = int(draft["lead_id"])
    lead = get_lead(lead_id)
    from ..followups.suppression import apply_suppression_for_lead

    if lead:
        apply_suppression_for_lead(lead)
        lead = get_lead(lead_id) or lead
        if action in {"approve", "save"} and (
            lead.get("status") == "suppressed" or lead.get("pipeline_status") == "suppressed"
        ):
            raise ValueError("该线索命中抑制名单，已标为 suppressed，不能继续生成或通过开发信。")
    profile = get_profile(int(lead["profile_id"])) if lead and lead.get("profile_id") else None
    review = refresh_review(lead_id, profile)
    draft = get_draft(draft_id) or draft
    if action == "save":
        return _review_item(get_lead(lead_id) or {}, draft)
    jobs = _lead_stage_jobs(lead_id, ("review", "deliver"))
    if action == "approve":
        blocked = (review.get("decision") or review.get("review_status")) == "block"
        confirmed = bool(edits.get("confirm_blocked"))
        reason = str(edits.get("confirm_reason") or "").strip()
        if blocked and not confirmed:
            raise ValueError("该草稿初审为拦截，不能直接通过。请先改稿清除红线，或提交二次确认原因。")
        if blocked and confirmed and not reason:
            raise ValueError("二次确认通过被拦截草稿时必须填写确认原因。")
        update_draft(draft_id, status="approved")
        update_lead(lead_id, pipeline_status="approved", last_completed_stage="deliver", status="approved")
        detail = {"action": "human_approve"}
        if blocked:
            detail = {"action": "human_approve_blocked", "confirm_reason": reason}
            review = dict(review)
            review["human_override"] = {"confirmed": True, "reason": reason}
            update_draft(draft_id, review_result_json=review, check_result_json=review)
        for job in jobs:
            if job["status"] == "needs_review":
                transition_job(job["id"], "approved", detail=detail)
                transition_job(job["id"], "completed", detail=detail)
    elif action == "reject":
        update_draft(draft_id, status="rejected")
        update_lead(lead_id, pipeline_status="rejected", last_completed_stage="deliver", status="rejected")
        for job in jobs:
            if job["status"] == "needs_review":
                transition_job(job["id"], "rejected", detail={"action": "human_reject"})
    else:
        raise ValueError("未知审核动作")
    lead = get_lead(lead_id)
    fresh = get_draft(draft_id)
    assert lead is not None and fresh is not None
    return _review_item(lead, fresh)


def _lead_stage_jobs(lead_id: int, stages: tuple[str, ...]) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in stages)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM ai_jobs WHERE lead_id = ? AND step_stage IN ({placeholders}) ORDER BY id ASC",
            (lead_id, *stages),
        ).fetchall()
    return [row_to_dict(r) or {} for r in rows]


def export_review_csv(profile_id: int | None = None) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    headers = [
        "company_name",
        "website",
        "country",
        "email",
        "mx_status",
        "verify_status",
        "verify_reason",
        "score",
        "tier",
        "review_decision",
        "review_flags",
        "subject",
        "body_en",
        "status",
        "requires_human_gate",
        "auto_send",
    ]
    writer.writerow([safe_cell(h) for h in headers])
    for item in review_queue(profile_id):
        flags = ",".join(flag.get("code", "") for flag in (item.get("review_result") or {}).get("flags") or [])
        writer.writerow(
            [
                safe_cell(item.get("company_name")),
                safe_cell(item.get("website")),
                safe_cell(item.get("country")),
                safe_cell(item.get("email") or ""),
                safe_cell(item.get("mx_status")),
                safe_cell(item.get("verify_status")),
                safe_cell(item.get("verify_reason")),
                safe_cell(item.get("score")),
                safe_cell(item.get("tier")),
                safe_cell((item.get("review_result") or {}).get("decision")),
                safe_cell(flags),
                safe_cell(item.get("subject")),
                safe_cell(item.get("body_en")),
                safe_cell(item.get("status")),
                safe_cell("true"),
                safe_cell("false"),
            ]
        )
    return output.getvalue()


def peer_review_queue(profile_id: int | None = None) -> list[dict[str, Any]]:
    items = []
    for lead in list_leads(profile_id):
        if lead.get("business_role") != "peer_suspected":
            continue
        if (lead.get("peer_review_status") or "pending") != "pending":
            continue
        items.append(
            {
                "lead_id": lead["id"],
                "company_name": lead.get("company_name"),
                "website": lead.get("website"),
                "business_role": lead.get("business_role"),
                "role_confidence": lead.get("role_confidence"),
                "role_reason": lead.get("role_reason"),
                "role_evidence": lead.get("role_evidence") or [],
                "demand_hits": lead.get("demand_hits") or [],
                "supply_hits": lead.get("supply_hits") or [],
                "pages": lead.get("pages") or [],
                "tier": lead.get("tier"),
                "score": lead.get("score"),
            }
        )
    return items


def decide_peer_review(
    lead_id: int,
    decision: str,
    reason: str = "",
    profile_id: int | None = None,
) -> dict[str, Any]:
    lead = get_lead(lead_id)
    if lead is None:
        raise LookupError("线索不存在")
    if profile_id is not None and int(lead.get("profile_id") or 0) != int(profile_id):
        raise LookupError("线索不属于当前档案")
    if lead.get("business_role") != "peer_suspected":
        raise ValueError("该线索不在疑似同行复核队列")
    action = (decision or "").strip().lower()
    if action in {"peer", "confirm_peer", "exclude"}:
        return update_lead(
            lead_id,
            business_role="peer_confirmed",
            peer_review_status="confirmed_peer",
            role_reason=reason or "人工确认为同行",
            exclusion_flag="peer_confirmed",
            exclusion_reason=reason or "人工确认为同行",
            veto_reason=reason or "人工确认为同行",
            tier="excluded",
            status="excluded",
            pipeline_status="completed",
            lifecycle_status="rejected",
            ai_review_decision="suspected_competitor",
        )
    if action in {"buyer", "confirm_buyer", "keep"}:
        next_lc = "promoted" if lead.get("lifecycle_status") == "promoted" else "ready"
        return update_lead(
            lead_id,
            business_role="buyer",
            peer_review_status="confirmed_buyer",
            role_reason=reason or "人工确认为买家，放行继续",
            exclusion_flag="none",
            exclusion_reason=reason or "人工确认为买家，放行继续",
            lifecycle_status=next_lc,
            ai_review_decision="pass",
        )
    raise ValueError("复核动作只能是确认同行或确认买家")


def current_profile_id() -> int | None:
    settings = get_public_settings()
    value = settings.get("current_profile_id")
    return int(value) if value else None


QUICK_PROFILE_NAME = "快速获客"
_STAGE_RANK = {"": 0, "intake": 0, "plan": 1, "research": 2, "execute": 3, "review": 4, "deliver": 5}


def get_or_create_quick_profile(keywords: list[str] | None = None, target_market: str | None = None) -> dict[str, Any]:
    from ..profiles import create_profile, list_profiles, update_profile

    payload: dict[str, Any] = {}
    if keywords:
        payload["keywords"] = {"quick": list(keywords)}
    if target_market:
        payload["target_markets"] = [target_market]
    for item in list_profiles():
        if (item.get("extra") or {}).get("ad_hoc"):
            if payload:
                extra = dict(item.get("extra") or {})
                payload["extra"] = extra
                return update_profile(int(item["id"]), payload)
            return item
    extra = {"ad_hoc": True, "quick_acquisition": True, "upgradeable": True}
    return create_profile({"name": QUICK_PROFILE_NAME, "extra": extra, **payload})


def collect_leads(
    profile_id: int,
    *,
    rows: list[dict[str, Any]] | None = None,
    keywords: list[str] | None = None,
    keyword_mode: str = "separate",
    target_market: str | None = None,
    use_keyword_search: bool = False,
    channel: str | None = None,
    channels: list[str] | None = None,
    countries: list[str] | None = None,
    cities: list[str] | None = None,
    template_id: int | None = None,
    limit_per_keyword: int | None = None,
    grid_coverage: bool = False,
) -> dict[str, Any]:
    profile = get_profile(profile_id)
    if profile is None:
        raise ValueError("档案不存在")
    if template_id is not None:
        from .outreach_templates import get_outreach_template

        if get_outreach_template(int(template_id)) is None:
            raise LookupError("开发信模板不存在")
    mode = normalize_keyword_mode(keyword_mode)
    clamped_limit = clamp_limit_per_keyword(limit_per_keyword)
    norm_countries = normalize_countries(countries, target_market)
    norm_cities = normalize_cities(cities)
    eff_channels = list(channels or ([channel] if channel else []))
    search_plan = plan_intake_calls(
        profile,
        keywords_override=keywords,
        target_market=target_market,
        channel=channel,
        channels=channels,
        countries=norm_countries or None,
        cities=norm_cities or None,
        keyword_mode=mode,
        limit_per_keyword=clamped_limit,
        grid_coverage=grid_coverage,
    )
    run_id = create_run(
        profile_id,
        channels=eff_channels or ["web_search"],
        countries=norm_countries,
        cities=norm_cities,
        keywords=list(keywords or []),
        keyword_mode=mode,
    )["run_id"]
    update_run(run_id, status="running")
    append_run_progress(
        run_id,
        "启动找客搜集任务",
        stage="intake",
        progress_pct=5,
    )
    job = create_contract_job(
        node="sourcing",
        profile_id=profile_id,
        workflow_run_id=run_id,
        role_id="intake_clerk",
        step_stage="intake",
        executor_type="browser_rpa",
        input_json={
            "keywords": keywords or [],
            "keyword_mode": mode,
            "row_count": len(rows or []),
            "channel": channel or "",
            "channels": eff_channels,
            "countries": norm_countries,
            "cities": norm_cities,
            "limit_per_keyword": clamped_limit,
            "grid_coverage": bool(grid_coverage),
            "grid": search_plan.get("grid"),
            "requests": search_plan.get("requests"),
        },
    )
    transition_job(job["id"], "running")
    imported: dict[str, Any] = {"created": 0, "duplicates": 0, "lead_ids": [], "input_count": 0}
    try:
        incoming = list(rows or [])
        if keywords or use_keyword_search or (eff_channels == ["customs_import"] or "customs_import" in eff_channels):
            if keywords or use_keyword_search or "customs_import" in eff_channels:
                incoming.extend(
                    intake_from_keywords(
                        profile,
                        limit_per_keyword=clamped_limit,
                        keywords_override=keywords,
                        target_market=target_market,
                        channel=channel,
                        channels=channels,
                        countries=norm_countries or None,
                        cities=norm_cities or None,
                        keyword_mode=mode,
                        run_id=run_id,
                        grid_coverage=grid_coverage,
                    )
                )
        if incoming:
            imported = import_rows(profile_id, incoming, workflow_run_id=run_id, source_type="pipeline")
        transition_job(job["id"], "completed", artifacts={"imported": imported, "step": "collect"})
    except HumanInterventionRequired as exc:
        return _handle_human_intervention(run_id, int(job["id"]), exc, profile_id=profile_id, partial_imported=imported)
    except Exception as exc:
        transition_job(job["id"], "failed", error_message=str(exc))
        update_run(run_id, status="failed", error_message=str(exc))
        append_run_progress(run_id, f"搜集异常终止：{exc}", stage="intake", level="error", progress_pct=100)
        raise
    stats = collect_stats(profile_id, imported, 0, workflow_run_id=run_id)
    stats["grid"] = search_plan.get("grid")
    stats["requests"] = search_plan.get("requests")
    stats["limit_per_keyword"] = clamped_limit
    stats["auto_send"] = False
    update_run(run_id, status="collected", progress_pct=100, stats=stats)
    append_run_progress(
        run_id,
        f"搜集完成：新增 {imported.get('created', 0)} 条，补全老客户 {imported.get('merged_enriched', 0)} 条，重复无变化 {imported.get('duplicate_unchanged', 0)} 条，黑名单跳过 {imported.get('suppressed_skipped', 0)} 条",
        stage="intake",
        progress_pct=100,
        found_count=int(imported.get("input_count") or 0),
        detail={"grid": search_plan.get("grid"), "auto_send": False},
    )
    return {
        "run": get_run(run_id),
        "run_id": run_id,
        "stats": stats,
        "imported": imported,
        "lead_ids": imported["lead_ids"],
        "needs_human_intervention": False,
        "auto_send": False,
    }


def _step_run_status(step_name: str, run_stats: dict[str, Any]) -> str:
    total = int(run_stats.get("lead_count") or 0)
    if total > 0 and int(run_stats.get("failed") or 0) == total:
        return "failed"
    if int(run_stats.get("needs_review") or 0) > 0:
        return "needs_review"
    if step_name == "clean":
        return "cleaned"
    if step_name == "research":
        return "researched"
    return "completed"


def generate_review_drafts(
    *,
    profile_id: int | None = None,
    lead_ids: list[int] | None = None,
    customer_ids: list[int] | None = None,
    template_id: int | None = None,
) -> dict[str, Any]:
    """按指定开发信模板（缺省使用 is_default 默认模板）批量或单客户生成待人工确认草稿。

    红线保证：严格 auto_send=False / requires_human_gate=True；已标记发出的草稿不覆盖。
    """
    from ..crm.store import get_customer, update_customer
    from ..followups.suppression import apply_suppression_for_lead
    from .outreach_templates import get_default_outreach_template, get_outreach_template
    from .store import insert_lead

    if template_id is not None:
        chosen_tpl = get_outreach_template(int(template_id))
        if chosen_tpl is None:
            raise LookupError("开发信模板不存在")
    else:
        chosen_tpl = get_default_outreach_template()

    resolved_lead_ids: list[int] = []
    for raw_lid in lead_ids or []:
        lid = int(raw_lid)
        if get_lead(lid) is None:
            raise LookupError(f"线索不存在：{lid}")
        if lid not in resolved_lead_ids:
            resolved_lead_ids.append(lid)

    for raw_cid in customer_ids or []:
        cid = int(raw_cid)
        cust = get_customer(cid)
        if cust is None:
            raise LookupError(f"客户不存在：{cid}")
        linked_lid = cust.get("lead_id")
        if linked_lid and get_lead(int(linked_lid)) is not None:
            lid = int(linked_lid)
        else:
            eff_pid = profile_id or cust.get("profile_id") or current_profile_id()
            created_lead = insert_lead(
                eff_pid,
                {
                    "company_name": cust.get("company_name") or cust.get("domain") or "未命名客户",
                    "website": cust.get("website") or "",
                    "domain": cust.get("domain") or "",
                    "country": cust.get("country") or "",
                    "email": cust.get("email") or "",
                    "phone": cust.get("phone") or "",
                    "city": cust.get("city") or "",
                    "address": cust.get("address") or "",
                    "contact_name": cust.get("contact_name") or "",
                    "acquisition_channel": cust.get("acquisition_channel") or "customer_import",
                    "lifecycle_status": "promoted",
                    "crm_customer_id": cid,
                },
            )
            if cust.get("tier") in {"A", "B", "C"}:
                created_lead = update_lead(int(created_lead["id"]), tier=cust["tier"], tier_auto=cust["tier"])
            lid = int(created_lead["id"])
            update_customer(cid, lead_id=lid)
        if lid not in resolved_lead_ids:
            resolved_lead_ids.append(lid)

    if resolved_lead_ids:
        target_leads = [lead for lid in resolved_lead_ids if (lead := get_lead(lid)) is not None]
    else:
        target_leads = [
            lead
            for lead in list_leads(profile_id)
            if lead.get("status") not in {"suppressed", "excluded"}
            and lead.get("pipeline_status") != "suppressed"
            and lead.get("lifecycle_status") != "rejected"
            and (lead.get("exclusion_flag") or "none") in {"none", "b2c_only"}
        ]

    generated_items: list[dict[str, Any]] = []
    skipped_sent: list[int] = []
    skipped_suppressed: list[int] = []

    for lead in target_leads:
        lid = int(lead["id"])
        if apply_suppression_for_lead(lid):
            skipped_suppressed.append(lid)
            continue
        existing_drafts = list_drafts(lid)
        if any(d.get("marked_sent_at") for d in existing_drafts):
            skipped_sent.append(lid)
            continue

        eff_pid = profile_id or lead.get("profile_id") or current_profile_id()
        profile = (get_profile(int(eff_pid)) if eff_pid else None) or {}
        card = lead.get("research") or {}
        hooks = card.get("hook_candidates") or []
        hook_obj = hooks[0] if hooks else None
        if not hook_obj:
            hook_text = str(lead.get("website_title") or lead.get("company_name") or "your product range").strip()
            hook_obj = {"text": hook_text, "source_url": lead.get("website") or ""}
        research = {
            **card,
            "summary": card.get("summary") or lead.get("website_excerpt") or lead.get("notes") or lead.get("company_name") or "",
            "hook": hook_obj,
            "tier": lead.get("tier") if lead.get("tier") in {"A", "B", "C"} else "B",
            "score": lead.get("score"),
        }
        draft_payload = build_drafts(lead, profile, research, template=chosen_tpl)
        if conflict_hits(
            " ".join([draft_payload.get("subject") or "", draft_payload.get("body_en") or "", draft_payload.get("body_zh") or ""]),
            profile,
        ):
            safe_fallback = build_drafts(lead, profile, research, template=None)
            safe_fallback["template_id"] = draft_payload.get("template_id")
            draft_payload = safe_fallback
        contacts = [c for c in list_contacts(lid) if c.get("email")]
        contact_id = contacts[0]["id"] if contacts else None
        save_drafts(lid, contact_id, draft_payload, "template")
        _run_review(lid, profile)
        fresh_lead = get_lead(lid) or lead
        round0 = next((d for d in list_drafts(lid) if int(d.get("round") or 0) == 0), None)
        if round0 is not None:
            generated_items.append(_review_item(fresh_lead, round0))

    return {
        "generated": len(generated_items),
        "items": generated_items,
        "skipped_sent": skipped_sent,
        "skipped_suppressed": skipped_suppressed,
        "template_id": chosen_tpl["id"] if chosen_tpl else None,
        "template_name": chosen_tpl["name"] if chosen_tpl else None,
        "requires_human_gate": True,
        "auto_send": False,
    }


def run_step(
    step: str,
    profile_id: int,
    *,
    run_id: str | None = None,
    lead_ids: list[int] | None = None,
    fetch_fn: FetchFn | None = None,
    check_mx: bool = True,
    template_id: int | None = None,
) -> dict[str, Any]:
    spec = {"clean": ("plan", 1), "research": ("research", 2), "draft": (None, 3)}.get(step)
    if spec is None:
        raise ValueError("未知步骤")
    stop_after, done_rank = spec
    profile = get_profile(profile_id)
    if profile is None:
        raise ValueError("档案不存在")
    if template_id is not None:
        from .outreach_templates import get_outreach_template

        if get_outreach_template(int(template_id)) is None:
            raise LookupError("开发信模板不存在")
    fetch = fetch_fn or fetch_url
    leads = list_leads(profile_id)
    if lead_ids:
        wanted = {int(i) for i in lead_ids}
        leads = [lead for lead in leads if int(lead["id"]) in wanted]
    elif run_id and run_id != "all":
        leads = [lead for lead in leads if lead.get("workflow_run_id") == run_id]
    if not leads:
        raise ValueError("当前范围内没有线索，请先在步骤 ① 搜集或导入线索")
    fallback_run: str | None = None
    touched_runs: list[str] = []
    if run_id and run_id != "all":
        touched_runs.append(run_id)
    processed: list[int] = []
    skipped = 0
    failed = 0
    auto_prepared = 0
    for lead in leads:
        existing_rid = lead.get("workflow_run_id")
        if existing_rid and existing_rid not in touched_runs:
            touched_runs.append(existing_rid)
        rank = _STAGE_RANK.get(lead.get("last_completed_stage") or "", 0)
        allow_template_redraft = (
            step == "draft"
            and template_id is not None
            and not any(d.get("marked_sent_at") for d in (lead.get("drafts") or []))
        )
        if (
            (rank >= done_rank and not allow_template_redraft)
            or lead.get("status") in {"suppressed", "excluded"}
            or lead.get("pipeline_status") == "suppressed"
        ):
            skipped += 1
            continue
        if step != "clean" and rank < 1:
            auto_prepared += 1
        rid = existing_rid
        if not rid:
            fallback_run = fallback_run or create_run(profile_id)["run_id"]
            rid = fallback_run
        if rid not in touched_runs:
            touched_runs.append(rid)
        try:
            if allow_template_redraft and rank >= 2:
                _run_drafts(lead, profile, template_id=template_id)
                _run_review(int(lead["id"]), profile)
            else:
                process_lead(
                    int(lead["id"]),
                    profile,
                    rid,
                    fetch,
                    check_mx=check_mx,
                    stop_after=stop_after,
                    template_id=template_id,
                )
            processed.append(int(lead["id"]))
        except Exception as exc:
            failed += 1
            logger.exception("单步处理失败 lead_id=%s", lead["id"])
            update_lead(int(lead["id"]), pipeline_status="failed", fail_reason=str(exc)[:500], status="failed")
    for rid in touched_runs:
        if get_run(rid) is not None:
            run_stats = collect_stats(profile_id, workflow_run_id=rid)
            update_run(rid, status=_step_run_status(step, run_stats), stats=run_stats)
    stats = collect_stats(profile_id, workflow_run_id=run_id if run_id and run_id != "all" else None)
    return {
        "step": step,
        "processed": len(processed),
        "skipped": skipped,
        "failed": failed,
        "auto_prepared": auto_prepared,
        "lead_ids": processed,
        "stats": stats,
    }


def _lead_has_valid_email(lead: dict[str, Any]) -> bool:
    for c in lead.get("contacts") or []:
        email = str(c.get("email") or "").strip()
        if not email or "@" not in email:
            continue
        if int(c.get("syntax_ok") or 1) == 0:
            continue
        if c.get("verify_status") == "do_not_send":
            continue
        if c.get("mx_status") == "invalid":
            continue
        return True
    return False


def _lead_is_cleaned_effective(lead: dict[str, Any]) -> bool:
    if lead.get("status") in {"excluded", "suppressed", "failed"} or lead.get("pipeline_status") == "suppressed":
        return False
    lc = str(lead.get("lifecycle_status") or "raw")
    if lc == "rejected":
        return False
    if lc in {"ready", "needs_review", "promoted"}:
        return True
    if (lead.get("exclusion_flag") or "none") == "none" and (lead.get("last_completed_stage") or "") in {
        "plan",
        "research",
        "execute",
        "review",
        "deliver",
    }:
        return True
    return False


def build_leads_analytics(
    profile_id: int | None = None,
    *,
    limit: int = 50,
    workspace_id: str = "default",
) -> dict[str, Any]:
    """构建线索池历史搜索记录与整体清洗有效性指标（GET /api/v1/leads/analytics）。"""
    runs = list_runs(limit=max(1, min(int(limit or 50), 200)), profile_id=profile_id)
    all_ws_leads = list_leads(None, workspace_id=workspace_id)
    scoped_leads = list_leads(profile_id, workspace_id=workspace_id) if profile_id is not None else all_ws_leads

    run_ids = [str(r["run_id"]) for r in runs if r.get("run_id")]
    intake_inputs: dict[str, dict[str, Any]] = {}
    if run_ids:
        placeholders = ",".join("?" for _ in run_ids)
        with get_conn() as conn:
            j_rows = conn.execute(
                f"""
                SELECT workflow_run_id, input_json
                FROM ai_jobs
                WHERE step_stage = 'intake' AND workflow_run_id IN ({placeholders})
                ORDER BY id ASC
                """,
                run_ids,
            ).fetchall()
        for jr in j_rows:
            rid = str(jr["workflow_run_id"] or "")
            parsed = loads(jr["input_json"], {})
            if rid and isinstance(parsed, dict):
                intake_inputs[rid] = parsed

    history: list[dict[str, Any]] = []
    for run in runs:
        rid = str(run["run_id"])
        r_stats = run.get("stats") or {}
        j_in = intake_inputs.get(rid) or {}
        touched_ids = {int(x) for x in (r_stats.get("touched_lead_ids") or []) if str(x).isdigit()}
        run_leads = [
            l for l in all_ws_leads if l.get("workflow_run_id") == rid or int(l["id"]) in touched_ids
        ]

        kws: list[str] = [str(k).strip() for k in (run.get("keywords") or j_in.get("keywords") or []) if str(k).strip()]
        if not kws:
            for l in run_leads:
                pk = str(l.get("product_keywords") or "").strip()
                if pk and pk not in kws:
                    kws.append(pk)

        countries: list[str] = [str(c).strip() for c in (run.get("countries") or j_in.get("countries") or []) if str(c).strip()]
        if not countries:
            for l in run_leads:
                ctry = str(l.get("country") or "").strip()
                if ctry and ctry not in countries:
                    countries.append(ctry)

        cities: list[str] = [str(c).strip() for c in (run.get("cities") or j_in.get("cities") or []) if str(c).strip()]
        if not cities:
            for l in run_leads:
                cty = str(l.get("city") or "").strip()
                if cty and cty not in cities:
                    cities.append(cty)

        raw_count = max(len(run_leads), int(r_stats.get("fetched") or 0))
        cleaned_count = sum(1 for l in run_leads if _lead_is_cleaned_effective(l))
        valid_email_count = sum(1 for l in run_leads if _lead_has_valid_email(l))
        promoted_count = sum(1 for l in run_leads if l.get("lifecycle_status") == "promoted" or l.get("in_crm"))
        eff_rate = round((cleaned_count / raw_count) * 100, 1) if raw_count > 0 else 0.0

        history.append(
            {
                "run_id": rid,
                "profile_id": run.get("profile_id"),
                "status": run.get("status"),
                "created_at": run.get("created_at"),
                "searched_at": run.get("created_at"),
                "keywords": kws,
                "keyword_mode": run.get("keyword_mode") or j_in.get("keyword_mode") or "separate",
                "countries": countries,
                "cities": cities,
                "channels": run.get("channels") or [],
                "raw_count": raw_count,
                "cleaned_count": cleaned_count,
                "valid_email_count": valid_email_count,
                "promoted_count": promoted_count,
                "effective_rate_pct": eff_rate,
            }
        )

    total_leads = len(scoped_leads)
    raw_uncleaned = sum(
        1
        for l in scoped_leads
        if (l.get("lifecycle_status") or "raw") == "raw"
        and (l.get("last_completed_stage") or "intake") in {"", "intake"}
    )
    cleaned_total = sum(1 for l in scoped_leads if _lead_is_cleaned_effective(l))
    rejected_total = sum(
        1
        for l in scoped_leads
        if l.get("lifecycle_status") == "rejected" or l.get("status") in {"excluded", "suppressed"}
    )
    valid_email_total = sum(1 for l in scoped_leads if _lead_has_valid_email(l))
    promoted_total = sum(1 for l in scoped_leads if l.get("lifecycle_status") == "promoted" or l.get("in_crm"))
    cleaned_attempted = cleaned_total + rejected_total

    summary = {
        "total_runs": len(history),
        "total_leads": total_leads,
        "raw_count": total_leads,
        "uncleaned_count": raw_uncleaned,
        "cleaned_count": cleaned_total,
        "rejected_count": rejected_total,
        "valid_email_count": valid_email_total,
        "promoted_count": promoted_total,
        "effective_rate_pct": round((cleaned_total / total_leads) * 100, 1) if total_leads > 0 else 0.0,
        "cleaning_pass_rate_pct": round((cleaned_total / cleaned_attempted) * 100, 1) if cleaned_attempted > 0 else 0.0,
        "valid_email_rate_pct": round((valid_email_total / total_leads) * 100, 1) if total_leads > 0 else 0.0,
        "promotion_rate_pct": round((promoted_total / total_leads) * 100, 1) if total_leads > 0 else 0.0,
    }
    return {
        "history": history,
        "runs": history,
        "summary": summary,
        "overall": summary,
        "auto_send": False,
    }
