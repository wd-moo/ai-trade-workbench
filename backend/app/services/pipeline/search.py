"""公开网页与多数据源搜索。

安全红线：
- Serper 接口仅允许请求固定域名 https://google.serper.dev（禁止重定向、防 SSRF、严格超时、不回显/记录密钥）。
- 免费公开网页搜索（DuckDuckGo / Bing）只读取公开结果页企业官网链接，绝不绕过验证码或反爬挑战，绝不伪造数据。
"""

from __future__ import annotations

import logging
import re
from html import unescape
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .filters import DIRECTORY_HOSTS, PLATFORM_HOSTS
from .textutil import normalize_domain, normalize_name

logger = logging.getLogger(__name__)

SERPER_ALLOWED_HOST = "google.serper.dev"
SERPER_SEARCH_URL = "https://google.serper.dev/search"
SERPER_MAPS_URL = "https://google.serper.dev/maps"
OVERPASS_ALLOWED_HOST = "overpass-api.de"
OVERPASS_API_URL = "https://overpass-api.de/api/interpreter"
DEFAULT_SEARCH_TIMEOUT = 12.0

SKIP_HOSTS = DIRECTORY_HOSTS | PLATFORM_HOSTS | {
    "duckduckgo.com",
    "google.com",
    "bing.com",
    "microsoft.com",
    "msn.com",
    "youtube.com",
    "facebook.com",
    "linkedin.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "wikipedia.org",
    "reddit.com",
    "yelp.com",
    "tripadvisor.com",
}


class SearchProviderError(ValueError):
    """外部搜索数据源请求失败（已脱敏，不含任何密钥材料）。"""


def _is_skipped_domain(domain: str) -> bool:
    if not domain:
        return True
    return any(domain == host or domain.endswith("." + host) for host in SKIP_HOSTS)


def _assert_fixed_serper_url(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname != SERPER_ALLOWED_HOST or parsed.port not in (None, 443):
        raise SearchProviderError("非法的 Serper 接口地址，已被 SSRF 安全策略拦截")
    if endpoint not in {SERPER_SEARCH_URL, SERPER_MAPS_URL}:
        raise SearchProviderError("不允许访问未注册的 Serper 路径")


def _post_serper(endpoint: str, payload: dict[str, Any], *, api_key: str, timeout: float = DEFAULT_SEARCH_TIMEOUT) -> dict[str, Any]:
    cleaned_key = (api_key or "").strip()
    if not cleaned_key:
        raise SearchProviderError("未配置 serper_api_key，无法请求 Serper 接口")
    _assert_fixed_serper_url(endpoint)
    headers = {
        "X-API-KEY": cleaned_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "HaiyuWorkbench/0.2",
    }
    client_timeout = httpx.Timeout(timeout, connect=min(5.0, timeout))
    try:
        with httpx.Client(follow_redirects=False, timeout=client_timeout) as client:
            response = client.post(endpoint, json=payload, headers=headers)
    except httpx.TimeoutException as exc:
        logger.warning("Serper 请求超时 endpoint=%s", endpoint)
        raise SearchProviderError("Serper 搜索请求超时，请稍后重试") from exc
    except httpx.RequestError as exc:
        logger.warning("Serper 网络请求异常 endpoint=%s err_type=%s", endpoint, exc.__class__.__name__)
        raise SearchProviderError("Serper 网络连接失败，请检查本机网络") from exc

    status = response.status_code
    if 300 <= status < 400:
        raise SearchProviderError("Serper 接口返回重定向响应，已按防 SSRF 策略中止")
    if status in {401, 403}:
        raise SearchProviderError("Serper API Key 无效或无访问权限，请在系统设置中核对")
    if status == 429:
        raise SearchProviderError("Serper API 调用额度不足或请求过于频繁（HTTP 429）")
    if status >= 400:
        raise SearchProviderError(f"Serper 接口返回异常状态（HTTP {status}）")

    try:
        data = response.json()
    except ValueError as exc:
        raise SearchProviderError("Serper 接口返回了非 JSON 响应") from exc
    if not isinstance(data, dict):
        raise SearchProviderError("Serper 接口响应结构异常")
    return data


def search_google_serper(
    query: str,
    *,
    api_key: str,
    limit: int = 8,
    timeout: float = DEFAULT_SEARCH_TIMEOUT,
) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit or 8), 20))
    data = _post_serper(SERPER_SEARCH_URL, {"q": query, "num": capped}, api_key=api_key, timeout=timeout)
    return parse_serper_search_results(data, limit=capped)


