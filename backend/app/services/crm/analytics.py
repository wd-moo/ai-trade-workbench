"""CRM 多维真实聚合分析（SQLite 实时统计，无数据返回空结构，绝不伪造业务数字）。"""

from __future__ import annotations

from typing import Any

from ...db import get_conn
from ..pipeline.channels import channel_label, normalize_channel
from ..pipeline.store import get_lead
from ..profile_links import safe_optional_profile_id
from .customers import funnel_stats
from .store import STAGE_LABELS, STAGES, WORKSPACE_ID, list_customers

CONTACTED_OR_BEYOND_STAGES = frozenset({"contacted", "replied", "sampling", "quoting", "won"})
REPLIED_OR_BEYOND_STAGES = frozenset({"replied", "sampling", "quoting", "won"})


def _resolve_customer_channel(customer: dict[str, Any], lead_cache: dict[int, dict[str, Any] | None]) -> str:
    raw = str(customer.get("acquisition_channel") or "").strip()
    if not raw and customer.get("lead_id"):
        lid = int(customer["lead_id"])
        if lid not in lead_cache:
            lead_cache[lid] = get_lead(lid)
        lead = lead_cache[lid]
        raw = str((lead or {}).get("acquisition_channel") or "").strip()
    return normalize_channel(raw or "unknown")


def _resolve_customer_tier(customer: dict[str, Any], lead_cache: dict[int, dict[str, Any] | None]) -> str:
    raw = str(customer.get("tier") or "").strip().upper()
    if raw in {"A", "B", "C"}:
        return raw
    if customer.get("lead_id"):
        lid = int(customer["lead_id"])
        if lid not in lead_cache:
            lead_cache[lid] = get_lead(lid)
        lead = lead_cache[lid]
        lead_tier = str((lead or {}).get("tier") or "").strip().upper()
        if lead_tier in {"A", "B", "C"}:
            return lead_tier
    return "unrated"


