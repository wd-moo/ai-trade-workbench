"""询盘到报价的五步契约串联。通过后只改状态，绝不自动发信。"""

from __future__ import annotations

import uuid
from typing import Any

from ...db import get_conn
from ...timeutil import now_iso
from ..jobs import (
    JobStateError,
    create_contract_job,
    get_contract_job,
    list_events,
    reopen_job_for_review,
    transition_job,
)
from ..profiles import get_profile
from ..settings_store import get_public_settings, update_public_settings
from .costing import CostCalcError, calculate_cost, merge_cost_inputs
from .parser import parse_inquiry, sample_inquiry_text
from .quotes import build_quote_and_reply, quote_csv, render_quote_html
from .review import review_quote
from .settings import get_quote_settings, save_quote_settings
from .store import (
    get_inquiry,
    get_quote_draft,
    list_inquiries,
    list_quote_drafts,
    save_inquiry,
    save_quote_draft,
    update_quote_status,
)

STAGES = (
    ("intake", "inquiry_intake", "inquiry_clerk"),
    ("plan", "inquiry_plan", "inquiry_analyst"),
    ("execute", "inquiry_execute", "quote_specialist"),
    ("review", "inquiry_review", "reviewer"),
    ("deliver", "inquiry_deliver", "human_gate"),
)


def current_profile_id() -> int | None:
    settings = get_public_settings()
    pid = settings.get("current_profile_id")
    return int(pid) if pid else None


def resolve_profile_id(profile_id: int | None) -> int:
    pid = profile_id or current_profile_id()
    if not pid:
        raise ValueError("请先创建或导入产品档案")
    if get_profile(int(pid)) is None:
        raise KeyError(pid)
    return int(pid)


def overview(profile_id: int) -> dict[str, Any]:
    profile = get_profile(profile_id)
    settings = get_quote_settings(profile_id)
    inquiries = list_inquiries(profile_id)
    drafts = list_quote_drafts(profile_id)
    latest = drafts[0] if drafts else None
    return {
        "profile": profile,
        "settings": settings,
        "sample_inquiry": sample_inquiry_text(profile),
        "inquiries": inquiries,
        "drafts": drafts,
        "latest_draft": latest,
        "auto_send": False,
        "review_label": (latest or {}).get("review_label") or "规则初审",
        "compliance": {
            "auto_send": False,
            "note": "报价与回复草稿通过后仍不会自动发信。",
        },
    }


def parse_and_store(profile_id: int, text: str, inquiry_id: int | None = None) -> dict[str, Any]:
    profile = get_profile(profile_id)
    if profile is None:
        raise KeyError(profile_id)
    run_id = _ensure_run(profile_id)
    jobs = _create_stage_jobs(profile_id, run_id, text)
    _advance(jobs["intake"], "running")
    _advance(jobs["intake"], "completed", artifacts={"raw_text": text[:2000]})
    _advance(jobs["plan"], "running")
    parsed = parse_inquiry(text, profile)
    inquiry = save_inquiry(
        profile_id=profile_id,
        raw_text=text,
        parsed=parsed,
        workflow_run_id=run_id,
        inquiry_id=inquiry_id,
    )
    _advance(jobs["plan"], "completed", artifacts={"parsed": parsed, "inquiry_id": inquiry["id"]})
    return {
        "inquiry": inquiry,
        "parsed": parsed,
        "workflow_run_id": run_id,
        "jobs": _job_map(run_id),
        "events": list_events(workflow_run_id=run_id),
        "auto_send": False,
    }


