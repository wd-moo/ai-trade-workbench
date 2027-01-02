"""按档案隔离的邮箱/域名抑制名单，并在生成或查看开发信时拦截。"""

from __future__ import annotations

import csv
import io
from typing import Any

from ...db import get_conn, row_to_dict
from ...timeutil import now_iso
from ..pipeline.store import get_lead, list_contacts, list_leads, update_lead
from ..pipeline.textutil import normalize_domain
from ..settings_store import get_public_settings

REASONS = (
    "unsubscribed",
    "bounced",
    "replied",
    "competitor",
    "manual_block",
)

PROFILE_ONLY_REASONS = {"competitor"}

REASON_ALIASES = {
    "unsubscribed": "unsubscribed",
    "unsubscribe": "unsubscribed",
    "退订": "unsubscribed",
    "bounced": "bounced",
    "bounce": "bounced",
    "退信": "bounced",
    "replied": "replied",
    "reply": "replied",
    "已回复": "replied",
    "competitor": "competitor",
    "同行": "competitor",
    "manual_block": "manual_block",
    "manual": "manual_block",
    "人工屏蔽": "manual_block",
    "屏蔽": "manual_block",
}

MATCH_TYPES = ("email", "domain")

PUBLIC_EMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "yahoo.com",
    "qq.com",
    "163.com",
    "126.com",
    "yeah.net",
    "sina.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
}


def normalize_email(value: str | None) -> str:
    return (value or "").strip().lower()


def normalize_match_domain(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if "@" in raw and "://" not in raw:
        raw = raw.split("@", 1)[1]
    return normalize_domain(raw)


def normalize_reason(value: str | None) -> str:
    key = (value or "").strip().lower()
    reason = REASON_ALIASES.get(key) or REASON_ALIASES.get((value or "").strip())
    if reason not in REASONS:
        raise ValueError("抑制原因必须是 unsubscribed / bounced / replied / competitor / manual_block")
    return reason


def infer_match(email: str | None = None, domain: str | None = None, match_type: str | None = None, match_value: str | None = None) -> tuple[str, str]:
    kind = (match_type or "").strip().lower()
    raw = (match_value or email or domain or "").strip()
    if not raw:
        raise ValueError("请提供邮箱或域名")
    if kind not in MATCH_TYPES:
        kind = "email" if "@" in raw and "://" not in raw else "domain"
    if kind == "email":
        value = normalize_email(raw)
        if "@" not in value or "." not in value.split("@", 1)[-1]:
            raise ValueError("邮箱格式无效")
        return "email", value
    value = normalize_match_domain(raw)
    if not value or "." not in value:
        raise ValueError("域名格式无效")
    if value in PUBLIC_EMAIL_DOMAINS:
        raise ValueError(f"{value} 是公共邮箱域名，不能按整域抑制。请改为按具体邮箱抑制。")
    return "domain", value


def current_profile_id(profile_id: int | None = None) -> int | None:
    if profile_id:
        return int(profile_id)
    settings = get_public_settings()
    value = settings.get("current_profile_id")
    return int(value) if value else None


def list_entries(
    workspace_id: str = "default",
    query: str | None = None,
    profile_id: int | None = None,
) -> list[dict[str, Any]]:
    pid = current_profile_id(profile_id)
    sql = "SELECT * FROM suppression_entries WHERE workspace_id = ?"
    params: list[Any] = [workspace_id]
    if pid:
        sql += " AND (profile_id = ? OR shared = 1 OR profile_id IS NULL)"
        params.append(pid)
    needle = (query or "").strip().lower()
    if needle:
        sql += " AND (match_value LIKE ? OR reason LIKE ? OR IFNULL(note, '') LIKE ?)"
        like = f"%{needle}%"
        params.extend([like, like, like])
    sql += " ORDER BY id DESC"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_decorate(row_to_dict(row) or {}) for row in rows]


