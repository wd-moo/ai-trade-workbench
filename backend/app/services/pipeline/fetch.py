"""公开网页抓取。只请求用户给出的公开 URL，超时单独失败。"""

from __future__ import annotations

from typing import Callable
from urllib.parse import urljoin, urlparse

from .pinned_http import redirect_target, request_pinned
from .safe_url import UnsafeURL, normalize_public_website

FetchFn = Callable[[str], dict]

HEADERS = {
    "User-Agent": "HaiyuWorkbench/0.2 (local research; public pages only)",
    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
}
MAX_REDIRECTS = 5
BLOCK_STATUSES = {401, 403, 429, 503}


class FetchBlocked(RuntimeError):
    """目标站返回 403/验证码/人机校验，按现状隔离，不绕过。"""


def fetch_url(url: str, timeout: float = 12.0, *, allow_http_error: bool = False) -> dict:
    current = normalize_public_website(url)
    for _ in range(MAX_REDIRECTS + 1):
        # 每一跳都重新做公网校验，并固定到已核对 IP。不自动跟随跳转。
        current = normalize_public_website(current)
        response = request_pinned("GET", current, timeout=timeout, headers=HEADERS)
        if response.is_redirect:
            current = normalize_public_website(redirect_target(current, response.headers.get("location")))
            continue
        status = int(response.status_code)
        html = response.text or ""
        if status in BLOCK_STATUSES or _looks_like_challenge(html, status):
            raise FetchBlocked(f"HTTP {status} 或人机校验，已隔离且不绕过")
        if not allow_http_error:
            response.raise_for_status()
        content_type = response.headers.get("content-type", "")
        if (
            not allow_http_error
            and "html" not in content_type
            and "text" not in content_type
            and content_type
        ):
            raise RuntimeError(f"非 HTML 内容：{content_type}")
        return {
            "url": current,
            "status_code": status,
            "html": html,
            "headers": dict(response.headers),
        }
    raise RuntimeError("重定向次数过多")


def fetch_robots_txt(website: str, timeout: float = 12.0) -> dict:
    safe = normalize_public_website(website)
    parsed = urlparse(safe)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    return fetch_url(robots_url, timeout=timeout, allow_http_error=True)


def candidate_pages(website: str) -> list[str]:
    safe = normalize_public_website(website)
    parsed = urlparse(safe)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise UnsafeURL("只接受公开的 http 或 https 官网")
    base = f"{parsed.scheme}://{parsed.netloc}"
    paths = ["", "/contact", "/contact-us", "/pages/contact", "/contactus"]
    urls = []
    for path in paths:
        urls.append(urljoin(base.rstrip("/") + "/", path.lstrip("/")))
    # 保序去重
    seen = set()
    ordered = []
    for url in urls:
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


def _looks_like_challenge(html: str, status: int) -> bool:
    blob = (html or "")[:4000].lower()
    needles = (
        "cf-browser-verification",
        "challenge-platform",
        "cdn-cgi/challenge",
        "attention required! | cloudflare",
        "just a moment...",
        "checking your browser before accessing",
        "captcha",
        "hcaptcha",
        "g-recaptcha",
        "verify you are human",
        "are you a robot",
    )
    if any(item in blob for item in needles):
        return True
    return status in BLOCK_STATUSES
