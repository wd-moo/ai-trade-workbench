"""人工发信批次与 3/7/14 天跟进排期。系统只记录发出，绝不自动发信。"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from ...db import get_conn, loads, row_to_dict
from ...timeutil import now_iso, today_iso
from ..jobs import create_contract_job, list_events, transition_job
from ..pipeline.outreach import build_drafts
from ..pipeline.profile_terms import conflict_needles, product_label, signature_lines
from ..pipeline.review import review_draft
from ..pipeline.store import get_draft, get_lead, list_contacts, list_drafts, list_leads, update_draft, update_lead
from ..pipeline.textutil import normalize_domain
from ..profiles import get_profile
from ..settings_store import get_public_settings
from .suppression import add_entry, apply_suppression_for_lead, assert_lead_allowed, scan_profile

FOLLOWUP_OFFSETS = (3, 7, 14)
OPEN_TASK_STATUSES = ("pending", "due")
COMPLIANCE_NOTE = "系统不提供任何自动发邮件或发消息功能。标记已发出只记录人工操作，不会发送邮件。"
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t")


class FollowupConflict(ValueError):
    """重复标记等冲突，接口层映射为 409。"""


def due_followup_counts(workspace_id: str = "default", profile_id: int | None = None) -> dict[str, int]:
    today = today_iso()
    sql = """
        SELECT
            SUM(CASE WHEN t.due_date = ? THEN 1 ELSE 0 END) AS due_today,
            SUM(CASE WHEN t.due_date < ? THEN 1 ELSE 0 END) AS overdue,
            SUM(CASE WHEN t.due_date > ? THEN 1 ELSE 0 END) AS upcoming
        FROM follow_up_tasks t
        JOIN leads l ON l.id = t.lead_id
        WHERE t.workspace_id = ?
          AND t.status IN ('pending', 'due')
          AND t.due_date IS NOT NULL
          AND IFNULL(l.status, '') != 'suppressed'
          AND IFNULL(l.pipeline_status, '') != 'suppressed'
    """
    params: list[Any] = [today, today, today, workspace_id]
    if profile_id:
        sql += " AND l.profile_id = ?"
        params.append(profile_id)
    with get_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    due_today = int(row["due_today"] or 0) if row else 0
    overdue = int(row["overdue"] or 0) if row else 0
    upcoming = int(row["upcoming"] or 0) if row else 0
    return {
        "due_today": due_today,
        "overdue": overdue,
        "due_total": due_today + overdue,
        "upcoming": upcoming,
    }


def get_workbench(profile_id: int | None = None, workspace_id: str = "default") -> dict[str, Any]:
    profile = _resolve_profile(profile_id)
    pid = int(profile["id"]) if profile else None
    if pid:
        scan_profile(pid, workspace_id=workspace_id)
    pending_first = _pending_first_touch(pid, workspace_id)
    due_items = _list_tasks(pid, workspace_id, due_only=True)
    upcoming = _list_tasks(pid, workspace_id, due_only=False, upcoming_only=True)
    counts = due_followup_counts(workspace_id, pid)
    return {
        "profile": _profile_brief(profile),
        "pending_first_touch": pending_first,
        "due_followups": due_items,
        "upcoming_followups": upcoming,
        "batches": list_batches(workspace_id, pid),
        "counts": counts,
        "follow_up_due_today": counts["due_total"],
        "follow_up_upcoming": counts["upcoming"],
        "auto_send": False,
        "compliance": {"auto_send": False, "note": COMPLIANCE_NOTE},
    }


def mark_first_sent(
    draft_ids: list[int],
    *,
    sent_at: str | None = None,
    channel_note: str | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    if not draft_ids:
        raise ValueError("请选择要标记已首触发出的草稿")
    stamp = parse_sent_at(sent_at)
    prepared: list[tuple[dict[str, Any], dict[str, Any]]] = []
    profile_ids: set[int] = set()
    already_marked: list[int] = []
    for draft_id in draft_ids:
        draft = get_draft(int(draft_id))
        if draft is None:
            raise ValueError(f"草稿不存在：{draft_id}")
        if int(draft.get("round") or 0) != 0:
            raise ValueError("只能对首触开发信标记已发出")
        if draft.get("status") != "approved":
            raise ValueError("只有审核通过的首触草稿才能标记已发出")
        if draft.get("marked_sent_at"):
            already_marked.append(int(draft["id"]))
            continue
        lead = get_lead(int(draft["lead_id"]))
        if lead is None:
            raise ValueError("线索不存在")
        assert_lead_allowed(lead, "标记首触发出")
        _review_or_block(lead, draft, action="标记首触发出")
        profile_ids.add(int(lead["profile_id"]))
        prepared.append((lead, draft))
    if already_marked and not prepared:
        raise FollowupConflict("该首触已经标记为人工发出，不能重复标记。")
    if already_marked:
        raise FollowupConflict("所选草稿中包含已标记发出的首触，不能重复标记。")
    if len(profile_ids) > 1:
        raise ValueError("不能跨档案批量标记首触发出，请按当前档案分别操作。")
    profile_id = next(iter(profile_ids)) if profile_ids else None
    batch_id = uuid.uuid4().hex[:12]
    records = []
    marked_ids: list[int] = []
    try:
        for lead, draft in prepared:
            _mark_draft_sent(int(draft["id"]), stamp)
            marked_ids.append(int(draft["id"]))
            _schedule_followups(lead, draft, stamp, workspace_id)
            records.append(
                {
                    "lead_id": int(lead["id"]),
                    "draft_id": int(draft["id"]),
                    "round": 0,
                    "follow_up_task_id": None,
                }
            )
        _insert_batch(batch_id, workspace_id, profile_id, stamp, channel_note, records)
    except Exception:
        _rollback_first_sent(marked_ids)
        raise
    return {
        "ok": True,
        "batch_id": batch_id,
        "sent_at": stamp,
        "item_count": len(records),
        "auto_send": False,
        "workbench": get_workbench(profile_id, workspace_id),
    }


def save_followup_draft(task_id: int, edits: dict[str, Any] | None = None) -> dict[str, Any]:
    task = _get_task(task_id)
    lead = get_lead(int(task["lead_id"]))
    if lead is None:
        raise ValueError("线索不存在")
    apply_suppression_for_lead(lead)
    lead = get_lead(int(task["lead_id"])) or lead
    draft = _task_draft(task)
    edits = edits or {}
    content = {
        key: edits[key]
        for key in ("subject", "body_en", "body_zh")
        if key in edits and edits[key] is not None
    }
    if content:
        draft = update_draft(
            int(draft["id"]),
            subject=content.get("subject", draft.get("subject")),
            body_en=content.get("body_en", draft.get("body_en")),
            body_zh=content.get("body_zh", draft.get("body_zh")),
        )
    review = _review_followup(lead, draft)
    update_draft(int(draft["id"]), review_result_json=review, check_result_json=review, requires_human_gate=1)
    item = _serialize_task(_get_task(task_id))
    item["review_result"] = review
    if review.get("decision") == "block":
        item["blocked"] = True
        if _review_suppressed(review):
            item["block_message"] = "该线索命中抑制名单，已标为 suppressed，不能标记跟进已发。"
        else:
            item["block_message"] = "跟进草稿触发红线拦截。请先改稿清除冲突词或承诺类红线，再标记已发。"
    return item


def mark_followup_sent(
    task_id: int,
    *,
    edits: dict[str, Any] | None = None,
    sent_at: str | None = None,
    channel_note: str | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    saved = save_followup_draft(task_id, edits)
    if saved.get("review_result", {}).get("decision") == "block":
        raise ValueError(saved.get("block_message") or "跟进草稿触发红线拦截，不能标记已发")
    task = _get_task(task_id)
    if task.get("status") not in OPEN_TASK_STATUSES:
        raise ValueError("该跟进任务当前不可标记已发")
    lead = get_lead(int(task["lead_id"]))
    if lead is None:
        raise ValueError("线索不存在")
    assert_lead_allowed(lead, "标记跟进已发")
    stamp = parse_sent_at(sent_at)
    draft = _task_draft(task)
    _mark_draft_sent(int(draft["id"]), stamp)
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE follow_up_tasks
            SET status = 'sent', sent_at = ?, channel_note = ?, completed_at = ?
            WHERE id = ?
            """,
            (stamp, channel_note, stamp, task_id),
        )
    _complete_task_job(task, "sent")
    batch_id = uuid.uuid4().hex[:12]
    _insert_batch(
        batch_id,
        workspace_id,
        int(lead["profile_id"]),
        stamp,
        channel_note,
        [
            {
                "lead_id": int(lead["id"]),
                "draft_id": int(draft["id"]),
                "round": int(task.get("round") or 0),
                "follow_up_task_id": task_id,
            }
        ],
    )
    return {
        "ok": True,
        "batch_id": batch_id,
        "auto_send": False,
        "task": _serialize_task(_get_task(task_id)),
        "counts": due_followup_counts(workspace_id, int(lead["profile_id"])),
    }


