"""无 API Key 时可独立运行的确定性背调摘要与 0-100 分层。"""

from __future__ import annotations

import re
from typing import Any

from .profile_terms import buyer_match_terms, product_match_terms

# 仅根据公开页面文本做确定性采购信号匹配，不调用模型、不编造联系人。
_PURCHASE_SIGNAL_RULES: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("批发采购", ("wholesale", "wholesaler", "批发"), 14),
    ("经销商", ("distributor", "distribution", "经销", "经销商"), 14),
    ("OEM代工", ("oem", "odm", "private label", "代工"), 12),
    ("进口商", ("importer", "importing", "进口"), 12),
    ("零售连锁", ("retail chain", "retailer", "retail stores", "连锁"), 10),
    ("询价采购", ("request for quote", "request a quote", "rfq", "询价"), 12),
    ("产品目录", ("catalog", "catalogue", "产品目录"), 8),
    ("经销网点", ("dealer", "dealers", "authorized dealer", "网点"), 10),
    ("多门店", ("our locations", "store locations", "branches", "our stores", "门店"), 8),
)


def _term_in_text(term: str, text: str) -> bool:
    needle = (term or "").strip().lower()
    if not needle:
        return False
    if re.search(r"[\u4e00-\u9fff]", needle) or " " in needle or "-" in needle:
        return needle in text
    return re.search(rf"\b{re.escape(needle)}s?\b", text) is not None


def extract_purchase_signals(page_text: str) -> tuple[list[str], int]:
    """从公开页面文本提取规则化采购信号，结果稳定可复现。"""
    text = (page_text or "").lower()
    labels: list[str] = []
    score = 0
    for label, terms, weight in _PURCHASE_SIGNAL_RULES:
        matched = next((term for term in terms if _term_in_text(term, text)), "")
        if not matched:
            continue
        labels.append(f"{label}：{matched}")
        score += weight
    return labels, max(0, min(100, score))


def research_and_score(lead: dict[str, Any], profile: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
    text = " ".join(
        [
            str(page.get("title") or ""),
            str(page.get("description") or ""),
            str(page.get("excerpt") or ""),
            str(page.get("text") or ""),
            str(lead.get("company_name") or ""),
        ]
    ).lower()
    purchase_signals, purchase_signal_score = extract_purchase_signals(text)
    match_words = product_match_terms(profile)
    buyer_words = buyer_match_terms(profile)
    hits = [word for word in match_words if _term_in_text(word, text)]
    buyer_hits = [word for word in buyer_words if _term_in_text(word, text)]
    score = 18
    if hits:
        score += min(46, 16 + len(hits) * 8)
    if buyer_hits:
        score += min(24, 10 + len(buyer_hits) * 4)
    if lead.get("exclusion_flag") not in (None, "", "none"):
        score = min(score, 25)
    if not page.get("excerpt"):
        score = min(score, 40)
    score = max(0, min(100, score))
    if lead.get("exclusion_flag") not in (None, "", "none"):
        tier = "excluded"
    elif score >= 72:
        tier = "A"
    elif score >= 50:
        tier = "B"
    else:
        tier = "C"
    reason = (
        f"页面命中品类词 {', '.join(hits) or '无'}；买家信号 {', '.join(buyer_hits) or '无'}。"
        f"依据来源：{page.get('url') or lead.get('website')}"
    )
    summary = page.get("description") or page.get("excerpt") or "官网正文不足，仅保留可核对来源。"
    return {
        "summary": summary[:400],
        "main_business": (page.get("title") or lead.get("company_name") or "")[:200],
        "sells_similar_products": "yes" if hits else "unknown",
        "score": score,
        "tier": tier,
        "match_reason": reason,
        "facts": [
            {
                "text": summary[:240],
                "source_url": page.get("url") or lead.get("website") or "",
            }
        ],
        "hook": {
            "text": (page.get("title") or lead.get("company_name") or "your product range")[:120],
            "source_url": page.get("url") or lead.get("website") or "",
        },
        "purchase_signals": purchase_signals,
        "purchase_signal_score": purchase_signal_score,
    }