def _aggregate_recent_activity_trend(
    *,
    profile_id: int | None,
    customer_ids: list[int],
    days: int = 30,
    workspace_id: str = WORKSPACE_ID,
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if profile_id is not None:
            if customer_ids:
                placeholders = ",".join("?" for _ in customer_ids)
                sql = f"""
                    SELECT substr(created_at, 1, 10) AS activity_date,
                           activity_type,
                           COUNT(*) AS cnt
                    FROM crm_activities
                    WHERE workspace_id = ?
                      AND substr(created_at, 1, 10) != ''
                      AND (profile_id = ? OR customer_id IN ({placeholders}))
                    GROUP BY activity_date, activity_type
                    ORDER BY activity_date ASC, activity_type ASC
                """
                params: list[Any] = [workspace_id, int(profile_id), *customer_ids]
            else:
                sql = """
                    SELECT substr(created_at, 1, 10) AS activity_date,
                           activity_type,
                           COUNT(*) AS cnt
                    FROM crm_activities
                    WHERE workspace_id = ?
                      AND substr(created_at, 1, 10) != ''
                      AND profile_id = ?
                    GROUP BY activity_date, activity_type
                    ORDER BY activity_date ASC, activity_type ASC
                """
                params = [workspace_id, int(profile_id)]
        else:
            sql = """
                SELECT substr(created_at, 1, 10) AS activity_date,
                       activity_type,
                       COUNT(*) AS cnt
                FROM crm_activities
                WHERE workspace_id = ?
                  AND substr(created_at, 1, 10) != ''
                GROUP BY activity_date, activity_type
                ORDER BY activity_date ASC, activity_type ASC
            """
            params = [workspace_id]
        rows = conn.execute(sql, params).fetchall()

    by_date: dict[str, dict[str, Any]] = {}
    for row in rows:
        day = str(row["activity_date"] or "").strip()
        if not day:
            continue
        act_type = str(row["activity_type"] or "other")
        cnt = int(row["cnt"] or 0)
        bucket = by_date.get(day)
        if bucket is None:
            bucket = {"date": day, "count": 0, "by_type": {}}
            by_date[day] = bucket
        bucket["count"] += cnt
        bucket["by_type"][act_type] = bucket["by_type"].get(act_type, 0) + cnt

    ordered_days = sorted(by_date.keys())
    if days > 0 and len(ordered_days) > days:
        ordered_days = ordered_days[-days:]
    return [by_date[d] for d in ordered_days]


def _aggregate_profile_comparison(
    *,
    selected_profile_id: int | None,
    all_workspace_customers: list[dict[str, Any]],
    lead_cache: dict[int, dict[str, Any] | None],
    workspace_id: str = WORKSPACE_ID,
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        prof_rows = conn.execute(
            "SELECT id, name FROM product_profiles WHERE workspace_id = ? ORDER BY updated_at DESC, id DESC",
            (workspace_id,),
        ).fetchall()
        lead_link_rows = conn.execute(
            """
            SELECT lpl.profile_id, COUNT(DISTINCT lpl.lead_id) AS cnt
            FROM lead_profile_links lpl
            JOIN leads l ON l.id = lpl.lead_id
            WHERE lpl.workspace_id = ? AND l.workspace_id = ?
            GROUP BY lpl.profile_id
            """,
            (workspace_id, workspace_id),
        ).fetchall()
    lead_count_by_pid = {int(r["profile_id"]): int(r["cnt"] or 0) for r in lead_link_rows if r["profile_id"] is not None}

    if not all_workspace_customers and not any(lead_count_by_pid.values()):
        return []

    comparison: list[dict[str, Any]] = []
    for p_row in prof_rows:
        pid = int(p_row["id"])
        if selected_profile_id is not None and pid != int(selected_profile_id):
            continue
        p_customers = [c for c in all_workspace_customers if pid in (c.get("profile_ids") or [])]
        c_total = len(p_customers)
        won_cnt = sum(1 for c in p_customers if c.get("stage") == "won")
        contacted_cnt = sum(1 for c in p_customers if c.get("stage") in CONTACTED_OR_BEYOND_STAGES)
        replied_cnt = sum(1 for c in p_customers if c.get("stage") in REPLIED_OR_BEYOND_STAGES)
        tier_a_cnt = sum(1 for c in p_customers if _resolve_customer_tier(c, lead_cache) == "A")
        amount_usd = round(
            sum(float(c.get("expected_amount_usd") or 0.0) for c in p_customers if c.get("stage") != "dormant"),
            2,
        )
        comparison.append(
            {
                "profile_id": pid,
                "profile_name": str(p_row["name"] or f"画像 #{pid}"),
                "customer_count": c_total,
                "lead_count": lead_count_by_pid.get(pid, 0),
                "tier_a_count": tier_a_cnt,
                "contacted_or_beyond": contacted_cnt,
                "replied_or_beyond": replied_cnt,
                "won_count": won_cnt,
                "contact_rate": round(contacted_cnt / c_total * 100, 1) if c_total else 0.0,
                "won_rate": round(won_cnt / c_total * 100, 1) if c_total else 0.0,
                "expected_amount_usd": amount_usd,
            }
        )

    if selected_profile_id is None:
        unbound = [c for c in all_workspace_customers if not (c.get("profile_ids") or [])]
        if unbound:
            u_total = len(unbound)
            u_won = sum(1 for c in unbound if c.get("stage") == "won")
            u_contacted = sum(1 for c in unbound if c.get("stage") in CONTACTED_OR_BEYOND_STAGES)
            u_replied = sum(1 for c in unbound if c.get("stage") in REPLIED_OR_BEYOND_STAGES)
            u_tier_a = sum(1 for c in unbound if _resolve_customer_tier(c, lead_cache) == "A")
            u_amount = round(
                sum(float(c.get("expected_amount_usd") or 0.0) for c in unbound if c.get("stage") != "dormant"),
                2,
            )
            comparison.append(
                {
                    "profile_id": None,
                    "profile_name": "未绑定画像",
                    "customer_count": u_total,
                    "lead_count": 0,
                    "tier_a_count": u_tier_a,
                    "contacted_or_beyond": u_contacted,
                    "replied_or_beyond": u_replied,
                    "won_count": u_won,
                    "contact_rate": round(u_contacted / u_total * 100, 1) if u_total else 0.0,
                    "won_rate": round(u_won / u_total * 100, 1) if u_total else 0.0,
                    "expected_amount_usd": u_amount,
                }
            )

    comparison.sort(key=lambda item: (-int(item["customer_count"]), -int(item["won_count"]), str(item["profile_name"])))
    return comparison


def build_crm_analytics(
    profile_id: int | None = None,
    *,
    profile_scope: str = "all",
    trend_days: int = 30,
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any]:
    wanted_pid = safe_optional_profile_id(profile_id)
    all_customers = list_customers(None, workspace_id=workspace_id)
    customers = (
        [c for c in all_customers if wanted_pid in (c.get("profile_ids") or [])]
        if wanted_pid is not None
        else list(all_customers)
    )
    total = len(customers)
    lead_cache: dict[int, dict[str, Any] | None] = {}

    funnel = funnel_stats(wanted_pid, workspace_id=workspace_id, customers_override=customers)
    stage_funnel = {
        "total": funnel["total"],
        "counts": funnel["counts"],
        "amounts": funnel["amounts"],
        "stages": [
            {
                "stage": stage,
                "label": STAGE_LABELS[stage],
                "count": funnel["counts"][stage],
                "amount_usd": round(float(funnel["amounts"][stage]), 2),
                "share_pct": round(funnel["counts"][stage] / total * 100, 1) if total else 0.0,
            }
            for stage in STAGES
        ],
        "conversions": funnel["conversions"],
        "won_rate": funnel["won_rate"],
        "expected_amount_usd": funnel["expected_amount_usd"],
    }

    # 1. Country 分布
    country_buckets: dict[str, dict[str, Any]] = {}
    for item in customers:
        raw_country = str(item.get("country") or "").strip() or "未知/未填"
        key = raw_country.lower()
        bucket = country_buckets.get(key)
        if bucket is None:
            bucket = {
                "country": raw_country,
                "count": 0,
                "won_count": 0,
                "expected_amount_usd": 0.0,
            }
            country_buckets[key] = bucket
        bucket["count"] += 1
        if item.get("stage") == "won":
            bucket["won_count"] += 1
        if item.get("stage") != "dormant":
            bucket["expected_amount_usd"] = round(
                bucket["expected_amount_usd"] + float(item.get("expected_amount_usd") or 0.0),
                2,
            )
    country_distribution = [
        {
            **b,
            "share_pct": round(b["count"] / total * 100, 1) if total else 0.0,
            "won_rate": round(b["won_count"] / b["count"] * 100, 1) if b["count"] else 0.0,
        }
        for b in sorted(country_buckets.values(), key=lambda x: (-int(x["count"]), str(x["country"])))
    ]

    # 2. A / B / C Tier 分布
    tier_order = ("A", "B", "C", "unrated")
    tier_counts = {t: 0 for t in tier_order}
    tier_won = {t: 0 for t in tier_order}
    tier_amounts = {t: 0.0 for t in tier_order}
    for item in customers:
        t_val = _resolve_customer_tier(item, lead_cache)
        tier_counts[t_val] += 1
        if item.get("stage") == "won":
            tier_won[t_val] += 1
        if item.get("stage") != "dormant":
            tier_amounts[t_val] = round(tier_amounts[t_val] + float(item.get("expected_amount_usd") or 0.0), 2)

    tier_distribution = (
        [
            {
                "tier": t_val,
                "count": tier_counts[t_val],
                "share_pct": round(tier_counts[t_val] / total * 100, 1) if total else 0.0,
                "won_count": tier_won[t_val],
                "won_rate": round(tier_won[t_val] / tier_counts[t_val] * 100, 1) if tier_counts[t_val] else 0.0,
                "expected_amount_usd": tier_amounts[t_val],
            }
            for t_val in tier_order
        ]
        if total > 0
        else []
    )

    # 3. Source Channel 转化
    channel_buckets: dict[str, dict[str, Any]] = {}
    for item in customers:
        ch = _resolve_customer_channel(item, lead_cache)
        bucket = channel_buckets.get(ch)
        if bucket is None:
            bucket = {
                "source_channel": ch,
                "label": channel_label(ch),
                "total": 0,
                "contacted_or_beyond": 0,
                "replied_or_beyond": 0,
                "won_count": 0,
                "expected_amount_usd": 0.0,
            }
            channel_buckets[ch] = bucket
        bucket["total"] += 1
        stage = str(item.get("stage") or "lead")
        if stage in CONTACTED_OR_BEYOND_STAGES:
            bucket["contacted_or_beyond"] += 1
        if stage in REPLIED_OR_BEYOND_STAGES:
            bucket["replied_or_beyond"] += 1
        if stage == "won":
            bucket["won_count"] += 1
        if stage != "dormant":
            bucket["expected_amount_usd"] = round(
                bucket["expected_amount_usd"] + float(item.get("expected_amount_usd") or 0.0),
                2,
            )

    source_channel_conversion = [
        {
            **b,
            "contact_rate": round(b["contacted_or_beyond"] / b["total"] * 100, 1) if b["total"] else 0.0,
            "reply_rate": round(b["replied_or_beyond"] / b["total"] * 100, 1) if b["total"] else 0.0,
            "won_rate": round(b["won_count"] / b["total"] * 100, 1) if b["total"] else 0.0,
        }
        for b in sorted(channel_buckets.values(), key=lambda x: (-int(x["total"]), str(x["source_channel"])))
    ]

    # 4. Persona / Profile 表现对比
    profile_comparison = _aggregate_profile_comparison(
        selected_profile_id=wanted_pid,
        all_workspace_customers=all_customers,
        lead_cache=lead_cache,
        workspace_id=workspace_id,
    )

    # 5. Recent Activity Trend
    customer_ids = [int(c["id"]) for c in customers if c.get("id") is not None]
    recent_activity_trend = _aggregate_recent_activity_trend(
        profile_id=wanted_pid,
        customer_ids=customer_ids,
        days=trend_days,
        workspace_id=workspace_id,
    )

    return {
        "selected_profile_id": wanted_pid,
        "profile_scope": profile_scope,
        "total_customers": total,
        "won_count": funnel["counts"]["won"],
        "won_rate": funnel["won_rate"],
        "expected_amount_usd": funnel["expected_amount_usd"],
        "country_distribution": country_distribution,
        "stage_funnel": stage_funnel,
        "tier_distribution": tier_distribution,
        "tier_counts": tier_counts,
        "source_channel_conversion": source_channel_conversion,
        "profile_comparison": profile_comparison,
        "recent_activity_trend": recent_activity_trend,
        "requires_human_gate": True,
        "auto_send": False,
    }