def skip_followup(task_id: int, reason: str | None = None) -> dict[str, Any]:
    task = _get_task(task_id)
    if task.get("status") not in OPEN_TASK_STATUSES:
        raise ValueError("该跟进任务当前不可跳过")
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE follow_up_tasks
            SET status = 'skipped', skip_reason = ?, completed_at = ?
            WHERE id = ?
            """,
            (reason or "人工跳过本次跟进", stamp, task_id),
        )
    _complete_task_job(task, "skipped")
    return {"ok": True, "auto_send": False, "task": _serialize_task(_get_task(task_id))}


def mark_replied(
    lead_id: int,
    *,
    add_suppression: bool = True,
    workspace_id: str = "default",
    note: str | None = None,
) -> dict[str, Any]:
    lead = get_lead(lead_id)
    if lead is None:
        raise ValueError("线索不存在")
    stamp = now_iso()
    paused = []
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM follow_up_tasks
            WHERE lead_id = ? AND status IN ('pending', 'due') AND offset_days >= 7
            """,
            (lead_id,),
        ).fetchall()
        for row in rows:
            conn.execute(
                """
                UPDATE follow_up_tasks
                SET status = 'paused', paused_reason = 'customer_replied', completed_at = ?
                WHERE id = ?
                """,
                (stamp, int(row["id"])),
            )
            paused.append(int(row["id"]))
        conn.execute(
            "UPDATE leads SET notes = ?, updated_at = ? WHERE id = ?",
            ((lead.get("notes") or "") + " 客户已回复，已暂停后续跟进。", stamp, lead_id),
        )
    for task_id in paused:
        _complete_task_job(_get_task(task_id), "replied_paused")
    suppression = None
    if add_suppression:
        contact = _primary_contact(lead)
        if contact and contact.get("email"):
            suppression = add_entry(
                workspace_id=workspace_id,
                profile_id=int(lead["profile_id"]),
                email=contact.get("email"),
                reason="replied",
                note=note or "客户已回复，不再自动跟进",
                source="replied_action",
            )
        elif lead.get("domain") or lead.get("website"):
            suppression = add_entry(
                workspace_id=workspace_id,
                profile_id=int(lead["profile_id"]),
                domain=lead.get("domain") or lead.get("website"),
                reason="replied",
                note=note or "客户已回复，不再自动跟进",
                source="replied_action",
            )
        apply_suppression_for_lead(lead_id, workspace_id=workspace_id)
    return {
        "ok": True,
        "paused_task_ids": paused,
        "suppression": suppression,
        "auto_send": False,
        "counts": due_followup_counts(workspace_id, int(lead["profile_id"])),
    }


