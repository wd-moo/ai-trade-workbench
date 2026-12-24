"""结构化报价单与英文回复草稿。不含内部成本，不自动发信。"""

from __future__ import annotations

import csv
import html
import io
from datetime import datetime, timedelta, timezone
from typing import Any

from ..pipeline.outreach import conflict_hits
from ..pipeline.profile_terms import signature_lines
from .settings import product_name_from_profile

CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def build_quote_and_reply(
    *,
    profile: dict[str, Any],
    inquiry: dict[str, Any],
    parsed: dict[str, Any],
    calc: dict[str, Any],
    settings: dict[str, Any],
) -> dict[str, Any]:
    product = (
        parsed.get("product")
        or settings.get("product_name")
        or product_name_from_profile(profile)
        or "quoted item"
    )
    qty = (
        (calc.get("inputs") or {}).get("quantity")
        or settings.get("quantity")
        or parsed.get("quantity")
        or 0
    )
    qty = float(qty or 0)
    term = str(calc.get("quote_term") or settings.get("quote_term") or "FOB").upper()
    unit = float(calc.get("quoted_unit_usd") or 0)
    total = round(unit * qty, int(settings.get("price_decimals") or 2))
    validity_days = int(settings.get("quote_validity_days") or 15)
    valid_until = (datetime.now(timezone.utc) + timedelta(days=validity_days)).date().isoformat()
    payment = str(settings.get("payment_terms") or "T/T 30% deposit, 70% before shipment")
    moq = (calc.get("inputs") or {}).get("moq") or settings.get("moq") or profile.get("moq") or ""
    lead_time = _english_lead_time(profile.get("lead_time") or "")
    company = _public_seller_name(profile)
    signature = "\n".join(signature_lines(profile))
    buyer = parsed.get("buyer_company") or "Purchasing Team"
    quote = {
        "title": "QUOTATION",
        "seller": company,
        "buyer": buyer,
        "buyer_email": parsed.get("buyer_email") or "",
        "buyer_country": parsed.get("buyer_country") or "",
        "product": product,
        "specs": parsed.get("specs") or "",
        "quantity": qty,
        "moq": moq,
        "incoterm": term,
        "unit_price_usd": unit,
        "total_usd": total,
        "currency": "USD",
        "payment_terms": payment,
        "validity_days": validity_days,
        "valid_until": valid_until,
        "lead_time": lead_time,
        "packaging": parsed.get("packaging") or "",
        "notes": "This draft is for internal review. Prices exclude destination charges unless the Incoterm states otherwise.",
        "term_prices_usd": calc.get("quoted_usd") or {},
        "auto_send": False,
    }
    quote["html"] = render_quote_html(quote)
    reply_subject = f"Quotation draft for {product} — {term} USD {unit:.2f}"
    lead_sentence = (
        f"Typical lead time is {lead_time}, subject to written confirmation before any commitment."
        if lead_time
        else "Lead time will be confirmed in writing after we check the current production slot."
    )
    reply_body_en = (
        f"Dear {buyer},\n\n"
        f"Thank you for your inquiry about {product}. "
        f"Please find a draft quotation for your review:\n\n"
        f"- Quantity: {qty:g}\n"
        f"- MOQ: {moq or 'to be confirmed'}\n"
        f"- Incoterm: {term}\n"
        f"- Unit price: USD {unit:.2f}\n"
        f"- Total: USD {total:.2f}\n"
        f"- Payment: {payment}\n"
        f"- Validity: {validity_days} days (until {valid_until})\n\n"
        f"{lead_sentence} "
        "This message is a draft for internal confirmation and is not an automatic offer.\n\n"
        f"Best regards,\n{signature}"
    )
    reply_body_zh = (
        f"您好，已根据询盘生成 {product} 的 {term} 报价草稿，单价 USD {unit:.2f}。"
        "交期与付款条件须人工确认后才能对外使用，系统不会自动发信。"
    )
    return {
        "quote": quote,
        "reply_subject": reply_subject,
        "reply_body_en": reply_body_en,
        "reply_body_zh": reply_body_zh,
    }


def render_quote_html(quote: dict[str, Any], *, banner: str | None = None) -> str:
    rows = "".join(
        f"<tr><th>{html.escape(str(label))}</th><td>{html.escape(str(value))}</td></tr>"
        for label, value in (
            ("Seller", quote.get("seller")),
            ("Buyer", quote.get("buyer")),
            ("Product", quote.get("product")),
            ("Quantity", quote.get("quantity")),
            ("MOQ", quote.get("moq")),
            ("Incoterm", quote.get("incoterm")),
            ("Unit price (USD)", f"{float(quote.get('unit_price_usd') or 0):.2f}"),
            ("Total (USD)", f"{float(quote.get('total_usd') or 0):.2f}"),
            ("Payment", quote.get("payment_terms")),
            ("Valid until", quote.get("valid_until")),
        )
    )
    banner_html = ""
    if banner:
        banner_html = (
            "<p style='background:#fff1f0;border:2px solid #cf1322;color:#cf1322;"
            "padding:12px;font-weight:700;font-size:18px'>"
            f"{html.escape(banner)}</p>"
        )
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Quotation</title>"
        "<style>body{font-family:sans-serif;padding:24px} table{border-collapse:collapse;width:100%}"
        "th,td{border:1px solid #ccc;padding:8px;text-align:left} th{width:220px;background:#f7f8fa}</style>"
        "</head><body>"
        f"{banner_html}"
        f"<h1>{html.escape(str(quote.get('title') or 'QUOTATION'))}</h1>"
        f"<table>{rows}</table>"
        f"<p>{html.escape(str(quote.get('notes') or ''))}</p>"
        "<p>Internal draft. Not sent automatically.</p>"
        "</body></html>"
    )


def csv_safe_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def quote_csv(quote: dict[str, Any], *, banner: str | None = None) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["field", "value"])
    if banner:
        writer.writerow([csv_safe_cell("review_mark"), csv_safe_cell(banner)])
    for key in (
        "seller",
        "buyer",
        "buyer_email",
        "buyer_country",
        "product",
        "quantity",
        "moq",
        "incoterm",
        "unit_price_usd",
        "total_usd",
        "payment_terms",
        "valid_until",
        "lead_time",
    ):
        writer.writerow([csv_safe_cell(key), csv_safe_cell(quote.get(key, ""))])
    writer.writerow(["auto_send", "false"])
    return output.getvalue()


def _public_seller_name(profile: dict[str, Any]) -> str:
    company = str(profile.get("company_name") or "").strip()
    if company and not conflict_hits(company, profile):
        return company
    name = str(profile.get("name") or "").strip()
    if name and not conflict_hits(name, profile):
        return name
    signature = str(profile.get("sender_signature") or "").strip()
    if signature and not conflict_hits(signature, profile):
        return signature
    return "Export Team"


def _english_lead_time(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if re_has_cjk(text):
        return ""
    return text


def re_has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)
