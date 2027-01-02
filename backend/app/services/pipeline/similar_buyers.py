"""从已确认买家检索相似公司。只复用既有搜索函数，不调用大模型，不自动发信。"""

from __future__ import annotations

import re
from typing import Any

from ..crm.dedup import check_suppression_hit, is_noise_platform_domain, normalize_dedup_domain
from ..crm.store import list_customers
from ..profiles import extract_target_product, get_profile
from ..settings_store import get_provider_quotas, get_serper_api_key
from .channels import ChannelConfigError, normalize_channel, validate_pipeline_channel
from .roles import ADDRESS_CHINA, located_in_supplier_country, supplier_tld_hit
from .search import (
    SearchProviderError,
    search_bing_public_web,
    search_google_maps_routed,
    search_google_serper,
    search_osm_overpass,
    search_public_web,
)
from .store import get_lead, list_leads
from .textutil import normalize_domain, normalize_name

DEFAULT_CHANNELS = ("web_search", "google_maps", "osm_overpass")
MAX_PROVIDER_CALLS = 6
DEFAULT_LIMIT = 10
MIN_LIMIT = 1
MAX_LIMIT = 20
_TOKEN_RE = re.compile(r"[A-Za-z0-9\u4e00-\u9fff]{2,}")
_STOP_TOKENS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "inc",
    "llc",
    "ltd",
    "gmbh",
    "company",
    "companies",
    "like",
}


def _clamp_limit(raw: Any) -> int:
    try:
        value = int(raw if raw is not None else DEFAULT_LIMIT)
    except (TypeError, ValueError):
        value = DEFAULT_LIMIT
    return max(MIN_LIMIT, min(MAX_LIMIT, value))


def _as_str_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def _english_tokens(*parts: Any) -> list[str]:
    tokens: list[str] = []
    for part in parts:
        for tok in _TOKEN_RE.findall(str(part or "")):
            low = tok.lower()
            if low in _STOP_TOKENS:
                continue
            if low not in tokens:
                tokens.append(low)
    return tokens


def _usable_domain(raw: Any) -> str:
    domain = normalize_dedup_domain(raw) or normalize_domain(str(raw or ""))
    return domain.strip().lower()


def _product_phrase(lead: dict[str, Any], profile: dict[str, Any] | None) -> str:
    for raw in (
        (profile or {}).get("target_product"),
        extract_target_product(profile) if profile else "",
        lead.get("product_keywords"),
        lead.get("product_interest"),
    ):
        text = " ".join(str(raw or "").split())
        if text:
            return text[:80]
    return ""


def build_similar_buyer_queries(
    lead: dict[str, Any],
    profile: dict[str, Any] | None,
    *,
    countries: list[str] | None = None,
) -> list[str]:
    product = _product_phrase(lead, profile)
    company = " ".join(str(lead.get("company_name") or "").split())
    domain = _usable_domain(lead.get("domain") or lead.get("website") or "")
    country = ""
    for item in countries or []:
        if str(item).strip():
            country = str(item).strip()
            break
    if not country:
        country = " ".join(str(lead.get("country") or "").split())

    queries: list[str] = []

    def _add(text: str) -> None:
        cleaned = " ".join(text.split())
        if cleaned and cleaned not in queries:
            queries.append(cleaned)

    if product and country:
        _add(f"{product} distributor {country}")
        _add(f"{product} wholesale {country}")
    elif product:
        _add(f"{product} distributor")
        _add(f"{product} wholesale")
    if company:
        _add(f"companies like {company}")
    if product and domain:
        _add(f"{product} importer {country}".strip())
    elif domain:
        _add(f"{domain} similar distributors {country}".strip())
    if len(queries) < 2 and company:
        _add(f"{company} competitors {country}".strip())
    return queries[:4]


def _channel_is_usable(channel: str) -> bool:
    canonical = normalize_channel(channel)
    if canonical in {"unknown", "manual_url", "csv_import", "customer_import", "customs_import"}:
        return False
    try:
        validate_pipeline_channel(canonical)
        return True
    except (ChannelConfigError, Exception):
        return False


def resolve_similar_buyer_channels(raw_channels: Any) -> list[str]:
    requested = _as_str_list(raw_channels) or list(DEFAULT_CHANNELS)
    resolved: list[str] = []
    blocked: list[str] = []
    explicit = bool(_as_str_list(raw_channels))
    for item in requested:
        canonical = normalize_channel(item) if item != "web_search" else "web_search"
        if item.strip().lower() == "web_search":
            canonical = "web_search"
        if canonical in resolved:
            continue
        if not _channel_is_usable(canonical if canonical != "web_search" else "web_search"):
            if explicit and canonical in {"google_maps_rpa", "google_search_rpa"}:
                # 显式勾选 RPA 时沿用既有校验，直接 400
                validate_pipeline_channel(canonical)
            blocked.append(item)
            continue
        resolved.append(canonical)
    if not resolved:
        raise ValueError("没有可用的检索渠道，请改用网页搜索、地图或 OpenStreetMap")
    return resolved