def export_due_csv(profile_id: int | None = None, workspace_id: str = "default") -> str:
    profile = _resolve_profile(profile_id)
    pid = int(profile["id"]) if profile else None
    if pid:
        scan_profile(pid, workspace_id=workspace_id)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "company_name",
            "website",
            "email",
            "round",
            "offset_days",
            "due_date",
            "subject",
            "body_en",
            "status",
            "requires_human_gate",
            "auto_send",
            "sender_signature",
            "product",
            "review_decision",
            "blocked",
        ]
    )
    brief = _profile_brief(profile)
    for item in _list_tasks(pid, workspace_id, due_only=True):
        review = item.get("review_result") or {}
        blocked = (review.get("decision") or review.get("review_status")) == "block"
        if blocked:
            continue
        writer.writerow(
            [
                _csv_cell(item.get("company_name")),
                _csv_cell(item.get("website")),
                _csv_cell(item.get("email") or ""),
                item.get("round"),
                item.get("offset_days"),
                item.get("due_date"),
                _csv_cell(item.get("subject")),
                _csv_cell(item.get("body_en")),
                item.get("status"),
                "true",
                "false",
                _csv_cell(brief.get("sender_signature") or ""),
                _csv_cell(brief.get("product") or ""),
                review.get("decision") or "",
                "false",
            ]
        )
    return output.getvalue()


