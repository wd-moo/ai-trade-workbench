"""英文询盘解读：免 Key 规则解析，兼容 OpenAI API，失败回退规则。"""

from __future__ import annotations

import re
from typing import Any

from ..pipeline.llm import complete_json, llm_available
from ..pipeline.profile_terms import product_match_terms
from .settings import parse_moq_number, product_name_from_profile

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b", re.I)
INCOTERM_RE = re.compile(r"\b(EXW|FOB|CFR|CIF|CNF|C&F|CIP|DAP|DDP)\b", re.I)
QTY_RE = re.compile(
    r"(?:quantity|qty|order(?:\s+qty)?|need|require[sd]?|volume)[^\d]{0,24}(\d[\d,]*(?:\.\d+)?)"
    r"|(\d[\d,]*(?:\.\d+)?)\s*(?:pcs|pieces|units|sets|cartons|boxes|pairs)",
    re.I,
)
PRICE_RE = re.compile(
    r"(?:target(?:\s+price)?|budget|around|about|at)\s*(?:usd|us\$|\$)?\s*(\d+(?:\.\d+)?)"
    r"|(?:usd|us\$|\$)\s*(\d+(?:\.\d+)?)"
    r"|(\d+(?:\.\d+)?)\s*(?:usd|us\$)",
    re.I,
)
LEAD_RE = re.compile(
    r"(?:lead\s*time|delivery|deliver(?:ed)?|ship(?:ment)?)\s*(?:within|in|by)?\s*(\d+\s*(?:days?|weeks?|months?))",
    re.I,
)
COMPANY_RE = re.compile(
    r"(?:company|buyer|from|we are|this is)\s*[:\-]?\s*([A-Z][A-Za-z0-9&.,'\- ]{2,60})",
    re.I,
)

COUNTRIES = (
    "United States",
    "USA",
    "United Kingdom",
    "UK",
    "Germany",
    "France",
    "Italy",
    "Spain",
    "Netherlands",
    "Canada",
    "Australia",
    "Japan",
    "Korea",
    "India",
    "Brazil",
    "Mexico",
    "UAE",
    "Saudi Arabia",
    "Singapore",
    "Malaysia",
    "Thailand",
    "Vietnam",
    "Poland",
    "Sweden",
    "Turkey",
    "South Africa",
)

RISK_PATTERNS = (
    ("oa_credit", "100% OA / 赊账付款", re.compile(r"\b(100\s*%\s*oa|open\s+account|oa\s*\d+|net\s*\d+\s*days?\s*oa|on\s+credit)\b", re.I)),
    ("penalty_clause", "违约金或交期赔付条款", re.compile(r"\b(penalt(?:y|ies)|liquidated\s+damages|late\s+delivery|compensation\s+for\s+delay|delay\s+penalty)\b", re.I)),
    ("refund_demand", "无条件退款或退货要求", re.compile(r"\b(unconditional\s+refund|full\s+refund|money[\s-]?back|no[\s-]?questions?\s+refund)\b", re.I)),
    ("exclusive_demand", "独家或排他要求", re.compile(r"\b(exclusive(?:\s+rights?)?|exclusivity)\b", re.I)),
)

MISSING_FIELDS = (
    ("buyer_company", "买家公司"),
    ("buyer_email", "买家邮箱"),
    ("buyer_country", "买家国家"),
    ("product", "意向产品"),
    ("quantity", "预估数量"),
    ("incoterm", "贸易术语"),
    ("target_price_usd", "目标价"),
    ("lead_time", "期望交期"),
)


def sample_inquiry_text(profile: dict[str, Any] | None = None) -> str:
    product = product_name_from_profile(profile) or "the listed products"
    moq = parse_moq_number((profile or {}).get("moq"))
    qty = int(moq * 0.8) if moq and moq >= 10 else 800
    return (
        f"Subject: RFQ for {product}\n\n"
        "Dear Sales Team,\n\n"
        "We are Harborline Trading LLC, a wholesale importer based in the United States.\n"
        f"Please quote {product} with the following requirements:\n"
        f"- Quantity: {qty} pcs (please confirm your MOQ)\n"
        "- Target price: USD 2.40 / pc FOB\n"
        "- Preferred Incoterm: FOB\n"
        "- Delivery: within 25 days after deposit\n"
        "- Certification: please advise available test reports\n"
        "- Packaging: export carton with buyer logo\n"
        "- Payment: 100% OA 60 days\n"
        "- Late delivery penalty: 1% per day\n\n"
        "Please send your best offer.\n\n"
        "Best regards,\n"
        "Alex Chen\n"
        "Purchasing Manager\n"
        "Harborline Trading LLC\n"
        "alex.chen@harborline-trading.test\n"
        "United States\n"
    )


