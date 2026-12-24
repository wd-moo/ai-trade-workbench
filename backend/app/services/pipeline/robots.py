"""读取并遵守 robots.txt。取不到时采用保守策略。"""

from __future__ import annotations

from typing import Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from .fetch import HEADERS, FetchBlocked, fetch_robots_txt
from .safe_url import normalize_public_website

FetchFn = Callable[[str], dict]


def robots_url_for(website: str) -> str:
    safe = normalize_public_website(website)
    parsed = urlparse(safe)
    return f"{parsed.scheme}://{parsed.netloc}/robots.txt"


def load_robots(website: str, fetch: FetchFn | None = None) -> dict:
    """返回 parser、是否取到、是否保守模式。robots 请求同样走公网校验。"""
    url = robots_url_for(website)
    normalize_public_website(url)
    raw = None
    try:
        if fetch is None or fetch is fetch_robots_txt:
            raw = fetch_robots_txt(website)
        else:
            raw = fetch(url)
    except FetchBlocked:
        return {"ok": False, "conservative": True, "parser": None, "reason": "robots 请求被拦截"}
    except Exception as exc:
        return {"ok": False, "conservative": True, "parser": None, "reason": str(exc)[:200]}
    status = int((raw or {}).get("status_code") or 0)
    text = str((raw or {}).get("html") or (raw or {}).get("text") or "")
    if status >= 400 or not _looks_like_robots(text):
        return {"ok": False, "conservative": True, "parser": None, "reason": "robots.txt 取不到"}
    parser = RobotFileParser()
    parser.set_url(url)
    parser.parse(text.splitlines())
    return {"ok": True, "conservative": False, "parser": parser, "reason": ""}


def allowed_by_robots(robots: dict, url: str, user_agent: str | None = None) -> bool:
    """只按本 UA 判断；RobotFileParser 在本 UA 无单独规则时会落到 *。

    禁止写成 can_fetch(ua) or can_fetch("*")：站点单独禁止本 UA、同时允许 * 时会被绕过。
    """
    if robots.get("conservative") or robots.get("parser") is None:
        return True
    parser: RobotFileParser = robots["parser"]
    agent = user_agent or HEADERS["User-Agent"]
    try:
        return bool(parser.can_fetch(agent, url))
    except Exception:
        return False


def _looks_like_robots(text: str) -> bool:
    blob = (text or "").lstrip()
    if not blob or blob[:15].lower().startswith("<!doctype") or blob[:6].lower().startswith("<html"):
        return False
    lowered = blob.lower()
    return "user-agent:" in lowered or "disallow:" in lowered or "allow:" in lowered