def parse_serper_search_results(data: dict[str, Any], limit: int = 8) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in data.get("organic") or []:
        if not isinstance(entry, dict):
            continue
        link = str(entry.get("link") or "").strip()
        title = str(entry.get("title") or "").strip()
        snippet = str(entry.get("snippet") or "").strip()
        domain = normalize_domain(link)
        if not domain or domain in seen or _is_skipped_domain(domain):
            continue
        seen.add(domain)
        items.append(
            {
                "company_name": title or domain,
                "website": f"https://{domain}/",
                "domain": domain,
                "acquisition_channel": "google_search",
                "source_type": "public_search",
                "source_name": "Google Search (Serper)",
                "notes": snippet[:300] or "Google 搜索结果",
            }
        )
        if len(items) >= limit:
            break
    return items


def search_google_maps_serper(
    query: str,
    *,
    api_key: str,
    limit: int = 8,
    timeout: float = DEFAULT_SEARCH_TIMEOUT,
) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit or 8), 20))
    data = _post_serper(SERPER_MAPS_URL, {"q": query}, api_key=api_key, timeout=timeout)
    return parse_serper_maps_results(data, limit=capped)


def parse_serper_maps_results(data: dict[str, Any], limit: int = 8) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    places = data.get("places")
    if not isinstance(places, list):
        places = data.get("organic") if isinstance(data.get("organic"), list) else []
    for place in places:
        if not isinstance(place, dict):
            continue
        title = str(place.get("title") or place.get("name") or "").strip()
        raw_site = str(place.get("website") or place.get("link") or "").strip()
        address = str(place.get("address") or "").strip()
        category = str(place.get("category") or place.get("type") or "").strip()
        country = str(place.get("country") or "").strip()
        domain = normalize_domain(raw_site) if raw_site else ""
        if domain and _is_skipped_domain(domain):
            domain = ""
        website = f"https://{domain}/" if domain else ""
        if not domain and not title:
            continue
        dedup_key = domain or f"place:{normalize_name(title)}:{address.lower()}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        note_parts = [part for part in (category, address) if part]
        items.append(
            {
                "company_name": title or domain,
                "website": website,
                "domain": domain,
                "country": country,
                "acquisition_channel": "google_maps",
                "source_type": "google_maps",
                "source_name": "Google Maps (Serper)",
                "notes": " · ".join(note_parts)[:300] or "Google Maps 商家结果",
            }
        )
        if len(items) >= limit:
            break
    return items


def search_public_web(query: str, limit: int = 8, timeout: float = DEFAULT_SEARCH_TIMEOUT) -> list[dict[str, Any]]:
    url = "https://html.duckduckgo.com/html/"
    headers = {
        "User-Agent": "HaiyuWorkbench/0.2 (local research; public search)",
        "Accept": "text/html",
    }
    with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as client:
        response = client.post(url, data={"q": query})
        response.raise_for_status()
        html = response.text
    return parse_results(html, limit=limit)


def parse_results(html: str, limit: int = 8) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for match in re.finditer(
        r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        html or "",
        flags=re.I | re.S,
    ):
        href = unescape(match.group(1))
        title = re.sub(r"<[^>]+>", "", unescape(match.group(2))).strip()
        target = unwrap_ddg(href)
        domain = normalize_domain(target)
        if not domain or domain in seen or _is_skipped_domain(domain):
            continue
        seen.add(domain)
        items.append(
            {
                "company_name": title or domain,
                "website": f"https://{domain}/",
                "domain": domain,
                "source_type": "public_search",
                "source_name": "DuckDuckGo HTML",
                "notes": "公开搜索结果",
            }
        )
        if len(items) >= limit:
            break
    return items


