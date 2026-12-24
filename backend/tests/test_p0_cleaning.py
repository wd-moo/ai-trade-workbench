"""P0 清洗增强：评分口径、抓取防护、角色三态、邮箱分层、否决后置。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.pipeline.crawl import crawl_site, discover_internal_pages, extract_directory_company_urls
from app.services.pipeline.emails import is_disposable_domain, verify_email
from app.services.pipeline.fetch import fetch_url
from app.services.pipeline.filters import classify_lead
from app.services.pipeline.profile_terms import followup_product_match_terms, product_match_terms
from app.services.pipeline.robots import allowed_by_robots, load_robots
from app.services.pipeline.roles import classify_role, supplier_country_tlds
from app.services.pipeline.safe_url import UnsafeURL, normalize_public_website
from app.services.pipeline.scoring import research_and_score
from app.services.pipeline.store import get_lead
from app.services.profiles import create_profile, get_profile
from app.services.seed import backfill_missing_seed_supplier_country_tlds


def _seed(client):
    response = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True})
    assert response.status_code == 200, response.text
    return response.json()["profile"]


def _baoyang_profile(client):
    return _seed(client)


HTML_HOME = """
<html><head><title>Blue Wave Wholesale Pools</title>
<meta name="description" content="Wholesale distributor of inflatable pool and outdoor products.">
</head><body>
<p>We are a wholesale distributor of inflatable pool toys.</p>
<a href="/about">About</a>
<a href="/wholesale">Wholesale</a>
<a href="/contact">Contact</a>
<a href="mailto:sales@buyer-example.test">sales</a>
</body></html>
"""

HTML_ABOUT = """
<html><head><title>About Blue Wave</title></head>
<body><p>We operate 12 stores and a warehouse for retailers.</p>
<a href="mailto:purchasing@buyer-example.test">purchasing</a></body></html>
"""


def fake_fetch(url: str) -> dict:
    if "timeout" in url:
        raise TimeoutError("官网超时")
    if url.rstrip("/").endswith("robots.txt"):
        return {"url": url, "status_code": 404, "html": "not found"}
    if "alibaba.com" in url:
        return {"url": url, "status_code": 200, "html": "<html><title>Alibaba</title><body>marketplace</body></html>"}
    if "/about" in url:
        return {"url": url, "status_code": 200, "html": HTML_ABOUT}
    return {"url": url, "status_code": 200, "html": HTML_HOME}


def test_scoring_terms_keep_air_water_but_followups_drop_them(client):
    profile = _baoyang_profile(client)
    scoring_terms = product_match_terms(profile)
    followup_terms = followup_product_match_terms(profile)
    assert "air" in scoring_terms
    assert "water" in scoring_terms
    assert "air" not in followup_terms
    assert "water" not in followup_terms

    float_page = {
        "url": "https://float.example/",
        "title": "Pool Float Wholesale",
        "description": "Wholesale inflatable pool float and water toys.",
        "excerpt": "We distribute inflatable swimming pool floats, air mattresses and water play products.",
    }
    air_water_page = {
        "url": "https://generic.example/",
        "title": "Air and Water",
        "description": "Air and water shipping available.",
        "excerpt": "We can ship by air or water.",
    }
    lead = {"company_name": "Float Buyer", "exclusion_flag": "none"}
    float_score = research_and_score(lead, profile, float_page)
    generic_score = research_and_score(lead, profile, air_water_page)
    # e60be4c 口径：air/water 仍计入评分。浮排页应保持高分，泛词页不应被打到 C 档低分。
    assert float_score["score"] >= 72
    assert float_score["tier"] == "A"
    assert generic_score["score"] == 64
    assert generic_score["tier"] == "B"
    assert "air" in float_score["match_reason"] or "water" in float_score["match_reason"]


def test_followup_air_or_water_still_not_product(client, monkeypatch):
    pid = _seed(client)["id"]
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "模型认为草稿可人工确认"}
        if "0-100" in prompt or "背调与" in prompt:
            return {
                "summary": "Wholesale distributor of inflatable pool products.",
                "score": 80,
                "tier": "A",
                "match_reason": "模型背调",
                "hook": {"text": "Blue Wave Wholesale Pools", "source_url": "https://bluewaveproducts.com/"},
            }
        return {
            "subject": "Catalog question for Blue Wave",
            "body_en": "Hello, may I share our public product catalog for your wholesale range?",
            "body_zh": "您好",
            "hook_text": "Blue Wave Wholesale Pools",
            "hook_source_url": "https://bluewaveproducts.com/",
            "follow_ups": [
                {"round": 1, "offset_days": 3, "subject": "Shipping options", "body_en": "We can ship by air or water if that helps your schedule.", "body_zh": "可空运或水运"},
                {"round": 2, "offset_days": 7, "subject": "Checking in", "body_en": "Just checking whether air or water freight is easier.", "body_zh": "再次联系"},
                {"round": 3, "offset_days": 14, "subject": "Closing", "body_en": "I will close this loop for now.", "body_zh": "结束"},
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    runner.run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads?run_id=all").json()["items"][0]
    follow_ups = [item for item in lead["drafts"] if int(item.get("round") or 0) > 0]
    blob = " ".join((item.get("subject") or "") + " " + (item.get("body_en") or "") for item in follow_ups)
    assert "by air or water" not in blob.lower()
    assert "Inflatable swimming pool" in blob


def test_multipage_discovers_internal_links_and_records_pages(client):
    pid = _seed(client)["id"]
    from app.services.pipeline.runner import run_pipeline

    run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads").json()["items"][0]
    urls = [page.get("url") for page in lead.get("pages") or []]
    assert any(url and url.rstrip("/").endswith("bluewaveproducts.com") or (url or "").endswith("/") for url in urls)
    assert any("/about" in (url or "") or "/wholesale" in (url or "") or "/contact" in (url or "") for url in urls)
    assert lead.get("pages")
    assert all("status" in page for page in lead["pages"])


def test_discovered_private_links_are_rejected():
    html = '<html><body><a href="http://127.0.0.1/about">About</a><a href="/wholesale">Wholesale</a></body></html>'
    found = discover_internal_pages("https://buyer-example.test/", html, "https://buyer-example.test/")
    assert all("127.0.0.1" not in url for url in found)
    with pytest.raises(UnsafeURL):
        normalize_public_website("http://127.0.0.1/about")
    with pytest.raises(UnsafeURL):
        fetch_url("http://169.254.169.254/latest/meta-data/")


def test_robots_disallow_and_conservative_fallback():
    calls: list[str] = []

    def fetch(url: str) -> dict:
        calls.append(url)
        if url.endswith("/robots.txt"):
            return {"url": url, "status_code": 200, "html": "User-agent: *\nDisallow: /wholesale\n"}
        html = HTML_HOME if url.rstrip("/").endswith("buyer-example.test") or url.endswith("/") else HTML_ABOUT
        return {"url": url, "status_code": 200, "html": html}

    result = crawl_site("https://buyer-example.test/", fetch=fetch, delay_seconds=0)
    statuses = {page["url"]: page["status"] for page in result["pages"]}
    assert any(status == "robots_disallow" for status in statuses.values())
    assert not any("/wholesale" in url and status == "ok" for url, status in statuses.items())

    def fetch_missing(url: str) -> dict:
        if url.endswith("/robots.txt"):
            raise RuntimeError("robots missing")
        return {"url": url, "status_code": 200, "html": HTML_HOME}

    conservative = crawl_site("https://buyer-example.test/", fetch=fetch_missing, delay_seconds=0)
    assert conservative["robots_conservative"] is True
    ok_pages = [page for page in conservative["pages"] if page.get("status") == "ok"]
    assert 1 <= len(ok_pages) <= 3


def test_robots_ua_specific_disallow_not_bypassed_by_star():
    """单独禁止本 UA、同时允许 * 时必须拒绝；不能 OR can_fetch('*')。"""

    def fetch(url: str) -> dict:
        return {
            "url": url,
            "status_code": 200,
            "html": "User-agent: HaiyuWorkbench\nDisallow: /\n\nUser-agent: *\nAllow: /\n",
        }

    robots = load_robots("https://buyer-example.test/", fetch=fetch)
    assert robots["ok"] is True
    assert allowed_by_robots(robots, "https://buyer-example.test/") is False
    assert allowed_by_robots(robots, "https://buyer-example.test/about") is False


def test_robots_falls_back_to_star_when_no_ua_rule():
    """本 UA 没有单独规则时按 * 判断。"""

    def fetch(url: str) -> dict:
        return {
            "url": url,
            "status_code": 200,
            "html": "User-agent: *\nDisallow: /private\nAllow: /\n",
        }

    robots = load_robots("https://buyer-example.test/", fetch=fetch)
    assert robots["ok"] is True
    assert allowed_by_robots(robots, "https://buyer-example.test/") is True
    assert allowed_by_robots(robots, "https://buyer-example.test/about") is True
    assert allowed_by_robots(robots, "https://buyer-example.test/private") is False


def test_cross_domain_redirect_rechecks_target_robots():
    """首页跳到其他域名后，必须读取并遵守目标站 robots；Disallow: / 时不得采用页面。"""
    robots_hits: list[str] = []

    def fetch(url: str) -> dict:
        if url.endswith("/robots.txt"):
            robots_hits.append(url)
            if "target-blocked.test" in url:
                return {"url": url, "status_code": 200, "html": "User-agent: *\nDisallow: /\n"}
            return {"url": url, "status_code": 200, "html": "User-agent: *\nAllow: /\n"}
        if "origin-redirect.test" in url:
            return {
                "url": "https://target-blocked.test/",
                "status_code": 200,
                "html": "<html><title>Blocked Target</title><body>should not be adopted</body></html>",
            }
        return {"url": url, "status_code": 200, "html": HTML_HOME}

    result = crawl_site("https://origin-redirect.test/", fetch=fetch, delay_seconds=0)
    assert any("target-blocked.test" in hit for hit in robots_hits)
    assert result["ok"] is False
    assert not any(page.get("status") == "ok" for page in result["pages"])
    assert any(page.get("status") == "robots_disallow" for page in result["pages"])
    assert "should not be adopted" not in (result.get("text") or "")
    assert "should not be adopted" not in (result.get("html") or "")


def test_http_403_is_isolated_without_retry(client):
    pid = _seed(client)["id"]
    from app.services.pipeline.fetch import FetchBlocked
    from app.services.pipeline.runner import run_pipeline

    calls = {"n": 0}

    def fetch_403(url: str) -> dict:
        calls["n"] += 1
        if url.endswith("robots.txt"):
            return {"url": url, "status_code": 404, "html": ""}
        raise FetchBlocked("HTTP 403 或人机校验，已隔离且不绕过")

    result = run_pipeline(
        pid,
        rows=[{"company_name": "Blocked Buyer", "website": "https://blocked-buyer.test/"}],
        fetch_fn=fetch_403,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads").json()["items"][0]
    assert lead["pipeline_status"] == "failed"
    assert "403" in (lead.get("fail_reason") or "")
    assert result["stats"]["failed"] >= 1
    assert calls["n"] <= 3


def test_directory_extract_requires_confirmed_terms():
    with pytest.raises(PermissionError):
        extract_directory_company_urls("https://yellowpages.com/search", terms_confirmed=False)
    with pytest.raises(PermissionError):
        extract_directory_company_urls(
            "https://yellowpages.com/search",
            terms_confirmed=True,
            allowlist=set(),
        )


def test_parked_media_directory_and_cn_tld_rules(client):
    profile = _baoyang_profile(client)
    parked = classify_lead(
        {
            "company_name": "Parked Co",
            "website": "https://parked-example.test/",
            "website_excerpt": "This domain is for sale. Buy this domain.",
            "pages": [],
        },
        profile,
    )
    assert parked["flag"] == "parked"
    assert parked["site_status"] == "parked"
    media = classify_lead(
        {
            "company_name": "Pool Blog",
            "website": "https://poolblog.example/",
            "website_excerpt": "Posted by editor. Leave a comment. Related articles. Blog post. Read more.",
            "html": '<meta property="og:type" content="article"><link type="application/rss+xml">',
            "pages": [],
        },
        profile,
    )
    assert media["source_type"] == "media"
    directory = classify_lead({"company_name": "YP", "website": "https://www.yellowpages.com/pool", "pages": []}, profile)
    assert directory["source_type"] == "directory"

    cn_role = classify_role(
        {
            "company_name": "Shanghai Cross Border",
            "website": "https://buyer.cn/",
            "website_excerpt": "We are an importer and wholesale distributor with a trade account.",
            "pages": [{"url": "https://buyer.cn/", "title": "Importer", "text": "importer wholesale distributor", "status": "ok"}],
        },
        profile,
    )
    assert cn_role["business_role"] == "peer_suspected"
    new_profile = create_profile({"name": "新档案", "company_name": "New Co", "product_lines": [{"name": "Towel"}]})
    assert supplier_country_tlds(new_profile) == []
    cn_new = classify_role(
        {
            "company_name": "Shanghai Cross Border",
            "website": "https://buyer.cn/",
            "pages": [{"url": "https://buyer.cn/", "title": "Importer", "text": "importer wholesale distributor", "status": "ok"}],
        },
        new_profile,
    )
    assert cn_new["business_role"] != "peer_confirmed"


def test_peer_confirmed_needs_supply_country_signals_not_dot_com():
    profile = {
        "location": "Linyi, Shandong, China",
        "extra": {"supplier_country_tlds": [".cn", ".com.cn"]},
        "target_markets": [{"market": "Argentina"}, {"market": "Cameroon"}],
    }
    confirmed = classify_role(
        {"website": "https://factory-peer.test/", "company_name": "Linyi Factory"},
        profile,
        [
            {
                "url": "https://factory-peer.test/about",
                "title": "Our Factory",
                "text": "Our factory and production line. We manufacture OEM/ODM. Address: Linyi, Shandong, China. Tel +86 539 1234567",
                "status": "ok",
            }
        ],
    )
    assert confirmed["business_role"] == "peer_confirmed"
    generic = classify_role(
        {"website": "https://brand-owner.test/", "company_name": "Brand Owner"},
        profile,
        [
            {
                "url": "https://brand-owner.test/",
                "title": "Brand",
                "text": "We are a manufacturer. Our brands and where to buy. Become a dealer.",
                "status": "ok",
            }
        ],
    )
    assert generic["business_role"] != "peer_confirmed"
    assert "mayorista" in " ".join(__import__("app.services.pipeline.roles", fromlist=["role_lexicon"]).role_lexicon(profile)[0])


def test_b2c_only_defaults_to_not_veto(client):
    profile = _baoyang_profile(client)
    result = classify_lead(
        {
            "company_name": "Family Shop",
            "website": "https://familyshop.test/",
            "website_excerpt": "Add to cart. Shopping cart. Retail price for families.",
            "pages": [],
        },
        profile,
    )
    assert result["flag"] == "b2c_only"
    assert result.get("veto") is False


def test_email_layers_disposable_role_and_same_domain():
    blocked = Path(__file__).resolve().parents[2] / "third_party" / "disposable-email-domains" / "disposable_email_blocklist.conf"
    assert blocked.exists()
    assert is_disposable_domain("mailinator.com") or is_disposable_domain("guerrillamail.com")
    assert not is_disposable_domain("gmail.com")
    assert not is_disposable_domain("outlook.com")
    named = verify_email("jane@buyer-example.com", check_mx=False, website="https://buyer-example.com/", source_url="https://buyer-example.com/contact")
    assert named["same_domain"] == 1
    assert named["role_type"] == "personal"
    assert named["smtp_checked"] == 0
    assert "未经 SMTP 验证" in named["reason"]
    assert "邮箱有效" not in named["reason"]
    info = verify_email("info@buyer-example.com", check_mx=False, website="https://buyer-example.com/")
    assert info["role_type"] == "business_role"
    never = verify_email("noreply@buyer-example.com", check_mx=False, website="https://buyer-example.com/")
    assert never["role_type"] == "never"
    assert never["deliverability_tier"] == "C_risky"
    purchasing = verify_email("purchasing@buyer-example.com", check_mx=False, website="https://buyer-example.com/")
    assert purchasing["role_type"] == "purchasing"


def _run_veto_case(client, monkeypatch, website: str, html: str, company: str = "Veto Co"):
    pid = _seed(client)["id"]
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fetch(url: str) -> dict:
        if url.endswith("robots.txt"):
            return {"url": url, "status_code": 404, "html": ""}
        return {"url": url, "status_code": 200, "html": html}

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "ok"}
        if "0-100" in prompt or "背调与" in prompt:
            return {"summary": "model", "score": 96, "tier": "A", "match_reason": "模型给了高分", "facts": [], "hook": {"text": "x", "source_url": website}}
        return {
            "subject": "Hello",
            "body_en": "Hello, may I share a catalog?",
            "body_zh": "您好",
            "hook_text": "x",
            "hook_source_url": website,
            "follow_ups": [
                {"round": 1, "offset_days": 3, "subject": "F1", "body_en": "Inflatable swimming pool follow", "body_zh": "跟进"},
                {"round": 2, "offset_days": 7, "subject": "F2", "body_en": "Inflatable swimming pool again", "body_zh": "再次"},
                {"round": 3, "offset_days": 14, "subject": "F3", "body_en": "Inflatable swimming pool close", "body_zh": "结束"},
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    runner.run_pipeline(pid, rows=[{"company_name": company, "website": website}], fetch_fn=fetch, check_mx=False)
    return client.get("/api/v1/leads?run_id=all").json()["items"][0]


@pytest.mark.parametrize(
    "website,html,company,flag",
    [
        ("https://dead-example.test/", "<html><title>Gone</title><body>website is no longer available</body></html>", "Dead Co", "dead_site"),
        ("https://parked-example.test/", "<html><title>Parked</title><body>This domain is for sale. Buy this domain.</body></html>", "Park Co", "parked"),
        ("https://www.yellowpages.com/pool", "<html><title>Directory</title><body>company list</body></html>", "YP", "media_directory"),
        (
            "https://factory-peer.test/",
            "<html><title>Our Factory</title><body>Our factory and production line. We manufacture. Address Linyi Shandong China. Tel +86 539 000111</body></html>",
            "Peer Factory",
            "peer_confirmed",
        ),
        ("https://self-example.test/", "<html><title>Baoyang</title><body>Linyi Baoyang Plastic wholesale</body></html>", "Linyi Baoyang Plastic", "self"),
    ],
)
def test_mode_b_veto_survives_high_model_score(client, monkeypatch, website, html, company, flag):
    lead = _run_veto_case(client, monkeypatch, website, html, company)
    assert lead["tier"] == "excluded"
    assert lead["exclusion_flag"] == flag
    assert lead.get("exclusion_reason") or lead.get("veto_reason")
    assert lead.get("veto_reason") or lead.get("exclusion_reason")


def test_mode_a_backfill_cannot_override_veto(client):
    pid = _seed(client)["id"]
    from app.services.pipeline.runner import apply_research_backfill, run_pipeline

    def fetch(url: str) -> dict:
        if url.endswith("robots.txt"):
            return {"url": url, "status_code": 404, "html": ""}
        return {
            "url": url,
            "status_code": 200,
            "html": "<html><title>Parked</title><body>This domain is for sale. Buy this domain.</body></html>",
        }

    run_pipeline(pid, rows=[{"company_name": "Park Co", "website": "https://parked-example.test/"}], fetch_fn=fetch, check_mx=False)
    lead = client.get("/api/v1/leads").json()["items"][0]
    updated = apply_research_backfill(int(lead["id"]), {"summary": "buyer", "score": 99, "tier": "A", "facts": [{"text": "x"}]})
    assert updated["tier"] == "excluded"
    assert updated["exclusion_flag"] == "parked"


def test_model_score_applies_when_no_veto(client, monkeypatch):
    pid = _seed(client)["id"]
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "ok"}
        if "0-100" in prompt or "背调与" in prompt:
            return {
                "summary": "Wholesale distributor of inflatable pool products.",
                "score": 91,
                "tier": "A",
                "match_reason": "模型背调",
                "hook": {"text": "Blue Wave Wholesale Pools", "source_url": "https://bluewaveproducts.com/"},
            }
        return {
            "subject": "Catalog question for Blue Wave",
            "body_en": "Hello, may I share our public product catalog for your wholesale range?",
            "body_zh": "您好",
            "hook_text": "Blue Wave Wholesale Pools",
            "hook_source_url": "https://bluewaveproducts.com/",
            "follow_ups": [
                {"round": 1, "offset_days": 3, "subject": "F1", "body_en": "Inflatable swimming pool follow", "body_zh": "跟进"},
                {"round": 2, "offset_days": 7, "subject": "F2", "body_en": "Inflatable swimming pool again", "body_zh": "再次"},
                {"round": 3, "offset_days": 14, "subject": "F3", "body_en": "Inflatable swimming pool close", "body_zh": "结束"},
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    runner.run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads?run_id=all").json()["items"][0]
    assert lead["tier"] == "A"
    assert lead["score"] == 91


def test_supplier_country_tlds_migration_and_second_company(client):
    from app.bootstrap import bootstrap
    from app.db import dumps, get_conn, loads

    profile = _seed(client)
    pid = int(profile["id"])
    assert profile["supplier_country_tlds"] == [".cn", ".com.cn"]

    with get_conn() as conn:
        row = conn.execute("SELECT extra_json FROM product_profiles WHERE id = ?", (pid,)).fetchone()
        extra = loads(row["extra_json"], {})
        extra.pop("supplier_country_tlds", None)
        conn.execute("UPDATE product_profiles SET extra_json = ? WHERE id = ?", (dumps(extra), pid))
    bootstrap()
    restored = get_profile(pid)
    assert restored is not None
    assert restored["supplier_country_tlds"] == [".cn", ".com.cn"]

    with get_conn() as conn:
        row = conn.execute("SELECT extra_json FROM product_profiles WHERE id = ?", (pid,)).fetchone()
        extra = loads(row["extra_json"], {})
        extra["supplier_country_tlds"] = []
        conn.execute("UPDATE product_profiles SET extra_json = ? WHERE id = ?", (dumps(extra), pid))
    bootstrap()
    emptied = get_profile(pid)
    assert emptied is not None
    assert emptied["supplier_country_tlds"] == []

    other = create_profile({"name": "示例保温杯", "company_name": "Drinkware Co", "product_lines": [{"name": "Vacuum bottle"}]})
    assert other["supplier_country_tlds"] == []
    backfill_missing_seed_supplier_country_tlds()
    again = get_profile(int(other["id"]))
    assert again is not None
    assert again["supplier_country_tlds"] == []


def test_peer_review_queue_confirm_actions(client):
    pid = _seed(client)["id"]
    from app.services.pipeline.runner import run_pipeline

    def fetch(url: str) -> dict:
        if url.endswith("robots.txt"):
            return {"url": url, "status_code": 404, "html": ""}
        return {
            "url": url,
            "status_code": 200,
            "html": "<html><title>Factory</title><body>Our factory and production capacity. Contact us.</body></html>",
        }

    run_pipeline(pid, rows=[{"company_name": "Maybe Factory", "website": "https://maybe-factory.test/"}], fetch_fn=fetch, check_mx=False)
    queue = client.get("/api/v1/peer-review-queue").json()["items"]
    assert queue
    lead_id = queue[0]["lead_id"]
    kept = client.post(f"/api/v1/peer-review-queue/{lead_id}", json={"decision": "buyer", "reason": "海外品牌商"})
    assert kept.status_code == 200, kept.text
    assert kept.json()["business_role"] == "buyer"
    assert kept.json()["exclusion_flag"] == "none"


def test_peer_review_rejects_lead_from_other_profile(client):
    """当前档案不是线索所属档案时，不得确认/排除该疑似同行线索。"""
    baoyang = _seed(client)
    from app.services.pipeline.runner import run_pipeline

    def fetch(url: str) -> dict:
        if url.endswith("robots.txt"):
            return {"url": url, "status_code": 404, "html": ""}
        return {
            "url": url,
            "status_code": 200,
            "html": "<html><title>Factory</title><body>Our factory and production capacity. Contact us.</body></html>",
        }

    run_pipeline(
        baoyang["id"],
        rows=[{"company_name": "Maybe Factory", "website": "https://maybe-factory.test/"}],
        fetch_fn=fetch,
        check_mx=False,
    )
    queue = client.get("/api/v1/peer-review-queue", params={"profile_id": baoyang["id"]}).json()["items"]
    assert queue
    lead_id = queue[0]["lead_id"]
    before = get_lead(lead_id)
    assert before is not None
    assert before["business_role"] == "peer_suspected"
    assert before["profile_id"] == baoyang["id"]

    other = create_profile(
        {"name": "其他档案", "company_name": "Other Co", "product_lines": [{"name": "Towel"}]}
    )
    activated = client.post(f"/api/v1/profiles/{other['id']}/activate")
    assert activated.status_code == 200, activated.text

    denied = client.post(
        f"/api/v1/peer-review-queue/{lead_id}",
        json={"decision": "peer", "reason": "应被拒绝"},
    )
    assert denied.status_code == 404, denied.text

    after = get_lead(lead_id)
    assert after is not None
    assert after["business_role"] == "peer_suspected"
    assert after.get("peer_review_status") in {None, "pending", ""}
    assert after.get("exclusion_flag") in {None, "none", ""}
    assert after["tier"] == before["tier"]
    assert after["status"] == before["status"]


def test_gold_template_has_no_annotation_rows():
    path = Path(__file__).resolve().parents[2] / "eval" / "gold_leads.template.csv"
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    header = lines[0]
    for field in (
        "profile_id",
        "gold_role",
        "worth_contacting",
        "email_from_official_site",
        "email_same_domain",
        "email_is_role",
    ):
        assert field in header
