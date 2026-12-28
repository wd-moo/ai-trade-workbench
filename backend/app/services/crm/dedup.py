"""线索与已有客户库的智能去重、非破坏性合并、四层过滤与状态标记引擎。

核心能力：
1. 三级主键去重：
   - 一级：标准化官网域名（去协议、www.、端口、路径、查询参数，转小写；排除公共免费邮箱域与聚合噪音域）
   - 二级：标准化邮箱（去空格、mailto:，转小写）
   - 三级：标准化公司名（剥离 Ltd/Limited/Inc/LLC/Co./Corp/GmbH/S.A./Pty 等公司后缀与标点空白）+ 国家/城市
2. 非破坏性智能合并：
   - 绝不覆盖人工改过的客户状态（stage/status/tier）、人工备注（notes）与跟进记录
   - 仅补全缺失字段（phone/email/address/city/country/website/contact_name/social_links）
   - 若新旧联系方式不同，追加至 extra_contacts，绝不覆盖主联系方式
   - 追加命中渠道至 sources（去重）；≥2 个数据源命中自动标记 multi_source_verified = True
   - 记录本次补全字段清单 enriched_fields
3. 四层过滤：
   - 第一层：黑名单/退订（suppression_entries）命中直接跳过，标记 suppressed_skipped
   - 第二层：平台/黄页/社交聚合/招聘噪音域名过滤（支持 settings.noise_filter_domains 自定义扩展）
   - 第三层：查询支持 hide_existing=true（仅看 new 新线索）及按 dedup_status / multi_source_verified 筛选
   - 第四层：无官网且无电话且无邮箱的记录自动标记 low_completeness = True
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from ...db import get_conn, row_to_dict
from ..export import safe_cell
from ..followups.suppression import PUBLIC_EMAIL_DOMAINS
from ..pipeline.channels import normalize_channel
from ..pipeline.safe_url import UnsafeURL, normalize_public_website

DEDUP_STATUSES = (
    "new",
    "merged_enriched",
    "duplicate_unchanged",
    "suppressed_skipped",
)

SOCIAL_HOSTS = frozenset(
    {
        "facebook.com",
        "fb.com",
        "instagram.com",
        "linkedin.com",
        "twitter.com",
        "x.com",
        "youtube.com",
        "tiktok.com",
        "pinterest.com",
    }
)

DEFAULT_NOISE_DOMAINS = frozenset(
    {
        # 跨境/电商平台
        "alibaba.com",
        "aliexpress.com",
        "1688.com",
        "taobao.com",
        "tmall.com",
        "made-in-china.com",
        "globalsources.com",
        "dhgate.com",
        "indiamart.com",
        "tradeindia.com",
        "ec21.com",
        "diytrade.com",
        "ebay.com",
        "etsy.com",
        "walmart.com",
        # 行业目录与评价聚合
        "thomasnet.com",
        "europages.com",
        "kompass.com",
        "yellowpages.com",
        "yelp.com",
        "tripadvisor.com",
        "bbb.org",
        "trustpilot.com",
        "dnb.com",
        "zoominfo.com",
        "crunchbase.com",
        # 搜索引擎与百科论坛
        "google.com",
        "bing.com",
        "duckduckgo.com",
        "yahoo.com",
        "wikipedia.org",
        "wikidata.org",
        "reddit.com",
        "quora.com",
        # 招聘平台
        "indeed.com",
        "glassdoor.com",
        "monster.com",
        "ziprecruiter.com",
        "seek.com.au",
        "stepstone.de",
        "reed.co.uk",
        "careerbuilder.com",
        "jooble.org",
        *SOCIAL_HOSTS,
    }
)

_NOISE_BRAND_PREFIXES = ("amazon.", "ebay.", "indeed.", "glassdoor.", "alibaba.", "aliexpress.", "yellowpages.", "yelp.", "linkedin.", "wikipedia.")

_CORP_SUFFIX_PATTERNS = re.compile(
    r"(?:\b(?:co\.?\s*,?\s*ltd\.?|limited|ltd\.?|incorporated|inc\.?|l\.l\.c\.?|llc|corp\.?|corporation|"
    r"company|co\.?|gmbh(?:\s*&\s*co\.?\s*kg)?|ag|kg|ohg|s\.a\.s\.?|sas|s\.a\.?|sa|s\.r\.l\.?|srl|"
    r"b\.v\.?|bv|n\.v\.?|nv|pty\.?|plc|llp|l\.p\.?|oy|ab|aps|a/s|sp\.?\s*z\s*o\.?o\.?|spzoo)\b|"
    r"有限责任公司|股份有限公司|有限公司|集团)$",
    flags=re.IGNORECASE,
)

_COUNTRY_ALIASES = {
    "us": "united states",
    "usa": "united states",
    "u.s.": "united states",
    "u.s.a.": "united states",
    "united states of america": "united states",
    "america": "united states",
    "美国": "united states",
    "uk": "united kingdom",
    "u.k.": "united kingdom",
    "great britain": "united kingdom",
    "britain": "united kingdom",
    "england": "united kingdom",
    "英国": "united kingdom",
    "de": "germany",
    "deutschland": "germany",
    "德国": "germany",
    "fr": "france",
    "法国": "france",
    "au": "australia",
    "澳大利亚": "australia",
    "澳洲": "australia",
    "ca": "canada",
    "加拿大": "canada",
    "it": "italy",
    "意大利": "italy",
    "es": "spain",
    "西班牙": "spain",
    "nl": "netherlands",
    "holland": "netherlands",
    "荷兰": "netherlands",
    "jp": "japan",
    "日本": "japan",
    "kr": "south korea",
    "korea": "south korea",
    "韩国": "south korea",
    "ae": "united arab emirates",
    "uae": "united arab emirates",
    "阿联酋": "united arab emirates",
    "br": "brazil",
    "巴西": "brazil",
    "mx": "mexico",
    "墨西哥": "mexico",
    "in": "india",
    "印度": "india",
    "za": "south africa",
    "南非": "south africa",
    "nz": "new zealand",
    "新西兰": "new zealand",
}


def normalize_dedup_domain(raw: Any) -> str:
    """一级去重键：标准化官网域名（去 http(s)://、www.、端口、路径、查询串，转小写）。"""
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    if "@" in text and "://" not in text:
        text = text.split("@", 1)[1].strip()
    if "://" not in text:
        text = "https://" + text
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""
    host = (parsed.hostname or "").strip().strip(".").lower()
    while host.startswith(("www.", "www1.", "www2.", "m.")):
        host = host.split(".", 1)[1]
    if not host or "." not in host or " " in host:
        return ""
    if host in PUBLIC_EMAIL_DOMAINS:
        return ""
    return host


