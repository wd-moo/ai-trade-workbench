"""商业角色三态判定：需求侧/供给侧信号，供应国不用通用顶级域名推断。"""

from __future__ import annotations

import re
from typing import Any

from .textutil import normalize_domain

EN_DEMAND = [
    "wholesale",
    "wholesale account",
    "trade account",
    "become a dealer",
    "dealer login",
    "distributor",
    "reseller",
    "stockist",
    "where to buy",
    "find a dealer",
    "brands we carry",
    "our brands",
    "our suppliers",
    "vendor",
    "purchasing",
    "procurement",
    "importer",
    "import",
    "imported from",
    "exclusive distributor",
    "authorized distributor",
    "locations",
    "stores",
    "branches",
    "warehouse",
    "distribution center",
    "serving retailers",
    "private label",
    "custom logo",
]
EN_SUPPLY = [
    "our factory",
    "factory direct",
    "production line",
    "production capacity",
    "manufacturing base",
    "workshop",
    "we manufacture",
    "oem/odm manufacturer",
    "export to",
    "manufacturer",
    "factory tour",
]
ES_DEMAND = ["mayorista", "distribuidor", "importador", "revendeur", "dónde comprar", "donde comprar"]
ES_SUPPLY = ["fábrica", "fabrica", "fabricante", "nuestra fábrica", "nuestra fabrica"]
FR_DEMAND = ["grossiste", "distributeur", "importateur", "revendeur", "où acheter", "ou acheter"]
FR_SUPPLY = ["fabricant", "usine", "notre usine", "fabricant oem"]

SPANISH_MARKETS = {
    "argentina",
    "mexico",
    "spain",
    "chile",
    "colombia",
    "peru",
    "uruguay",
    "paraguay",
    "bolivia",
    "ecuador",
    "venezuela",
}
FRENCH_MARKETS = {"cameroon", "france", "belgium", "senegal", "ivory coast", "cote d'ivoire", "canada"}

PHONE_CHINA = re.compile(r"(?:\+|00)?86[\s\-]?\d{2,4}")
ADDRESS_CHINA = (
    "china",
    "prc",
    "中国",
    "shenzhen",
    "guangzhou",
    "yiwu",
    "linyi",
    "ningbo",
    "shanghai",
    "zhejiang",
    "guangdong",
    "shandong",
    "jiangsu",
)


def classify_role(lead: dict[str, Any], profile: dict[str, Any], pages: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    pages = pages or list(lead.get("pages") or [])
    demand_terms, supply_terms = role_lexicon(profile)
    demand_hits: list[dict[str, str]] = []
    supply_hits: list[dict[str, str]] = []
    evidence: list[dict[str, str]] = []
    texts = _page_texts(lead, pages)
    for url, text in texts:
        lowered = text.lower()
        for term in demand_terms:
            snippet = _snippet(text, term)
            if snippet:
                hit = {"term": term, "url": url, "snippet": snippet}
                demand_hits.append(hit)
                evidence.append({"side": "demand", **hit})
        for term in supply_terms:
            snippet = _snippet(text, term)
            if snippet:
                hit = {"term": term, "url": url, "snippet": snippet}
                supply_hits.append(hit)
                evidence.append({"side": "supply", **hit})

    demand_n = len({item["term"] for item in demand_hits})
    supply_n = len({item["term"] for item in supply_hits})
    tld_hit = supplier_tld_hit(lead.get("website") or lead.get("domain") or "", profile)
    in_supplier_country = located_in_supplier_country(lead, profile, texts)
    oem_buyer = any(word in " ".join(t for _, t in texts).lower() for word in ("brands we carry", "where to buy", "retail partners", "our brands"))

    role = "buyer"
    confidence = 0.45
    reason = "需求侧信号不少于供给侧，按买家继续"
    if supply_n >= 2 and demand_n == 0 and in_supplier_country and not oem_buyer:
        role = "peer_confirmed"
        confidence = 0.86
        reason = "供给侧信号强、缺少需求侧信号，且页面地址或电话显示位于供应国"
    elif supply_n > demand_n or tld_hit or (supply_n >= 1 and demand_n == 0):
        role = "peer_suspected"
        confidence = 0.62
        reason = "疑似同行，进入人工复核，不直接删除"
        if tld_hit:
            reason = "命中档案配置的供应国域名，仅作为疑似同行信号进入复核"
    elif demand_n == 0 and supply_n == 0:
        role = "unknown"
        confidence = 0.3
        reason = "多页文本中需求侧与供给侧信号都不足"

    if oem_buyer and role == "peer_confirmed":
        role = "peer_suspected"
        reason = "自称制造但同时出现品牌/经销信号，转人工复核"

    return {
        "business_role": role,
        "role_confidence": confidence,
        "demand_hits": demand_hits[:20],
        "supply_hits": supply_hits[:20],
        "role_evidence": evidence[:30],
        "role_reason": reason,
        "supplier_tld_hit": tld_hit,
        "in_supplier_country": in_supplier_country,
        "demand_score": demand_n,
        "supply_score": supply_n,
    }


def role_lexicon(profile: dict[str, Any]) -> tuple[list[str], list[str]]:
    extra = profile.get("extra") or {}
    demand = list(profile.get("demand_terms") or extra.get("demand_terms") or EN_DEMAND)
    supply = list(profile.get("supply_terms") or extra.get("supply_terms") or EN_SUPPLY)
    langs = set(str(x).lower() for x in (profile.get("role_lexicon_langs") or extra.get("role_lexicon_langs") or []))
    langs.update(_langs_from_markets(profile))
    if "es" in langs:
        demand.extend(ES_DEMAND)
        supply.extend(ES_SUPPLY)
    if "fr" in langs:
        demand.extend(FR_DEMAND)
        supply.extend(FR_SUPPLY)
    return _unique(demand), _unique(supply)


def supplier_country_tlds(profile: dict[str, Any]) -> list[str]:
    extra = profile.get("extra") or {}
    raw = profile.get("supplier_country_tlds")
    if raw is None:
        raw = extra.get("supplier_country_tlds")
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.replace(";", ",").split(",") if part.strip()]
    else:
        items = [str(item).strip() for item in raw if str(item).strip()]
    normalized = []
    for item in items:
        value = item.lower()
        if not value.startswith("."):
            value = "." + value
        normalized.append(value)
    return normalized


