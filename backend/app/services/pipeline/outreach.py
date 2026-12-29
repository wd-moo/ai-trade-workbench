"""确定性开发信草稿。署名、品类和卖点都来自当前企业档案。"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from .outreach_templates import get_default_outreach_template, get_outreach_template
from .profile_terms import conflict_needles, product_label, signature_lines

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}|\{\s*([a-zA-Z0-9_]+)\s*\}")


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


def _render_template_text(template_text: str, context: dict[str, str]) -> str:
    if not template_text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        raw_key = (match.group(1) or match.group(2) or "").strip().lower()
        if raw_key in context:
            return context[raw_key]
        return match.group(0)

    return _PLACEHOLDER_RE.sub(_replace, template_text)


def _resolve_template(
    template: dict[str, Any] | None = None,
    template_id: int | None = None,
) -> dict[str, Any] | None:
    if template is not None:
        return template
    if template_id is not None:
        found = get_outreach_template(int(template_id))
        if found is None:
            raise LookupError("开发信模板不存在")
        return found
    try:
        return get_default_outreach_template()
    except sqlite3.OperationalError:
        return None


def build_drafts(
    lead: dict[str, Any],
    profile: dict[str, Any],
    research: dict[str, Any],
    *,
    template: dict[str, Any] | None = None,
    template_id: int | None = None,
) -> dict[str, Any]:
    buyer = str(lead.get("company_name") or "").strip() or "there"
    contacts = lead.get("contacts") or []
    contact_person = str(
        lead.get("contact_name")
        or next((c.get("full_name") for c in contacts if isinstance(c, dict) and c.get("full_name")), "")
        or ""
    ).strip()
    greeting_contact = contact_person or f"{buyer} team"
    country = str(lead.get("country") or "").strip() or "your market"
    website = str(lead.get("website") or lead.get("domain") or "").strip()
    hook = str((research.get("hook") or {}).get("text") or lead.get("website_title") or "").strip() or "your product range"
    hook_url = str((research.get("hook") or {}).get("source_url") or lead.get("website") or "").strip()
    product = product_label(profile)
    point = safe_selling_points(profile)
    value = point[0] if point else "OEM and ODM options for the listed product lines"
    signature = "\n".join(signature_lines(profile))
    sender_company = str(profile.get("company_name") or "").strip()

    chosen_tpl = _resolve_template(template=template, template_id=template_id)
    context = {
        "company_name": buyer,
        "buyer_name": buyer,
        "buyer": buyer,
        "contact_name": greeting_contact,
        "country": country,
        "website": website,
        "domain": str(lead.get("domain") or website),
        "hook": hook,
        "product": product,
        "product_line": product,
        "selling_point": value,
        "value_prop": value,
        "signature": signature,
        "sender_company": sender_company,
    }

    if chosen_tpl is not None:
        subject = _render_template_text(str(chosen_tpl.get("subject_template") or ""), context).strip() or f"{product} for {buyer}"
        body = _render_template_text(str(chosen_tpl.get("body_en_template") or ""), context).strip()
        body_zh = _render_template_text(str(chosen_tpl.get("body_zh_template") or ""), context).strip()
        if not body_zh:
            body_zh = f"您好，我们在贵司网站看到「{hook}」，想介绍公开产品线中的{product}，并询问是否需要目录或样品沟通。"
        used_template_id = int(chosen_tpl["id"]) if chosen_tpl.get("id") is not None else None
        used_template_name = str(chosen_tpl.get("name") or "") or None
    else:
        subject = f"{product} for {buyer}"
        body = (
            f"Hello {buyer} team,\n\n"
            f"I saw {hook} on your website and thought our {product} could fit your range. "
            f"We support {value}. "
            f"Would a short catalog or sample discussion be useful?\n\n"
            f"Best regards,\n{signature}"
        )
        body_zh = f"您好，我们在贵司网站看到「{hook}」，想介绍公开产品线中的{product}，并询问是否需要目录或样品沟通。"
        used_template_id = None
        used_template_name = None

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
    subject_options = [subject]
    alt_subject = f"Quick question for {buyer}"
    if alt_subject not in subject_options:
        subject_options.append(alt_subject)
    return {
        "subject": subject,
        "subject_options": subject_options,
        "body_en": body,
        "body_zh": body_zh,
        "hook_text": hook,
        "hook_source_url": hook_url,
        "word_count": len(words),
        "follow_ups": followups,
        "template_id": used_template_id,
        "template_name": used_template_name,
        "requires_human_gate": True,
        "auto_send": False,
    }


def conflict_hits(text: str, profile: dict[str, Any] | None = None) -> list[str]:
    hits: list[str] = []
    blob = text or ""
    lowered = blob.lower()
    for needle in conflict_needles(profile):
        if needle.lower() in lowered:
            hits.append(needle)
    return hits