def normalize_dedup_email(raw: Any) -> str:
    """二级去重键：标准化邮箱（去空格与 mailto:，转小写）。"""
    text = str(raw or "").strip().lower()
    if text.startswith("mailto:"):
        text = text[7:].split("?", 1)[0].strip()
    text = re.sub(r"\s+", "", text)
    if not text or "@" not in text or len(text) > 180:
        return ""
    if text[0] in {"=", "+", "-", "@", "＝", "＋", "－", "＠", "'"}:
        return ""
    local, _, domain = text.partition("@")
    if not local or not domain or "." not in domain:
        return ""
    return f"{local}@{domain.strip('.')}"


def normalize_dedup_phone(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    cleaned = re.sub(r"[^\d+()\-.\s]", "", text).strip()
    digits = re.sub(r"\D", "", cleaned)
    if len(digits) < 6 or len(digits) > 20:
        return ""
    return cleaned[:40]


def normalize_company_key(raw_name: Any) -> str:
    """三级去重键（公司名部分）：剥离常见公司法律后缀及标点空格并转小写。"""
    text = str(raw_name or "").strip().lower()
    if text.startswith("'"):
        text = text[1:].strip()
    if not text:
        return ""
    # 反复剥离末尾法律主体后缀（例如 "Acme Trading Co., Ltd."）
    for _ in range(4):
        trimmed = re.sub(r"[\s,.;:()\[\]\-_/&]+$", "", text)
        next_text = _CORP_SUFFIX_PATTERNS.sub("", trimmed).strip()
        next_text = re.sub(r"[\s,.;:()\[\]\-_/]+$", "", next_text)
        if next_text == text or not next_text:
            text = next_text or trimmed
            break
        text = next_text
    compact = re.sub(r"[^\w\u4e00-\u9fff]+", "", text, flags=re.UNICODE)
    return compact


def normalize_location_token(country: Any = "", city: Any = "") -> tuple[str, str]:
    c_raw = re.sub(r"\s+", " ", str(country or "").strip().lstrip("'")).lower()
    norm_country = _COUNTRY_ALIASES.get(c_raw, c_raw)
    norm_city = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(city or "").strip().lstrip("'").lower())
    return norm_country, norm_city


