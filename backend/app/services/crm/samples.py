"""样品寄送跟踪；签收后生成回访草稿任务。"""

from __future__ import annotations

import csv
import io
from typing import Any

from ...timeutil import today_iso
from ..export import safe_cell
from ..profiles import get_profile
from .followups import (
    decide_followup_draft,
    generate_delivery_followups,
    sample_product_warning,
    sync_unapproved_followups,
)
from .store import (
    CARRIERS,
    PAYERS,
    SAMPLE_STATUS_LABELS,
    SAMPLE_STATUSES,
    add_activity,
    get_customer,
    get_followup_draft,
    get_sample,
    insert_sample,
    list_followup_drafts,
    list_samples,
    update_sample,
)


def _require_customer(customer_id: int, profile_id: int) -> dict[str, Any]:
    customer = get_customer(customer_id, profile_id=profile_id)
    if customer is None:
        raise ValueError("客户不存在或不属于当前企业档案")
    return customer


def create_sample(profile_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    customer_id = int(payload.get("customer_id") or 0)
    customer = _require_customer(customer_id, profile_id)
    sample_name = str(payload.get("sample_name") or "").strip()
    if not sample_name:
        raise ValueError("请填写样品型号或名称")
    status = payload.get("status") or "preparing"
    if status not in SAMPLE_STATUSES:
        raise ValueError("未知样品状态")
    sample = insert_sample(
        {
            "profile_id": profile_id,
            "customer_id": customer_id,
            "sample_name": sample_name,
            "spec": payload.get("spec") or "",
            "quantity": int(payload.get("quantity") or 1),
            "sample_fee_payer": payload.get("sample_fee_payer") or "",
            "freight_payer": payload.get("freight_payer") or "",
            "carrier": payload.get("carrier") or "",
            "tracking_no": payload.get("tracking_no") or "",
            "shipped_at": payload.get("shipped_at") or "",
            "delivered_at": payload.get("delivered_at") or "",
            "status": status,
            "notes": payload.get("notes") or "",
        }
    )
    add_activity(
        profile_id=profile_id,
        customer_id=customer_id,
        activity_type="sample",
        title=f"新建样品单 · {sample_name}",
        content=SAMPLE_STATUS_LABELS.get(status, status),
        related_type="sample_order",
        related_id=int(sample["id"]),
    )
    if customer.get("stage") in {"lead", "contacted", "replied"}:
        from .store import update_customer

        update_customer(int(customer["id"]), stage="sampling")
        add_activity(
            profile_id=profile_id,
            customer_id=customer_id,
            activity_type="stage_change",
            title="因样品单进入打样/寄样中",
            content="sampling",
        )
    if status == "delivered":
        sample = mark_sample_status(int(sample["id"]), profile_id, "delivered")
    return serialize_sample(sample, profile_id)


def serialize_sample(sample: dict[str, Any], profile_id: int) -> dict[str, Any]:
    item = dict(sample)
    customer = get_customer(int(sample["customer_id"]), profile_id=profile_id)
    item["company_name"] = (customer or {}).get("company_name")
    item["customer_email"] = (customer or {}).get("email")
    item["status_label"] = SAMPLE_STATUS_LABELS.get(sample.get("status") or "", sample.get("status"))
    item["followup_drafts"] = list_followup_drafts(profile_id, sample_order_id=int(sample["id"]))
    item["auto_send"] = False
    item["product_mismatch_warning"] = sample_product_warning(str(sample.get("sample_name") or ""), get_profile(profile_id))
    return item


def empty_sample_board() -> dict[str, Any]:
    return {
        "items": [],
        "drafts": [],
        "carriers": list(CARRIERS),
        "payers": list(PAYERS),
        "statuses": [{"value": key, "label": SAMPLE_STATUS_LABELS[key]} for key in SAMPLE_STATUSES],
        "auto_send": False,
        "needs_profile": True,
        "compliance": {
            "auto_send": False,
            "note": "样品回访只生成英文草稿，须人工确认后导出，系统不会自动发信。",
        },
    }


def list_sample_board(profile_id: int) -> dict[str, Any]:
    items = [serialize_sample(sample, profile_id) for sample in list_samples(profile_id)]
    drafts = []
    for draft in list_followup_drafts(profile_id):
        customer = get_customer(int(draft["customer_id"]), profile_id=profile_id)
        public = dict(draft)
        public["company_name"] = (customer or {}).get("company_name")
        public["email"] = (customer or {}).get("email")
        public["auto_send"] = False
        public["review_label"] = (draft.get("review_result") or {}).get("review_label") or "规则初审"
        public["confirm_reason"] = draft.get("confirm_reason") or (
            ((draft.get("review_result") or {}).get("human_override") or {}).get("reason") or ""
        )
        drafts.append(public)
    return {
        "items": items,
        "drafts": drafts,
        "carriers": list(CARRIERS),
        "payers": list(PAYERS),
        "statuses": [{"value": key, "label": SAMPLE_STATUS_LABELS[key]} for key in SAMPLE_STATUSES],
        "auto_send": False,
        "compliance": {
            "auto_send": False,
            "note": "样品回访只生成英文草稿，须人工确认后导出，系统不会自动发信。",
        },
    }


def patch_sample(sample_id: int, profile_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    sample = get_sample(sample_id, profile_id=profile_id)
    if sample is None:
        raise ValueError("样品单不存在")
    if payload.get("customer_id"):
        _require_customer(int(payload["customer_id"]), profile_id)
    fields = {
        key: payload[key]
        for key in (
            "sample_name",
            "spec",
            "quantity",
            "sample_fee_payer",
            "freight_payer",
            "carrier",
            "tracking_no",
            "shipped_at",
            "notes",
            "customer_id",
        )
        if key in payload and payload[key] is not None
    }
    previous_customer_id = int(sample.get("customer_id") or 0)
    previous_name = str(sample.get("sample_name") or "")
    previous_spec = str(sample.get("spec") or "")
    if fields:
        sample = update_sample(sample_id, **fields)
    customer_changed = int(sample.get("customer_id") or 0) != previous_customer_id
    content_changed = str(sample.get("sample_name") or "") != previous_name or str(sample.get("spec") or "") != previous_spec
    if customer_changed or content_changed:
        customer = _require_customer(int(sample["customer_id"]), profile_id)
        profile = get_profile(profile_id) or {}
        sync_unapproved_followups(sample=sample, customer=customer, profile=profile)
        add_activity(
            profile_id=profile_id,
            customer_id=int(customer["id"]),
            activity_type="followup",
            title="样品或客户变更，未通过回访草稿已同步并退回待确认",
            content=sample.get("sample_name") or "",
            related_type="sample_order",
            related_id=sample_id,
        )
    if payload.get("status"):
        return mark_sample_status(sample_id, profile_id, str(payload["status"]))
    return serialize_sample(sample, profile_id)


def mark_sample_status(sample_id: int, profile_id: int, status: str) -> dict[str, Any]:
    if status not in SAMPLE_STATUSES:
        raise ValueError("未知样品状态")
    sample = get_sample(sample_id, profile_id=profile_id)
    if sample is None:
        raise ValueError("样品单不存在")
    customer = _require_customer(int(sample["customer_id"]), profile_id)
    fields: dict[str, Any] = {"status": status}
    if status == "shipped" and not sample.get("shipped_at"):
        fields["shipped_at"] = today_iso()
    if status == "delivered":
        fields["delivered_at"] = sample.get("delivered_at") or today_iso()
    updated = update_sample(sample_id, **fields)
    add_activity(
        profile_id=profile_id,
        customer_id=int(customer["id"]),
        activity_type="sample",
        title=f"样品单状态更新为{SAMPLE_STATUS_LABELS.get(status, status)}",
        content=updated.get("sample_name") or "",
        related_type="sample_order",
        related_id=sample_id,
    )
    drafts: list[dict[str, Any]] = []
    if status == "delivered":
        profile = get_profile(profile_id) or {}
        drafts = generate_delivery_followups(customer=customer, sample=updated, profile=profile)
        add_activity(
            profile_id=profile_id,
            customer_id=int(customer["id"]),
            activity_type="followup",
            title="已签收，生成 +3 / +7 天样品回访草稿",
            content="草稿进入人工确认队列，系统不会自动发信。",
            related_type="sample_order",
            related_id=sample_id,
        )
    result = serialize_sample(updated, profile_id)
    result["generated_followups"] = drafts
    return result


def review_queue(profile_id: int) -> dict[str, Any]:
    board = list_sample_board(profile_id)
    items = [item for item in board["drafts"] if item.get("status") in {"needs_review", "approved", "rejected"}]
    return {"items": items, "auto_send": False, "review_label": "规则初审"}


def csv_safe(value: Any) -> str:
    return safe_cell(value)


def _export_flag(draft: dict[str, Any]) -> tuple[str, str]:
    status = draft.get("status") or ""
    review = draft.get("review_result") or {}
    if status == "approved":
        confirmation = "已人工确认"
    elif status == "rejected":
        confirmation = "已驳回"
    else:
        confirmation = "未确认"
    blocked = "被拦截" if review.get("decision") == "block" or review.get("blocked") else "未拦截"
    return confirmation, blocked


def export_followup_csv(profile_id: int, *, scope: str = "approved") -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "draft_id",
            "company_name",
            "email",
            "sample_order_id",
            "offset_days",
            "due_date",
            "subject",
            "body_en",
            "status",
            "review_decision",
            "confirmation_status",
            "block_status",
            "confirm_reason",
            "requires_human_gate",
            "auto_send",
        ]
    )
    drafts = list_followup_drafts(profile_id)
    if scope != "all":
        drafts = [draft for draft in drafts if draft.get("status") == "approved"]
    for draft in drafts:
        customer = get_customer(int(draft["customer_id"]), profile_id=profile_id) or {}
        review = draft.get("review_result") or {}
        confirmation, blocked = _export_flag(draft)
        writer.writerow(
            [
                csv_safe(draft.get("id")),
                csv_safe(customer.get("company_name") or ""),
                csv_safe(customer.get("email") or ""),
                csv_safe(draft.get("sample_order_id")),
                csv_safe(draft.get("offset_days")),
                csv_safe(draft.get("due_date")),
                csv_safe(draft.get("subject") or ""),
                csv_safe(draft.get("body_en") or ""),
                csv_safe(draft.get("status") or ""),
                csv_safe(review.get("decision") or ""),
                csv_safe(confirmation),
                csv_safe(blocked),
                csv_safe(draft.get("confirm_reason") or ""),
                "true",
                "false",
            ]
        )
    return output.getvalue()


def get_draft_or_raise(draft_id: int, profile_id: int) -> dict[str, Any]:
    draft = get_followup_draft(draft_id)
    if draft is None or int(draft.get("profile_id") or 0) != profile_id:
        raise ValueError("回访草稿不存在")
    return draft


def apply_draft_action(draft_id: int, profile_id: int, action: str, edits: dict[str, Any] | None = None) -> dict[str, Any]:
    get_draft_or_raise(draft_id, profile_id)
    return decide_followup_draft(draft_id, action, edits)
