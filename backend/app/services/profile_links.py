"""客户画像（product_profiles）与客户线索（leads / crm_customers）多对多关联与兼容层。

支持特性：
1. 每条客户记录或线索可关联 0 个（历史空 profile_id 兼容）、1 个或多个客户画像（profile_ids）。
2. 去重/合并/导入时非破坏性保留并追加已有客户画像关联，绝不覆盖或丢失旧关联。
3. 同时维护记录上的 profile_ids_json 与轻量关联表 customer_profile_links / lead_profile_links，
   支持按单个 profile_id 精确筛选、按「全部客户画像」汇总查询，以及批量统计每个客户画像关联的线索数。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..db import dumps, get_conn, loads
from ..timeutil import now_iso


def safe_optional_profile_id(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if not text:
        return None
    try:
        pid = int(text)
    except ValueError:
        return None
    return pid if pid > 0 else None


def merge_profile_ids(*sources: Any) -> list[int]:
    """按出现顺序合并并去重所有有效正整数 profile_id；兼容 None / 空串 / JSON 字符串 / 整数 / 列表。"""
    result: list[int] = []
    seen: set[int] = set()

    def _collect(item: Any) -> None:
        if item is None or isinstance(item, bool):
            return
        if isinstance(item, int):
            if item > 0 and item not in seen:
                seen.add(item)
                result.append(item)
            return
        if isinstance(item, str):
            text = item.strip()
            if not text:
                return
            if text.startswith("["):
                parsed = loads(text, [])
                if isinstance(parsed, list):
                    for sub in parsed:
                        _collect(sub)
                return
            pid = safe_optional_profile_id(text)
            if pid and pid not in seen:
                seen.add(pid)
                result.append(pid)
            return
        if isinstance(item, (list, tuple, set)):
            for sub in item:
                _collect(sub)

    for src in sources:
        _collect(src)
    return result


def get_profile_name_map(conn: sqlite3.Connection | None = None) -> dict[int, str]:
    if conn is not None:
        rows = conn.execute("SELECT id, name FROM product_profiles").fetchall()
        return {int(r["id"]): str(r["name"] or "").strip() for r in rows}
    with get_conn() as c:
        rows = c.execute("SELECT id, name FROM product_profiles").fetchall()
    return {int(r["id"]): str(r["name"] or "").strip() for r in rows}


def sync_customer_profile_links(
    conn: sqlite3.Connection,
    customer_id: int,
    profile_ids: list[int],
    *,
    workspace_id: str = "default",
) -> None:
    clean_ids = merge_profile_ids(profile_ids)
    stamp = now_iso()
    for pid in clean_ids:
        conn.execute(
            """
            INSERT OR IGNORE INTO customer_profile_links (workspace_id, customer_id, profile_id, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (workspace_id, int(customer_id), int(pid), stamp),
        )


