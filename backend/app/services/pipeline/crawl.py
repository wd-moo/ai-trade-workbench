"""多页公开抓取：站内链接发现、robots、同域限速。所有请求复用现有公网防护。"""

from __future__ import annotations

import os
import time
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .fetch import FetchBlocked, candidate_pages, fetch_url
from .robots import allowed_by_robots, load_robots
from .safe_url import UnsafeURL, normalize_public_website
from .textutil import extract_page, normalize_domain

FetchFn = Callable[[str], dict]

PAGE_HINTS = (
    "about",
    "about-us",
    "aboutus",
    "company",
    "wholesale",
    "dealer",
    "dealers",
    "become-a-dealer",
    "distributor",
    "brand",
    "brands",
    "location",
    "locations",
    "store",
    "stores",
    "product",
    "products",
    "contact",
    "contact-us",
    "where-to-buy",
    "stockist",
)
SKIP_HINTS = (
    "login",
    "signin",
    "signup",
    "cart",
    "checkout",
    "account",
    "wp-admin",
    "privacy",
    "terms",
    "cookie",
)
MAX_PAGES = 6
CONSERVATIVE_MAX_PAGES = 3
_LAST_FETCH_AT: dict[str, float] = {}


def fetch_delay_seconds() -> float:
    raw = os.environ.get("HAIYU_FETCH_DELAY_SECONDS", "0.5")
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.5


def crawl_site(
    website: str,
    fetch: FetchFn | None = None,
    *,
    max_pages: int = MAX_PAGES,
    delay_seconds: float | None = None,
) -> dict[str, Any]:
    fetch_fn = fetch or fetch_url
    delay = fetch_delay_seconds() if delay_seconds is None else max(0.0, delay_seconds)
    home = normalize_public_website(website)
    robots_by_host: dict[str, dict[str, Any]] = {}

    def _robots_for(url: str) -> dict[str, Any]:
        host = normalize_domain(url)
        cached = robots_by_host.get(host)
        if cached is not None:
            return cached
        loaded = load_robots(url, fetch=None if fetch is None else fetch_fn)
        robots_by_host[host] = loaded
        return loaded

    robots = _robots_for(home)
    conservative = bool(robots.get("conservative"))
    limit = min(max_pages, CONSERVATIVE_MAX_PAGES if conservative else max_pages)
    pages: list[dict[str, Any]] = []
    emails: list[str] = []
    email_sources: dict[str, str] = {}
    last_error = ""
    blocked = False

    def _get(url: str) -> dict[str, Any] | None:
        nonlocal last_error, blocked
        try:
            safe = normalize_public_website(url)
        except UnsafeURL as exc:
            last_error = str(exc)
            pages.append(_page_stub(url, "blocked_unsafe", str(exc)))
            return None
        site_robots = _robots_for(safe)
        if not allowed_by_robots(site_robots, safe):
            pages.append(_page_stub(safe, "robots_disallow", "robots.txt 禁止抓取该路径"))
            return None
        _throttle(safe, delay)
        try:
            raw = fetch_fn(safe)
        except FetchBlocked as exc:
            last_error = str(exc)
            blocked = True
            pages.append(_page_stub(safe, "blocked", str(exc)))
            return None
        except Exception as exc:
            last_error = str(exc)[:300]
            pages.append(_page_stub(safe, "error", last_error))
            return None
        html = str(raw.get("html") or "")
        final_url = str(raw.get("url") or safe)
        try:
            final_url = normalize_public_website(final_url)
        except UnsafeURL as exc:
            last_error = str(exc)
            pages.append(_page_stub(safe, "blocked_unsafe", str(exc)))
            return None
        # 跨域跳转后按最终域名重新读取并遵守 robots（仍走 safe_url / 注入的 fetch）。
        if normalize_domain(final_url) != normalize_domain(safe):
            final_robots = _robots_for(final_url)
            if not allowed_by_robots(final_robots, final_url):
                pages.append(
                    _page_stub(final_url, "robots_disallow", "跨域跳转后目标站 robots.txt 禁止抓取")
                )
                return None
        extracted = extract_page(html, final_url)
        record = {
            "url": final_url,
            "title": extracted.get("title") or "",
            "text": (extracted.get("excerpt") or extracted.get("text") or "")[:800],
            "status": "ok",
            "status_code": raw.get("status_code") or 200,
            "html": html,
        }
        pages.append({k: v for k, v in record.items() if k != "html"})
        for email in extracted.get("emails") or []:
            if email not in emails:
                emails.append(email)
                email_sources[email] = final_url
        record["extracted"] = extracted
        return record

    home_page = _get(home)
    if home_page is None:
        return {
            "ok": False,
            "error": last_error or "官网抓取失败",
            "blocked": blocked,
            "emails": emails,
            "email_sources": email_sources,
            "title": "",
            "excerpt": "",
            "text": "",
            "description": "",
            "url": home,
            "pages": pages,
            "robots_conservative": conservative,
            "html": "",
        }

    discovered = discover_internal_pages(home, home_page.get("html") or "", home_page["url"])
    if conservative:
        fallback = candidate_pages(home)[1:3]
        queue = _unique(discovered[:2] + fallback)
    else:
        queue = _unique(discovered + candidate_pages(home)[1:])
    for url in queue:
        if len([p for p in pages if p.get("status") == "ok"]) >= limit:
            break
        if normalize_domain(url) != normalize_domain(home):
            continue
        _get(url)

    ok_pages = [p for p in pages if p.get("status") == "ok"]
    merged_text = " ".join(str(p.get("text") or "") for p in ok_pages)
    first = home_page["extracted"]
    return {
        "ok": True,
        "error": "",
        "blocked": blocked,
        "emails": emails,
        "email_sources": email_sources,
        "title": first.get("title") or "",
        "excerpt": (first.get("excerpt") or merged_text)[:800],
        "text": (merged_text or first.get("text") or "")[:8000],
        "description": first.get("description") or "",
        "url": home_page.get("url") or home,
        "pages": pages,
        "robots_conservative": conservative,
        "html": home_page.get("html") or "",
        "status_code": home_page.get("status_code") or 200,
    }


