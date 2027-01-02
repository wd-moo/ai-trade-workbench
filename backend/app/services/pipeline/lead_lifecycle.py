"""线索池 V2 统一四阶段清洗深挖（clean-and-enrich）与勾选转入 CRM（promote）服务。

红线约束：
- 零自动外发：auto_send=False，requires_human_gate=True，绝不触发任何邮件或消息外发。
- 无 LLM API Key 时提供确定性规则回退，绝不崩溃或伪造外发。
- 转入 CRM 必须显式传入非空 lead_ids，禁止无选择全量盲推。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

from bs4 import BeautifulSoup

from ...timeutil import now_iso
from ..crm.dedup import (
    SOCIAL_HOSTS,
    build_nondestructive_merge_patch,
    check_suppression_hit,
    compute_low_completeness,
    find_matching_record,
    prepare_candidate,
)
from ..crm.store import (
    add_activity,
    find_customer_by_domain,
    get_customer,
    insert_customer,
    list_customers,
    update_customer,
)
from ..followups.suppression import apply_suppression_for_lead
from ..profile_links import merge_profile_ids, safe_optional_profile_id
from ..profiles import get_profile
from . import crawl as crawl_mod
from . import runner as runner_mod
from .fetch import fetch_url as _default_fetch_url
from .filters import classify_lead
from .llm import research_prompt
from .roles import ADDRESS_CHINA, PHONE_CHINA, classify_role
from .scoring import research_and_score
from .store import (
    get_lead,
    infer_country,
    list_contacts,
    list_leads,
    replace_contacts,
    save_research,
    update_lead,
)
from .textutil import normalize_domain
from .veto import apply_final_veto

logger = logging.getLogger(__name__)

FetchFn = Callable[[str], dict]

LEGAL_AI_DEEP_MODULES = (
    "crawl_products",
    "decision_contacts",
    "peer_review",
    "buying_signals",
    "tier_pitch",
)
IMPLEMENTED_AI_DEEP_MODULES = (
    "crawl_products",
    "decision_contacts",
    "peer_review",
    "tier_pitch",
)

VALID_LIFECYCLE_STATUSES = ("raw", "cleaning", "needs_review", "ready", "promoted", "rejected")
VALID_AI_REVIEW_DECISIONS = ("pass", "suspected_competitor", "needs_human_review")
DEFAULT_PROMOTABLE_LIFECYCLES = frozenset({"ready", "needs_review"})

_PHONE_EXTRACT_RE = re.compile(r"\+?\d[\d\s().\-]{7,18}\d")
_DATE_LIKE_RE = re.compile(r"^(?:19|20)\d{2}[\-/.]\d{1,2}[\-/.]\d{1,2}$")
_RFC2606_TEST_SUFFIXES = (".test", ".example", ".invalid", ".localhost")
_FREE_MAIL_DOMAINS = frozenset(
    {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "qq.com", "163.com", "126.com"}
)


def _is_reserved_test_domain(domain: str) -> bool:
    host = (domain or "").strip().lower()
    if not host:
        return False
    return any(host == s.lstrip(".") or host.endswith(s) for s in _RFC2606_TEST_SUFFIXES if s != ".localhost")


def _is_reserved_test_email(email: str) -> bool:
    if "@" not in email:
        return False
    host = email.rsplit("@", 1)[-1].strip().lower()
    return any(host == s.lstrip(".") or host.endswith(s) for s in _RFC2606_TEST_SUFFIXES)


def _extract_social_links(html: str, existing: list[str] | None = None) -> list[str]:
    merged: list[str] = [str(s).strip() for s in (existing or []) if str(s).strip()]
    if not html:
        return merged
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("a", href=True):
        href = str(tag.get("href") or "").strip()
        if not href.startswith(("http://", "https://")):
            continue
        dom = normalize_domain(href)
        if any(dom == h or dom.endswith("." + h) for h in SOCIAL_HOSTS):
            if href not in merged:
                merged.append(href)
                if len(merged) >= 12:
                    break
    return merged


def _extract_phone_from_text(text: str, html: str = "") -> str:
    if html:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.find_all("a", href=True):
            href = str(tag.get("href") or "").strip()
            if href.lower().startswith("tel:"):
                tel_val = re.sub(r"\s+", " ", href[4:]).strip()
                if 7 <= len(re.sub(r"\D", "", tel_val)) <= 15:
                    return tel_val[:40]
    if not text:
        return ""
    for match in _PHONE_EXTRACT_RE.finditer(text[:8000]):
        cand = re.sub(r"\s+", " ", match.group(0)).strip(" .-\t\r\n")
        if _DATE_LIKE_RE.match(cand):
            continue
        digits = re.sub(r"\D", "", cand)
        if 8 <= len(digits) <= 15:
            return cand[:40]
    return ""


def normalize_ai_deep_modules(modules: list[str] | None) -> list[str] | None:
    if modules is None:
        return None
    if not isinstance(modules, (list, tuple)):
        raise ValueError("modules 必须是字符串列表")
    cleaned: list[str] = []
    for raw in modules:
        name = str(raw or "").strip()
        if not name:
            continue
        if name not in LEGAL_AI_DEEP_MODULES:
            raise ValueError(f"未知 AI 深度挖掘模块：{name}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def _ai_deep_module_report(modules: list[str] | None) -> tuple[list[str], list[str]]:
    if modules is None:
        executed = list(IMPLEMENTED_AI_DEEP_MODULES)
        skipped = [name for name in LEGAL_AI_DEEP_MODULES if name not in executed]
        return executed, skipped
    executed = [name for name in modules if name in IMPLEMENTED_AI_DEEP_MODULES]
    skipped = [name for name in LEGAL_AI_DEEP_MODULES if name not in executed]
    for name in modules:
        if name not in executed and name not in skipped:
            skipped.append(name)
    return executed, skipped


def _resolve_lead_profile(lead: dict[str, Any], explicit_profile_id: int | None) -> dict[str, Any]:
    for cand_pid in (
        explicit_profile_id,
        lead.get("profile_id"),
        (lead.get("profile_ids") or [None])[0],
        runner_mod.current_profile_id(),
    ):
        pid = safe_optional_profile_id(cand_pid)
        if pid:
            prof = get_profile(pid)
            if prof is not None:
                return prof
    return {}


def clean_and_enrich_leads(
    lead_ids: list[int] | None = None,
    *,
    profile_id: int | None = None,
    fetch_fn: FetchFn | None = None,
    check_mx: bool = True,
    enable_ai_deep: bool = False,
    target_lifecycles: set[str] | None = None,
    workspace_id: str = "default",
    modules: list[str] | None = None,
) -> dict[str, Any]:
    """对选中线索（为空时默认处理全部 raw 未清洗线索）执行清洗与分级。

    V2.1 默认 enable_ai_deep=False：只做规则去重 + 邮箱格式/MX/退订检查 + 确定性规则分级，零 LLM 调用；
    仅当显式 enable_ai_deep=True（或调用 ai_deep_enrich_leads）时才调用大模型做 AI 深度挖掘与 AI 同行审核。
    """
    explicit_pid = safe_optional_profile_id(profile_id)
    if explicit_pid is not None and get_profile(explicit_pid) is None:
        raise LookupError("档案不存在")

    selected_modules = normalize_ai_deep_modules(modules) if enable_ai_deep else None
    executed_modules, skipped_modules = (
        _ai_deep_module_report(selected_modules) if enable_ai_deep else ([], [])
    )
    # modules is None keeps today's full deep-enrich behavior. A provided list skips unselected LLM/deep stages.
    run_full_deep = selected_modules is None
    run_crawl_products = run_full_deep or ("crawl_products" in (selected_modules or []))
    run_peer_review = run_full_deep or ("peer_review" in (selected_modules or []))
    run_tier_pitch = run_full_deep or ("tier_pitch" in (selected_modules or []))

    skipped_promoted: list[int] = []
    missing_ids: list[int] = []
    targets: list[dict[str, Any]] = []

    if lead_ids:
        seen_ids: list[int] = []
        for raw_id in lead_ids:
            lid = int(raw_id)
            if lid not in seen_ids:
                seen_ids.append(lid)
        for lid in seen_ids:
            lead = get_lead(lid)
            if lead is None:
                missing_ids.append(lid)
                continue
            if (lead.get("lifecycle_status") or "raw") == "promoted":
                skipped_promoted.append(lid)
                continue
            targets.append(lead)
        if not targets and missing_ids and not skipped_promoted:
            raise LookupError("未找到指定线索")
    else:
        wanted_lcs = target_lifecycles or {"raw"}
        pool = list_leads(explicit_pid, workspace_id=workspace_id)
        targets = [item for item in pool if (item.get("lifecycle_status") or "raw") in wanted_lcs]

    eff_fetch = fetch_fn
    if eff_fetch is None and runner_mod.fetch_url is not _default_fetch_url:
        eff_fetch = runner_mod.fetch_url

    allow_llm = bool(enable_ai_deep and runner_mod.llm_available())
    llm_calls = 0
    dedup_merged_count = 0

    target_id_set = {int(x["id"]) for x in targets}
    canonical_pool: list[dict[str, Any]] = [
        item
        for item in list_leads(None, workspace_id=workspace_id)
        if int(item["id"]) not in target_id_set and (item.get("lifecycle_status") or "raw") != "rejected"
    ]

    cleaned_items: list[dict[str, Any]] = []
    counts = {"ready": 0, "needs_review": 0, "rejected": 0}

    for initial_lead in targets:
        lid = int(initial_lead["id"])
        # ---------- 规则去重（同域名 / 邮箱 / 归一化公司名合并去重） ----------
        init_contacts = list_contacts(lid)
        init_email = next((str(c.get("email") or "").strip() for c in init_contacts if str(c.get("email") or "").strip()), "")
        cand_for_dedup = prepare_candidate(
            {
                "company_name": initial_lead.get("company_name") or "",
                "website": initial_lead.get("website") or "",
                "domain": initial_lead.get("domain") or "",
                "email": init_email,
                "phone": initial_lead.get("phone") or "",
                "city": initial_lead.get("city") or "",
                "country": initial_lead.get("country") or "",
                "address": initial_lead.get("address") or "",
                "contact_name": initial_lead.get("contact_name") or "",
                "social_links": initial_lead.get("social_links") or [],
                "acquisition_channel": initial_lead.get("acquisition_channel") or "web_search",
            },
            default_channel=str(initial_lead.get("acquisition_channel") or "web_search"),
        )
        dup_target, _ = find_matching_record(cand_for_dedup, canonical_pool)
        if dup_target is not None and int(dup_target["id"]) != lid:
            merge_patch, _, _ = build_nondestructive_merge_patch(dup_target, cand_for_dedup, is_customer=False)
            merge_patch.pop("_new_primary_email", None)
            merge_patch["add_profile_ids"] = merge_profile_ids(
                initial_lead.get("profile_id"),
                initial_lead.get("profile_ids"),
            )
            refreshed_canon = update_lead(int(dup_target["id"]), **merge_patch)
            canonical_pool = [
                refreshed_canon if int(x["id"]) == int(refreshed_canon["id"]) else x for x in canonical_pool
            ]
            dup_reason = f"规则去重：与线索 #{dup_target['id']} 重复并已合并字段"
            rejected_dup = update_lead(
                lid,
                lifecycle_status="rejected",
                tier="excluded",
                tier_auto="excluded",
                exclusion_flag="duplicate",
                exclusion_reason=dup_reason,
                veto_reason=dup_reason,
                dedup_status="duplicate_unchanged",
                status="excluded",
                pipeline_status="completed",
                clean_stage={
                    "completed_stages": ["rule_dedup"],
                    "lifecycle_status": "rejected",
                    "duplicate_of": int(dup_target["id"]),
                    "ai_deep_enabled": bool(enable_ai_deep),
                    "requires_human_gate": True,
                    "auto_send": False,
                },
            )
            dedup_merged_count += 1
            counts["rejected"] = counts.get("rejected", 0) + 1
            cleaned_items.append(rejected_dup)
            continue

        lead = update_lead(lid, lifecycle_status="cleaning")
        profile = _resolve_lead_profile(lead, explicit_pid)

        # ---------- (a) AI 深度挖掘补全 ----------
        website = str(lead.get("website") or "").strip()
        lead_domain = normalize_domain(website or lead.get("domain") or "")
        crawled: dict[str, Any] = {
            "ok": False,
            "error": "",
            "blocked": False,
            "emails": [],
            "email_sources": {},
            "title": "",
            "excerpt": "",
            "text": "",
            "description": "",
            "url": website,
            "pages": [],
            "html": "",
        }
        offline_dns_fallback = False
        if website:
            if eff_fetch is None and _is_reserved_test_domain(lead_domain):
                offline_dns_fallback = True
            else:
                # Unselected crawl_products still keeps a homepage fetch so rule cleaning can extract emails.
                crawled = crawl_mod.crawl_site(
                    website,
                    fetch=eff_fetch,
                    delay_seconds=0.0 if eff_fetch is not None else None,
                    max_pages=crawl_mod.MAX_PAGES if run_crawl_products or not enable_ai_deep else 1,
                )
                err_msg = str(crawled.get("error") or "")
                if (
                    not crawled.get("ok")
                    and not crawled.get("blocked")
                    and eff_fetch is None
                    and ("无法解析该公网主机名" in err_msg or "Network is unreachable" in err_msg)
                ):
                    offline_dns_fallback = True

        title = str(crawled.get("title") or lead.get("website_title") or "").strip()
        excerpt = str(
            crawled.get("excerpt")
            or lead.get("website_excerpt")
            or lead.get("notes")
            or lead.get("product_keywords")
            or ""
        ).strip()
        raw_html = str(crawled.get("html") or "")
        html_body_text = BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True)[:6000] if raw_html else ""
        merged_text = " ".join(
            part for part in (str(crawled.get("text") or "").strip(), html_body_text, excerpt) if part
        ).strip()[:8000]
        pages = list(crawled.get("pages") or lead.get("pages") or [])

        existing_contacts = list_contacts(lid)
        existing_emails = [
            str(c.get("email") or "").strip()
            for c in existing_contacts
            if str(c.get("email") or "").strip()
        ]
        crawled_emails = [str(e).strip() for e in (crawled.get("emails") or []) if str(e).strip()]
        all_discovered_emails: list[str] = []
        for em in crawled_emails + existing_emails:
            if em and em.lower() not in {x.lower() for x in all_discovered_emails}:
                all_discovered_emails.append(em)

        enriched_fields: list[str] = list(lead.get("enriched_fields") or [])
        phone = str(lead.get("phone") or "").strip()
        if not phone:
            extracted_phone = _extract_phone_from_text(merged_text, raw_html)
            if extracted_phone:
                phone = extracted_phone
                if "phone" not in enriched_fields:
                    enriched_fields.append("phone")

        country = str(lead.get("country") or "").strip()
        if not country and lead_domain:
            inferred_c = infer_country(lead_domain)
            if inferred_c:
                country = inferred_c
                if "country" not in enriched_fields:
                    enriched_fields.append("country")

        socials = _extract_social_links(str(crawled.get("html") or ""), lead.get("social_links"))
        if len(socials) > len(lead.get("social_links") or []) and "social_links" not in enriched_fields:
            enriched_fields.append("social_links")
        if crawled_emails and not existing_emails and "email" not in enriched_fields:
            enriched_fields.append("email")

        enrich_engine = "deterministic_fallback"
        ai_business_focus = ""
        if allow_llm and run_crawl_products:
            try:
                enrich_prompt = (
                    "根据企业公开信息提取主营业务一句话摘要（不超过80字），不要编造联系方式。返回 JSON：{\"business_focus\": \"...\"}\n"
                    f"公司：{lead.get('company_name')}\n官网：{website}\n标题：{title}\n摘要：{excerpt[:400]}"
                )
                llm_calls += 1
                llm_enrich = runner_mod.complete_json(enrich_prompt)
                if isinstance(llm_enrich, dict) and llm_enrich.get("business_focus"):
                    ai_business_focus = str(llm_enrich["business_focus"]).strip()[:200]
                    enrich_engine = "api_ai"
            except Exception as exc:
                logger.warning("深度挖掘模型调用失败，回退确定性引擎 lead=%s err=%s", lid, exc)

        enrichment_payload: dict[str, Any] = {
            "company_name": lead.get("company_name"),
            "domain": lead_domain,
            "website": website,
            "website_title": title,
            "website_excerpt": excerpt[:600],
            "business_focus": ai_business_focus or (title or excerpt[:160] or str(lead.get("company_name") or "")),
            "discovered_emails": all_discovered_emails,
            "phone": phone,
            "country": country,
            "social_links": socials,
            "pages_crawled": len([p for p in pages if p.get("status") == "ok"]),
            "crawl_ok": bool(crawled.get("ok")),
            "crawl_mode": (
                "crawled"
                if crawled.get("ok")
                else ("offline_metadata_fallback" if offline_dns_fallback else ("no_website" if not website else "crawl_failed"))
            ),
            "enriched_fields": enriched_fields,
            "engine": enrich_engine,
        }
        stage_a = {
            "status": "completed",
            "engine": enrich_engine,
            "discovered_email_count": len(all_discovered_emails),
            "phone_present": bool(phone),
            "social_count": len(socials),
            "pages_crawled": enrichment_payload["pages_crawled"],
            "enriched_fields": enriched_fields,
        }

        # ---------- (b) 邮箱与合规清洗 ----------
        email_sources = crawled.get("email_sources") or {}
        same_dom_emails = [
            em
            for em in all_discovered_emails
            if lead_domain and (em.lower().endswith("@" + lead_domain) or em.split("@")[-1].lower().endswith("." + lead_domain))
        ]
        chosen_emails = same_dom_emails or [
            em for em in all_discovered_emails if em.split("@")[-1].lower() not in _FREE_MAIL_DOMAINS
        ] or all_discovered_emails

        verified_contacts: list[dict[str, Any]] = []
        for em in chosen_emails:
            eff_mx = False if _is_reserved_test_email(em) else check_mx
            v_item = runner_mod.verify_email(
                em,
                check_mx=eff_mx,
                website=website,
                source_url=email_sources.get(em) or crawled.get("url") or website,
            )
            em_dom = em.split("@", 1)[-1].lower() if "@" in em else ""
            if lead_domain and em_dom and em_dom != lead_domain and not em_dom.endswith("." + lead_domain):
                if v_item.get("verify_status") != "do_not_send":
                    v_item["verify_status"] = "caution"
                v_item["reason"] = (v_item.get("reason") or "") + "；邮箱域名与官网不一致，需人工核对"
            verified_contacts.append(v_item)

        verified_contacts.sort(
            key=lambda item: (
                0 if item.get("role_type") == "purchasing" else 1,
                0 if lead_domain and str(item.get("email") or "").lower().endswith("@" + lead_domain) else 1,
                0 if item.get("role_type") == "personal" else 1,
            )
        )
        if verified_contacts:
            saved_contacts = replace_contacts(lid, verified_contacts)
        elif not existing_contacts:
            saved_contacts = replace_contacts(
                lid,
                [
                    {
                        "email": None,
                        "syntax_ok": 0,
                        "mx_status": "unchecked",
                        "is_generic": 0,
                        "verify_status": "not_found",
                        "reason": "公开渠道暂未发现可提取邮箱",
                    }
                ],
            )
        else:
            saved_contacts = existing_contacts

        sup_hit = check_suppression_hit(
            profile_id=lead.get("profile_id"),
            domain=lead_domain,
            emails=all_discovered_emails,
            workspace_id=workspace_id,
        )
        is_suppressed = bool(sup_hit is not None or apply_suppression_for_lead(lid))

        explicit_fetch_failed = bool(website and not crawled.get("ok") and not offline_dns_fallback)
        ok_pages_for_classify = [p for p in pages if p.get("status") in {None, "ok"}]
        classify_input = {
            **lead,
            "website": website,
            "domain": lead_domain,
            "title": title,
            "excerpt": excerpt,
            "text": merged_text,
            "html": crawled.get("html") or "",
            "pages": ok_pages_for_classify,
            "status_code": crawled.get("status_code"),
            "fetch_failed": explicit_fetch_failed and not ok_pages_for_classify,
        }
        classified = classify_lead(classify_input, profile)
        if crawled.get("blocked") and classified.get("flag") in {None, "", "none"}:
            # 遇到站点反爬 403/验证码：不绕过、不盲杀为死链，转人工复核
            compliance_blocked_for_review = True
        else:
            compliance_blocked_for_review = False

        flag = str(classified.get("flag") or "none")
        exclusion_reason = str(classified.get("reason") or "")
        hard_compliance_veto = bool(is_suppressed or classified.get("veto"))
        if is_suppressed and flag in {"none", ""}:
            flag = "suppressed"
            exclusion_reason = "命中黑名单或退订抑制表"

        usable_emails = [
            c for c in saved_contacts if c.get("email") and c.get("verify_status") != "do_not_send"
        ]
        stage_b = {
            "status": "rejected" if hard_compliance_veto else "passed",
            "suppressed": is_suppressed,
            "site_status": classified.get("site_status") or ("alive" if not explicit_fetch_failed else "dead"),
            "source_type": classified.get("source_type") or "company",
            "exclusion_flag": flag,
            "exclusion_reason": exclusion_reason,
            "email_total": len([c for c in saved_contacts if c.get("email")]),
            "usable_email_count": len(usable_emails),
            "deliverability_tiers": [c.get("deliverability_tier") for c in saved_contacts if c.get("email")],
        }

        # ---------- (c) AI 疑似同行初审（仅 ambiguous → needs_review） ----------
        role = classify_role(
            {
                **lead,
                "website": website,
                "domain": lead_domain,
                "country": country,
                "website_title": title,
                "website_excerpt": excerpt,
                "text": merged_text,
            },
            profile,
            ok_pages_for_classify,
        )
        supply_n = int(role.get("supply_score") or 0)
        demand_n = int(role.get("demand_score") or 0)
        blob_all = " ".join(
            [
                str(lead.get("company_name") or ""),
                title,
                excerpt,
                merged_text,
                country,
                str(lead.get("address") or ""),
                phone,
            ]
        ).lower()
        has_supplier_country_signal = bool(
            role.get("in_supplier_country")
            or PHONE_CHINA.search(blob_all)
            or any(sig in blob_all for sig in ADDRESS_CHINA)
        )
        oem_buyer = any(
            phrase in blob_all
            for phrase in ("brands we carry", "where to buy", "retail partners", "our brands")
        )

        definite_competitor = bool(
            role.get("business_role") == "peer_confirmed"
            or (
                supply_n >= 2
                and demand_n == 0
                and (has_supplier_country_signal or supply_n >= 3)
                and not oem_buyer
            )
        )
        ambiguous_competitor = bool(
            not definite_competitor
            and (
                role.get("business_role") == "peer_suspected"
                or (supply_n >= 1 and demand_n >= 1)
            )
        )

        review_engine = "deterministic_fallback"
        if not hard_compliance_veto and allow_llm and run_peer_review:
            try:
                peer_prompt = (
                    "判断该企业对我们而言是目标海外采购商(pass)、明确同行制造商(suspected_competitor)、"
                    "还是兼具制造与经销信号需人工复核的模糊对象(needs_human_review)。"
                    "返回 JSON：{\"decision\": \"pass|suspected_competitor|needs_human_review\", \"reason\": \"...\"}\n"
                    f"我方品类：{profile.get('name') or ''}\n"
                    f"目标公司：{lead.get('company_name')} ({website})\n"
                    f"文本摘要：{excerpt[:500]}"
                )
                llm_calls += 1
                model_peer = runner_mod.complete_json(peer_prompt)
                m_dec = str((model_peer or {}).get("decision") or "").strip().lower()
                if m_dec in VALID_AI_REVIEW_DECISIONS:
                    review_engine = "api_ai"
                    if m_dec == "suspected_competitor" and demand_n == 0:
                        definite_competitor = True
                        ambiguous_competitor = False
                    elif m_dec == "needs_human_review" and not definite_competitor:
                        ambiguous_competitor = True
                    if model_peer.get("reason"):
                        role["role_reason"] = str(model_peer["reason"]).strip()[:240]
            except Exception as exc:
                logger.warning("同行初审模型调用失败，回退确定性引擎 lead=%s err=%s", lid, exc)

        peer_review_status = ""
        ai_review_decision: str | None
        lifecycle_status: str

        if hard_compliance_veto:
            lifecycle_status = "rejected"
            if definite_competitor or ambiguous_competitor or classified.get("source_type") == "platform":
                ai_review_decision = "suspected_competitor"
            else:
                ai_review_decision = None
        elif definite_competitor:
            ai_review_decision = "suspected_competitor"
            lifecycle_status = "rejected"
            role["business_role"] = "peer_confirmed"
            peer_review_status = "confirmed_peer"
            if flag in {"none", ""}:
                flag = "peer_confirmed"
                exclusion_reason = str(role.get("role_reason") or "高置信同行制造商，已自动过滤")
        elif ambiguous_competitor or compliance_blocked_for_review:
            ai_review_decision = "needs_human_review"
            lifecycle_status = "needs_review"
            if ambiguous_competitor:
                role["business_role"] = "peer_suspected"
                peer_review_status = "pending"
                if flag in {"none", ""}:
                    exclusion_reason = str(role.get("role_reason") or "疑似同行（信号模糊），待人工复核")
            elif compliance_blocked_for_review:
                exclusion_reason = "目标站点存在访问挑战，未绕过验证，转人工复核"
        else:
            ai_review_decision = "pass"
            lifecycle_status = "ready"

        stage_c = {
            "status": "completed",
            "engine": review_engine,
            "business_role": role.get("business_role"),
            "role_confidence": role.get("role_confidence"),
            "demand_score": demand_n,
            "supply_score": supply_n,
            "ai_review_decision": ai_review_decision,
            "ambiguous_only_to_review": True,
            "reason": role.get("role_reason") or exclusion_reason,
        }

        # ---------- (d) AI 背调与分级 ----------
        lead_for_scoring = {
            **lead,
            "website": website,
            "domain": lead_domain,
            "country": country,
            "phone": phone,
            "exclusion_flag": flag if lifecycle_status == "rejected" else "none",
            "exclusion_reason": exclusion_reason,
            "business_role": role.get("business_role"),
            "site_status": stage_b["site_status"],
            "source_type": stage_b["source_type"],
        }
        page_for_scoring = {
            "url": crawled.get("url") or website or (f"https://{lead_domain}/" if lead_domain else ""),
            "title": title or str(lead.get("company_name") or ""),
            "description": str(crawled.get("description") or excerpt or ""),
            "excerpt": excerpt,
            "text": merged_text,
        }
        research = research_and_score(lead_for_scoring, profile, page_for_scoring)
        research_engine = "deterministic_fallback"
        if allow_llm and run_tier_pitch:
            try:
                llm_calls += 1
                model_res = runner_mod.complete_json(research_prompt(lead_for_scoring, profile, page_for_scoring))
                research = runner_mod._merge_research(research, model_res, page_for_scoring)
                research_engine = "api_ai"
            except Exception as exc:
                logger.warning("背调分级模型调用失败，回退确定性引擎 lead=%s err=%s", lid, exc)

        research = apply_final_veto(lead_for_scoring, research, profile)
        if research.get("tier") == "excluded" or lifecycle_status == "rejected":
            final_tier = "excluded"
            lifecycle_status = "rejected"
            if research.get("veto_flag") and flag in {"none", ""}:
                flag = str(research["veto_flag"])
            if research.get("veto_reason") and not exclusion_reason:
                exclusion_reason = str(research["veto_reason"])
        else:
            final_tier = str(research.get("tier") or "C")

        match_reason = str(research.get("match_reason") or exclusion_reason or "").strip()
        research["tier"] = final_tier
        research["match_reason"] = match_reason
        save_research(lid, research, "api_ai" if research_engine == "api_ai" else "rules")

        stage_d = {
            "status": "completed",
            "engine": research_engine,
            "score": research.get("score"),
            "tier": final_tier,
            "match_reason": match_reason,
            "summary": research.get("summary"),
        }

        clean_stage_payload = {
            "stage_a_enrichment": stage_a,
            "stage_b_compliance": stage_b,
            "stage_c_competitor_review": stage_c,
            "stage_d_research": stage_d,
            "completed_stages": [
                "a_enrichment",
                "b_compliance",
                "c_competitor_review",
                "d_research",
            ],
            "lifecycle_status": lifecycle_status,
            "ai_deep_enabled": bool(enable_ai_deep),
            "requires_human_gate": True,
            "auto_send": False,
        }

        low_comp = compute_low_completeness(
            website=website,
            domain=lead_domain,
            phone=phone,
            contacts=saved_contacts,
            extra_contacts=lead.get("extra_contacts") or [],
        )
        legacy_status = (
            "suppressed"
            if is_suppressed
            else ("excluded" if lifecycle_status == "rejected" else ("needs_review" if lifecycle_status == "needs_review" else "cleaned"))
        )
        legacy_pipeline_status = (
            "suppressed"
            if is_suppressed
            else ("completed" if lifecycle_status == "rejected" else ("needs_review" if lifecycle_status == "needs_review" else "cleaned"))
        )

        updated = update_lead(
            lid,
            lifecycle_status=lifecycle_status,
            ai_review_decision=ai_review_decision,
            enrichment=enrichment_payload,
            clean_stage=clean_stage_payload,
            tier=final_tier,
            tier_auto=final_tier,
            score=research.get("score"),
            match_reason=match_reason,
            website_title=title or lead.get("website_title") or "",
            website_excerpt=excerpt[:800] or lead.get("website_excerpt") or "",
            phone=phone,
            country=country,
            social_links=socials,
            enriched_fields=enriched_fields,
            low_completeness=1 if low_comp else 0,
            exclusion_flag=flag,
            exclusion_reason=exclusion_reason,
            veto_reason=exclusion_reason if lifecycle_status == "rejected" else "",
            site_status=stage_b["site_status"],
            source_type=stage_b["source_type"],
            business_role=role.get("business_role"),
            role_confidence=role.get("role_confidence"),
            demand_hits=role.get("demand_hits") or [],
            supply_hits=role.get("supply_hits") or [],
            role_evidence=role.get("role_evidence") or [],
            pages=pages,
            peer_review_status=peer_review_status,
            role_reason=role.get("role_reason") or "",
            last_completed_stage="research",
            pipeline_status=legacy_pipeline_status,
            status=legacy_status,
            fail_reason=None,
        )
        counts[lifecycle_status] = counts.get(lifecycle_status, 0) + 1
        if lifecycle_status != "rejected":
            canonical_pool.append(updated)
        cleaned_items.append(updated)

    return {
        "processed": len(cleaned_items),
        "counts": counts,
        "dedup_merged_count": dedup_merged_count,
        "enable_ai_deep": bool(enable_ai_deep),
        "llm_calls": llm_calls,
        "lead_ids": [int(item["id"]) for item in cleaned_items],
        "skipped_promoted": skipped_promoted,
        "missing_ids": missing_ids,
        "items": cleaned_items,
        "executed_modules": executed_modules,
        "skipped_modules": skipped_modules,
        "requires_human_gate": True,
        "auto_send": False,
    }


def ai_deep_enrich_leads(
    lead_ids: list[int] | None = None,
    *,
    profile_id: int | None = None,
    fetch_fn: FetchFn | None = None,
    check_mx: bool = True,
    workspace_id: str = "default",
    modules: list[str] | None = None,
) -> dict[str, Any]:
    """显式执行 AI 深度挖掘与 AI 同行/背调审核接口（enable_ai_deep=True）。"""
    return clean_and_enrich_leads(
        lead_ids,
        profile_id=profile_id,
        fetch_fn=fetch_fn,
        check_mx=check_mx,
        enable_ai_deep=True,
        target_lifecycles={"raw", "ready", "needs_review"},
        workspace_id=workspace_id,
        modules=modules,
    )


def _pick_lead_email(lead: dict[str, Any]) -> tuple[str, str]:
    contacts = lead.get("contacts") or []
    for contact in contacts:
        email = str(contact.get("email") or "").strip()
        if email and contact.get("mx_status") == "ok" and contact.get("verify_status") != "do_not_send":
            return email, "ok"
    for contact in contacts:
        email = str(contact.get("email") or "").strip()
        if email and contact.get("verify_status") != "do_not_send":
            return email, str(contact.get("mx_status") or "")
    for contact in contacts:
        email = str(contact.get("email") or "").strip()
        if email:
            return email, str(contact.get("mx_status") or "")
    return "", ""


def promote_selected_leads(
    lead_ids: list[int] | None,
    *,
    profile_id: int | None = None,
    allowed_lifecycles: list[str] | set[str] | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    """将用户显式勾选且处于允许生命周期（默认 ready / needs_review）的线索转入 CRM。禁止无选择盲推。"""
    if not lead_ids:
        raise ValueError("请至少勾选一条线索后再转入 CRM（禁止无选择全量转入）")

    ordered_ids: list[int] = []
    for raw_id in lead_ids:
        try:
            lid = int(raw_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("lead_ids 必须是正整数列表") from exc
        if lid <= 0:
            raise ValueError("lead_ids 必须是正整数列表")
        if lid not in ordered_ids:
            ordered_ids.append(lid)

    if not ordered_ids:
        raise ValueError("请至少勾选一条线索后再转入 CRM（禁止无选择全量转入）")

    explicit_pid = safe_optional_profile_id(profile_id)
    if explicit_pid is not None and get_profile(explicit_pid) is None:
        raise LookupError("档案不存在")

    allowed_set = set(DEFAULT_PROMOTABLE_LIFECYCLES)
    if allowed_lifecycles:
        for st in allowed_lifecycles:
            norm_st = str(st or "").strip().lower()
            if norm_st in {"ready", "needs_review", "raw"}:
                allowed_set.add(norm_st)

    existing_customers = list_customers(None, workspace_id=workspace_id)
    created_customers = 0
    merged_customers = 0
    promoted_lead_ids: list[int] = []
    customer_ids: list[int] = []
    already_promoted: list[int] = []
    ineligible: list[dict[str, Any]] = []
    missing_ids: list[int] = []

    found_any = False
    for lid in ordered_ids:
        lead = get_lead(lid)
        if lead is None:
            missing_ids.append(lid)
            continue
        found_any = True
        lc = str(lead.get("lifecycle_status") or "raw")
        if lc == "promoted":
            already_promoted.append(lid)
            existing_cid = safe_optional_profile_id(lead.get("crm_customer_id") or lead.get("matched_customer_id"))
            if existing_cid and existing_cid not in customer_ids:
                customer_ids.append(existing_cid)
            continue

        if lead.get("status") == "suppressed" or lead.get("pipeline_status") == "suppressed":
            ineligible.append({"lead_id": lid, "lifecycle_status": lc, "reason": "线索命中黑名单/抑制表，不可转入 CRM"})
            continue

        if lc == "rejected" or (lead.get("exclusion_flag") or "none") not in {"none", "b2c_only"}:
            ineligible.append(
                {
                    "lead_id": lid,
                    "lifecycle_status": lc,
                    "reason": f"线索状态为 {lc}（{lead.get('exclusion_flag') or '已排除'}），不可转入 CRM",
                }
            )
            continue

        if lc not in allowed_set:
            ineligible.append(
                {
                    "lead_id": lid,
                    "lifecycle_status": lc,
                    "reason": f"线索当前为 {lc}，请先完成清洗深挖达到 ready 或 needs_review 后再勾选转入 CRM",
                }
            )
            continue

        eff_pid = explicit_pid or safe_optional_profile_id(lead.get("profile_id"))
        new_pids = merge_profile_ids(eff_pid, lead.get("profile_ids"), lead.get("profile_id"))
        domain = normalize_domain(lead.get("domain") or lead.get("website") or "")
        email, mx_status = _pick_lead_email(lead)

        cand = prepare_candidate(
            {
                "company_name": lead.get("company_name") or domain,
                "website": lead.get("website") or "",
                "domain": domain,
                "email": email,
                "phone": lead.get("phone") or "",
                "city": lead.get("city") or "",
                "country": lead.get("country") or "",
                "address": lead.get("address") or "",
                "contact_name": lead.get("contact_name") or "",
                "social_links": lead.get("social_links") or [],
                "acquisition_channel": lead.get("acquisition_channel") or "web_search",
            },
            default_channel=str(lead.get("acquisition_channel") or "web_search"),
        )

        prioritized_pool = sorted(
            existing_customers,
            key=lambda c: 0 if (eff_pid and eff_pid in (c.get("profile_ids") or [])) else 1,
        )
        matched = find_customer_by_domain(eff_pid, domain, workspace_id=workspace_id) if (domain and eff_pid) else None
        if matched is None and lead.get("matched_customer_id"):
            matched = get_customer(int(lead["matched_customer_id"]), workspace_id=workspace_id)
        if matched is None:
            matched, _ = find_matching_record(cand, prioritized_pool)

        stamp = now_iso()
        tier_val = str(lead.get("tier") or "")
        if tier_val not in {"A", "B", "C"}:
            tier_val = ""

        if matched is not None:
            merge_patch, _, _ = build_nondestructive_merge_patch(matched, cand, is_customer=True)
            if tier_val and not matched.get("tier"):
                merge_patch["tier"] = tier_val
            customer = update_customer(
                int(matched["id"]),
                **merge_patch,
                lead_id=matched.get("lead_id") or lid,
                add_profile_ids=new_pids,
            )
            existing_customers = [customer if int(x["id"]) == int(customer["id"]) else x for x in existing_customers]
            merged_customers += 1
        else:
            customer = insert_customer(
                {
                    "workspace_id": workspace_id,
                    "profile_id": eff_pid,
                    "profile_ids": new_pids,
                    "lead_id": lid,
                    "company_name": lead.get("company_name") or domain or "未命名客户",
                    "domain": domain,
                    "website": lead.get("website") or "",
                    "country": lead.get("country") or "",
                    "city": lead.get("city") or "",
                    "phone": lead.get("phone") or "",
                    "address": lead.get("address") or "",
                    "contact_name": lead.get("contact_name") or "",
                    "social_links": lead.get("social_links") or [],
                    "acquisition_channel": lead.get("acquisition_channel") or "",
                    "sources": lead.get("sources") or [],
                    "tier": tier_val,
                    "email": email,
                    "mx_status": mx_status,
                    "stage": "lead",
                    "notes": lead.get("notes") or "",
                }
            )
            existing_customers.append(customer)
            created_customers += 1

        cid = int(customer["id"])
        add_activity(
            profile_id=eff_pid,
            customer_id=cid,
            activity_type="promote",
            title="从线索池勾选转入 CRM",
            content=f"线索 #{lid}（分级 {tier_val or '未分级'}）经人工勾选转入客户管理。",
            related_type="lead",
            related_id=lid,
            workspace_id=workspace_id,
        )
        update_lead(
            lid,
            lifecycle_status="promoted",
            crm_customer_id=cid,
            matched_customer_id=cid,
            promoted_at=stamp,
        )
        promoted_lead_ids.append(lid)
        if cid not in customer_ids:
            customer_ids.append(cid)

    if not found_any and missing_ids:
        raise LookupError("未找到指定线索")

    selected_count = len(ordered_ids)
    skipped_count = len(already_promoted) + len(ineligible) + len(missing_ids)
    summary = {
        "selected_count": selected_count,
        "created_count": created_customers,
        "merged_count": merged_customers,
        "skipped_count": skipped_count,
        "customer_ids": customer_ids,
    }

    return {
        **summary,
        "summary": summary,
        "promoted": len(promoted_lead_ids),
        "created_customers": created_customers,
        "merged_customers": merged_customers,
        "promoted_lead_ids": promoted_lead_ids,
        "already_promoted": already_promoted,
        "ineligible": ineligible,
        "ineligible_ids": [int(x["lead_id"]) for x in ineligible],
        "missing_ids": missing_ids,
        "items": [get_lead(lid) for lid in promoted_lead_ids],
        "requires_human_gate": True,
        "auto_send": False,
    }