def unwrap_ddg(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in (parsed.hostname or ""):
        qs = parse_qs(parsed.query)
        if qs.get("uddg"):
            return unquote(qs["uddg"][0])
    return href


_CHALLENGE_MARKERS = ("captcha", "turnstile", "hcaptcha", "g-recaptcha", "verify you are human")


def search_bing_public_web(query: str, limit: int = 8, timeout: float = DEFAULT_SEARCH_TIMEOUT) -> list[dict[str, Any]]:
    """Bing 国际版公开结果页兜底检索。如遇验证码/风控挑战直接返回空列表，绝不绕过。"""
    url = "https://www.bing.com/search"
    headers = {
        "User-Agent": "HaiyuWorkbench/0.2 (local research; public search)",
        "Accept": "text/html",
    }
    with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as client:
        response = client.get(url, params={"q": query, "ensearch": "1"})
        response.raise_for_status()
        html = response.text
    lowered = (html or "").lower()
    if any(marker in lowered for marker in _CHALLENGE_MARKERS) and "b_algo" not in lowered:
        logger.info("Bing 返回风控挑战页，已按合规策略安全跳过")
        return []
    return parse_bing_results(html, limit=limit)


def parse_bing_results(html: str, limit: int = 8) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for block in re.finditer(r'<li[^>]*class="[^"]*\bb_algo\b[^"]*"[^>]*>(.*?)</li>', html or "", flags=re.I | re.S):
        link_match = re.search(r'<h2[^>]*>\s*<a[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', block.group(1), flags=re.I | re.S)
        if not link_match:
            continue
        href = unescape(link_match.group(1)).strip()
        title = re.sub(r"<[^>]+>", "", unescape(link_match.group(2))).strip()
        domain = normalize_domain(href)
        if not domain or domain in seen or _is_skipped_domain(domain):
            continue
        seen.add(domain)
        items.append(
            {
                "company_name": title or domain,
                "website": f"https://{domain}/",
                "domain": domain,
                "acquisition_channel": "bing",
                "source_type": "public_search",
                "source_name": "Bing Public HTML",
                "notes": "Bing 公开搜索结果",
            }
        )
        if len(items) >= limit:
            break
    return items


# ---------- OpenStreetMap Overpass 公共商业 POI 免费通道 ----------


def _assert_fixed_overpass_url(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname != OVERPASS_ALLOWED_HOST or parsed.port not in (None, 443):
        raise SearchProviderError("非法的 Overpass 接口地址，已被 SSRF 安全策略拦截")
    if endpoint != OVERPASS_API_URL:
        raise SearchProviderError("不允许访问未注册的 Overpass 路径")


def build_overpass_ql(keyword: str, country: str = "", limit: int = 12) -> str:
    safe_kw = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff\s\-]', " ", (keyword or "")).strip()[:60]
    tokens = [t for t in safe_kw.split() if len(t) >= 2][:3]
    pattern = "|".join(re.escape(t) for t in tokens) or "pool|outdoor|wholesale"
    capped = max(1, min(int(limit or 10), 40))
    safe_country = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff\s\-]', "", (country or "")).strip()[:40]
    if safe_country:
        return (
            f'[out:json][timeout:12];'
            f'area["name:en"="{safe_country}"]->.searchArea;'
            f'('
            f'nwr["name"~"{pattern}",i]["shop"](area.searchArea);'
            f'nwr["name"~"{pattern}",i]["office"](area.searchArea);'
            f'nwr["name"~"{pattern}",i]["craft"](area.searchArea);'
            f');'
            f'out center {capped};'
        )
    return (
        f'[out:json][timeout:12];'
        f'('
        f'nwr["name"~"{pattern}",i]["shop"]["website"];'
        f'nwr["name"~"{pattern}",i]["office"]["website"];'
        f'nwr["name"~"{pattern}",i]["industrial"]["website"];'
        f');'
        f'out center {capped};'
    )