def discover_internal_pages(website: str, html: str, base_url: str) -> list[str]:
    home_domain = normalize_domain(website)
    soup = BeautifulSoup(html or "", "html.parser")
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for tag in soup.find_all("a", href=True):
        href = str(tag.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        try:
            safe = normalize_public_website(absolute)
        except UnsafeURL:
            continue
        if normalize_domain(safe) != home_domain:
            continue
        path = (urlparse(safe).path or "/").lower()
        label = f"{path} {tag.get_text(' ', strip=True)}".lower()
        if any(skip in label for skip in SKIP_HINTS):
            continue
        score = sum(1 for hint in PAGE_HINTS if hint in label)
        if score <= 0:
            continue
        key = safe.rstrip("/")
        if key in seen or key == website.rstrip("/"):
            continue
        seen.add(key)
        scored.append((score, safe))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [url for _, url in scored]


def extract_directory_company_urls(
    directory_url: str,
    *,
    terms_confirmed: bool,
    allowlist: set[str] | None = None,
    fetch: FetchFn | None = None,
) -> list[str]:
    """目录站抽取入口。未确认条款或未列入白名单时拒绝抓取正文。抽出的 URL 仍走公网校验。"""
    host = normalize_domain(directory_url)
    allowed = allowlist or set()
    if not terms_confirmed or host not in allowed:
        raise PermissionError("目录站使用条款尚未确认，不抽取页面正文或外链")
    crawled = crawl_site(directory_url, fetch=fetch, max_pages=2)
    html = crawled.get("html") or ""
    soup = BeautifulSoup(html, "html.parser")
    found: list[str] = []
    seen: set[str] = set()
    for tag in soup.find_all("a", href=True):
        href = str(tag.get("href") or "").strip()
        absolute = urljoin(crawled.get("url") or directory_url, href)
        try:
            safe = normalize_public_website(absolute)
        except UnsafeURL:
            continue
        domain = normalize_domain(safe)
        if not domain or domain == host or domain in seen:
            continue
        seen.add(domain)
        found.append(safe)
    return found


def _throttle(url: str, delay: float) -> None:
    if delay <= 0:
        return
    host = normalize_domain(url)
    now = time.monotonic()
    last = _LAST_FETCH_AT.get(host)
    if last is not None:
        wait = delay - (now - last)
        if wait > 0:
            time.sleep(wait)
    _LAST_FETCH_AT[host] = time.monotonic()


def _page_stub(url: str, status: str, error: str) -> dict[str, Any]:
    return {"url": url, "title": "", "text": "", "status": status, "error": error[:300]}


def _unique(urls: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for url in urls:
        key = url.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        ordered.append(url)
    return ordered