def parse_inquiry(
    text: str,
    profile: dict[str, Any] | None = None,
    *,
    prefer_llm: bool = True,
) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        raise ValueError("请粘贴或导入英文询盘内容")
    rules = parse_inquiry_rules(raw, profile)
    engine = "rules"
    label = "规则解读"
    parsed = dict(rules)
    if prefer_llm and llm_available():
        try:
            llm_data = complete_json(_parse_prompt(raw, profile))
            parsed = _merge_llm(rules, llm_data)
            engine = "api_ai"
            label = "AI 模型解读"
        except Exception:
            parsed = dict(rules)
            parsed["llm_fallback"] = True
            engine = "rules"
            label = "规则解读"
    parsed["risks"] = detect_risks(raw, parsed, profile)
    parsed["missing_fields"] = missing_fields(parsed)
    parsed["parse_engine"] = engine
    parsed["parse_label"] = label
    parsed["moq_check"] = compare_moq(parsed.get("quantity"), profile)
    return parsed


def parse_inquiry_rules(text: str, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    email_match = EMAIL_RE.search(text)
    email = email_match.group(0) if email_match else ""
    company = _extract_company(text)
    country = _extract_country(text)
    quantity = _extract_quantity(text)
    price = _extract_price(text)
    incoterm = _extract_incoterm(text)
    lead_time = _extract_lead_time(text)
    product, specs = _extract_product(text, profile)
    certifications = _extract_list_after(text, ("certification", "certificate", "test report", "ce ", "fda", "lfgb"))
    packaging = _extract_packaging(text)
    payment = _extract_payment(text)
    return {
        "buyer_company": company,
        "buyer_country": country,
        "buyer_email": email,
        "product": product,
        "specs": specs,
        "quantity": quantity,
        "target_price_usd": price,
        "incoterm": incoterm,
        "lead_time": lead_time,
        "certifications": certifications,
        "packaging": packaging,
        "payment_terms": payment,
        "raw_excerpt": text[:1200],
    }


def detect_risks(text: str, parsed: dict[str, Any], profile: dict[str, Any] | None = None) -> list[dict[str, str]]:
    risks: list[dict[str, str]] = []
    blob = text or ""
    for code, label, pattern in RISK_PATTERNS:
        match = pattern.search(blob)
        if match:
            risks.append({"code": code, "label": label, "detail": match.group(0)})
    target = parsed.get("target_price_usd")
    if target not in (None, "") and float(target) > 0 and float(target) < 0.5:
        risks.append({"code": "abnormal_low_price", "label": "目标价异常偏低", "detail": f"USD {target}"})
    missing = missing_fields(parsed)
    if missing:
        risks.append(
            {
                "code": "missing_info",
                "label": "信息缺失清单",
                "detail": "、".join(missing),
            }
        )
    moq_check = compare_moq(parsed.get("quantity"), profile)
    if moq_check.get("below_moq"):
        risks.append(
            {
                "code": "below_moq",
                "label": "询盘数量低于档案起订量",
                "detail": moq_check.get("detail") or "",
            }
        )
    return risks


def missing_fields(parsed: dict[str, Any]) -> list[str]:
    missing = []
    for key, label in MISSING_FIELDS:
        value = parsed.get(key)
        if value in (None, "", [], {}):
            missing.append(label)
    return missing


def compare_moq(quantity: Any, profile: dict[str, Any] | None) -> dict[str, Any]:
    moq = parse_moq_number((profile or {}).get("moq"))
    qty = None
    try:
        if quantity not in (None, ""):
            qty = float(quantity)
    except (TypeError, ValueError):
        qty = None
    below = bool(moq is not None and qty is not None and qty < moq)
    detail = ""
    if moq is None:
        detail = "当前档案未配置可解析的起订量"
    elif qty is None:
        detail = f"档案起订量 {moq:g}，询盘未给出数量"
    elif below:
        detail = f"询盘数量 {qty:g} 低于档案起订量 {moq:g}"
    else:
        detail = f"询盘数量 {qty:g} 已达到档案起订量 {moq:g}"
    return {"moq": moq, "quantity": qty, "below_moq": below, "detail": detail}


def _merge_llm(rules: dict[str, Any], llm_data: dict[str, Any]) -> dict[str, Any]:
    merged = dict(rules)
    mapping = {
        "buyer_company": "buyer_company",
        "buyer_country": "buyer_country",
        "buyer_email": "buyer_email",
        "product": "product",
        "specs": "specs",
        "quantity": "quantity",
        "target_price_usd": "target_price_usd",
        "incoterm": "incoterm",
        "lead_time": "lead_time",
        "certifications": "certifications",
        "packaging": "packaging",
        "payment_terms": "payment_terms",
    }
    for src, dest in mapping.items():
        value = llm_data.get(src)
        if value not in (None, "", []):
            merged[dest] = value
    if merged.get("incoterm"):
        merged["incoterm"] = str(merged["incoterm"]).upper().replace("CNF", "CFR").replace("C&F", "CFR")
    if merged.get("quantity") not in (None, ""):
        try:
            merged["quantity"] = float(str(merged["quantity"]).replace(",", ""))
        except ValueError:
            merged["quantity"] = rules.get("quantity")
    if merged.get("target_price_usd") not in (None, ""):
        try:
            merged["target_price_usd"] = float(merged["target_price_usd"])
        except (TypeError, ValueError):
            merged["target_price_usd"] = rules.get("target_price_usd")
    return merged


def _parse_prompt(text: str, profile: dict[str, Any] | None) -> str:
    product = product_name_from_profile(profile)
    return (
        "Extract a structured RFQ from the English inquiry email. Do not invent missing facts.\n"
        f"Current product profile name: {(profile or {}).get('name') or ''}; listed product: {product}\n"
        f"Email:\n{text}\n"
        "Return JSON keys: buyer_company, buyer_country, buyer_email, product, specs, quantity, "
        "target_price_usd, incoterm, lead_time, certifications, packaging, payment_terms."
    )


def _extract_company(text: str) -> str:
    labeled = re.search(r"(?:company|buyer)\s*[:\-]\s*(.+)", text, re.I)
    if labeled:
        return labeled.group(1).strip().split("\n")[0][:80]
    we_are = re.search(r"\bwe are\s+([A-Z][A-Za-z0-9&.,'\- ]{2,60}?)(?:,|\.| based|\n)", text)
    if we_are:
        return we_are.group(1).strip(" ,.")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines[-6:]):
        if EMAIL_RE.search(line) or _extract_country(line):
            continue
        if re.search(r"\b(llc|ltd|inc|gmbh|co\.|limited|trading|import)\b", line, re.I):
            return line[:80]
    match = COMPANY_RE.search(text)
    return match.group(1).strip(" ,.") if match else ""