def list_batches(workspace_id: str = "default", profile_id: int | None = None, limit: int = 20) -> list[dict[str, Any]]:
    sql = "SELECT * FROM manual_send_batches WHERE workspace_id = ?"
    params: list[Any] = [workspace_id]
    if profile_id:
        sql += " AND profile_id = ?"
        params.append(profile_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
        items = []
        for row in rows:
            item = row_to_dict(row) or {}
            records = conn.execute(
                "SELECT * FROM manual_send_records WHERE batch_id = ? ORDER BY id ASC",
                (item.get("batch_id"),),
            ).fetchall()
            item["records"] = [row_to_dict(record) or {} for record in records]
            items.append(item)
    return items


def _pending_first_touch(profile_id: int | None, workspace_id: str) -> list[dict[str, Any]]:
    items = []
    for lead in list_leads(profile_id, workspace_id=workspace_id):
        if lead.get("status") == "suppressed" or lead.get("pipeline_status") == "suppressed":
            continue
        drafts = [d for d in lead.get("drafts") or [] if int(d.get("round") or 0) == 0]
        if not drafts:
            continue
        draft = drafts[0]
        if draft.get("status") != "approved" or draft.get("marked_sent_at"):
            continue
        items.append(_serialize_first_touch(lead, draft))
    return items


def _list_tasks(
    profile_id: int | None,
    workspace_id: str,
    *,
    due_only: bool,
    upcoming_only: bool = False,
) -> list[dict[str, Any]]:
    today = today_iso()
    sql = """
        SELECT t.* FROM follow_up_tasks t
        JOIN leads l ON l.id = t.lead_id
        WHERE t.workspace_id = ?
          AND t.status IN ('pending', 'due')
          AND t.due_date IS NOT NULL
          AND IFNULL(l.status, '') != 'suppressed'
          AND IFNULL(l.pipeline_status, '') != 'suppressed'
    """
    params: list[Any] = [workspace_id]
    if profile_id:
        sql += " AND l.profile_id = ?"
        params.append(profile_id)
    if due_only:
        sql += " AND t.due_date <= ?"
        params.append(today)
    elif upcoming_only:
        sql += " AND t.due_date > ?"
        params.append(today)
    sql += " ORDER BY t.due_date ASC, t.id ASC"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_serialize_task(row_to_dict(row) or {}) for row in rows]