def _configured_noise_domains(extra_domains: list[str] | set[str] | None = None) -> set[str]:
    domains = set(DEFAULT_NOISE_DOMAINS)
    if extra_domains:
        for d in extra_domains:
            nd = normalize_dedup_domain(d)
            if nd:
                domains.add(nd)
    else:
        try:
            from ..settings_store import get_public_settings

            for d in get_public_settings().get("noise_filter_domains") or []:
                nd = normalize_dedup_domain(d)
                if nd:
                    domains.add(nd)
        except Exception:
            pass
    return domains


def is_social_domain(domain: str) -> bool:
    d = (domain or "").strip().lower()
    if not d:
        return False
    return any(d == host or d.endswith("." + host) for host in SOCIAL_HOSTS)


def is_noise_platform_domain(url_or_domain: Any, extra_noise_domains: list[str] | set[str] | None = None) -> bool:
    """四层过滤第 2 层：判断域名是否属于电商/黄页/社交聚合/百科/招聘等噪音平台。"""
    domain = normalize_dedup_domain(url_or_domain)
    if not domain:
        return False
    noise_set = _configured_noise_domains(extra_noise_domains)
    if any(domain == host or domain.endswith("." + host) for host in noise_set):
        return True
    if any(domain.startswith(prefix) or (f".{prefix}" in domain) for prefix in _NOISE_BRAND_PREFIXES):
        return True
    return False


def check_suppression_hit(
    *,
    profile_id: int | None,
    domain: str = "",
    emails: list[str] | None = None,
    workspace_id: str = "default",
) -> dict[str, Any] | None:
    """四层过滤第 1 层：匹配黑名单/退订抑制表（当前档案或全局共享）。"""
    clean_emails = {normalize_dedup_email(e) for e in (emails or []) if normalize_dedup_email(e)}
    clean_domains: set[str] = set()
    norm_dom = normalize_dedup_domain(domain)
    if norm_dom:
        clean_domains.add(norm_dom)
    for em in clean_emails:
        em_dom = em.split("@", 1)[1]
        if em_dom and em_dom not in PUBLIC_EMAIL_DOMAINS:
            clean_domains.add(em_dom)
    if not clean_emails and not clean_domains:
        return None

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM suppression_entries WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
    for row in rows:
        entry = row_to_dict(row) or {}
        shared = int(entry.get("shared") or 0) == 1 or entry.get("profile_id") in (None, "", 0)
        if not shared:
            if profile_id is None or int(entry.get("profile_id") or 0) != int(profile_id):
                continue
        m_type = str(entry.get("match_type") or "").lower()
        m_val = str(entry.get("match_value") or "").strip().lower()
        if m_type == "email" and m_val in clean_emails:
            return entry
        if m_type == "domain" and any(d == m_val or d.endswith("." + m_val) for d in clean_domains):
            return entry
    return None


def compute_low_completeness(
    *,
    website: Any = "",
    domain: Any = "",
    phone: Any = "",
    email: Any = "",
    contacts: list[dict[str, Any]] | None = None,
    extra_contacts: list[dict[str, Any]] | None = None,
) -> bool:
    """四层过滤第 4 层：无官网且无电话且无邮箱时标记 low_completeness = True。"""
    has_site = bool(normalize_dedup_domain(domain or website))
    has_phone = bool(normalize_dedup_phone(phone))
    has_email = bool(normalize_dedup_email(email))
    for c in contacts or []:
        if isinstance(c, dict):
            if normalize_dedup_email(c.get("email")):
                has_email = True
            if normalize_dedup_phone(c.get("phone")):
                has_phone = True
    for ec in extra_contacts or []:
        if isinstance(ec, dict):
            kind = str(ec.get("type") or "").lower()
            if kind == "email" and normalize_dedup_email(ec.get("value")):
                has_email = True
            elif kind == "phone" and normalize_dedup_phone(ec.get("value")):
                has_phone = True
            elif kind == "website" and normalize_dedup_domain(ec.get("value")):
                has_site = True
    return not (has_site or has_phone or has_email)


