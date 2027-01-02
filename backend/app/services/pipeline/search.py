"""公开网页与多数据源搜索。

安全红线：
- Serper 接口仅允许请求固定域名 https://google.serper.dev（禁止重定向、防 SSRF、严格超时、不回显/记录密钥）。
- 免费公开网页搜索（DuckDuckGo / Bing）只读取公开结果页企业官网链接，绝不绕过验证码或反爬挑战，绝不伪造数据。
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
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
SERPAPI_ALLOWED_HOST = "serpapi.com"
SERPAPI_SEARCH_URL = "https://serpapi.com/search.json"
DATAFORSEO_ALLOWED_HOST = "api.dataforseo.com"
DATAFORSEO_MAPS_URL = "https://api.dataforseo.com/v3/serp/google/maps/live/advanced"
OVERPASS_ALLOWED_HOST = "overpass-api.de"
OVERPASS_API_URL = "https://overpass-api.de/api/interpreter"
DEFAULT_SEARCH_TIMEOUT = 12.0
DEFAULT_AROUND_RADIUS_M = 25000
GRID_SUBQUERY_CAP = 4
GRID_OFFSET_DEG = 0.15

# 与前端 MAJOR_GRID_CITIES 对齐的大城市名单（网格检索只对这些城市展开）。
MAJOR_GRID_CITIES: frozenset[str] = frozenset(
    {
        "los angeles",
        "new york",
        "houston",
        "chicago",
        "miami",
        "dallas",
        "london",
        "hamburg",
        "munich",
        "berlin",
        "paris",
        "milan",
        "madrid",
        "barcelona",
        "dubai",
        "tokyo",
        "osaka",
        "seoul",
        "sydney",
        "melbourne",
        "toronto",
        "sao paulo",
        "mexico city",
    }
)

# 离线城市坐标表（纬度, 经度）。覆盖 MAJOR_GRID_CITIES 与常见外贸城市。
CITY_COORDINATES: dict[str, tuple[float, float]] = {
    "los angeles": (34.0522, -118.2437),
    "new york": (40.7128, -74.0060),
    "houston": (29.7604, -95.3698),
    "chicago": (41.8781, -87.6298),
    "miami": (25.7617, -80.1918),
    "dallas": (32.7767, -96.7970),
    "london": (51.5074, -0.1278),
    "hamburg": (53.5511, 9.9937),
    "munich": (48.1351, 11.5820),
    "berlin": (52.5200, 13.4050),
    "paris": (48.8566, 2.3522),
    "milan": (45.4642, 9.1900),
    "madrid": (40.4168, -3.7038),
    "barcelona": (41.3874, 2.1686),
    "dubai": (25.2048, 55.2708),
    "tokyo": (35.6762, 139.6503),
    "osaka": (34.6937, 135.5023),
    "seoul": (37.5665, 126.9780),
    "sydney": (-33.8688, 151.2093),
    "melbourne": (-37.8136, 144.9631),
    "toronto": (43.6532, -79.3832),
    "sao paulo": (-23.5505, -46.6333),
    "mexico city": (19.4326, -99.1332),
    "amsterdam": (52.3676, 4.9041),
    "rotterdam": (51.9244, 4.4777),
    "antwerp": (51.2194, 4.4025),
    "warsaw": (52.2297, 21.0122),
    "istanbul": (41.0082, 28.9784),
    "singapore": (1.3521, 103.8198),
    "bangkok": (13.7563, 100.5018),
    "jakarta": (-6.2088, 106.8456),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "ho chi minh city": (10.8231, 106.6297),
    "kuala lumpur": (3.1390, 101.6869),
    "manila": (14.5995, 120.9842),
    "riyadh": (24.7136, 46.6753),
    "jeddah": (21.4858, 39.1925),
    "tel aviv": (32.0853, 34.7818),
    "johannesburg": (-26.2041, 28.0473),
    "lagos": (6.5244, 3.3792),
    "nairobi": (-1.2921, 36.8219),
    "auckland": (-36.8509, 174.7645),
    "vancouver": (49.2827, -123.1207),
    "montreal": (45.5017, -73.5673),
    "guadalajara": (20.6597, -103.3496),
    "monterrey": (25.6866, -100.3161),
    "lima": (-12.0464, -77.0428),
    "santiago": (-33.4489, -70.6693),
    "bogota": (4.7110, -74.0721),
    "buenos aires": (-34.6037, -58.3816),
}

_CITY_ALIASES: dict[str, str] = {
    "new york city": "new york",
    "nyc": "new york",
    "la": "los angeles",
    "sao paulo": "sao paulo",
    "sao paulo city": "sao paulo",
    "mexico": "mexico city",
    "ciudad de mexico": "mexico city",
    "cdmx": "mexico city",
    "saigon": "ho chi minh city",
    "hcmc": "ho chi minh city",
    "hochiminh": "ho chi minh city",
    "hochiminh city": "ho chi minh city",
    "bombay": "mumbai",
    "new delhi": "delhi",
}

GRID_QUADRANTS: tuple[tuple[str, int, int], ...] = (
    ("NW", 1, -1),
    ("NE", 1, 1),
    ("SW", -1, -1),
    ("SE", -1, 1),
)


def normalize_city_key(city: str) -> str:
    text = unicodedata.normalize("NFKD", str(city or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff\s\-]", " ", text)
    text = " ".join(text.lower().split())
    if text.endswith(" city") and text not in CITY_COORDINATES and text.replace(" city", "") in CITY_COORDINATES:
        text = text[: -len(" city")]
    return _CITY_ALIASES.get(text, text)


def lookup_city_coordinates(city: str) -> tuple[float, float] | None:
    key = normalize_city_key(city)
    if not key:
        return None
    return CITY_COORDINATES.get(key)


def is_major_grid_city(city: str) -> bool:
    return normalize_city_key(city) in MAJOR_GRID_CITIES


def city_grid_subqueries(city: str, *, grid_coverage: bool = False) -> list[dict[str, Any]]:
    """返回某个城市的检索槽位。网格开启且城市在大城市名单中时最多 4 个象限子查询。"""
    coords = lookup_city_coordinates(city)
    lat = coords[0] if coords else None
    lon = coords[1] if coords else None
    base = {"city": city, "lat": lat, "lon": lon, "quadrant": "", "grid": False}
    if not grid_coverage or not city or not is_major_grid_city(city) or coords is None:
        return [base]
    slots: list[dict[str, Any]] = []
    lat0, lon0 = coords
    lon_scale = max(0.2, abs(math.cos(math.radians(lat0))))
    for label, dlat, dlon in GRID_QUADRANTS[:GRID_SUBQUERY_CAP]:
        slots.append(
            {
                "city": city,
                "lat": round(lat0 + dlat * GRID_OFFSET_DEG, 6),
                "lon": round(lon0 + (dlon * GRID_OFFSET_DEG) / lon_scale, 6),
                "quadrant": label,
                "grid": True,
            }
        )
    return slots or [base]


def _safe_record_quota(provider: str, count: int = 1) -> None:
    try:
        from ..settings_store import record_provider_usage

        record_provider_usage(provider, count)
    except Exception:
        pass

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
    _safe_record_quota("serper", 1)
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


def build_overpass_ql(
    keyword: str,
    country: str = "",
    limit: int = 12,
    *,
    city: str = "",
    lat: float | None = None,
    lon: float | None = None,
    radius_m: int = DEFAULT_AROUND_RADIUS_M,
) -> str:
    safe_kw = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff\s\-]', " ", (keyword or "")).strip()[:60]
    tokens = [t for t in safe_kw.split() if len(t) >= 2][:3]
    pattern = "|".join(re.escape(t) for t in tokens) or "pool|outdoor|wholesale"
    capped = max(1, min(int(limit or 10), 40))
    safe_country = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff\s\-]', "", (country or "")).strip()[:40]
    use_lat = lat
    use_lon = lon
    if use_lat is None or use_lon is None:
        coords = lookup_city_coordinates(city)
        if coords:
            use_lat, use_lon = coords
    if use_lat is not None and use_lon is not None:
        radius = max(1000, min(int(radius_m or DEFAULT_AROUND_RADIUS_M), 50000))
        around = f"(around:{radius},{float(use_lat):.6f},{float(use_lon):.6f})"
        return (
            f'[out:json][timeout:12];'
            f'('
            f'nwr["name"~"{pattern}",i]["shop"]{around};'
            f'nwr["name"~"{pattern}",i]["office"]{around};'
            f'nwr["name"~"{pattern}",i]["craft"]{around};'
            f');'
            f'out center {capped};'
        )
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
    city: str = "",
    lat: float | None = None,
    lon: float | None = None,
    radius_m: int = DEFAULT_AROUND_RADIUS_M,
) -> list[dict[str, Any]]:
    """调用固定官方 HTTPS 接口 https://overpass-api.de/api/interpreter 检索商业 POI。"""
    _assert_fixed_overpass_url(OVERPASS_API_URL)
    ql = build_overpass_ql(
        query,
        country=country,
        limit=limit,
        city=city,
        lat=lat,
        lon=lon,
        radius_m=radius_m,
    )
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
    _safe_record_quota("osm_overpass", 1)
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


