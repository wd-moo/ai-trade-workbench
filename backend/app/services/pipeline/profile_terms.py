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
    return "our products"


def signature_lines(profile: dict[str, Any]) -> list[str]:
    signature = str(profile.get("sender_signature") or "").strip()
    if signature and _signature_blocked(signature, profile):
        signature = ""
    lines = [signature or "Export Team"]
    host = website_host(profile.get("website"))
    if host:
        lines.append(host)
    return lines


def product_match_terms(profile: dict[str, Any]) -> list[str]:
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
    terms = _unique_terms(chunks, drop_buyer_words=True)
    for line in profile.get("product_lines") or []:
        name = str(line.get("name") if isinstance(line, dict) else line).strip().lower()
        if len(name) >= 3 and name not in terms:
            terms.append(name)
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
    return _unique_terms(chunks, drop_buyer_words=False)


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


def _unique_terms(chunks: list[str], *, drop_buyer_words: bool) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    buyer = set(GENERIC_BUYER_WORDS)
    for chunk in chunks:
        for token in _tokens(chunk):
            if token in STOPWORDS:
                continue
            if drop_buyer_words and token in buyer:
                continue
            if drop_buyer_words and token in GENERIC_PRODUCT_WORDS:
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