def filter_items_by_dedup_query(
    items: list[dict[str, Any]],
    *,
    hide_existing: bool = False,
    dedup_status: str | None = None,
    multi_source_verified: bool | None = None,
    low_completeness: bool | None = None,
) -> list[dict[str, Any]]:
    """四层过滤第 3 层：按去重状态、hide_existing、多源验证、完整度筛选结果列表。"""
    result = list(items)
    if hide_existing:
        result = [item for item in result if (item.get("dedup_status") or "new") == "new"]
    if dedup_status:
        wanted = dedup_status.strip().lower()
        if wanted == "multi_source_verified":
            result = [item for item in result if bool(item.get("multi_source_verified"))]
        else:
            result = [item for item in result if (item.get("dedup_status") or "new") == wanted]
    if multi_source_verified is not None:
        result = [item for item in result if bool(item.get("multi_source_verified")) is bool(multi_source_verified)]
    if low_completeness is not None:
        result = [item for item in result if bool(item.get("low_completeness")) is bool(low_completeness)]
    return result


def summarize_dedup_counts(items: list[dict[str, Any]], *, suppressed_skipped: int = 0, noise_filtered: int = 0) -> dict[str, int]:
    counts = {
        "new": 0,
        "merged_enriched": 0,
        "duplicate_unchanged": 0,
        "suppressed_skipped": int(suppressed_skipped),
        "multi_source_verified": 0,
        "low_completeness": 0,
        "noise_filtered": int(noise_filtered),
    }
    for item in items:
        st = str(item.get("dedup_status") or "new")
        if st in counts:
            counts[st] += 1
        if item.get("multi_source_verified"):
            counts["multi_source_verified"] += 1
        if item.get("low_completeness"):
            counts["low_completeness"] += 1
    return counts


def prepare_candidate(
    raw: dict[str, Any],
    *,
    default_channel: str = "unknown",
    extra_noise_domains: list[str] | set[str] | None = None,
) -> dict[str, Any]:
    """清洗并提取单条候选线索的三级主键、联系方式与噪音判定。"""
    raw_site = str(raw.get("website") or raw.get("url") or "").strip()
    raw_domain = str(raw.get("domain") or "").strip()
    social_links: list[str] = []
    for link in raw.get("social_links") or []:
        s = str(link or "").strip()
        if s and s not in social_links:
            social_links.append(s[:300])

    channel = normalize_channel(raw.get("acquisition_channel") or default_channel)
    if channel == "unknown" and default_channel:
        channel = normalize_channel(default_channel)
    source_tag = str(raw.get("acquisition_channel") or default_channel or channel).strip().lower() or channel

    phone = normalize_dedup_phone(raw.get("phone") or raw.get("phoneNumber") or raw.get("tel"))
    email = normalize_dedup_email(raw.get("email") or raw.get("contact_email"))
    address = str(raw.get("address") or "").strip()[:300]
    city = str(raw.get("city") or "").strip()[:100]
    country = str(raw.get("country") or "").strip()[:100]
    contact_name = str(raw.get("contact_name") or raw.get("contact") or raw.get("full_name") or "").strip()[:120]
    company_name = str(raw.get("company_name") or raw.get("name") or raw.get("title") or "").strip()[:200]
    rating = raw.get("rating")
    try:
        rating_val = round(float(rating), 2) if rating not in (None, "") else None
    except (TypeError, ValueError):
        rating_val = None

    candidate_dom = normalize_dedup_domain(raw_domain or raw_site)
    website = ""
    domain = ""
    noise_filtered = False

    if candidate_dom:
        if is_social_domain(candidate_dom):
            if raw_site and raw_site not in social_links:
                social_links.append(raw_site[:300])
            # 若来自地图/海关/名录且本身有公司名及电话/邮箱/地址，保留商家主体但清空聚合社交官网；若纯网页搜索噪音则直接过滤
            if channel in {"web_search", "duckduckgo", "bing", "google_search", "google_search_rpa"} and not (phone or email):
                noise_filtered = True
        elif is_noise_platform_domain(candidate_dom, extra_noise_domains):
            if channel in {"web_search", "duckduckgo", "bing", "google_search", "google_search_rpa"} or not (company_name and (phone or email)):
                noise_filtered = True
        else:
            try:
                website = normalize_public_website(raw_site or f"https://{candidate_dom}/")
                domain = normalize_dedup_domain(website)
            except (UnsafeURL, ValueError):
                website = ""
                domain = ""

    if not domain and email:
        em_dom = email.split("@", 1)[1]
        if em_dom not in PUBLIC_EMAIL_DOMAINS and not is_noise_platform_domain(em_dom, extra_noise_domains):
            domain = em_dom

    if not company_name and domain:
        company_name = domain

    low_comp = compute_low_completeness(website=website, domain=domain, phone=phone, email=email)
    return {
        "company_name": company_name,
        "company_key": normalize_company_key(company_name),
        "website": website,
        "domain": domain,
        "email": email,
        "phone": phone,
        "address": address,
        "city": city,
        "country": country,
        "contact_name": contact_name,
        "rating": rating_val,
        "social_links": social_links,
        "acquisition_channel": channel,
        "source_tag": source_tag,
        "source_type": str(raw.get("source_type") or channel or "manual"),
        "source_name": str(raw.get("source_name") or raw.get("source_label") or ""),
        "product_keywords": str(raw.get("product_keywords") or ""),
        "notes": str(raw.get("notes") or "").strip()[:500],
        "noise_filtered": noise_filtered,
        "low_completeness": low_comp,
    }


