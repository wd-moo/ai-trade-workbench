"""确定性开发信草稿。署名、品类和卖点都来自当前企业档案。"""

from __future__ import annotations

import re
from typing import Any

from .profile_terms import conflict_needles, product_label, signature_lines


def safe_selling_points(profile: dict[str, Any]) -> list[str]:
    points = []
    for item in profile.get("selling_points") or []:
        if not isinstance(item, dict):
            continue
        if item.get("status") == "conflict":
            continue
        text = str(item.get("text") or "")
        if conflict_hits(text, profile):
            continue
        if text:
            points.append(text)
    return points[:3]


def build_drafts(lead: dict[str, Any], profile: dict[str, Any], research: dict[str, Any]) -> dict[str, Any]:
    buyer = lead.get("company_name") or "there"
    hook = (research.get("hook") or {}).get("text") or lead.get("website_title") or "your product range"
    hook_url = (research.get("hook") or {}).get("source_url") or lead.get("website") or ""
    product = product_label(profile)
    point = safe_selling_points(profile)
    value = point[0] if point else "OEM and ODM options for the listed product lines"
    signature = "\n".join(signature_lines(profile))
    body = (
        f"Hello {buyer} team,\n\n"
        f"I saw {hook} on your website and thought our {product} could fit your range. "
        f"We support {value}. "
        f"Would a short catalog or sample discussion be useful?\n\n"
        f"Best regards,\n{signature}"
    )
    words = re.findall(r"[A-Za-z0-9']+", body)
    followups = [
        {
            "round": 1,
            "offset_days": 3,
            "subject": f"Following up on {product}",
            "body_en": (
                f"Hello, just checking whether a brief catalog for {product} would help your team. "
                "Happy to share publicly listed product lines only."
            ),
            "body_zh": "您好，想确认一份产品目录是否对贵司有帮助。我们只提供已公开的产品线信息。",
        },
        {
            "round": 2,
            "offset_days": 7,
            "subject": f"Sample timing for {product}",
            "body_en": (
                f"Hello, if useful I can outline sample timing for {product} from our public product information. "
                "Happy to share publicly listed product lines only."
            ),
            "body_zh": "您好，如需要，我可以根据公开产品信息说明打样节奏。本草稿只提供已公开的产品信息。",
        },
        {
            "round": 3,
            "offset_days": 14,
            "subject": "Closing the loop",
            "body_en": (
                f"Hello, I will close this note for now. If {product} becomes relevant later, I am glad to reconnect."
            ),
            "body_zh": f"您好，先就此打住。若后续需要{product}，欢迎再联系。",
        },
    ]
    return {
        "subject": f"{product} for {buyer}",
        "subject_options": [f"{product} for {buyer}", f"Quick question for {buyer}"],
        "body_en": body,
        "body_zh": f"您好，我们在贵司网站看到「{hook}」，想介绍公开产品线中的{product}，并询问是否需要目录或样品沟通。",
        "hook_text": hook,
        "hook_source_url": hook_url,
        "word_count": len(words),
        "follow_ups": followups,
    }


def conflict_hits(text: str, profile: dict[str, Any] | None = None) -> list[str]:
    hits: list[str] = []
    blob = text or ""
    lowered = blob.lower()
    for needle in conflict_needles(profile):
        if needle.lower() in lowered:
            hits.append(needle)
    return hits
