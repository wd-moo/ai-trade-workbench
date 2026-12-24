"""公开网页抓取。只请求用户给出的公开 URL，超时单独失败。"""

from __future__ import annotations

from typing import Callable
from urllib.parse import urljoin, urlparse

from .pinned_http import redirect_target, request_pinned
from .safe_url import UnsafeURL, normalize_public_website

FetchFn = Callable[[str], dict]

HEADERS = {
    "User-Agent": "HaiyuWorkbench/0.2 (local research; public pages only)",
    "Accept": "text/html,application/xhtml+xml",
}
MAX_REDIRECTS = 5


def fetch_url(url: str, timeout: float = 12.0) -> dict:
    current = normalize_public_website(url)
    for _ in range(MAX_REDIRECTS + 1):
        response = request_pinned("GET", current, timeout=timeout, headers=HEADERS)
        if response.is_redirect:
            current = normalize_public_website(redirect_target(current, response.headers.get("location")))
            continue
        response.raise_for_status()
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type and "text" not in content_type and content_type:
            raise RuntimeError(f"非 HTML 内容：{content_type}")
        return {"url": current, "status_code": response.status_code, "html": response.text}
    raise RuntimeError("重定向次数过多")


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