def _paid_quota_ok(provider: str) -> bool:
    quotas = get_provider_quotas()
    info = quotas.get(provider) or {}
    if info.get("is_free_source"):
        return True
    remaining = info.get("free_quota_remaining")
    if remaining is None:
        return bool(info.get("configured"))
    try:
        return int(remaining) > 0 or int(info.get("free_quota_limit") or 0) == 0
    except (TypeError, ValueError):
        return True


def _search_channel(
    channel: str,
    query: str,
    *,
    country: str,
    limit: int,
) -> list[dict[str, Any]]:
    if channel == "google_search":
        if not _paid_quota_ok("serper"):
            return []
        key = get_serper_api_key().strip()
        if not key:
            return []
        return search_google_serper(query, api_key=key, limit=limit)
    if channel == "google_maps":
        return search_google_maps_routed(query, country=country, serper_key=get_serper_api_key().strip(), limit=limit)
    if channel == "osm_overpass":
        return search_osm_overpass(query, country=country, limit=limit)
    if channel == "bing":
        try:
            return search_bing_public_web(query, limit=limit)
        except Exception:
            return []
    try:
        return search_public_web(query, limit=limit)
    except SearchProviderError:
        raise
    except Exception:
        return []


def _existing_domains(profile_id: int | None) -> set[str]:
    domains: set[str] = set()
    for lead in list_leads(None):
        domain = _usable_domain(lead.get("domain") or lead.get("website") or "")
        if domain:
            domains.add(domain)
    for customer in list_customers(None):
        domain = _usable_domain(customer.get("domain") or customer.get("website") or "")
        if domain:
            domains.add(domain)
    return domains


def _is_domestic_or_chinese(candidate: dict[str, Any], profile: dict[str, Any] | None) -> bool:
    domain = _usable_domain(candidate.get("domain") or candidate.get("website") or "")
    if domain.endswith(".cn") or domain.endswith(".com.cn"):
        return True
    country = str(candidate.get("country") or "").strip().lower()
    if country in {"china", "prc", "cn", "中国"}:
        return True
    profile = profile or {}
    website = str(candidate.get("website") or domain)
    if supplier_tld_hit(website, profile):
        return True
    # 复用供应国定位助手；无页面文本时主要看国家/摘要
    if located_in_supplier_country(candidate, profile, None):
        blob = " ".join(
            str(candidate.get(key) or "")
            for key in ("country", "city", "address", "notes", "company_name")
        ).lower()
        if any(sig in blob for sig in ADDRESS_CHINA):
            return True
    return False


def _similarity_reason(shared: list[str], country: str) -> str:
    terms = [t for t in shared if t][:4]
    if terms and country:
        return f"共享词：{'、'.join(terms)}；目标市场 {country}"
    if terms:
        return f"共享词：{'、'.join(terms)}"
    if country:
        return f"目标市场 {country} 的同类买家"
    return "检索结果与源买家品类相近"


def _score_candidate(candidate: dict[str, Any], terms: list[str]) -> tuple[int, list[str]]:
    blob = " ".join(
        str(candidate.get(key) or "")
        for key in ("company_name", "notes", "domain", "website", "country", "city")
    ).lower()
    shared = [term for term in terms if term and term in blob]
    return len(shared), shared


def _public_source_lead(lead: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(lead["id"]),
        "company_name": lead.get("company_name") or "",
        "website": lead.get("website") or "",
        "domain": lead.get("domain") or "",
        "country": lead.get("country") or "",
        "city": lead.get("city") or "",
        "product_keywords": lead.get("product_keywords") or "",
        "acquisition_channel": lead.get("acquisition_channel") or "",
        "profile_id": lead.get("profile_id"),
    }