def _schedule_followups(lead: dict[str, Any], base_draft: dict[str, Any], sent_at: str, workspace_id: str) -> None:
    lead_id = int(lead["id"])
    sent_date = parse_sent_date(sent_at)
    drafts = {int(d.get("round") or 0): d for d in list_drafts(lead_id)}
    profile = get_profile(int(lead["profile_id"])) or {}
    if any(offset_round not in drafts for offset_round in (1, 2, 3)):
        generated = build_drafts(lead, profile, lead.get("research") or {})
        _ensure_followup_drafts(lead, base_draft, generated)
        drafts = {int(d.get("round") or 0): d for d in list_drafts(lead_id)}
    existing = _tasks_by_round(lead_id)
    upstream = _latest_job_id(lead_id)
    workflow_run_id = lead.get("workflow_run_id")
    stamp = now_iso()
    for index, offset in enumerate(_schedule_days(), start=1):
        due = (sent_date + timedelta(days=offset)).isoformat()
        draft = drafts.get(index)
        task = existing.get(index)
        job = create_contract_job(
            node="followup",
            mode="followup",
            profile_id=int(lead["profile_id"]),
            lead_id=lead_id,
            workflow_run_id=workflow_run_id,
            upstream_job_id=upstream,
            role_id="followup_specialist",
            step_stage="deliver",
            requires_human_gate=True,
            workspace_id=workspace_id,
            input_json={
                "round": index,
                "offset_days": offset,
                "due_date": due,
                "base_draft_id": base_draft.get("id"),
                "auto_send": False,
            },
        )
        transition_job(job["id"], "running", detail={"action": "schedule_followup"})
        review = _review_followup(lead, draft or {})
        transition_job(
            job["id"],
            "needs_review",
            artifacts={
                "draft_id": (draft or {}).get("id"),
                "subject": (draft or {}).get("subject"),
                "due_date": due,
                "auto_send": False,
            },
            review_result=review,
            requires_human_gate=True,
            detail={"action": "followup_needs_human"},
        )
        with get_conn() as conn:
            if task:
                conn.execute(
                    """
                    UPDATE follow_up_tasks
                    SET due_date = ?, status = 'pending', workflow_run_id = ?, job_id = ?,
                        base_draft_id = ?, draft_id = COALESCE(?, draft_id), workspace_id = ?
                    WHERE id = ?
                    """,
                    (
                        due,
                        workflow_run_id,
                        job["id"],
                        base_draft.get("id"),
                        (draft or {}).get("id"),
                        workspace_id,
                        int(task["id"]),
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO follow_up_tasks (
                        lead_id, base_draft_id, round, offset_days, due_date, base_date_type,
                        status, draft_id, created_at, workspace_id, workflow_run_id, job_id
                    ) VALUES (?, ?, ?, ?, ?, 'first_sent', 'pending', ?, ?, ?, ?, ?)
                    """,
                    (
                        lead_id,
                        base_draft.get("id"),
                        index,
                        offset,
                        due,
                        (draft or {}).get("id"),
                        stamp,
                        workspace_id,
                        workflow_run_id,
                        job["id"],
                    ),
                )
        upstream = job["id"]
    update_lead(lead_id, last_completed_stage="deliver")


def _ensure_followup_drafts(lead: dict[str, Any], base_draft: dict[str, Any], generated: dict[str, Any]) -> None:
    stamp = now_iso()
    existing_rounds = {int(d.get("round") or 0) for d in list_drafts(int(lead["id"]))}
    contact = _primary_contact(lead)
    with get_conn() as conn:
        for item in generated.get("follow_ups") or []:
            round_no = int(item.get("round") or 0)
            if round_no in existing_rounds:
                continue
            conn.execute(
                """
                INSERT INTO email_drafts (
                    lead_id, contact_id, round, subject, body_en, body_zh, status,
                    generated_by, requires_human_gate, workspace_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'approved', 'rules', 1, 'default', ?, ?)
                """,
                (
                    int(lead["id"]),
                    (contact or {}).get("id") or base_draft.get("contact_id"),
                    round_no,
                    item.get("subject"),
                    item.get("body_en"),
                    item.get("body_zh"),
                    stamp,
                    stamp,
                ),
            )


def _review_or_block(lead: dict[str, Any], draft: dict[str, Any], action: str) -> dict[str, Any]:
    review = _review_followup(lead, draft)
    if review.get("decision") == "block":
        if _review_suppressed(review):
            raise ValueError(f"该线索命中抑制名单，已标为 suppressed，不能{action}。")
        raise ValueError(f"草稿触发红线拦截，不能{action}。请先改稿清除冲突词或承诺类红线。")
    return review


def _review_followup(lead: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
    profile = get_profile(int(lead["profile_id"])) if lead.get("profile_id") else None
    contacts = [c for c in list_contacts(int(lead["id"])) if c.get("email")]
    research = lead.get("research") or {}
    hook = research.get("hook") or ((research.get("hook_candidates") or [None])[0])
    result = review_draft(
        lead=lead,
        draft=draft,
        research={
            "summary": research.get("summary"),
            "match_reason": research.get("match_reason"),
            "tier": lead.get("tier"),
            "hook": hook,
        },
        contact=contacts[0] if contacts else None,
        profile=profile,
        review_engine="rules",
    )
    if lead.get("status") == "suppressed" or lead.get("pipeline_status") == "suppressed":
        flags = list(result.get("flags") or [])
        flags.append({"code": "suppressed", "label": "命中抑制名单", "detail": lead.get("fail_reason") or ""})
        result["flags"] = flags
        result["decision"] = "block"
        result["review_status"] = "block"
        result["blocked"] = True
        result["summary"] = "线索已在抑制名单中，禁止继续生成或跟进"
    result["requires_human_gate"] = True
    result["auto_send"] = False
    return result


def _compute_first_touch_progress(lead: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
    from ..pipeline.runner import compute_outreach_progress

    return compute_outreach_progress(lead, draft)


def _serialize_first_touch(lead: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
    contact = _primary_contact(lead)
    profile = get_profile(int(lead["profile_id"])) if lead.get("profile_id") else None
    progress = _compute_first_touch_progress(lead, draft)
    return {
        "lead_id": lead["id"],
        "draft_id": draft["id"],
        "round": progress["round"],
        "total_rounds": progress["total_rounds"],
        "progress_label": progress["progress_label"],
        "company_name": lead.get("company_name"),
        "website": lead.get("website"),
        "domain": lead.get("domain") or normalize_domain(lead.get("website") or ""),
        "email": (contact or {}).get("email"),
        "subject": draft.get("subject"),
        "body_en": draft.get("body_en"),
        "body_zh": draft.get("body_zh"),
        "status": draft.get("status"),
        "review_result": draft.get("review_result"),
        "requires_human_gate": True,
        "profile": _profile_brief(profile),
        "auto_send": False,
    }


def _serialize_task(task: dict[str, Any]) -> dict[str, Any]:
    lead = get_lead(int(task["lead_id"])) or {}
    draft = get_draft(int(task["draft_id"])) if task.get("draft_id") else None
    contact = _primary_contact(lead) if lead else None
    profile = get_profile(int(lead["profile_id"])) if lead.get("profile_id") else None
    due = task.get("due_date")
    today = today_iso()
    timing = "upcoming"
    if due and due < today:
        timing = "overdue"
    elif due == today:
        timing = "due_today"
    job = None
    events = []
    if task.get("job_id"):
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM ai_jobs WHERE id = ?", (int(task["job_id"]),)).fetchone()
        job = row_to_dict(row)
        if job:
            job["requires_human_gate"] = bool(job.get("requires_human_gate"))
            job["artifacts"] = loads(job.get("artifacts"), None)
            job["review_result"] = loads(job.get("review_result"), None)
            events = list_events(job_id=int(task["job_id"]), limit=20)
    review = (draft or {}).get("review_result")
    if draft and not review:
        review = _review_followup(lead, draft) if lead else None
    schedule_days = get_public_settings().get("follow_up_schedule_days") or [3, 7, 14]
    total_rounds = max(len(lead.get("drafts") or []), 1 + len(schedule_days), 1)
    disp_round = int(task.get("round") or 1) + 1
    return {
        "id": task.get("id"),
        "lead_id": task.get("lead_id"),
        "draft_id": task.get("draft_id"),
        "round": task.get("round"),
        "outreach_round": disp_round,
        "total_rounds": total_rounds,
        "progress_label": f"第 {disp_round} 轮 · 跟进",
        "offset_days": task.get("offset_days"),
        "due_date": due,
        "status": task.get("status"),
        "timing": timing,
        "company_name": lead.get("company_name"),
        "website": lead.get("website"),
        "email": (contact or {}).get("email"),
        "subject": (draft or {}).get("subject"),
        "body_en": (draft or {}).get("body_en"),
        "body_zh": (draft or {}).get("body_zh"),
        "review_result": review,
        "workspace_id": task.get("workspace_id") or "default",
        "workflow_run_id": task.get("workflow_run_id") or lead.get("workflow_run_id"),
        "job_id": task.get("job_id"),
        "role_id": (job or {}).get("role_id") or "followup_specialist",
        "step_stage": (job or {}).get("step_stage") or "deliver",
        "requires_human_gate": True,
        "upstream_job_id": (job or {}).get("upstream_job_id"),
        "job_events": events,
        "profile": _profile_brief(profile),
        "auto_send": False,
        "sent_at": task.get("sent_at"),
        "channel_note": task.get("channel_note"),
    }


def _profile_brief(profile: dict[str, Any] | None) -> dict[str, Any]:
    if not profile:
        return {
            "id": None,
            "name": "",
            "company_name": "",
            "website": "",
            "sender_signature": "",
            "product": "",
            "signature_lines": [],
        }
    return {
        "id": profile.get("id"),
        "name": profile.get("name") or "",
        "company_name": profile.get("company_name") or "",
        "website": profile.get("website") or "",
        "sender_signature": profile.get("sender_signature") or "",
        "product": product_label(profile),
        "signature_lines": signature_lines(profile),
        "company_name_pending": _company_name_pending(profile),
        "display_name": (profile.get("sender_signature") or ""),
    }


def _resolve_profile(profile_id: int | None) -> dict[str, Any] | None:
    if profile_id:
        profile = get_profile(int(profile_id))
        if profile is None:
            raise ValueError("档案不存在")
        return profile
    settings = get_public_settings()
    current_id = settings.get("current_profile_id")
    if current_id:
        return get_profile(int(current_id))
    return None


def _get_task(task_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM follow_up_tasks WHERE id = ?", (task_id,)).fetchone()
    data = row_to_dict(row)
    if not data:
        raise ValueError("跟进任务不存在")
    return data


def _task_draft(task: dict[str, Any]) -> dict[str, Any]:
    if not task.get("draft_id"):
        raise ValueError("跟进任务缺少草稿")
    draft = get_draft(int(task["draft_id"]))
    if draft is None:
        raise ValueError("跟进草稿不存在")
    return draft


def _tasks_by_round(lead_id: int) -> dict[int, dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM follow_up_tasks WHERE lead_id = ? ORDER BY round ASC, id ASC",
            (lead_id,),
        ).fetchall()
    items: dict[int, dict[str, Any]] = {}
    for row in rows:
        item = row_to_dict(row) or {}
        items[int(item.get("round") or 0)] = item
    return items


def _mark_draft_sent(draft_id: int, sent_at: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE email_drafts SET marked_sent_at = ?, updated_at = ? WHERE id = ?",
            (sent_at, now_iso(), draft_id),
        )


def _insert_batch(
    batch_id: str,
    workspace_id: str,
    profile_id: int | None,
    sent_at: str,
    channel_note: str | None,
    records: list[dict[str, Any]],
) -> None:
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO manual_send_batches (
                workspace_id, profile_id, batch_id, channel_note, item_count, sent_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (workspace_id, profile_id, batch_id, channel_note, len(records), sent_at, stamp),
        )
        for record in records:
            conn.execute(
                """
                INSERT INTO manual_send_records (
                    workspace_id, batch_id, lead_id, draft_id, round, follow_up_task_id,
                    sent_at, channel_note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    batch_id,
                    record["lead_id"],
                    record["draft_id"],
                    record.get("round") or 0,
                    record.get("follow_up_task_id"),
                    sent_at,
                    channel_note,
                    stamp,
                ),
            )


def _complete_task_job(task: dict[str, Any], action: str) -> None:
    job_id = task.get("job_id")
    if not job_id:
        return
    try:
        job_id = int(job_id)
        from ..jobs import get_contract_job

        job = get_contract_job(job_id)
        if not job:
            return
        if job["status"] == "needs_review":
            transition_job(job_id, "approved", detail={"action": action, "auto_send": False})
            transition_job(job_id, "completed", detail={"action": action, "auto_send": False})
        elif job["status"] == "approved":
            transition_job(job_id, "completed", detail={"action": action, "auto_send": False})
    except Exception:
        return


def _latest_job_id(lead_id: int) -> int | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM ai_jobs WHERE lead_id = ? ORDER BY id DESC LIMIT 1",
            (lead_id,),
        ).fetchone()
    return int(row["id"]) if row else None


