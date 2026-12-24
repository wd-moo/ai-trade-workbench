"""询盘与报价草稿的读写。"""

from __future__ import annotations

from typing import Any

from ...db import dumps, get_conn, loads, row_to_dict
from ...timeutil import now_iso


def save_inquiry(
    *,
    profile_id: int,
    raw_text: str,
    parsed: dict[str, Any],
    workflow_run_id: str | None = None,
    workspace_id: str = "default",
    inquiry_id: int | None = None,
) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        if inquiry_id:
            conn.execute(
                """
                UPDATE inquiries SET
                    raw_text=?, parsed_json=?, risk_json=?, parse_engine=?, parse_label=?,
                    workflow_run_id=COALESCE(?, workflow_run_id), status=?, updated_at=?
                WHERE id=? AND profile_id=?
                """,
                (
                    raw_text,
                    dumps(parsed),
                    dumps(parsed.get("risks") or []),
                    parsed.get("parse_engine"),
                    parsed.get("parse_label"),
                    workflow_run_id,
                    "parsed",
                    stamp,
                    inquiry_id,
                    profile_id,
                ),
            )
            row_id = inquiry_id
        else:
            cur = conn.execute(
                """
                INSERT INTO inquiries (
                    workspace_id, profile_id, workflow_run_id, raw_text, parsed_json, risk_json,
                    parse_engine, parse_label, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'parsed', ?, ?)
                """,
                (
                    workspace_id,
                    profile_id,
                    workflow_run_id,
                    raw_text,
                    dumps(parsed),
                    dumps(parsed.get("risks") or []),
                    parsed.get("parse_engine"),
                    parsed.get("parse_label"),
                    stamp,
                    stamp,
                ),
            )
            row_id = int(cur.lastrowid)
    item = get_inquiry(row_id)
    assert item is not None
    return item


def get_inquiry(inquiry_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM inquiries WHERE id = ?", (inquiry_id,)).fetchone()
    return _decode_inquiry(row_to_dict(row))


def list_inquiries(profile_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM inquiries WHERE profile_id = ? ORDER BY id DESC",
            (profile_id,),
        ).fetchall()
    return [_decode_inquiry(row_to_dict(r)) or {} for r in rows]


def save_quote_draft(
    *,
    profile_id: int,
    inquiry_id: int | None,
    workflow_run_id: str | None,
    calc: dict[str, Any],
    quote: dict[str, Any],
    reply_subject: str,
    reply_body_en: str,
    reply_body_zh: str,
    review: dict[str, Any],
    workspace_id: str = "default",
    draft_id: int | None = None,
    status: str = "needs_review",
) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        if draft_id:
            conn.execute(
                """
                UPDATE quote_drafts SET
                    calc_json=?, quote_json=?, reply_subject=?, reply_body_en=?, reply_body_zh=?,
                    review_result_json=?, status=?, requires_human_gate=1,
                    confirm_reason=CASE WHEN ? = 'needs_review' THEN NULL ELSE confirm_reason END,
                    updated_at=?
                WHERE id=? AND profile_id=?
                """,
                (
                    dumps(calc),
                    dumps(quote),
                    reply_subject,
                    reply_body_en,
                    reply_body_zh,
                    dumps(review),
                    status,
                    status,
                    stamp,
                    draft_id,
                    profile_id,
                ),
            )
            row_id = draft_id
        else:
            cur = conn.execute(
                """
                INSERT INTO quote_drafts (
                    workspace_id, profile_id, inquiry_id, workflow_run_id, calc_json, quote_json,
                    reply_subject, reply_body_en, reply_body_zh, review_result_json, status,
                    requires_human_gate, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    workspace_id,
                    profile_id,
                    inquiry_id,
                    workflow_run_id,
                    dumps(calc),
                    dumps(quote),
                    reply_subject,
                    reply_body_en,
                    reply_body_zh,
                    dumps(review),
                    status,
                    stamp,
                    stamp,
                ),
            )
            row_id = int(cur.lastrowid)
    item = get_quote_draft(row_id)
    assert item is not None
    return item


def get_quote_draft(draft_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM quote_drafts WHERE id = ?", (draft_id,)).fetchone()
    return _decode_draft(row_to_dict(row))


def list_quote_drafts(profile_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM quote_drafts WHERE profile_id = ? ORDER BY id DESC",
            (profile_id,),
        ).fetchall()
    return [_decode_draft(row_to_dict(r)) or {} for r in rows]


def update_quote_status(
    draft_id: int,
    status: str,
    confirm_reason: str | None = None,
    *,
    clear_confirm_reason: bool = False,
) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        if clear_confirm_reason:
            conn.execute(
                "UPDATE quote_drafts SET status=?, confirm_reason=NULL, updated_at=? WHERE id=?",
                (status, stamp, draft_id),
            )
        else:
            conn.execute(
                "UPDATE quote_drafts SET status=?, confirm_reason=COALESCE(?, confirm_reason), updated_at=? WHERE id=?",
                (status, confirm_reason, stamp, draft_id),
            )
    item = get_quote_draft(draft_id)
    assert item is not None
    return item


def _decode_inquiry(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if not data:
        return None
    data["parsed"] = loads(data.get("parsed_json"), {})
    data["risks"] = loads(data.get("risk_json"), [])
    return data


def _decode_draft(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if not data:
        return None
    data["calc"] = loads(data.get("calc_json"), {})
    data["quote"] = loads(data.get("quote_json"), {})
    data["review_result"] = loads(data.get("review_result_json"), {})
    data["requires_human_gate"] = bool(data.get("requires_human_gate"))
    data["review_label"] = (data.get("review_result") or {}).get("review_label") or "规则初审"
    data["auto_send"] = False
    return data