def find_similar_buyers(
    lead_id: int,
    *,
    profile_id: int | None = None,
    channels: list[str] | str | None = None,
    limit: int | None = None,
    countries: list[str] | str | None = None,
    do_import: bool = False,
    selected_domains: list[str] | None = None,
) -> dict[str, Any]:
    lead = get_lead(int(lead_id))
    if lead is None:
        raise LookupError("线索不存在")

    pid = profile_id or lead.get("profile_id")
    profile = get_profile(int(pid)) if pid else None
    country_list = _as_str_list(countries)
    capped_limit = _clamp_limit(limit)
    usable_channels = resolve_similar_buyer_channels(channels)
    queries = build_similar_buyer_queries(lead, profile, countries=country_list)
    if len(queries) < 2:
        raise ValueError("源线索缺少可用于检索的公司名、官网或产品词")

    source_domain = _usable_domain(lead.get("domain") or lead.get("website") or "")
    existing = _existing_domains(int(pid) if pid else None)
    if source_domain:
        existing.add(source_domain)

    terms = _english_tokens(
        _product_phrase(lead, profile),
        lead.get("company_name"),
        lead.get("product_keywords"),
        *(country_list or [lead.get("country") or ""]),
        "distributor",
        "wholesale",
        "importer",
    )
    country_for_search = country_list[0] if country_list else str(lead.get("country") or "")

    raw_hits: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen_domains: set[str] = set()
    provider_calls = 0

    for query in queries:
        for channel in usable_channels:
            if provider_calls >= MAX_PROVIDER_CALLS:
                break
            try:
                hits = _search_channel(channel, query, country=country_for_search, limit=capped_limit)
            except SearchProviderError:
                hits = []
            except ChannelConfigError:
                raise
            provider_calls += 1
            for hit in hits or []:
                if not isinstance(hit, dict):
                    continue
                domain = _usable_domain(hit.get("domain") or hit.get("website") or "")
                company_name = str(hit.get("company_name") or "").strip()
                reason = ""
                if not domain:
                    reason = "缺少可用官网域名"
                elif domain == source_domain:
                    reason = "与源买家官网相同"
                elif domain in existing or domain in seen_domains:
                    reason = "已在线索池或客户库中"
                elif is_noise_platform_domain(domain):
                    reason = "平台或目录站域名"
                elif check_suppression_hit(
                    profile_id=int(pid) if pid else None,
                    domain=domain,
                    emails=[str(hit.get("email") or "")] if hit.get("email") else [],
                ):
                    reason = "命中退订或黑名单"
                elif _is_domestic_or_chinese({**hit, "domain": domain}, profile):
                    reason = "国内或中文站点"
                if reason:
                    skipped.append(
                        {
                            "company_name": company_name,
                            "domain": domain,
                            "reason": reason,
                            "source_channel": channel,
                        }
                    )
                    continue
                seen_domains.add(domain)
                score, shared = _score_candidate({**hit, "domain": domain}, terms)
                raw_hits.append(
                    {
                        "company_name": company_name or domain,
                        "website": str(hit.get("website") or f"https://{domain}/"),
                        "domain": domain,
                        "country": str(hit.get("country") or country_for_search or ""),
                        "city": str(hit.get("city") or ""),
                        "phone": str(hit.get("phone") or ""),
                        "email": str(hit.get("email") or ""),
                        "notes": str(hit.get("notes") or "")[:300],
                        "similarity_score": score,
                        "similarity_reason": _similarity_reason(shared, country_for_search),
                        "source_channel": channel,
                        "acquisition_channel": channel,
                    }
                )
        if provider_calls >= MAX_PROVIDER_CALLS:
            break

    raw_hits.sort(key=lambda item: (-int(item.get("similarity_score") or 0), str(item.get("domain") or "")))
    items = raw_hits[:capped_limit]

    imported_ids: list[int] = []
    imported_count = 0
    if do_import and items:
        wanted = {normalize_dedup_domain(d) or str(d).strip().lower() for d in (selected_domains or []) if str(d).strip()}
        chosen = [item for item in items if not wanted or item["domain"] in wanted]
        from .runner import import_rows

        source_name = str(lead.get("company_name") or lead.get("domain") or f"#{lead_id}")
        rows = []
        for item in chosen:
            rows.append(
                {
                    "company_name": item["company_name"],
                    "website": item["website"],
                    "domain": item["domain"],
                    "country": item.get("country") or "",
                    "city": item.get("city") or "",
                    "phone": item.get("phone") or "",
                    "email": item.get("email") or "",
                    "notes": f"相似买家：来自线索 {source_name}（#{int(lead_id)}）",
                    "acquisition_channel": item.get("source_channel") or "web_search",
                    "source_type": item.get("source_channel") or "web_search",
                    "source_name": "找相似买家",
                    "_from_discovery": True,
                }
            )
        if rows:
            imported = import_rows(int(pid) if pid else None, rows, source_type="similar_buyers")
            imported_ids = [int(x) for x in (imported.get("lead_ids") or [])]
            imported_count = int(imported.get("created") or 0)

    return {
        "source_lead": _public_source_lead(lead),
        "queries": queries,
        "items": items,
        "imported": imported_ids if do_import else [],
        "imported_count": imported_count if do_import else 0,
        "lead_ids": imported_ids if do_import else [],
        "skipped": skipped,
        "channels": usable_channels,
        "provider_calls": provider_calls,
        "auto_send": False,
        "requires_human_gate": True,
    }