def get_entry(entry_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM suppression_entries WHERE id = ?", (entry_id,)).fetchone()
    data = row_to_dict(row)
    return _decorate(data) if data else None


def add_entry(
    *,
    workspace_id: str = "default",
    profile_id: int | None = None,
    email: str | None = None,
    domain: str | None = None,
    match_type: str | None = None,
    match_value: str | None = None,
    reason: str = "manual_block",
    note: str | None = None,
    source: str = "manual",
    scan: bool = True,
    shared: bool = False,
) -> dict[str, Any]:
    kind, value = infer_match(email=email, domain=domain, match_type=match_type, match_value=match_value)
    reason_key = normalize_reason(reason)
    pid = None if shared else current_profile_id(profile_id)
    if reason_key in PROFILE_ONLY_REASONS:
        if not pid:
            raise ValueError("「同行」只对单个档案成立，请先选择当前档案后再添加。")
        shared = False
    if not shared and not pid:
        raise ValueError("请先选择当前档案，再添加抑制名单。")
    stamp = now_iso()
    with get_conn() as conn:
        existing = conn.execute(
            """
            SELECT id FROM suppression_entries
            WHERE workspace_id = ? AND IFNULL(profile_id, 0) = ? AND match_type = ? AND match_value = ?
            """,
            (workspace_id, int(pid or 0), kind, value),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE suppression_entries
                SET reason = ?, note = ?, source = ?, profile_id = ?, shared = ?, updated_at = ?
                WHERE id = ?
                """,
                (reason_key, note, source, pid, 1 if shared else 0, stamp, int(existing["id"])),
            )
            entry_id = int(existing["id"])
        else:
            cur = conn.execute(
                """
                INSERT INTO suppression_entries (
                    workspace_id, match_type, match_value, reason, note, source,
                    profile_id, shared, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (workspace_id, kind, value, reason_key, note, source, pid, 1 if shared else 0, stamp, stamp),
            )
            entry_id = int(cur.lastrowid)
    if scan:
        scan_workspace(workspace_id)
    entry = get_entry(entry_id)
    assert entry is not None
    return entry


class SuppressionForbidden(PermissionError):
    """当前档案无权删除该抑制条目。"""


class SuppressionConfirmRequired(ValueError):
    """删除共享抑制条目前必须明确确认。"""


def remove_entry(
    entry_id: int,
    workspace_id: str = "default",
    profile_id: int | None = None,
    confirm_shared: bool = False,
) -> dict[str, Any]:
    entry = get_entry(entry_id)
    if entry is None or (entry.get("workspace_id") or "default") != workspace_id:
        raise ValueError("抑制名单条目不存在")
    current = current_profile_id(profile_id)
    shared = bool(entry.get("shared"))
    owner = entry.get("profile_id")
    if not shared and owner not in (None, "", 0) and current and int(owner) != int(current):
        raise SuppressionForbidden("不能删除其他档案的专属抑制条目")
    if not shared and owner not in (None, "", 0) and not current:
        raise SuppressionForbidden("不能删除其他档案的专属抑制条目")
    if shared and not confirm_shared:
        raise SuppressionConfirmRequired("这是所有档案共享的抑制条目，删除会影响所有档案。请确认后再删除。")
    with get_conn() as conn:
        conn.execute("DELETE FROM suppression_entries WHERE id = ?", (entry_id,))
    scan_workspace(workspace_id)
    return {"ok": True, "removed": entry}


MAX_SUPPRESSION_IMPORT_ROWS = 500


def import_csv(csv_text: str, workspace_id: str = "default", profile_id: int | None = None) -> dict[str, Any]:
    text = (csv_text or "").lstrip("\ufeff")
    if not text.strip():
        raise ValueError("CSV 内容为空")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV 缺少表头")
    rows = list(reader)
    if len(rows) > MAX_SUPPRESSION_IMPORT_ROWS:
        raise ValueError(f"单次最多导入 {MAX_SUPPRESSION_IMPORT_ROWS} 行数据")
    created = 0
    updated = 0
    errors: list[str] = []
    pid = current_profile_id(profile_id)
    for index, row in enumerate(rows, start=2):
        payload = {str(key or "").strip().lower(): (value or "").strip() for key, value in row.items()}
        try:
            before = _find_existing(
                workspace_id,
                pid,
                email=payload.get("email"),
                domain=payload.get("domain"),
                match_type=payload.get("match_type") or payload.get("type"),
                match_value=payload.get("match_value") or payload.get("value") or payload.get("email") or payload.get("domain"),
            )
            add_entry(
                workspace_id=workspace_id,
                profile_id=pid,
                email=payload.get("email") or None,
                domain=payload.get("domain") or None,
                match_type=payload.get("match_type") or payload.get("type") or None,
                match_value=payload.get("match_value") or payload.get("value") or None,
                reason=payload.get("reason") or "manual_block",
                note=payload.get("note") or payload.get("notes") or None,
                source="csv",
                scan=False,
            )
            if before:
                updated += 1
            else:
                created += 1
        except ValueError as exc:
            errors.append(f"第 {index} 行：{exc}")
    scan_workspace(workspace_id)
    return {
        "ok": True,
        "created": created,
        "updated": updated,
        "error_count": len(errors),
        "errors": errors[:20],
        "items": list_entries(workspace_id, profile_id=pid),
        "auto_send": False,
    }


def match_lead(lead: dict[str, Any], workspace_id: str | None = None) -> dict[str, Any] | None:
    ws = workspace_id or lead.get("workspace_id") or "default"
    profile_id = int(lead["profile_id"]) if lead.get("profile_id") else None
    emails = [normalize_email(item.get("email")) for item in (lead.get("contacts") or list_contacts(int(lead["id"]))) if item.get("email")]
    domains = set()
    lead_domain = normalize_match_domain(lead.get("domain") or lead.get("website"))
    if lead_domain:
        domains.add(lead_domain)
    for email in emails:
        if "@" in email:
            domains.add(normalize_match_domain(email.split("@", 1)[1]))
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM suppression_entries WHERE workspace_id = ?",
            (ws,),
        ).fetchall()
    for row in rows:
        item = _decorate(row_to_dict(row) or {})
        if not _entry_applies(item, profile_id):
            continue
        kind = item.get("match_type")
        value = item.get("match_value") or ""
        if kind == "email" and value in emails:
            return item
        if kind == "domain" and value in domains:
            return item
    return None


def apply_suppression_for_lead(lead: dict[str, Any] | int, workspace_id: str | None = None) -> dict[str, Any] | None:
    data = get_lead(lead) if isinstance(lead, int) else lead
    if not data:
        return None
    hit = match_lead(data, workspace_id=workspace_id)
    lead_id = int(data["id"])
    if hit:
        reason = hit.get("reason") or "manual_block"
        update_lead(
            lead_id,
            status="suppressed",
            pipeline_status="suppressed",
            fail_reason=f"命中抑制名单（{reason}）：{hit.get('match_type')} {hit.get('match_value')}",
        )
        _pause_open_followups(lead_id, f"suppressed:{reason}")
        return hit
    if (data.get("status") == "suppressed") or (data.get("pipeline_status") == "suppressed"):
        restored = "approved" if _first_draft_status(lead_id) == "approved" else (
            "needs_review" if _first_draft_status(lead_id) else "new"
        )
        update_lead(
            lead_id,
            status=restored,
            pipeline_status=restored if restored != "new" else "queued",
            fail_reason=None,
        )
        _restore_paused_followups(lead_id)
    return None


def scan_profile(profile_id: int | None = None, workspace_id: str = "default") -> list[dict[str, Any]]:
    hits = []
    for lead in list_leads(profile_id, workspace_id=workspace_id):
        hit = apply_suppression_for_lead(lead, workspace_id=workspace_id)
        if hit:
            hits.append({"lead_id": lead["id"], "entry": hit})
    return hits


def scan_workspace(workspace_id: str = "default") -> list[dict[str, Any]]:
    return scan_profile(None, workspace_id=workspace_id)


def assert_lead_allowed(lead: dict[str, Any] | int, action: str = "继续跟进") -> None:
    data = get_lead(lead) if isinstance(lead, int) else lead
    if not data:
        raise ValueError("线索不存在")
    hit = apply_suppression_for_lead(data)
    if hit:
        raise ValueError(
            f"该线索命中抑制名单（{hit.get('reason')} / {hit.get('match_value')}），已标为 suppressed，不能{action}。"
        )


def _entry_applies(entry: dict[str, Any], profile_id: int | None) -> bool:
    if int(entry.get("shared") or 0) == 1 or entry.get("profile_id") in (None, "", 0):
        return True
    if profile_id is None:
        return False
    return int(entry.get("profile_id") or 0) == int(profile_id)


def _decorate(item: dict[str, Any]) -> dict[str, Any]:
    shared = int(item.get("shared") or 0) == 1 or item.get("profile_id") in (None, "")
    item["shared"] = shared
    item["scope_label"] = "所有档案共享" if shared else "仅当前档案"
    return item


def _find_existing(
    workspace_id: str,
    profile_id: int | None,
    *,
    email: str | None,
    domain: str | None,
    match_type: str | None,
    match_value: str | None,
) -> dict[str, Any] | None:
    try:
        kind, value = infer_match(email=email, domain=domain, match_type=match_type, match_value=match_value)
    except ValueError:
        return None
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT * FROM suppression_entries
            WHERE workspace_id = ? AND IFNULL(profile_id, 0) = ? AND match_type = ? AND match_value = ?
            """,
            (workspace_id, int(profile_id or 0), kind, value),
        ).fetchone()
    data = row_to_dict(row)
    return _decorate(data) if data else None


def _first_draft_status(lead_id: int) -> str | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT status FROM email_drafts WHERE lead_id = ? AND round = 0 ORDER BY id DESC LIMIT 1",
            (lead_id,),
        ).fetchone()
    return str(row["status"]) if row else None


def _pause_open_followups(lead_id: int, reason: str) -> None:
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE follow_up_tasks
            SET status = 'paused', paused_reason = ?, completed_at = COALESCE(completed_at, ?)
            WHERE lead_id = ? AND status IN ('pending', 'due')
            """,
            (reason, stamp, lead_id),
        )


def _restore_paused_followups(lead_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE follow_up_tasks
            SET status = 'pending', paused_reason = NULL, completed_at = NULL
            WHERE lead_id = ?
              AND status = 'paused'
              AND (
                    IFNULL(paused_reason, '') LIKE 'suppressed:%'
                    OR paused_reason = 'customer_replied'
              )
            """,
            (lead_id,),
        )