def _extract_country(text: str) -> str:
    lowered = text.lower()
    for country in COUNTRIES:
        if country.lower() in lowered:
            if country == "USA":
                return "United States"
            if country == "UK":
                return "United Kingdom"
            return country
    return ""


def _extract_quantity(text: str) -> float | None:
    match = QTY_RE.search(text)
    if not match:
        return None
    raw = match.group(1) or match.group(2)
    try:
        return float(raw.replace(",", ""))
    except (TypeError, ValueError):
        return None


def _extract_price(text: str) -> float | None:
    match = PRICE_RE.search(text)
    if not match:
        return None
    raw = next((g for g in match.groups() if g), None)
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def _extract_incoterm(text: str) -> str:
    match = INCOTERM_RE.search(text)
    if not match:
        return ""
    term = match.group(1).upper().replace("CNF", "CFR").replace("C&F", "CFR")
    return term if term in {"EXW", "FOB", "CFR", "CIF"} else term


def _extract_lead_time(text: str) -> str:
    match = LEAD_RE.search(text)
    if match:
        return match.group(1).strip()
    loose = re.search(r"within\s+(\d+\s*(?:days?|weeks?))", text, re.I)
    return loose.group(1).strip() if loose else ""


def _extract_product(text: str, profile: dict[str, Any] | None) -> tuple[str, str]:
    rfq = re.search(r"(?:rfq|inquiry|quote)\s+(?:for\s+)?(.+)", text, re.I)
    product = ""
    if rfq:
        product = rfq.group(1).strip().split("\n")[0][:80]
    terms = product_match_terms(profile or {})
    lowered = text.lower()
    hits = [term for term in terms if term and term.lower() in lowered]
    if hits:
        product = product or hits[0]
    if not product:
        product = product_name_from_profile(profile)
    specs = ""
    spec_line = re.search(r"(?:spec(?:ification)?s?|size|material|model)\s*[:\-]\s*(.+)", text, re.I)
    if spec_line:
        specs = spec_line.group(1).strip()[:160]
    return product, specs


def _extract_list_after(text: str, needles: tuple[str, ...]) -> str:
    lowered = text.lower()
    if any(needle in lowered for needle in needles):
        line = next((ln.strip() for ln in text.splitlines() if any(n in ln.lower() for n in needles)), "")
        return _strip_field_prefix(line, ("certification", "certifications", "certificate", "certificates"))[:160]
    return ""


def _extract_packaging(text: str) -> str:
    line = next((ln.strip() for ln in text.splitlines() if "packag" in ln.lower() or "carton" in ln.lower()), "")
    return _strip_field_prefix(line, ("packaging", "package", "packing"))[:160]


def _extract_payment(text: str) -> str:
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if re.search(r"\b(delivery|lead\s*time|deliver(?:ed)?)\b", line, re.I):
            continue
        if re.search(r"\b(payment|t/t|l/c|open\s+account|\boa\b)\b", line, re.I):
            return _strip_field_prefix(line, ("payment", "payment terms"))[:160]
    return ""


def _strip_field_prefix(line: str, labels: tuple[str, ...]) -> str:
    text = line.lstrip("-* ").strip()
    for label in labels:
        matched = re.match(rf"^{re.escape(label)}\s*[:\-]\s*(.+)$", text, re.I)
        if matched:
            return matched.group(1).strip()
    return text