def _locations_compatible(cand_country: str, cand_city: str, rec_country: str, rec_city: str) -> bool:
    c1, city1 = normalize_location_token(cand_country, cand_city)
    c2, city2 = normalize_location_token(rec_country, rec_city)
    if c1 and c2 and c1 != c2:
        return False
    if not c1 and not c2 and city1 and city2 and city1 != city2:
        return False
    return True


def _record_emails(record: dict[str, Any]) -> set[str]:
    emails: set[str] = set()
    if record.get("email"):
        em = normalize_dedup_email(record.get("email"))
        if em:
            emails.add(em)
    for c in record.get("contacts") or []:
        if isinstance(c, dict):
            em = normalize_dedup_email(c.get("email"))
            if em:
                emails.add(em)
    for ec in record.get("extra_contacts") or []:
        if isinstance(ec, dict) and str(ec.get("type") or "").lower() == "email":
            em = normalize_dedup_email(ec.get("value"))
            if em:
                emails.add(em)
    return emails


def find_matching_record(
    candidate: dict[str, Any],
    records: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str]:
    """按三级主键依次匹配既有记录，返回 (命中记录, 命中级别 'domain'|'email'|'company_location'|'')。"""
    c_dom = candidate.get("domain") or ""
    c_email = candidate.get("email") or ""
    c_key = candidate.get("company_key") or ""

    if c_dom:
        for rec in records:
            r_dom = normalize_dedup_domain(rec.get("domain") or rec.get("website"))
            if r_dom and r_dom == c_dom:
                return rec, "domain"

    if c_email:
        for rec in records:
            if c_email in _record_emails(rec):
                return rec, "email"

    if c_key:
        for rec in records:
            r_key = normalize_company_key(rec.get("company_name") or "")
            if r_key and r_key == c_key:
                if _locations_compatible(
                    candidate.get("country") or "",
                    candidate.get("city") or "",
                    rec.get("country") or "",
                    rec.get("city") or "",
                ):
                    return rec, "company_location"

    return None, ""