# ---------- SerpApi / DataForSEO Google Maps 数据源与优先级路由 ----------


def _assert_fixed_serpapi_url(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname != SERPAPI_ALLOWED_HOST or parsed.port not in (None, 443):
        raise SearchProviderError("非法的 SerpApi 接口地址，已被 SSRF 安全策略拦截")
    if endpoint != SERPAPI_SEARCH_URL:
        raise SearchProviderError("不允许访问未注册的 SerpApi 路径")


def search_google_maps_serpapi(
    query: str,
    *,
    api_key: str,
    limit: int = 8,
    timeout: float = DEFAULT_SEARCH_TIMEOUT,
) -> list[dict[str, Any]]:
    cleaned_key = (api_key or "").strip()
    if not cleaned_key:
        raise SearchProviderError("未配置 serpapi_api_key，无法请求 SerpApi 接口")
    _assert_fixed_serpapi_url(SERPAPI_SEARCH_URL)
    capped = max(1, min(int(limit or 8), 20))
    headers = {
        "Accept": "application/json",
        "User-Agent": "HaiyuWorkbench/0.2",
    }
    client_timeout = httpx.Timeout(timeout, connect=min(5.0, timeout))
    try:
        with httpx.Client(follow_redirects=False, timeout=client_timeout) as client:
            response = client.get(
                SERPAPI_SEARCH_URL,
                params={"engine": "google_maps", "q": query, "type": "search", "api_key": cleaned_key},
                headers=headers,
            )
    except httpx.TimeoutException as exc:
        logger.warning("SerpApi 请求超时")
        raise SearchProviderError("SerpApi 搜索请求超时，请稍后重试") from exc
    except httpx.RequestError as exc:
        logger.warning("SerpApi 网络异常 err_type=%s", exc.__class__.__name__)
        raise SearchProviderError("SerpApi 网络连接失败，请检查本机网络") from exc

    status = response.status_code
    if 300 <= status < 400:
        raise SearchProviderError("SerpApi 接口返回重定向响应，已按防 SSRF 策略中止")
    if status in {401, 403}:
        raise SearchProviderError("SerpApi API Key 无效或无访问权限，请在系统设置中核对")
    if status == 429:
        raise SearchProviderError("SerpApi 调用额度不足或请求过于频繁（HTTP 429）")
    if status >= 400:
        raise SearchProviderError(f"SerpApi 接口返回异常状态（HTTP {status}）")

    try:
        data = response.json()
    except ValueError as exc:
        raise SearchProviderError("SerpApi 接口返回了非 JSON 响应") from exc
    if not isinstance(data, dict):
        raise SearchProviderError("SerpApi 接口响应结构异常")
    _safe_record_quota("serpapi", 1)
    places = data.get("local_results") if isinstance(data.get("local_results"), list) else data.get("places")
    parsed_items = parse_serper_maps_results({"places": places if isinstance(places, list) else []}, limit=capped)
    for item in parsed_items:
        item["source_name"] = "Google Maps (SerpApi)"
    return parsed_items


def _assert_fixed_dataforseo_url(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname != DATAFORSEO_ALLOWED_HOST or parsed.port not in (None, 443):
        raise SearchProviderError("非法的 DataForSEO 接口地址，已被 SSRF 安全策略拦截")
    if endpoint != DATAFORSEO_MAPS_URL:
        raise SearchProviderError("不允许访问未注册的 DataForSEO 路径")


def search_google_maps_dataforseo(
    query: str,
    *,
    login: str,
    password: str,
    limit: int = 8,
    timeout: float = DEFAULT_SEARCH_TIMEOUT,
) -> list[dict[str, Any]]:
    cleaned_login = (login or "").strip()
    cleaned_pwd = (password or "").strip()
    if not cleaned_login or not cleaned_pwd:
        raise SearchProviderError("未配置 dataforseo_login 或 dataforseo_password，无法请求 DataForSEO 接口")
    _assert_fixed_dataforseo_url(DATAFORSEO_MAPS_URL)
    capped = max(1, min(int(limit or 8), 20))
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "HaiyuWorkbench/0.2",
    }
    payload = [{"keyword": query, "language_code": "en", "depth": capped}]
    client_timeout = httpx.Timeout(timeout, connect=min(5.0, timeout))
    try:
        with httpx.Client(follow_redirects=False, timeout=client_timeout) as client:
            response = client.post(
                DATAFORSEO_MAPS_URL,
                json=payload,
                headers=headers,
                auth=(cleaned_login, cleaned_pwd),
            )
    except httpx.TimeoutException as exc:
        logger.warning("DataForSEO 请求超时")
        raise SearchProviderError("DataForSEO 搜索请求超时，请稍后重试") from exc
    except httpx.RequestError as exc:
        logger.warning("DataForSEO 网络异常 err_type=%s", exc.__class__.__name__)
        raise SearchProviderError("DataForSEO 网络连接失败，请检查本机网络") from exc

    status = response.status_code
    if 300 <= status < 400:
        raise SearchProviderError("DataForSEO 接口返回重定向响应，已按防 SSRF 策略中止")
    if status in {401, 403}:
        raise SearchProviderError("DataForSEO 凭证无效或无访问权限，请在系统设置中核对")
    if status == 429:
        raise SearchProviderError("DataForSEO 请求过于频繁或余额不足（HTTP 429）")
    if status >= 400:
        raise SearchProviderError(f"DataForSEO 接口返回异常状态（HTTP {status}）")

    try:
        data = response.json()
    except ValueError as exc:
        raise SearchProviderError("DataForSEO 接口返回了非 JSON 响应") from exc
    if not isinstance(data, dict):
        raise SearchProviderError("DataForSEO 接口响应结构异常")
    _safe_record_quota("dataforseo", 1)

    raw_items: list[dict[str, Any]] = []
    for task in data.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        for res_block in task.get("result") or []:
            if not isinstance(res_block, dict):
                continue
            for entry in res_block.get("items") or []:
                if isinstance(entry, dict):
                    raw_items.append(
                        {
                            "title": entry.get("title") or entry.get("name"),
                            "website": entry.get("url") or entry.get("website") or entry.get("domain"),
                            "address": entry.get("address") or "",
                            "category": entry.get("category") or "",
                        }
                    )
    parsed_items = parse_serper_maps_results({"places": raw_items}, limit=capped)
    for item in parsed_items:
        item["source_name"] = "Google Maps (DataForSEO)"
    return parsed_items


def resolve_google_maps_candidate_order(*, include_osm_free: bool = False) -> list[str]:
    """根据配置的 gmaps_provider_priority 解析当前已就绪的 Google Maps 数据源优先级列表。"""
    from ..settings_store import (
        DEFAULT_GMAPS_PROVIDER_PRIORITY,
        get_dataforseo_login,
        get_dataforseo_password,
        get_provider_quotas,
        get_public_settings,
        get_serpapi_api_key,
        get_serper_api_key,
        normalize_gmaps_provider_priority,
    )
    from .rpa import _discover_gmaps_scraper_cli

    st = get_public_settings()
    try:
        priority = normalize_gmaps_provider_priority(st.get("gmaps_provider_priority"))
    except ValueError:
        priority = list(DEFAULT_GMAPS_PROVIDER_PRIORITY)

    gosom_cli = _discover_gmaps_scraper_cli(str(st.get("gmaps_scraper_cli_path") or "").strip())
    ready_map = {
        "gosom": bool(gosom_cli),
        "osm_overpass": bool(include_osm_free),
        "serper": bool(get_serper_api_key().strip()),
        "serpapi": bool(get_serpapi_api_key().strip()),
        "dataforseo": bool(get_dataforseo_login().strip() and get_dataforseo_password().strip()),
    }
    quotas = get_provider_quotas()

    expanded: list[str] = []
    for token in priority:
        if token == "free_first":
            for free_p in ("gosom", "osm_overpass"):
                if ready_map.get(free_p) and free_p not in expanded:
                    expanded.append(free_p)
        elif token in ready_map and ready_map[token] and token not in expanded:
            expanded.append(token)

    for fallback_p in ("gosom", "serper", "serpapi", "dataforseo"):
        if ready_map.get(fallback_p) and fallback_p not in expanded:
            expanded.append(fallback_p)

    with_quota: list[str] = []
    exhausted: list[str] = []
    for prov in expanded:
        q_info = quotas.get(prov) or {}
        rem = q_info.get("free_quota_remaining")
        is_free = bool(q_info.get("is_free_source"))
        if is_free or rem is None or int(rem) > 0 or q_info.get("free_quota_limit") == 0:
            with_quota.append(prov)
        else:
            exhausted.append(prov)
    return with_quota + exhausted


def search_google_maps_routed(
    query: str,
    *,
    country: str = "",
    serper_key: str = "",
    limit: int = 8,
    city: str = "",
    lat: float | None = None,
    lon: float | None = None,
) -> list[dict[str, Any]]:
    """按用户配置的 Google Maps 数据源优先级执行检索并累计额度计数。"""
    from ..settings_store import (
        get_dataforseo_login,
        get_dataforseo_password,
        get_public_settings,
        get_serpapi_api_key,
        get_serper_api_key,
    )
    from .rpa import _discover_gmaps_scraper_cli, run_gmaps_scraper_cli

    primary = resolve_google_maps_candidate_order(include_osm_free=False)
    if not primary and serper_key.strip():
        primary = ["serper"]
    # Paid/gosom first; OSM is the free fallback when those are unavailable or all fail.
    order = list(primary)
    if "osm_overpass" not in order:
        order.append("osm_overpass")

    last_err: Exception | None = None
    for prov in order:
        try:
            if prov == "gosom":
                cli = _discover_gmaps_scraper_cli(str(get_public_settings().get("gmaps_scraper_cli_path") or "").strip())
                if cli:
                    items = run_gmaps_scraper_cli(query, cli_path=cli, limit=limit)
                    for item in items:
                        item["acquisition_channel"] = "google_maps"
                        item["source_name"] = "Google Maps (Gosom CLI)"
                    return items
            elif prov == "serper":
                key = serper_key.strip() or get_serper_api_key().strip()
                if key:
                    return search_google_maps_serper(query, api_key=key, limit=limit)
            elif prov == "serpapi":
                key = get_serpapi_api_key().strip()
                if key:
                    return search_google_maps_serpapi(query, api_key=key, limit=limit)
            elif prov == "dataforseo":
                login = get_dataforseo_login().strip()
                pwd = get_dataforseo_password().strip()
                if login and pwd:
                    return search_google_maps_dataforseo(query, login=login, password=pwd, limit=limit)
            elif prov == "osm_overpass":
                items = search_osm_overpass(
                    query,
                    country=country,
                    limit=limit,
                    city=city,
                    lat=lat,
                    lon=lon,
                )
                for item in items:
                    item["maps_fallback"] = "osm_overpass"
                    item["source_name"] = "Google Maps 免费兜底 · OpenStreetMap Overpass"
                    item["source_type"] = "osm_overpass"
                return items
        except SearchProviderError as exc:
            last_err = exc
            continue
    if last_err is not None:
        raise last_err
    return []
