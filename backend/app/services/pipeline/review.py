"""独立初审：幻觉、企业待确认红线、买家匹配、报价承诺。"""

from __future__ import annotations

from typing import Any

from .outreach import conflict_hits

PROMISE_WORDS = (
    "guarantee",
    "guaranteed",
    "best price",
    "lowest price",
    "unit price",
    "fob price",
    "price quote",
    "contract",
    "refund",
    "money back",
    "in stock now",
    "certified ce",
    "ce certified",
    "lead time guaranteed",
    "delivery guaranteed",
    "we promise",
    "交期保证",
    "保证交期",
    "退款",
    "合同条款",
    "最低价",
    "报价承诺",
)


def review_draft(
    *,
    lead: dict[str, Any],
    draft: dict[str, Any],
    research: dict[str, Any],
    contact: dict[str, Any] | None,
    profile: dict[str, Any] | None = None,
    review_engine: str = "rules",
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
    source_blob = " ".join(
        [
            str(research.get("summary") or ""),
            str(lead.get("website_excerpt") or ""),
            str(lead.get("company_name") or ""),
            str((research.get("hook") or {}).get("text") or ""),
        ]
    ).lower()
    hook = str(draft.get("hook_text") or "")
    if hook and hook.lower() not in source_blob and hook.lower() not in str(lead.get("website_title") or "").lower():
        flags.append({"code": "hallucination", "label": "钩子无法在背调来源中核对", "detail": hook})
    if (lead.get("exclusion_flag") or "none") != "none" or research.get("tier") == "excluded":
        flags.append(
            {
                "code": "buyer_mismatch",
                "label": "买家匹配度不足或已被排除",
                "detail": lead.get("exclusion_reason") or research.get("match_reason") or "",
            }
        )
    elif research.get("tier") == "C":
        flags.append(
            {
                "code": "buyer_mismatch",
                "label": "买家匹配度偏低，需人工确认",
                "detail": research.get("match_reason") or "",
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
    if not contact or contact.get("verify_status") in {None, "not_found", "do_not_send"}:
        flags.append(
            {
                "code": "email_unverified",
                "label": "缺少可核对的公开邮箱或 MX 未通过",
                "detail": (contact or {}).get("reason") or (contact or {}).get("verify_reason") or "未找到公开邮箱",
            }
        )
    blocked = any(flag["code"] in {"profile_unconfirmed", "promise_redline"} for flag in flags) or (
        (lead.get("exclusion_flag") or "none") != "none"
    )
    decision = "block" if blocked else ("flag" if flags else "pass")
    engine = "api_ai" if review_engine == "api_ai" else "rules"
    label = "AI 模型初审" if engine == "api_ai" else "规则初审"
    return {
        "decision": decision,
        "review_status": decision,
        "blocked": blocked,
        "flags": flags,
        "summary": "初审拦截" if blocked else ("初审标记，需人工确认" if flags else "初审未发现红线，仍须人工确认后才能对外使用"),
        "requires_human_gate": True,
        "review_engine": engine,
        "review_label": label,
    }