def sync_lead_profile_links(
    conn: sqlite3.Connection,
    lead_id: int,
    profile_ids: list[int],
    *,
    workspace_id: str = "default",
) -> None:
    clean_ids = merge_profile_ids(profile_ids)
    stamp = now_iso()
    for pid in clean_ids:
        conn.execute(
            """
            INSERT OR IGNORE INTO lead_profile_links (workspace_id, lead_id, profile_id, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (workspace_id, int(lead_id), int(pid), stamp),
        )


def load_customer_links_map(
    conn: sqlite3.Connection,
    *,
    workspace_id: str = "default",
    customer_id: int | None = None,
) -> dict[int, list[int]]:
    if customer_id is not None:
        rows = conn.execute(
            "SELECT customer_id, profile_id FROM customer_profile_links WHERE workspace_id = ? AND customer_id = ? ORDER BY id ASC",
            (workspace_id, int(customer_id)),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT customer_id, profile_id FROM customer_profile_links WHERE workspace_id = ? ORDER BY id ASC",
            (workspace_id,),
        ).fetchall()
    mapping: dict[int, list[int]] = {}
    for row in rows:
        cid = int(row["customer_id"])
        pid = safe_optional_profile_id(row["profile_id"])
        if pid:
            bucket = mapping.setdefault(cid, [])
            if pid not in bucket:
                bucket.append(pid)
    return mapping


def load_lead_links_map(
    conn: sqlite3.Connection,
    *,
    workspace_id: str = "default",
    lead_id: int | None = None,
) -> dict[int, list[int]]:
    if lead_id is not None:
        rows = conn.execute(
            "SELECT lead_id, profile_id FROM lead_profile_links WHERE workspace_id = ? AND lead_id = ? ORDER BY id ASC",
            (workspace_id, int(lead_id)),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT lead_id, profile_id FROM lead_profile_links WHERE workspace_id = ? ORDER BY id ASC",
            (workspace_id,),
        ).fetchall()
    mapping: dict[int, list[int]] = {}
    for row in rows:
        lid = int(row["lead_id"])
        pid = safe_optional_profile_id(row["profile_id"])
        if pid:
            bucket = mapping.setdefault(lid, [])
            if pid not in bucket:
                bucket.append(pid)
    return mapping


def resolve_record_profiles(
    row: dict[str, Any],
    *,
    table_links: list[int] | None = None,
    name_map: dict[int, str] | None = None,
) -> tuple[int | None, list[int], list[str]]:
    """统一提取单条记录的 (primary_profile_id, profile_ids, profile_names)，兼容历史空 profile_id。"""
    raw_primary = safe_optional_profile_id(row.get("profile_id"))
    pids = merge_profile_ids(raw_primary, row.get("profile_ids_json"), row.get("profile_ids"), table_links)
    primary = raw_primary if raw_primary is not None else (pids[0] if pids else None)
    names: list[str] = []
    if name_map and pids:
        for pid in pids:
            nm = name_map.get(pid)
            if nm and nm not in names:
                names.append(nm)
    return primary, pids, names


def compute_all_profile_counts(workspace_id: str = "default") -> dict[int, dict[str, int]]:
    """批量统计每个客户画像关联的客户数（crm_customers）、线索池数（leads）与去重总客户线索数。"""
    with get_conn() as conn:
        cust_links = load_customer_links_map(conn, workspace_id=workspace_id)
        lead_links = load_lead_links_map(conn, workspace_id=workspace_id)
        cust_rows = conn.execute(
            "SELECT id, profile_id, profile_ids_json, lead_id, domain FROM crm_customers WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
        lead_rows = conn.execute(
            "SELECT id, profile_id, profile_ids_json, matched_customer_id, domain FROM leads WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()

    cust_by_profile: dict[int, set[int]] = {}
    covered_lead_ids_by_profile: dict[int, set[int]] = {}
    covered_domains_by_profile: dict[int, set[str]] = {}

    for row in cust_rows:
        cid = int(row["id"])
        pids = merge_profile_ids(row["profile_id"], row["profile_ids_json"], cust_links.get(cid))
        lid = safe_optional_profile_id(row["lead_id"])
        dom = str(row["domain"] or "").strip().lower()
        for pid in pids:
            cust_by_profile.setdefault(pid, set()).add(cid)
            if lid:
                covered_lead_ids_by_profile.setdefault(pid, set()).add(lid)
            if dom:
                covered_domains_by_profile.setdefault(pid, set()).add(dom)

    leads_by_profile: dict[int, set[int]] = {}
    unpromoted_leads_by_profile: dict[int, set[int]] = {}

    for row in lead_rows:
        lid = int(row["id"])
        pids = merge_profile_ids(row["profile_id"], row["profile_ids_json"], lead_links.get(lid))
        matched_cid = safe_optional_profile_id(row["matched_customer_id"])
        dom = str(row["domain"] or "").strip().lower()
        for pid in pids:
            leads_by_profile.setdefault(pid, set()).add(lid)
            cust_set = cust_by_profile.get(pid, set())
            lead_cov = covered_lead_ids_by_profile.get(pid, set())
            dom_cov = covered_domains_by_profile.get(pid, set())
            if lid in lead_cov or (matched_cid and matched_cid in cust_set) or (dom and dom in dom_cov):
                continue
            unpromoted_leads_by_profile.setdefault(pid, set()).add(lid)

    all_pids = set(cust_by_profile.keys()) | set(leads_by_profile.keys())
    counts: dict[int, dict[str, int]] = {}
    for pid in all_pids:
        c_cnt = len(cust_by_profile.get(pid, set()))
        l_cnt = len(leads_by_profile.get(pid, set()))
        total_cnt = c_cnt + len(unpromoted_leads_by_profile.get(pid, set()))
        counts[pid] = {
            "customer_count": c_cnt,
            "lead_count": l_cnt,
            "linked_lead_count": total_cnt,
            "linked_customer_count": total_cnt,
        }
    return counts


def detach_deleted_profile(conn: sqlite3.Connection, deleted_profile_id: int) -> None:
    """删除客户画像时清理关联表，并将仍关联其他画像的客户记录平滑切换到剩余画像或置空。"""
    target = int(deleted_profile_id)
    conn.execute("DELETE FROM customer_profile_links WHERE profile_id = ?", (target,))
    conn.execute("DELETE FROM lead_profile_links WHERE profile_id = ?", (target,))

    cust_rows = conn.execute(
        "SELECT id, profile_id, profile_ids_json FROM crm_customers WHERE profile_id = ? OR profile_ids_json LIKE ?",
        (target, f"%{target}%"),
    ).fetchall()
    for row in cust_rows:
        cid = int(row["id"])
        remaining = [pid for pid in merge_profile_ids(row["profile_id"], row["profile_ids_json"]) if pid != target]
        old_primary = safe_optional_profile_id(row["profile_id"])
        new_primary = old_primary if (old_primary and old_primary != target) else (remaining[0] if remaining else None)
        conn.execute(
            "UPDATE crm_customers SET profile_id = ?, profile_ids_json = ? WHERE id = ?",
            (new_primary, dumps(remaining), cid),
        )

    lead_rows = conn.execute(
        "SELECT id, profile_id, profile_ids_json FROM leads WHERE profile_ids_json LIKE ?",
        (f"%{target}%",),
    ).fetchall()
    for row in lead_rows:
        lid = int(row["id"])
        old_primary = safe_optional_profile_id(row["profile_id"])
        if old_primary == target:
            continue  # 主关联若走 ON DELETE CASCADE 将被级联清理，否则保持剩余关联
        remaining = [pid for pid in merge_profile_ids(old_primary, row["profile_ids_json"]) if pid != target]
        conn.execute("UPDATE leads SET profile_ids_json = ? WHERE id = ?", (dumps(remaining), lid))
