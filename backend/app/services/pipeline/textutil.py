"""公开网页正文提取与域名规范化。"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urlparse

from bs4 import BeautifulSoup

EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
SKIP_EMAIL_PARTS = (
    "example.com",
    "example.org",
    "domain.com",
    "email.com",
    "address.com",
    "yourdomain",
    "sentry.io",
    "wixpress.com",
    "cloudflare.com",
    "schema.org",
    "godaddy.com",
    "w3.org",
    "jquery.com",
    "github.com",
    "google.com",
    "gstatic.com",
)
PLACEHOLDER_LOCALS = {"user", "email", "name", "yourname", "username", "test", "sample"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            text = data.strip()
            if text:
                self.parts.append(text)


def normalize_domain(url_or_domain: str | None) -> str:
    if not url_or_domain:
        return ""
    raw = url_or_domain.strip().lower()
    if "://" not in raw:
        raw = "https://" + raw
    host = urlparse(raw).hostname or ""
    if host.startswith("www."):
        host = host[4:]
    return host


def normalize_name(name: str) -> str:
    text = (name or "").lower()
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", text)
    for suffix in (" ltd", " limited", " inc", " llc", " gmbh", " co", " corp", " plc", " pty"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return re.sub(r"\s+", " ", text).strip()


def extract_page(html: str, url: str) -> dict:
    soup = BeautifulSoup(html or "", "html.parser")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    desc = ""
    meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    if meta and meta.get("content"):
        desc = str(meta.get("content")).strip()
    parser = _TextExtractor()
    try:
        parser.feed(html or "")
    except Exception:
        parser.parts = []
    text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    excerpt = (desc or text)[:800]
    emails = sorted({e.lower() for e in EMAIL_RE.findall(html or "") if _keep_email(e)})
    return {
        "url": url,
        "title": title[:200],
        "description": desc[:400],
        "excerpt": excerpt,
        "text": text[:6000],
        "emails": emails,
    }


def _keep_email(email: str) -> bool:
    value = email.lower().strip(".")
    if any(part in value for part in SKIP_EMAIL_PARTS):
        return False
    if value.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")):
        return False
    local = value.split("@", 1)[0]
    if local in PLACEHOLDER_LOCALS:
        return False
    return True
