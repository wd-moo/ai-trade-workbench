"""买家线索过滤规则，借鉴公开外贸获客项目的黄页/平台/同行过滤思路。"""

from __future__ import annotations

from typing import Any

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
}
PLATFORM_HOSTS = {
    "amazon.com",
    "amazon.co.uk",
    "ebay.com",
    "alibaba.com",
    "aliexpress.com",
    "made-in-china.com",
    "globalsources.com",
    "walmart.com",
}
FREIGHT_WORDS = ("freight", "forwarder", "logistics", "customs broker", "shipping agency")
FACTORY_WORDS = ("manufacturer", "manufacture", "manufacturing", "factory", "producer", "producers")


def classify_lead(lead: dict[str, Any], profile: dict[str, Any]) -> dict[str, str]:
    domain = normalize_domain(lead.get("website") or lead.get("domain") or "")
    blob = " ".join(
        str(lead.get(key) or "")
        for key in (
            "company_name",
            "website",
            "website_title",
            "website_excerpt",
            "title",
            "excerpt",
            "description",
            "notes",
        )
    ).lower()
    rules = profile.get("exclusion_rules") or {}
    self_names = [str(x).lower() for x in (rules.get("self_names") or [])]
    keywords = [str(x).lower() for x in (rules.get("keywords") or [])]

    if domain.endswith(".cn") or domain.endswith(".com.cn"):
        return {"flag": "peer_factory", "reason": "中国域名，按同行供应商过滤"}
    if any(domain == host or domain.endswith("." + host) for host in PLATFORM_HOSTS):
        return {"flag": "unrelated", "reason": "平台页面，不是买家公司官网"}
    if any(domain == host or domain.endswith("." + host) for host in DIRECTORY_HOSTS):
        return {"flag": "unrelated", "reason": "黄页或目录站，不是买家公司"}
    if any(name and name in blob for name in self_names):
        return {"flag": "self", "reason": "命中本企业或关联主体名称"}
    if any(word in blob for word in FREIGHT_WORDS):
        return {"flag": "freight_forwarder", "reason": "名称或页面含货代/物流词"}
    if "customs broker" in blob or "clearance" in blob:
        return {"flag": "customs_broker", "reason": "疑似报关行"}
    # 仅当页面明确自称工厂且没有批发/零售信号时才标同行
    buyer_signals = ("wholesale", "distributor", "distribute", "importer", "retail", "dealer", "supplier to")
    if any(word in blob for word in FACTORY_WORDS + tuple(keywords)) and not any(
        word in blob for word in buyer_signals
    ):
        if "china" in blob or "manufacturer" in blob:
            return {"flag": "peer_factory", "reason": "页面自称工厂/制造商且缺少买家信号"}
    return {"flag": "none", "reason": ""}