def calculate_for_profile(profile_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = get_quote_settings(profile_id)
    merged = merge_cost_inputs(settings, payload or {})
    if payload:
        for key in ("buyer_target_price_usd", "quantity", "quote_term", "min_margin_rate"):
            if key in payload:
                merged[key] = payload[key]
    result = calculate_cost(merged)
    result["auto_send"] = False
    result["profile_id"] = profile_id
    return result


def generate_quote(
    profile_id: int,
    *,
    inquiry_id: int | None = None,
    text: str | None = None,
    calc_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    profile = get_profile(profile_id)
    if profile is None:
        raise KeyError(profile_id)
    inquiry = get_inquiry(inquiry_id) if inquiry_id else None
    if inquiry_id and inquiry is None:
        raise ValueError("询盘不存在")
    if inquiry is not None and int(inquiry.get("profile_id") or 0) != int(profile_id):
        raise PermissionError("询盘不属于当前档案")
    if inquiry is None:
        if not text:
            raise ValueError("请先解读询盘，或提供询盘原文")
        parsed_bundle = parse_and_store(profile_id, text)
        inquiry = parsed_bundle["inquiry"]
    parsed = inquiry.get("parsed") or {}
    run_id = inquiry.get("workflow_run_id") or _ensure_run(profile_id)
    jobs = _jobs_for_run(run_id)
    if "execute" not in jobs:
        created = _create_stage_jobs(profile_id, run_id, inquiry.get("raw_text") or "", start_from="execute")
        jobs.update(created)
    settings = get_quote_settings(profile_id)
    payload = dict(calc_payload or {})
    if parsed.get("quantity") and "quantity" not in payload:
        payload["quantity"] = parsed["quantity"]
    if parsed.get("incoterm") in {"EXW", "FOB", "CFR", "CIF"} and "quote_term" not in payload:
        payload["quote_term"] = parsed["incoterm"]
    if parsed.get("target_price_usd") not in (None, "") and "buyer_target_price_usd" not in payload:
        payload["buyer_target_price_usd"] = parsed["target_price_usd"]
    _advance_if(jobs.get("execute"), "running")
    calc = calculate_for_profile(profile_id, payload)
    built = build_quote_and_reply(
        profile=profile,
        inquiry=inquiry,
        parsed=parsed,
        calc=calc,
        settings=settings,
    )
    _advance_if(
        jobs.get("execute"),
        "completed",
        artifacts={"calc": calc, "quote": built["quote"], "reply_subject": built["reply_subject"]},
    )
    _advance_if(jobs.get("review"), "running")
    review = review_quote(
        quote=built["quote"],
        reply_subject=built["reply_subject"],
        reply_body_en=built["reply_body_en"],
        reply_body_zh=built["reply_body_zh"],
        calc=calc,
        inquiry=parsed,
        profile=profile,
    )
    draft = save_quote_draft(
        profile_id=profile_id,
        inquiry_id=inquiry["id"],
        workflow_run_id=run_id,
        calc=calc,
        quote=built["quote"],
        reply_subject=built["reply_subject"],
        reply_body_en=built["reply_body_en"],
        reply_body_zh=built["reply_body_zh"],
        review=review,
        status="needs_review",
    )
    _advance_if(jobs.get("review"), "needs_review", artifacts={"draft_id": draft["id"]}, review_result=review)
    if jobs.get("deliver"):
        _advance_if(jobs["deliver"], "running")
        _advance_if(
            jobs["deliver"],
            "needs_review",
            artifacts={"draft_id": draft["id"], "auto_send": False},
            review_result=review,
        )
    return {
        "draft": get_quote_draft(draft["id"]),
        "inquiry": inquiry,
        "calc": calc,
        "review": review,
        "workflow_run_id": run_id,
        "jobs": _job_map(run_id),
        "events": list_events(workflow_run_id=run_id),
        "auto_send": False,
    }


def preview_draft_edits(draft: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    profile = get_profile(int(draft["profile_id"]))
    inquiry = get_inquiry(int(draft["inquiry_id"])) if draft.get("inquiry_id") else None
    quote = dict(draft.get("quote") or {})
    for key in ("payment_terms", "notes", "lead_time", "moq", "incoterm"):
        if payload.get(key) is not None:
            quote[key] = payload[key]
    calc = dict(draft.get("calc") or {})
    if payload.get("incoterm"):
        term = str(payload["incoterm"]).upper()
        quote["incoterm"] = term
        if calc:
            calc["quote_term"] = term
            quoted = (calc.get("quoted_usd") or {}).get(term)
            if quoted is not None and payload.get("unit_price_usd") is None:
                quote["unit_price_usd"] = float(quoted)
    if payload.get("unit_price_usd") is not None:
        quote["unit_price_usd"] = float(payload["unit_price_usd"])
    quote["total_usd"] = round(float(quote.get("unit_price_usd") or 0) * float(quote.get("quantity") or 0), 2)
    quote["html"] = render_quote_html(quote)
    reply_subject = payload.get("reply_subject", draft.get("reply_subject") or "")
    reply_body_en = payload.get("reply_body_en", draft.get("reply_body_en") or "")
    reply_body_zh = payload.get("reply_body_zh", draft.get("reply_body_zh") or "")
    if payload.get("incoterm") and calc:
        calc = _sync_calc_term(calc, str(payload["incoterm"]).upper())
        inputs = dict(calc.get("inputs") or {})
        inputs["quote_term"] = str(payload["incoterm"]).upper()
        calc["inputs"] = inputs
    if payload.get("unit_price_usd") is not None and calc:
        calc = _recalc_with_manual_price(calc, float(payload["unit_price_usd"]))
        if payload.get("incoterm"):
            calc["quote_term"] = str(payload["incoterm"]).upper()
    review = review_quote(
        quote=quote,
        reply_subject=reply_subject,
        reply_body_en=reply_body_en,
        reply_body_zh=reply_body_zh,
        calc=calc,
        inquiry=(inquiry or {}).get("parsed") or {},
        profile=profile,
    )
    return {
        "quote": quote,
        "calc": calc,
        "reply_subject": reply_subject,
        "reply_body_en": reply_body_en,
        "reply_body_zh": reply_body_zh,
        "review": review,
    }


def save_draft_edits(draft_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    draft = get_quote_draft(draft_id)
    if draft is None:
        raise ValueError("报价草稿不存在")
    preview = preview_draft_edits(draft, payload)
    saved = save_quote_draft(
        profile_id=int(draft["profile_id"]),
        inquiry_id=draft.get("inquiry_id"),
        workflow_run_id=draft.get("workflow_run_id"),
        calc=preview["calc"],
        quote=preview["quote"],
        reply_subject=preview["reply_subject"],
        reply_body_en=preview["reply_body_en"],
        reply_body_zh=preview["reply_body_zh"],
        review=preview["review"],
        draft_id=draft_id,
        status="needs_review",
    )
    _reopen_review_jobs(saved, preview["review"])
    saved["auto_send"] = False
    return saved


def decide_quote(draft_id: int, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    if action == "save":
        return save_draft_edits(draft_id, payload)
    draft = get_quote_draft(draft_id)
    if draft is None:
        raise ValueError("报价草稿不存在")
    content_keys = {
        "reply_subject",
        "reply_body_en",
        "reply_body_zh",
        "payment_terms",
        "notes",
        "lead_time",
        "moq",
        "incoterm",
        "unit_price_usd",
    }
    has_edits = any(key in payload and payload[key] is not None for key in content_keys)
    if action == "approve" and draft.get("status") == "approved" and has_edits:
        stored_quote = draft.get("quote") or {}

        def _differs(key: str) -> bool:
            value = payload.get(key)
            if value is None:
                return False
            if key in {"reply_subject", "reply_body_en", "reply_body_zh"}:
                return str(value) != str(draft.get(key) or "")
            current = stored_quote.get(key)
            if key == "unit_price_usd":
                try:
                    return abs(float(value) - float(current)) > 1e-9
                except (TypeError, ValueError):
                    return True
            if key == "incoterm":
                return str(value).upper() != str(current or "").upper()
            return str(value) != str(current if current is not None else "")

        if any(_differs(key) for key in content_keys):
            raise ValueError("已通过的草稿不能在通过接口中直接改稿。请先保存改稿退回待审核后再重新审核。")
        has_edits = False
    preview = preview_draft_edits(draft, payload) if has_edits else None
    review = (preview or {}).get("review") or draft.get("review_result") or {}
    jobs = _jobs_for_run(draft.get("workflow_run_id") or "")
    if action == "approve":
        if draft.get("status") == "rejected":
            raise ValueError("已驳回的草稿不能直接通过。请先改稿并重新初审。")
        if draft.get("status") == "approved" and not has_edits:
            draft["auto_send"] = False
            return draft
        blocked = (review.get("decision") or review.get("review_status")) == "block"
        confirmed = bool(payload.get("confirm_blocked"))
        reason = str(payload.get("confirm_reason") or "").strip()
        if blocked and not confirmed:
            raise ValueError("该报价初审为拦截，不能直接通过。请先改稿清除红线，或提交二次确认原因。")
        if blocked and confirmed and not reason:
            raise ValueError("二次确认通过被拦截报价时必须填写确认原因。")
        if has_edits and preview is not None:
            draft = save_quote_draft(
                profile_id=int(draft["profile_id"]),
                inquiry_id=draft.get("inquiry_id"),
                workflow_run_id=draft.get("workflow_run_id"),
                calc=preview["calc"],
                quote=preview["quote"],
                reply_subject=preview["reply_subject"],
                reply_body_en=preview["reply_body_en"],
                reply_body_zh=preview["reply_body_zh"],
                review=preview["review"],
                draft_id=draft_id,
                status="needs_review",
            )
            _reopen_review_jobs(draft, preview["review"])
            jobs = _jobs_for_run(draft.get("workflow_run_id") or "")
            review = preview["review"]
        if draft.get("status") not in {"needs_review", "approved"}:
            raise ValueError("当前状态不能直接通过，请先重新初审。")
        updated = update_quote_status(draft_id, "approved", reason or None)
        detail = {"action": "human_approve", "auto_send": False}
        if blocked:
            detail = {"action": "human_approve_blocked", "confirm_reason": reason, "auto_send": False}
            review = dict(review)
            review["human_override"] = {"confirmed": True, "reason": reason}
            save_quote_draft(
                profile_id=int(draft["profile_id"]),
                inquiry_id=draft.get("inquiry_id"),
                workflow_run_id=draft.get("workflow_run_id"),
                calc=draft.get("calc") or {},
                quote=draft.get("quote") or {},
                reply_subject=draft.get("reply_subject") or "",
                reply_body_en=draft.get("reply_body_en") or "",
                reply_body_zh=draft.get("reply_body_zh") or "",
                review=review,
                draft_id=draft_id,
                status="approved",
            )
        for stage in ("review", "deliver"):
            job = jobs.get(stage)
            if job and job.get("status") == "needs_review":
                transition_job(job["id"], "approved", detail=detail)
                transition_job(job["id"], "completed", detail=detail)
        result = get_quote_draft(draft_id) or updated
        result["auto_send"] = False
        return result
    if action == "reject":
        if draft.get("status") == "approved":
            raise ValueError("已通过的草稿如需驳回，请先改稿退回待审核。")
        updated = update_quote_status(draft_id, "rejected")
        for stage in ("review", "deliver"):
            job = jobs.get(stage)
            if job and job.get("status") == "needs_review":
                transition_job(job["id"], "rejected", detail={"action": "human_reject", "auto_send": False})
        updated["auto_send"] = False
        return updated
    raise ValueError("未知审核动作")


def export_banner(draft: dict[str, Any]) -> str | None:
    status = draft.get("status")
    decision = (draft.get("review_result") or {}).get("decision")
    if status == "approved":
        return None
    if status == "rejected":
        return "已驳回"
    if decision == "block":
        return "已拦截"
    return "未审核"


def require_draft_for_profile(draft_id: int, profile_id: int) -> dict[str, Any]:
    draft = get_quote_draft(draft_id)
    if draft is None or int(draft.get("profile_id") or 0) != int(profile_id):
        raise KeyError(draft_id)
    return draft


def export_quote_html(draft_id: int, *, internal: bool = False) -> str:
    draft = get_quote_draft(draft_id)
    if draft is None:
        raise ValueError("报价草稿不存在")
    banner = export_banner(draft)
    if banner and not internal:
        raise PermissionError("对外导出仅允许已通过的报价草稿")
    quote = draft.get("quote") or {}
    return render_quote_html(quote, banner=banner)


def export_quote_csv(draft_id: int, *, internal: bool = False) -> str:
    draft = get_quote_draft(draft_id)
    if draft is None:
        raise ValueError("报价草稿不存在")
    banner = export_banner(draft)
    if banner and not internal:
        raise PermissionError("对外导出仅允许已通过的报价草稿")
    return quote_csv(draft.get("quote") or {}, banner=banner)


def update_settings(profile_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    return save_quote_settings(profile_id, payload)


def _recalc_with_manual_price(calc: dict[str, Any], unit_price: float) -> dict[str, Any]:
    inputs = dict(calc.get("inputs") or {})
    inputs["buyer_target_price_usd"] = unit_price
    try:
        refreshed = calculate_cost(inputs)
        refreshed["quoted_unit_usd"] = unit_price
        refreshed["manual_unit_price"] = True
        term = str(refreshed.get("quote_term") or calc.get("quote_term") or "FOB")
        breakeven = float((refreshed.get("breakeven_usd") or {}).get(term) or 0)
        refreshed["below_breakeven"] = unit_price + 1e-12 < breakeven
        return refreshed
    except CostCalcError:
        calc = dict(calc)
        calc["quoted_unit_usd"] = unit_price
        term = str(calc.get("quote_term") or "FOB")
        breakeven = float((calc.get("breakeven_usd") or {}).get(term) or 0)
        calc["below_breakeven"] = unit_price + 1e-12 < breakeven
        return calc


def _sync_calc_term(calc: dict[str, Any], term: str) -> dict[str, Any]:
    updated = dict(calc)
    updated["quote_term"] = term
    quoted = (updated.get("quoted_usd") or {}).get(term)
    if quoted is not None:
        updated["quoted_unit_usd"] = quoted
    breakeven = float((updated.get("breakeven_usd") or {}).get(term) or 0)
    unit = float(updated.get("quoted_unit_usd") or 0)
    updated["below_breakeven"] = unit + 1e-12 < breakeven
    return updated


def _reopen_review_jobs(draft: dict[str, Any], review: dict[str, Any]) -> None:
    jobs = _jobs_for_run(draft.get("workflow_run_id") or "")
    for stage in ("review", "deliver"):
        job = jobs.get(stage)
        if not job:
            continue
        reopen_job_for_review(
            int(job["id"]),
            review_result=review,
            artifacts={"draft_id": draft.get("id"), "auto_send": False},
            detail={"action": "draft_edited", "auto_send": False},
        )


def _ensure_run(profile_id: int) -> str:
    run_id = "inq-" + uuid.uuid4().hex[:10]
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO workflow_runs (run_id, workspace_id, profile_id, status, stats_json, created_at, updated_at)
            VALUES (?, 'default', ?, 'running', '{}', ?, ?)
            """,
            (run_id, profile_id, stamp, stamp),
        )
    return run_id


def _create_stage_jobs(
    profile_id: int,
    run_id: str,
    text: str,
    start_from: str = "intake",
) -> dict[str, dict[str, Any]]:
    jobs: dict[str, dict[str, Any]] = {}
    upstream = None
    started = start_from == "intake"
    for stage, node, role in STAGES:
        if not started:
            if stage == start_from:
                started = True
            else:
                continue
        job = create_contract_job(
            node=node,
            mode="inquiry",
            profile_id=profile_id,
            workflow_run_id=run_id,
            upstream_job_id=upstream,
            role_id=role,
            step_stage=stage,
            executor_type="api_ai",
            requires_human_gate=True,
            input_json={"text": text[:2000]} if stage == "intake" else {"stage": stage},
        )
        jobs[stage] = job
        upstream = job["id"]
    return jobs


def _jobs_for_run(run_id: str) -> dict[str, dict[str, Any]]:
    if not run_id:
        return {}
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, step_stage FROM ai_jobs WHERE workflow_run_id = ? ORDER BY id ASC",
            (run_id,),
        ).fetchall()
    jobs = {}
    for row in rows:
        job = get_contract_job(int(row["id"]))
        if job and job.get("step_stage"):
            jobs[str(job["step_stage"])] = job
    return jobs


def _job_map(run_id: str) -> list[dict[str, Any]]:
    jobs = _jobs_for_run(run_id)
    return [jobs[stage] for stage, _, _ in STAGES if stage in jobs]


def _advance(job: dict[str, Any], status: str, artifacts: Any = None, review_result: Any = None) -> dict[str, Any]:
    current = get_contract_job(int(job["id"])) or job
    if current["status"] == "queued" and status != "running":
        current = transition_job(current["id"], "running")
    if current["status"] != status:
        current = transition_job(
            current["id"],
            status,
            artifacts=artifacts,
            review_result=review_result,
            requires_human_gate=True,
        )
    return current


def _advance_if(job: dict[str, Any] | None, status: str, artifacts: Any = None, review_result: Any = None) -> None:
    if not job:
        return
    try:
        _advance(job, status, artifacts=artifacts, review_result=review_result)
    except JobStateError:
        current = get_contract_job(int(job["id"]))
        if current and current["status"] == "queued":
            transition_job(current["id"], "running")
            if status != "running":
                transition_job(current["id"], status, artifacts=artifacts, review_result=review_result, requires_human_gate=True)
