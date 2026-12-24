"""报价单与英文回复草稿的独立初审。"""

from __future__ import annotations

from typing import Any

from ..pipeline.llm import complete_json, llm_available
from ..pipeline.outreach import conflict_hits
from ..pipeline.profile_terms import conflict_needles

PROMISE_PATTERNS = (
    ("lead_time_guarantee", "未确认交期保证", ("lead time guaranteed", "delivery guaranteed", "guaranteed delivery", "we guarantee delivery", "交期保证", "保证交期")),
    ("unconditional_refund", "无条件退款承诺", ("unconditional refund", "full refund", "money back guarantee", "no questions asked", "无条件退款")),
    ("price_promise", "未审核报价承诺", ("best price", "lowest price", "price guaranteed", "最低价")),
    ("penalty_accept", "接受违约金或赔付条款", ("we accept the penalty", "penalty accepted", "liquidated damages accepted")),
)


def review_quote(
    *,
    quote: dict[str, Any],
    reply_subject: str,
    reply_body_en: str,
    reply_body_zh: str = "",
    calc: dict[str, Any] | None = None,
    inquiry: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
    prefer_llm: bool = True,
) -> dict[str, Any]:
    blob = " ".join(
        [
            str(quote.get("html") or ""),
            str(quote.get("notes") or ""),
            reply_subject or "",
            reply_body_en or "",
            reply_body_zh or "",
            str(quote.get("payment_terms") or ""),
            str(quote.get("lead_time") or ""),
        ]
    )
    flags: list[dict[str, str]] = []
    calc = calc or {}
    if calc.get("below_margin_floor"):
        flags.append(
            {
                "code": "low_margin",
                "label": "低毛利红线",
                "detail": (
                    f"测算毛利率低于档案红线 {float(calc.get('min_margin_rate') or 0.15):.0%}"
                ),
            }
        )
    conflicts = conflict_hits(blob, profile)
    if conflicts:
        flags.append(
            {
                "code": "profile_unconfirmed",
                "label": "命中档案显式待确认冲突词",
                "detail": ", ".join(conflicts),
            }
        )
    lowered = blob.lower()
    for code, label, words in PROMISE_PATTERNS:
        hits = [word for word in words if word in lowered]
        if hits:
            flags.append({"code": code, "label": label, "detail": "、".join(hits)})
    inquiry_risks = (inquiry or {}).get("risks") or []
    high_risk_codes = {item.get("code") for item in inquiry_risks if isinstance(item, dict)}
    if "oa_credit" in high_risk_codes:
        flags.append({"code": "oa_credit", "label": "询盘含赊账付款要求", "detail": "需人工确认付款条件后再对外回复"})
    if "penalty_clause" in high_risk_codes:
        flags.append({"code": "penalty_clause", "label": "询盘含违约金/交期赔付条款", "detail": "回复草稿不得擅自接受赔付"})

    blocked_codes = {
        "low_margin",
        "profile_unconfirmed",
        "lead_time_guarantee",
        "unconditional_refund",
        "price_promise",
        "penalty_accept",
    }
    blocked = any(flag["code"] in blocked_codes for flag in flags)
    engine = "rules"
    label = "规则初审"
    summary = "初审拦截" if blocked else ("初审标记，需人工确认" if flags else "初审未发现红线，仍须人工确认后才能对外使用")
    if prefer_llm and llm_available():
        try:
            llm_result = complete_json(_review_prompt(blob, calc, profile))
            engine = "api_ai"
            label = "AI 模型初审"
            llm_decision = str(llm_result.get("decision") or "").lower()
            for item in llm_result.get("flags") or []:
                if isinstance(item, dict) and item.get("code"):
                    flags.append(
                        {
                            "code": str(item.get("code")),
                            "label": str(item.get("label") or item.get("code")),
                            "detail": str(item.get("detail") or ""),
                        }
                    )
                elif item:
                    flags.append({"code": "llm_flag", "label": str(item), "detail": ""})
            if llm_decision == "block":
                blocked = True
            if llm_result.get("summary"):
                summary = str(llm_result.get("summary"))
        except Exception:
            engine = "rules"
            label = "规则初审"
    decision = "block" if blocked else ("flag" if flags else "pass")
    if blocked:
        summary = summary if engine == "api_ai" and summary else "初审拦截"
    return {
        "decision": decision,
        "review_status": decision,
        "blocked": blocked,
        "flags": flags,
        "summary": summary,
        "requires_human_gate": True,
        "review_engine": engine,
        "review_label": label,
        "conflict_needles": conflict_needles(profile),
        "auto_send": False,
    }


def _review_prompt(blob: str, calc: dict[str, Any], profile: dict[str, Any] | None) -> str:
    return (
        "独立初审这份报价单和英文回复草稿。检查低毛利、待确认冲突词、未确认交期保证、无条件退款。"
        "不要改写草稿，不要建议自动发信。\n"
        f"档案：{(profile or {}).get('name')}\n"
        f"毛利：{calc.get('order')}\n"
        f"红线：{calc.get('min_margin_rate')}\n"
        f"草稿：{blob[:4000]}\n"
        "返回 JSON：decision, flags, summary。decision 只能是 pass/flag/block。"
    )