def search_osm_overpass(
    query: str,
    *,
    country: str = "",
    limit: int = 10,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """调用固定官方 HTTPS 接口 https://overpass-api.de/api/interpreter 检索商业 POI。"""
    _assert_fixed_overpass_url(OVERPASS_API_URL)
    ql = build_overpass_ql(query, country=country, limit=limit)
    headers = {
        "User-Agent": "HaiyuWorkbench/0.2 (B2B POI discovery)",
        "Accept": "application/json",
    }
    client_timeout = httpx.Timeout(timeout, connect=min(5.0, timeout))
    try:
        with httpx.Client(follow_redirects=False, timeout=client_timeout, headers=headers) as client:
            response = client.post(OVERPASS_API_URL, data={"data": ql})
    except httpx.TimeoutException as exc:
        logger.warning("OSM Overpass 请求超时")
        raise SearchProviderError("OpenStreetMap Overpass 检索超时，请稍后重试") from exc
    except httpx.RequestError as exc:
        logger.warning("OSM Overpass 网络异常 err=%s", exc.__class__.__name__)
        raise SearchProviderError("OpenStreetMap Overpass 网络连接失败") from exc

    if 300 <= response.status_code < 400:
        raise SearchProviderError("Overpass 接口返回重定向响应，已按防 SSRF 策略中止")
    if response.status_code >= 400:
        raise SearchProviderError(f"Overpass 接口返回异常状态（HTTP {response.status_code}）")

    try:
        data = response.json()
    except ValueError as exc:
        raise SearchProviderError("Overpass 接口返回了非 JSON 响应") from exc
    if not isinstance(data, dict):
        return []
    return parse_overpass_elements(data, fallback_country=country, limit=limit)


def parse_overpass_elements(
    data: dict[str, Any],
    *,
    fallback_country: str = "",
    limit: int = 10,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for el in data.get("elements") or []:
        if not isinstance(el, dict):
            continue
        tags = el.get("tags")
        if not isinstance(tags, dict):
            continue
        name = str(tags.get("name") or tags.get("brand") or tags.get("operator") or "").strip()
        raw_site = str(tags.get("website") or tags.get("contact:website") or tags.get("url") or "").strip()
        phone = str(tags.get("phone") or tags.get("contact:phone") or "").strip()
        email = str(tags.get("email") or tags.get("contact:email") or "").strip()
        city = str(tags.get("addr:city") or "").strip()
        country_val = str(tags.get("addr:country") or fallback_country or "").strip()
        street = " ".join(
            p for p in (str(tags.get("addr:housenumber") or "").strip(), str(tags.get("addr:street") or "").strip()) if p
        )
        address = ", ".join(p for p in (street, city, country_val) if p)

        domain = normalize_domain(raw_site) if raw_site else ""
        if domain and _is_skipped_domain(domain):
            domain = ""
        website = f"https://{domain}/" if domain else ""
        if not name and not domain:
            continue
        dedup_key = domain or f"osm:{normalize_name(name)}:{city.lower()}:{country_val.lower()}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        poi_kind = str(tags.get("shop") or tags.get("office") or tags.get("industrial") or tags.get("craft") or "POI")
        items.append(
            {
                "company_name": name or domain,
                "website": website,
                "domain": domain,
                "phone": phone,
                "email": email,
                "city": city,
                "country": country_val,
                "address": address,
                "acquisition_channel": "osm_overpass",
                "source_type": "osm_overpass",
                "source_name": "OpenStreetMap Overpass",
                "notes": f"OSM {poi_kind} · {address}".strip(" ·")[:300],
            }
        )
        if len(items) >= limit:
            break
    return items