def build_nondestructive_merge_patch(
    existing: dict[str, Any],
    candidate: dict[str, Any],
    *,
    is_customer: bool = False,
) -> tuple[dict[str, Any], list[str], str]:
    """计算非破坏性合并补丁。

    绝不修改已有 stage / status / tier / 人工 notes；
    缺失字段直接补全；不同的新联系方式追加至 extra_contacts；追加命中来源至 sources。
    返回：(update_fields, enriched_fields, dedup_status)
    """
    patch: dict[str, Any] = {}
    enriched: list[str] = []
    source_tag = candidate.get("source_tag") or candidate.get("acquisition_channel") or "unknown"

    extra_contacts: list[dict[str, Any]] = [
        dict(x) for x in (existing.get("extra_contacts") or []) if isinstance(x, dict)
    ]
    existing_extra_keys = {
        (str(x.get("type") or "").lower(), str(x.get("value") or "").strip().lower())
        for x in extra_contacts
    }

    def _add_extra(kind: str, val: str) -> None:
        if not val:
            return
        k = (kind.lower(), val.strip().lower())
        if k in existing_extra_keys:
            return
        existing_extra_keys.add(k)
        extra_contacts.append({"type": kind, "value": val.strip(), "source": source_tag})
        if "extra_contacts" not in enriched:
            enriched.append("extra_contacts")

    # 1. 官网与域名
    ex_site = str(existing.get("website") or "").strip()
    ex_dom = normalize_dedup_domain(existing.get("domain") or ex_site)
    cand_site = candidate.get("website") or ""
    cand_dom = candidate.get("domain") or ""
    if not ex_site and cand_site:
        patch["website"] = cand_site
        enriched.append("website")
    elif ex_site and cand_site and ex_dom and cand_dom and ex_dom != cand_dom:
        _add_extra("website", cand_site)
    if not ex_dom and cand_dom:
        patch["domain"] = cand_dom
        if "website" not in enriched and "domain" not in enriched:
            enriched.append("domain")

    # 2. 邮箱（客户表有主 email 列；线索表既有 contacts 子表也可带扩展联系方式）
    cand_email = candidate.get("email") or ""
    ex_emails = _record_emails(existing)
    if is_customer:
        ex_primary_email = str(existing.get("email") or "").strip()
        if not ex_primary_email and cand_email:
            patch["email"] = cand_email
            enriched.append("email")
        elif cand_email and cand_email not in ex_emails:
            _add_extra("email", cand_email)
    else:
        if cand_email and cand_email not in ex_emails:
            if not ex_emails:
                patch["_new_primary_email"] = cand_email
                enriched.append("email")
            else:
                _add_extra("email", cand_email)

    # 3. 电话
    ex_phone = normalize_dedup_phone(existing.get("phone"))
    cand_phone = candidate.get("phone") or ""
    if not ex_phone and cand_phone:
        patch["phone"] = cand_phone
        enriched.append("phone")
    elif ex_phone and cand_phone and re.sub(r"\D", "", ex_phone) != re.sub(r"\D", "", cand_phone):
        _add_extra("phone", cand_phone)

    # 4. 地址 / 城市 / 国家 / 联系人 / 评分
    for field_name, max_len in (("address", 300), ("city", 100), ("country", 100), ("contact_name", 120)):
        ex_val = str(existing.get(field_name) or "").strip()
        cand_val = str(candidate.get(field_name) or "").strip()[:max_len]
        if not ex_val and cand_val:
            patch[field_name] = cand_val
            enriched.append(field_name)
        elif field_name == "contact_name" and ex_val and cand_val and ex_val.lower() != cand_val.lower():
            _add_extra("contact", cand_val)

    if not is_customer and existing.get("rating") is None and candidate.get("rating") is not None:
        patch["rating"] = candidate["rating"]
        enriched.append("rating")

    # 5. 社交链接
    ex_socials = [str(s).strip() for s in (existing.get("social_links") or []) if str(s).strip()]
    cand_socials = [str(s).strip() for s in (candidate.get("social_links") or []) if str(s).strip()]
    merged_socials = list(ex_socials)
    added_social = False
    for s in cand_socials:
        if s not in merged_socials:
            merged_socials.append(s)
            added_social = True
    if added_social:
        patch["social_links"] = merged_socials
        enriched.append("social_links")

    if "extra_contacts" in enriched:
        patch["extra_contacts"] = extra_contacts

    # 6. 来源列表与多源交叉验证
    sources: list[str] = [str(s).strip() for s in (existing.get("sources") or []) if str(s).strip()]
    ex_ch = str(existing.get("acquisition_channel") or "").strip()
    if ex_ch and ex_ch != "unknown" and ex_ch not in sources:
        sources.append(ex_ch)
    if source_tag and source_tag != "unknown" and source_tag not in sources:
        sources.append(source_tag)
    patch["sources"] = sources
    multi_verified = len(sources) >= 2 or bool(existing.get("multi_source_verified"))
    patch["multi_source_verified"] = 1 if multi_verified else 0
    if not is_customer and multi_verified:
        patch["cross_verified"] = 1

    # 7. 重新评估完整度标记
    merged_view = {**existing, **patch, "extra_contacts": extra_contacts}
    new_emails_contacts = list(existing.get("contacts") or [])
    if patch.get("_new_primary_email"):
        new_emails_contacts.append({"email": patch["_new_primary_email"]})
    low_comp = compute_low_completeness(
        website=merged_view.get("website"),
        domain=merged_view.get("domain"),
        phone=merged_view.get("phone"),
        email=merged_view.get("email"),
        contacts=new_emails_contacts,
        extra_contacts=extra_contacts,
    )
    patch["low_completeness"] = 1 if low_comp else 0

    dedup_status = "merged_enriched" if enriched else "duplicate_unchanged"
    patch["dedup_status"] = dedup_status
    patch["enriched_fields"] = enriched
    return patch, enriched, dedup_status
