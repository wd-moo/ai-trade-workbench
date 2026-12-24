"""公开网页搜索。只读取公开结果页中的公司官网链接，不绕过风控。"""

from __future__ import annotations

import re
from html import unescape
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .filters import DIRECTORY_HOSTS, PLATFORM_HOSTS
from .textutil import normalize_domain

SKIP_HOSTS = DIRECTORY_HOSTS | PLATFORM_HOSTS | {
    "duckduckgo.com",
    "google.com",
    "bing.com",
    "youtube.com",
    "facebook.com",
    "linkedin.com",
    "wikipedia.org",
    "reddit.com",
}


def search_public_web(query: str, limit: int = 8, timeout: float = 12.0) -> list[dict[str, Any]]:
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
        if not domain or domain in seen:
            continue
        if any(domain == host or domain.endswith("." + host) for host in SKIP_HOSTS):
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
