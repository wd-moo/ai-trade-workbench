"""样品签收后的英文回访草稿：动态读取企业档案，规则初审，强制人工闸门。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ...db import get_conn
from ...timeutil import today_iso
from ..jobs import (
    JobStateError,
    create_contract_job,
    get_contract_job,
    reopen_job_for_review,
    transition_job,
    update_job_review,
)
from ..pipeline.outreach import conflict_hits
from ..pipeline.profile_terms import product_label, product_match_terms, signature_lines
from ..pipeline.review import PROMISE_WORDS
from ..profiles import get_profile
from .store import (
    get_customer,
    get_followup_draft,
    insert_followup_draft,
    list_followup_drafts,
    update_followup_draft,
)

FOLLOWUP_OFFSETS = (3, 7)
CONTENT_KEYS = ("subject", "body_en", "body_zh")


def sample_label(sample: dict[str, Any], profile: dict[str, Any] | None) -> str:
    name = str(sample.get("sample_name") or "").strip()
    spec = str(sample.get("spec") or "").strip()
    if name and spec and spec.lower() not in name.lower():
        return f"{name} ({spec})"
    if name:
        return name
    if spec:
        return spec
    return product_label(profile or {})


def sample_product_warning(sample_name: str, profile: dict[str, Any] | None) -> str | None:
    name = (sample_name or "").strip()
    if not name or not profile:
        return None
    label = product_label(profile)
    terms = [label, *product_match_terms(profile)]
    blob = name.lower()
    for term in terms:
        token = str(term or "").strip().lower()
        if len(token) >= 3 and (token in blob or blob in token):
            return None
    if not label or label == "our products":
        return None
    return f"样品名与当前档案产品「{label}」不一致，请核对后再安排寄送。该提示不阻止保存。"


def build_followup_drafts(
    *,
    customer: dict[str, Any],
    sample: dict[str, Any],
    profile: dict[str, Any],
) -> list[dict[str, Any]]:
    buyer = customer.get("company_name") or "there"
    label = sample_label(sample, profile)
    signature = "\n".join(signature_lines(profile))
    carrier = str(sample.get("carrier") or "").strip()
    tracking = str(sample.get("tracking_no") or "").strip()
    ship_note = ""
    if carrier or tracking:
        bits = [part for part in (carrier, tracking) if part]
        ship_note = f" The shipment was sent via {' / '.join(bits)}."
    drafts = [
        {
            "offset_days": 3,
            "subject": f"Checking in after your {label} sample",
            "body_en": (
                f"Hello {buyer} team,\n\n"
                f"I hope the {label} sample has arrived in good condition.{ship_note} "
                "Could you share any first impressions on quality, packaging, or fit with your range? "
                "I am happy to answer questions based on our publicly listed product information.\n\n"
                f"Best regards,\n{signature}"
            ),
            "body_zh": f"您好，想确认{label}样品是否已完好签收，并听取对品质、包装或产品匹配度的初步反馈。本草稿不含报价或商务承诺。",
        },
        {
            "offset_days": 7,
            "subject": f"Sample feedback for {label}",
            "body_en": (
                f"Hello {buyer} team,\n\n"
                f"Following up on the {label} sample.{ship_note} "
                "If the sample is useful for your evaluation, I can share a catalog overview of our publicly listed product lines. "
                "This note does not include pricing or other commercial commitments.\n\n"
                f"Best regards,\n{signature}"
            ),
            "body_zh": f"您好，跟进{label}样品评估进度。如需目录，可提供已公开产品线信息。本草稿不含报价或其他商务承诺。",
        },
    ]
    return drafts


def review_followup_draft(
    *,
    draft: dict[str, Any],
    customer: dict[str, Any],
    profile: dict[str, Any] | None,
) -> dict[str, Any]:
    body = " ".join(
        [
            str(draft.get("subject") or ""),
            str(draft.get("body_en") or ""),
            str(draft.get("body_zh") or ""),
        ]
    )
    flags: list[dict[str, str]] = []
    conflicts = conflict_hits(body, profile)
    if conflicts:
        flags.append(
            {
                "code": "profile_unconfirmed",
                "label": "命中企业待确认冲突信息",
                "detail": ", ".join(conflicts),
            }
        )
    lowered = body.lower()
    promise_hits = [word for word in PROMISE_WORDS if word in lowered]
    if promise_hits:
        flags.append(
            {
                "code": "promise_redline",
                "label": "出现报价/交期/合同类敏感承诺",
                "detail": "、".join(promise_hits),
            }
        )
    if not (customer.get("email") or "").strip():
        flags.append(
            {
                "code": "email_unverified",
                "label": "客户缺少可核对的有效 MX 邮箱",
                "detail": "回访草稿仍须人工确认，系统不会自动发信",
            }
        )
    blocked = any(flag["code"] in {"profile_unconfirmed", "promise_redline"} for flag in flags)
    decision = "block" if blocked else ("flag" if flags else "pass")
    return {
        "decision": decision,
        "review_status": decision,
        "blocked": blocked,
        "flags": flags,
        "summary": "初审拦截" if blocked else ("初审标记，需人工确认" if flags else "初审未发现红线，仍须人工确认后才能对外使用"),
        "requires_human_gate": True,
        "review_engine": "rules",
        "review_label": "规则初审",
        "auto_send": False,
    }


def _due_date(offset_days: int, base: str | None = None) -> str:
    raw = (base or today_iso())[:10]
    try:
        start = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        start = datetime.strptime(today_iso(), "%Y-%m-%d").date()
    return (start + timedelta(days=offset_days)).isoformat()


def _latest_lead_job_id(lead_id: int | None) -> int | None:
    if not lead_id:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM ai_jobs WHERE lead_id = ? ORDER BY id DESC LIMIT 1",
            (int(lead_id),),
        ).fetchone()
    return int(row["id"]) if row else None


def _ensure_source_job(
    *,
    sample: dict[str, Any],
    customer: dict[str, Any],
    workspace_id: str,
) -> dict[str, Any]:
    workflow_run_id = f"sample-{sample['id']}"
    lead_id = customer.get("lead_id")
    source = create_contract_job(
        node="sample_followup",
        mode="crm",
        profile_id=int(sample["profile_id"]),
        lead_id=int(lead_id) if lead_id else None,
        workflow_run_id=workflow_run_id,
        upstream_job_id=_latest_lead_job_id(int(lead_id) if lead_id else None),
        role_id="sample_followup",
        step_stage="execute",
        requires_human_gate=True,
        workspace_id=workspace_id,
        input_json={
            "sample_order_id": sample["id"],
            "customer_id": customer["id"],
            "sample_name": sample.get("sample_name"),
        },
    )
    transition_job(source["id"], "running")
    return transition_job(
        source["id"],
        "completed",
        artifacts={"sample_order_id": sample["id"], "auto_send": False},
        detail={"auto_send": False, "stage": "execute"},
    )


def generate_delivery_followups(
    *,
    customer: dict[str, Any],
    sample: dict[str, Any],
    profile: dict[str, Any],
    workspace_id: str = "default",
) -> list[dict[str, Any]]:
    existing = list_followup_drafts(int(sample["profile_id"]), sample_order_id=int(sample["id"]), workspace_id=workspace_id)
    if existing:
        return existing
    created: list[dict[str, Any]] = []
    workflow_run_id = f"sample-{sample['id']}"
    lead_id = customer.get("lead_id")
    source_job = _ensure_source_job(sample=sample, customer=customer, workspace_id=workspace_id)
    for item in build_followup_drafts(customer=customer, sample=sample, profile=profile):
        job = create_contract_job(
            node="sample_followup",
            mode="crm",
            profile_id=int(sample["profile_id"]),
            lead_id=int(lead_id) if lead_id else None,
            workflow_run_id=workflow_run_id,
            upstream_job_id=int(source_job["id"]),
            role_id="sample_followup_review",
            step_stage="review",
            requires_human_gate=True,
            workspace_id=workspace_id,
            input_json={
                "sample_order_id": sample["id"],
                "customer_id": customer["id"],
                "offset_days": item["offset_days"],
                "sample_name": sample.get("sample_name"),
            },
        )
        transition_job(job["id"], "running")
        review = review_followup_draft(draft=item, customer=customer, profile=profile)
        artifacts = {
            "subject": item["subject"],
            "body_en": item["body_en"],
            "offset_days": item["offset_days"],
            "auto_send": False,
        }
        reviewed = transition_job(
            job["id"],
            "needs_review",
            artifacts=artifacts,
            review_result=review,
            requires_human_gate=True,
            detail={"auto_send": False, "requires_human_gate": True, "stage": "review"},
        )
        draft = insert_followup_draft(
            {
                "workspace_id": workspace_id,
                "profile_id": sample["profile_id"],
                "customer_id": customer["id"],
                "sample_order_id": sample["id"],
                "job_id": reviewed["id"],
                "offset_days": item["offset_days"],
                "due_date": _due_date(item["offset_days"], sample.get("delivered_at")),
                "subject": item["subject"],
                "body_en": item["body_en"],
                "body_zh": item["body_zh"],
                "review_result": review,
                "status": "needs_review",
            }
        )
        created.append(draft)
    return created


def _content_changed(draft: dict[str, Any], edits: dict[str, Any] | None) -> bool:
    if not edits:
        return False
    for key in CONTENT_KEYS:
        if edits.get(key) is None:
            continue
        if str(edits.get(key) or "") != str(draft.get(key) or ""):
            return True
    return False


def _sync_job(
    job_id: int | None,
    *,
    to_status: str | None,
    review: dict[str, Any],
    artifacts: dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
    reopen: bool = False,
) -> None:
    if not job_id:
        return
    job = get_contract_job(int(job_id))
    if job is None:
        return
    payload = detail or {"auto_send": False}
    try:
        if reopen or (to_status == "needs_review" and job.get("status") != "needs_review"):
            reopen_job_for_review(int(job_id), review_result=review, artifacts=artifacts, detail=payload)
            return
        if to_status and to_status != job.get("status"):
            if job.get("status") == "needs_review" or to_status in {"approved", "rejected"}:
                if job.get("status") != "needs_review" and to_status in {"approved", "rejected"}:
                    reopen_job_for_review(int(job_id), review_result=review, artifacts=artifacts, detail=payload)
                transition_job(
                    int(job_id),
                    to_status,
                    artifacts=artifacts,
                    review_result=review,
                    requires_human_gate=True,
                    detail=payload,
                )
                return
        update_job_review(int(job_id), review_result=review, artifacts=artifacts, detail=payload)
    except JobStateError:
        reopen_job_for_review(int(job_id), review_result=review, artifacts=artifacts, detail=payload)
        if to_status and to_status != "needs_review":
            transition_job(
                int(job_id),
                to_status,
                artifacts=artifacts,
                review_result=review,
                requires_human_gate=True,
                detail=payload,
            )


def decide_followup_draft(draft_id: int, action: str, edits: dict[str, Any] | None = None) -> dict[str, Any]:
    draft = get_followup_draft(draft_id)
    if draft is None:
        raise ValueError("回访草稿不存在")
    customer = get_customer(int(draft["customer_id"]))
    if customer is None:
        raise ValueError("客户不存在")
    profile = get_profile(int(draft["profile_id"]))
    payload = dict(draft)
    if edits:
        for key in CONTENT_KEYS:
            if edits.get(key) is not None:
                payload[key] = edits[key]
    review = review_followup_draft(draft=payload, customer=customer, profile=profile)
    artifacts = {
        "subject": payload.get("subject"),
        "body_en": payload.get("body_en"),
        "auto_send": False,
    }
    fields: dict[str, Any] = {
        "subject": payload.get("subject"),
        "body_en": payload.get("body_en"),
        "body_zh": payload.get("body_zh"),
        "review_result_json": review,
    }
    current = draft.get("status") or "needs_review"
    changed = _content_changed(draft, edits)

    if action == "save":
        reopen = current in {"approved", "rejected"} and (changed or current == "rejected")
        if current == "approved" and not changed:
            updated = update_followup_draft(draft_id, **fields)
            _sync_job(updated.get("job_id"), to_status=None, review=review, artifacts=artifacts, detail={"action": "save"})
            return _public_draft(updated, customer)
        if reopen:
            fields["status"] = "needs_review"
            fields["confirm_reason"] = ""
            review = dict(review)
            review.pop("human_override", None)
            fields["review_result_json"] = review
        updated = update_followup_draft(draft_id, **fields)
        _sync_job(
            updated.get("job_id"),
            to_status="needs_review" if reopen else None,
            review=review,
            artifacts=artifacts,
            detail={"action": "save", "reopened": reopen, "auto_send": False},
            reopen=reopen,
        )
        return _public_draft(updated, customer)

    if action == "approve":
        if current == "rejected":
            raise ValueError("已驳回的草稿不能直接通过，请先修改或重新提交回到待确认。")
        if current == "approved" and not changed:
            return _public_draft(draft, customer)
        if current == "approved" and changed:
            raise ValueError("已通过的草稿修改后须重新确认，请先保存改稿。")
        if current != "needs_review":
            raise ValueError("只有待确认草稿可以通过。")
        if review.get("blocked") and not (edits or {}).get("confirm_blocked"):
            raise ValueError("该草稿初审为拦截。请先改稿清除红线，或填写二次确认原因后再通过。")
        reason = str((edits or {}).get("confirm_reason") or "").strip()
        if review.get("blocked") and not reason:
            raise ValueError("拦截草稿须填写二次确认原因后才能通过。")
        if review.get("blocked"):
            review = dict(review)
            review["human_override"] = {"confirmed": True, "reason": reason}
            fields["confirm_reason"] = reason
        else:
            fields["confirm_reason"] = ""
        fields["status"] = "approved"
        fields["review_result_json"] = review
        updated = update_followup_draft(draft_id, **fields)
        _sync_job(
            updated.get("job_id"),
            to_status="approved",
            review=review,
            artifacts=artifacts,
            detail={"auto_send": False, "action": "approve", "confirm_reason": fields.get("confirm_reason") or ""},
        )
        return _public_draft(updated, customer)

    if action == "reject":
        if current == "rejected":
            return _public_draft(draft, customer)
        if current not in {"needs_review", "approved"}:
            raise ValueError("当前状态不能驳回。")
        fields["status"] = "rejected"
        fields["confirm_reason"] = ""
        updated = update_followup_draft(draft_id, **fields)
        _sync_job(
            updated.get("job_id"),
            to_status="rejected",
            review=review,
            artifacts=artifacts,
            detail={"auto_send": False, "action": "reject"},
        )
        return _public_draft(updated, customer)
    raise ValueError("未知审核动作")


def sync_unapproved_followups(
    *,
    sample: dict[str, Any],
    customer: dict[str, Any],
    profile: dict[str, Any],
) -> list[dict[str, Any]]:
    drafts = list_followup_drafts(int(sample["profile_id"]), sample_order_id=int(sample["id"]))
    rebuilt = {int(item["offset_days"]): item for item in build_followup_drafts(customer=customer, sample=sample, profile=profile)}
    updated: list[dict[str, Any]] = []
    for draft in drafts:
        if draft.get("status") == "approved":
            updated.append(draft)
            continue
        item = rebuilt.get(int(draft.get("offset_days") or 0))
        if not item:
            updated.append(draft)
            continue
        review = review_followup_draft(draft=item, customer=customer, profile=profile)
        saved = update_followup_draft(
            int(draft["id"]),
            customer_id=int(customer["id"]),
            subject=item["subject"],
            body_en=item["body_en"],
            body_zh=item["body_zh"],
            status="needs_review",
            confirm_reason="",
            review_result_json=review,
        )
        _sync_job(
            saved.get("job_id"),
            to_status="needs_review",
            review=review,
            artifacts={"subject": item["subject"], "body_en": item["body_en"], "auto_send": False},
            detail={"action": "sample_or_customer_changed", "auto_send": False},
            reopen=draft.get("status") != "needs_review",
        )
        updated.append(saved)
    return updated


def _public_draft(draft: dict[str, Any], customer: dict[str, Any] | None = None) -> dict[str, Any]:
    item = dict(draft)
    item["company_name"] = (customer or {}).get("company_name")
    item["email"] = (customer or {}).get("email")
    item["auto_send"] = False
    item["requires_human_gate"] = True
    item["review_label"] = (item.get("review_result") or {}).get("review_label") or "规则初审"
    item["confirm_reason"] = item.get("confirm_reason") or ((item.get("review_result") or {}).get("human_override") or {}).get("reason") or ""
    return item