def supplier_tld_hit(website: str, profile: dict[str, Any]) -> bool:
    domain = normalize_domain(website)
    for tld in supplier_country_tlds(profile):
        if domain.endswith(tld):
            return True
    return False


def located_in_supplier_country(
    lead: dict[str, Any],
    profile: dict[str, Any],
    texts: list[tuple[str, str]] | None = None,
) -> bool:
    blob = " ".join(
        [
            str(lead.get("country") or ""),
            str(lead.get("website_excerpt") or ""),
            str(lead.get("text") or ""),
        ]
        + [text for _, text in (texts or [])]
    ).lower()
    extra = profile.get("extra") or {}
    signals = [str(x).lower() for x in (profile.get("supplier_country_signals") or extra.get("supplier_country_signals") or [])]
    location = str(profile.get("location") or "").lower()
    if "china" in location or "中国" in location:
        signals.extend(ADDRESS_CHINA)
        if PHONE_CHINA.search(blob):
            return True
    if any(signal and signal in blob for signal in signals):
        return True
    # 通用顶级域名如 .com 不能推断所在国
    return False


def _langs_from_markets(profile: dict[str, Any]) -> set[str]:
    langs: set[str] = set()
    for item in profile.get("target_markets") or []:
        name = str(item.get("market") if isinstance(item, dict) else item).strip().lower()
        if name in SPANISH_MARKETS:
            langs.add("es")
        if name in FRENCH_MARKETS:
            langs.add("fr")
    return langs


def _page_texts(lead: dict[str, Any], pages: list[dict[str, Any]]) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for page in pages:
        if page.get("status") not in {None, "ok"}:
            continue
        text = " ".join([str(page.get("title") or ""), str(page.get("text") or "")]).strip()
        if text:
            items.append((str(page.get("url") or lead.get("website") or ""), text))
    if not items:
        fallback = " ".join(
            [
                str(lead.get("website_title") or lead.get("title") or ""),
                str(lead.get("website_excerpt") or lead.get("excerpt") or ""),
                str(lead.get("text") or ""),
            ]
        )
        items.append((str(lead.get("website") or ""), fallback))
    return items


def _snippet(text: str, term: str) -> str:
    lowered = text.lower()
    needle = term.lower()
    idx = lowered.find(needle)
    if idx < 0:
        return ""
    start = max(0, idx - 40)
    end = min(len(text), idx + len(term) + 40)
    return re.sub(r"\s+", " ", text[start:end]).strip()


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = str(item).strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(str(item).strip())
    return out
