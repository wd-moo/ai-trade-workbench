"""从企业档案提取产品词、买家词和待确认冲突词，避免写死某一家企业。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "your",
    "our",
    "are",
    "was",
    "were",
    "into",
    "over",
    "under",
    "about",
    "after",
    "before",
    "their",
    "them",
    "they",
    "have",
    "has",
    "had",
    "not",
    "but",
    "you",
    "all",
    "any",
    "can",
    "may",
    "per",
    "via",
    "ltd",
    "inc",
    "llc",
    "co",
    "company",
    "product",
    "products",
    "item",
    "items",
    "line",
    "lines",
}

GENERIC_PRODUCT_WORDS = {
    "air",
    "water",
    "sea",
    "land",
    "shipping",
    "freight",
    "sample",
    "samples",
    "catalog",
    "catalogue",
}

GENERIC_BUYER_WORDS = (
    "wholesale",
    "wholesaler",
    "distributor",
    "importer",
    "dealer",
    "retail",
    "retailer",
    "trade",
    "supplier",
)


def website_host(website: str | None) -> str:
    raw = (website or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    host = urlparse(raw).hostname or ""
    if host.startswith("www."):
        host = host[4:]
    return host


SIGNATURE_PLACEHOLDER = "[Your Name / Company]"


def product_label(profile: dict[str, Any]) -> str:
    for line in profile.get("product_lines") or []:
        if isinstance(line, dict) and line.get("name"):
            return str(line["name"]).strip()
        if isinstance(line, str) and line.strip():
            return line.strip()
    keywords = profile.get("keywords") or {}
    if isinstance(keywords, dict):
        for key in keywords:
            if str(key).strip():
                return str(key).strip()
    name = str(profile.get("name") or "").strip()
    if name:
        return name
    return "our products"


def _usable_identity(value: Any, profile: dict[str, Any]) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if _signature_blocked(text, profile):
        return ""
    return text


def signature_lines(profile: dict[str, Any]) -> list[str]:
    """署名优先级：发件署名 → 可用公司名 → 冲突主体用 Export Team → 无公司用占位。"""
    signature = _usable_identity(profile.get("sender_signature"), profile)
    if not signature:
        company_raw = str(profile.get("company_name") or "").strip()
        usable_company = _usable_identity(company_raw, profile)
        if usable_company:
            signature = usable_company
        elif company_raw:
            # 公司名存在但被冲突词挡住（如宝洋）：沿用 main 的中性署名
            signature = "Export Team"
        else:
            signature = SIGNATURE_PLACEHOLDER
    lines = [signature]
    host = website_host(profile.get("website"))
    if host:
        lines.append(host)
    return lines


def product_match_terms(profile: dict[str, Any]) -> list[str]:
    """评分用品类词。保持 e60be4c 口径，不排除 air/water 等泛词。"""
    return _product_terms(profile, drop_generic_product_words=False)


def followup_product_match_terms(profile: dict[str, Any]) -> list[str]:
    """跟进信是否点到当前产品。排除 air/water 等泛词，避免运输方式误判为产品。"""
    terms = _product_terms(profile, drop_generic_product_words=True)
    return [term for term in terms if len(term) >= 4 and term.lower() not in GENERIC_PRODUCT_WORDS]


def _product_terms(profile: dict[str, Any], *, drop_generic_product_words: bool) -> list[str]:
    chunks: list[str] = []
    for line in profile.get("product_lines") or []:
        if isinstance(line, dict):
            chunks.append(str(line.get("name") or ""))
            chunks.append(str(line.get("zh") or ""))
        else:
            chunks.append(str(line))
    keywords = profile.get("keywords") or {}
    if isinstance(keywords, dict):
        for key, values in keywords.items():
            chunks.append(str(key))
            if isinstance(values, list):
                chunks.extend(str(v) for v in values)
            elif values:
                chunks.append(str(values))
    name = str(profile.get("name") or "").strip()
    if name:
        chunks.append(name)
    terms = _unique_terms(
        chunks,
        drop_buyer_words=True,
        drop_generic_product_words=drop_generic_product_words,
    )
    for line in profile.get("product_lines") or []:
        line_name = str(line.get("name") if isinstance(line, dict) else line).strip().lower()
        if len(line_name) >= 3 and line_name not in terms:
            terms.append(line_name)
    if name and name.lower() not in terms and len(name) >= 2:
        terms.append(name.lower())
    return terms


def buyer_match_terms(profile: dict[str, Any]) -> list[str]:
    chunks = list(GENERIC_BUYER_WORDS)
    for item in profile.get("buyer_types") or []:
        if isinstance(item, dict):
            chunks.append(str(item.get("type") or item.get("name") or ""))
        else:
            chunks.append(str(item))
    keywords = profile.get("keywords") or {}
    if isinstance(keywords, dict):
        for values in keywords.values():
            if isinstance(values, list):
                chunks.extend(str(v) for v in values)
    return _unique_terms(chunks, drop_buyer_words=False, drop_generic_product_words=False)


def conflict_needles(profile: dict[str, Any] | None) -> list[str]:
    """只读取档案显式配置的待确认冲突词，不从卖点或公司名自动推断。"""
    if not profile:
        return []
    extra = profile.get("extra") or {}
    raw = profile.get("conflict_needles")
    if raw is None:
        raw = extra.get("conflict_needles") if isinstance(extra, dict) else None
    needles: list[str] = []
    if isinstance(raw, str):
        needles.extend(part.strip() for part in re.split(r"[\n,，;；]+", raw) if part.strip())
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                value = str(item.get("text") or item.get("needle") or item.get("name") or "").strip()
            else:
                value = str(item or "").strip()
            if value:
                needles.append(value)
    seen: set[str] = set()
    unique: list[str] = []
    for needle in needles:
        key = needle.lower()
        if key not in seen:
            seen.add(key)
            unique.append(needle)
    return unique


def _signature_blocked(signature: str, profile: dict[str, Any]) -> bool:
    lowered = signature.lower()
    for needle in conflict_needles(profile):
        if needle.lower() in lowered or lowered in needle.lower():
            return True
    return False


def _unique_terms(
    chunks: list[str],
    *,
    drop_buyer_words: bool,
    drop_generic_product_words: bool = False,
) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    buyer = set(GENERIC_BUYER_WORDS)
    for chunk in chunks:
        for token in _tokens(chunk):
            if token in STOPWORDS:
                continue
            if drop_buyer_words and token in buyer:
                continue
            if drop_generic_product_words and token in GENERIC_PRODUCT_WORDS:
                continue
            if token not in seen:
                seen.add(token)
                terms.append(token)
    return terms


def _tokens(text: str) -> list[str]:
    raw = (text or "").lower()
    english = re.findall(r"[a-z][a-z0-9\-]{2,}", raw)
    chinese = re.findall(r"[\u4e00-\u9fff]{2,}", raw)
    return english + chinese
