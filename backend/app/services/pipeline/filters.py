"""买家线索过滤规则。多企业复用，不写死某一家供应商或品类。"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from .textutil import normalize_domain

DIRECTORY_HOSTS = {
    "yellowpages.com",
    "thomasnet.com",
    "europages.com",
    "kompass.com",
    "hotfrog.com",
    "yelp.com",
    "bbb.org",
    "crunchbase.com",
    "manta.com",
    "superpages.com",
    "brownbook.net",
    "cylex.us",
    "cylex.com",
    "hotfrog.co.uk",
    "yalwa.com",
    "tuugo.us",
    "chamberofcommerce.com",
    "merchantcircle.com",
    "opendi.us",
    "n49.com",
    "spoke.com",
    "zoominfo.com",
    "dnb.com",
    "hoovers.com",
    "indiamart.com",
    "tradeindia.com",
    "exportersindia.com",
    "go4worldbusiness.com",
    "tradekey.com",
    "ec21.com",
    "ecplaza.net",
    "eworldtrade.com",
    "diytrade.com",
    "busytrade.com",
    "listcompany.org",
    "companieslist.com",
}
PLATFORM_HOSTS = {
    "amazon.com",
    "amazon.co.uk",
    "amazon.de",
    "amazon.fr",
    "ebay.com",
    "alibaba.com",
    "aliexpress.com",
    "made-in-china.com",
    "globalsources.com",
    "walmart.com",
    "etsy.com",
    "shopify.com",
    "facebook.com",
    "instagram.com",
    "linkedin.com",
}
# 目录站抽取白名单：仅在人工确认该站条款允许后再加入。默认空。
DIRECTORY_EXTRACT_ALLOWLIST: set[str] = set()

PARKED_WORDS = (
    "domain is for sale",
    "buy this domain",
    "this domain is parked",
    "parked domain",
    "domain parking",
    "this domain may be for sale",
    "inquire about this domain",
    "godaddy.com/park",
    "sedo.com",
    "hugedomains.com",
    "dan.com",
    "afternic.com",
)
DEAD_WORDS = (
    "this site can't be reached",
    "website is no longer available",
    "account suspended",
    "this domain has expired",
    "site not found",
    "error 404",
)
MEDIA_WORDS = (
    "posted by",
    "leave a comment",
    "related articles",
    "news archive",
    "blog post",
    "read more",
    "categories",
    "subscribe to our newsletter",
)
FREIGHT_WORDS = ("freight", "forwarder", "logistics", "customs broker", "shipping agency")
B2C_WORDS = ("add to cart", "shopping cart", "buy now", "add to bag", "retail price")
B2B_WORDS = ("wholesale", "trade account", "bulk order", "become a dealer", "distributor")


def classify_lead(lead: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    domain = normalize_domain(lead.get("website") or lead.get("domain") or "")
    pages = list(lead.get("pages") or [])
    blob = _lead_blob(lead, pages)
    rules = profile.get("exclusion_rules") or {}
    self_names = [str(x).lower() for x in (rules.get("self_names") or [])]
    extra = profile.get("extra") or {}
    site_status = detect_site_status(lead, blob)
    source_type = detect_source_type(domain, blob, lead)

    result = {
        "flag": "none",
        "reason": "",
        "site_status": site_status,
        "source_type": source_type,
        "veto": False,
    }

    if site_status == "dead":
        return {**result, "flag": "dead_site", "reason": "官网无法访问或页面显示站点已失效", "veto": True}
    if site_status == "parked":
        return {**result, "flag": "parked", "reason": "停泊或待售域名", "veto": True}
    if source_type == "platform":
        return {**result, "flag": "media_directory", "reason": "平台页面，不是买家公司官网", "veto": True}
    if source_type == "directory":
        return {**result, "flag": "media_directory", "reason": "黄页或目录站，不是买家公司", "veto": True}
    if source_type == "media":
        return {**result, "flag": "media_directory", "reason": "媒体、博客或文章站，不是买家公司官网", "veto": True}
    if any(name and name in blob for name in self_names):
        return {**result, "flag": "self", "reason": "命中本企业或关联主体名称", "veto": True}
    if any(word in blob for word in FREIGHT_WORDS):
        return {**result, "flag": "freight_forwarder", "reason": "名称或页面含货代/物流词", "veto": True}
    if "customs broker" in blob or "clearance" in blob:
        return {**result, "flag": "customs_broker", "reason": "疑似报关行", "veto": True}

    b2c = detect_b2c_only(blob)
    if b2c:
        action = str(extra.get("b2c_only_action") or profile.get("b2c_only_action") or "downgrade_c")
        result.update({"flag": "b2c_only", "reason": "页面以零售购物为主，缺少批发或经销入口", "b2c_action": action})
        if action == "exclude":
            result["veto"] = True
        return result
    return result


def detect_site_status(lead: dict[str, Any], blob: str) -> str:
    if lead.get("fetch_failed") and not lead.get("pages"):
        return "dead"
    status_code = lead.get("status_code")
    try:
        code = int(status_code) if status_code is not None else 0
    except (TypeError, ValueError):
        code = 0
    if code >= 400:
        return "dead"
    if any(word in blob for word in PARKED_WORDS):
        return "parked"
    if any(word in blob for word in DEAD_WORDS):
        return "dead"
    final_url = str(lead.get("final_url") or lead.get("url") or lead.get("website") or "")
    original = str(lead.get("website") or "")
    if final_url and original:
        if normalize_domain(final_url) and normalize_domain(original):
            if normalize_domain(final_url) != normalize_domain(original) and any(
                host in normalize_domain(final_url) for host in ("sedo.com", "godaddy.com", "hugedomains.com", "dan.com")
            ):
                return "parked"
    return "alive"


def detect_source_type(domain: str, blob: str, lead: dict[str, Any] | None = None) -> str:
    if any(domain == host or domain.endswith("." + host) for host in PLATFORM_HOSTS):
        return "platform"
    if any(domain == host or domain.endswith("." + host) for host in DIRECTORY_HOSTS):
        return "directory"
    html = str((lead or {}).get("html") or "")
    path = urlparse(str((lead or {}).get("website") or "")).path.lower()
    if "/directory/" in path or "/company/" in path:
        return "directory"
    media_hits = sum(1 for word in MEDIA_WORDS if word in blob)
    if 'og:type" content="article"' in html.lower() or "application/rss+xml" in html.lower():
        media_hits += 2
    if media_hits >= 3 and "wholesale" not in blob and "distributor" not in blob:
        return "media"
    directory_hits = blob.count("company list") + blob.count("listed companies") + blob.count("/directory/")
    if directory_hits >= 2:
        return "directory"
    return "company"


def detect_b2c_only(blob: str) -> bool:
    if not any(word in blob for word in B2C_WORDS):
        return False
    return not any(word in blob for word in B2B_WORDS)


def _lead_blob(lead: dict[str, Any], pages: list[dict[str, Any]]) -> str:
    parts = [
        str(lead.get(key) or "")
        for key in (
            "company_name",
            "website",
            "website_title",
            "website_excerpt",
            "title",
            "excerpt",
            "description",
            "text",
            "notes",
        )
    ]
    for page in pages:
        parts.append(str(page.get("title") or ""))
        parts.append(str(page.get("text") or ""))
        parts.append(str(page.get("url") or ""))
    return " ".join(parts).lower()