def _primary_contact(lead: dict[str, Any]) -> dict[str, Any] | None:
    contacts = [c for c in (lead.get("contacts") or list_contacts(int(lead["id"]))) if c.get("email")]
    return contacts[0] if contacts else None


def _schedule_days() -> tuple[int, ...]:
    settings = get_public_settings()
    raw = settings.get("follow_up_schedule_days") or list(FOLLOWUP_OFFSETS)
    days = []
    for item in raw:
        try:
            days.append(int(item))
        except (TypeError, ValueError):
            continue
    return tuple(days[:3] or FOLLOWUP_OFFSETS)


def parse_sent_at(value: str | None, as_date: bool = False) -> str | date:
    text = (value or "").strip() or now_iso()
    parsed_date = _parse_full_sent_at(text)
    if as_date:
        return parsed_date
    return text


def _parse_full_sent_at(text: str) -> date:
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        normalized = text.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        return parsed.date()
    except ValueError as exc:
        raise ValueError("发出时间格式无效，请使用 YYYY-MM-DD 或完整 ISO 日期时间。") from exc


def parse_sent_date(value: str | None) -> date:
    parsed = parse_sent_at(value, as_date=True)
    assert isinstance(parsed, date)
    return parsed


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def _review_suppressed(review: dict[str, Any] | None) -> bool:
    return any(flag.get("code") == "suppressed" for flag in (review or {}).get("flags") or [])


def _company_name_pending(profile: dict[str, Any]) -> bool:
    name = str(profile.get("company_name") or "").strip()
    if not name:
        return False
    lowered = name.lower()
    return any(needle.lower() in lowered or lowered in needle.lower() for needle in conflict_needles(profile))


def _rollback_first_sent(draft_ids: list[int]) -> None:
    if not draft_ids:
        return
    with get_conn() as conn:
        for draft_id in draft_ids:
            conn.execute(
                "UPDATE email_drafts SET marked_sent_at = NULL, updated_at = ? WHERE id = ?",
                (now_iso(), draft_id),
            )
            row = conn.execute("SELECT lead_id FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
            if not row:
                continue
            lead_id = int(row["lead_id"])
            conn.execute(
                """
                UPDATE follow_up_tasks
                SET due_date = NULL, status = 'pending', job_id = NULL, workflow_run_id = NULL
                WHERE lead_id = ? AND status IN ('pending', 'due')
                """,
                (lead_id,),
            )
