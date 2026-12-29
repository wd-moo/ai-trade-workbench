"""Haiyu V2 Batch A 定向测试：多关键词模式、无头 RPA 状态 API、常用搜索模板 CRUD、线索池导入/四阶段清洗深挖/勾选转入 CRM。

全部离线运行，所有外部 HTTP 抓取与搜索均通过 mock 注入，零外网请求、零自动外发。
"""

from __future__ import annotations

import inspect
import sqlite3

from app.db import get_conn, migrate_schema
from app.services.pipeline import rpa, runner


def _clear_profiles(client) -> None:
    for item in client.get("/api/v1/profiles").json()["items"]:
        res = client.delete(f"/api/v1/profiles/{item['id']}")
        assert res.status_code == 200, res.text


def _create_solar_profile(client, name: str = "工商业太阳能逆变器") -> dict:
    res = client.post(
        "/api/v1/profiles",
        json={
            "name": name,
            "company_name": "SunCore Power Equipment Co., Ltd.",
            "website": "https://suncore-export.example.test",
            "location": "China",
            "product_lines": [{"name": "Solar Inverter", "zh": "太阳能逆变器"}],
            "buyer_types": ["wholesaler", "distributor", "importer"],
            "keywords": {"core": ["solar inverter", "energy storage"]},
            "target_markets": [{"market": "Germany"}, {"market": "Australia"}],
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


# ---------- 1. Schema v10 建表与旧库平滑升级 ----------


def test_schema_v10_tables_columns_and_migration_from_v9(client, tmp_path):
    with get_conn() as conn:
        ver = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        assert ver is not None and int(ver["value"]) >= 10
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "search_templates" in tables
        lead_cols = {r["name"] for r in conn.execute("PRAGMA table_info(leads)").fetchall()}
        assert {
            "lifecycle_status",
            "crm_customer_id",
            "promoted_at",
            "ai_review_decision",
            "enrichment_json",
            "clean_stage_json",
            "tier",
            "match_reason",
        } <= lead_cols

        tpl_cols = {r["name"] for r in conn.execute("PRAGMA table_info(search_templates)").fetchall()}
        assert {
            "id",
            "name",
            "keywords_json",
            "keyword_mode",
            "countries_json",
            "channels_json",
            "profile_id",
            "is_default",
            "created_at",
            "updated_at",
        } <= tpl_cols

    # 模拟 v9 旧库执行 migrate_schema 幂等升级到 v10
    legacy_db = tmp_path / "legacy_v9.db"
    raw_conn = sqlite3.connect(legacy_db)
    raw_conn.row_factory = sqlite3.Row
    raw_conn.executescript(
        """
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta VALUES ('schema_version', '9');
        CREATE TABLE product_profiles (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, extra_json TEXT NOT NULL DEFAULT '{}',
            pending_fields_json TEXT NOT NULL DEFAULT '[]', is_seed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE leads (
            id INTEGER PRIMARY KEY, profile_id INTEGER, company_name TEXT NOT NULL,
            domain TEXT, website TEXT, tier TEXT NOT NULL DEFAULT 'unrated',
            status TEXT NOT NULL DEFAULT 'new', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO leads (id, profile_id, company_name, domain, website, created_at, updated_at)
        VALUES (1, NULL, 'Legacy Solar GmbH', 'legacy-solar.de', 'https://legacy-solar.de', '2026-01-01', '2026-01-01');
        CREATE TABLE contacts (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, email TEXT, created_at TEXT NOT NULL);
        CREATE TABLE research_cards (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE email_drafts (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, round INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE follow_up_tasks (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, round INTEGER NOT NULL, offset_days INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE source_records (id INTEGER PRIMARY KEY, lead_id INTEGER, source_type TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE prompt_templates (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, node TEXT NOT NULL, name TEXT NOT NULL, body TEXT NOT NULL, json_schema TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE ai_jobs (id INTEGER PRIMARY KEY, node TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE import_batches (id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
        CREATE TABLE activity_log (id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, action TEXT NOT NULL, created_at TEXT NOT NULL);
        """
    )
    migrate_schema(raw_conn)
    upgraded_ver = raw_conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()["value"]
    assert int(upgraded_ver) >= 11
    upgraded_tables = {
        r["name"]
        for r in raw_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert "search_templates" in upgraded_tables
    assert "outreach_templates" in upgraded_tables
    legacy_row = raw_conn.execute(
        "SELECT lifecycle_status, enrichment_json, clean_stage_json, crm_customer_id FROM leads WHERE id = 1"
    ).fetchone()
    assert legacy_row["lifecycle_status"] == "raw"
    assert legacy_row["enrichment_json"] == "{}"
    assert legacy_row["clean_stage_json"] == "{}"
    assert legacy_row["crm_customer_id"] is None
    raw_conn.close()


# ---------- 2. #4 多关键词搜索模式 keyword_mode (separate | combined) ----------


def test_keyword_mode_separate_vs_combined_across_collect_and_run(client, monkeypatch):
    _clear_profiles(client)
    prof = _create_solar_profile(client)
    captured_queries: list[str] = []

    def fake_public_search(query: str, limit: int = 8):
        captured_queries.append(query)
        if "solar inverter" in query and "wholesaler" in query:
            return [
                {
                    "company_name": "Combined Solar Depot GmbH",
                    "website": "https://combined-solar.example.test/",
                    "domain": "combined-solar.example.test",
                }
            ]
        if "solar inverter" in query:
            return [
                {
                    "company_name": "Alpha Inverter Trade GmbH",
                    "website": "https://alpha-inverter.example.test/",
                    "domain": "alpha-inverter.example.test",
                },
                {
                    "company_name": "Shared Energy Supply GmbH",
                    "website": "https://shared-energy.example.test/",
                    "domain": "shared-energy.example.test",
                },
            ]
        return [
            {
                "company_name": "Shared Energy Supply GmbH",
                "website": "https://shared-energy.example.test/",
                "domain": "shared-energy.example.test",
            },
            {
                "company_name": "Beta Wholesaler GmbH",
                "website": "https://beta-wholesaler.example.test/",
                "domain": "beta-wholesaler.example.test",
            },
        ]

    monkeypatch.setattr(runner, "search_public_web", fake_public_search)

    # 1) 默认 keyword_mode="separate"（旧调用不传 keyword_mode 保持兼容）：每个关键词独立检索并按域去重合并
    res_sep = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["solar inverter", "wholesaler"],
            "countries": ["Germany"],
            "channel": "duckduckgo",
        },
    )
    assert res_sep.status_code == 200, res_sep.text
    assert captured_queries == ["solar inverter Germany", "wholesaler Germany"]
    # 两个关键词共返回 4 条，其中 shared-energy 跨关键词去重后应新增 3 条
    assert res_sep.json()["imported"]["created"] == 3

    # 2) keyword_mode="combined"：将多个关键词拼成单条组合查询
    captured_queries.clear()
    res_comb = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["solar inverter", "wholesaler"],
            "keyword_mode": "combined",
            "countries": ["Germany"],
            "channel": "duckduckgo",
        },
    )
    assert res_comb.status_code == 200, res_comb.text
    assert captured_queries == ["solar inverter wholesaler Germany"]
    assert res_comb.json()["imported"]["created"] == 1

    # 3) POST /api/v1/pipeline/run 同样支持 keyword_mode="combined" 且严格保持 auto_send=False
    captured_queries.clear()
    monkeypatch.setattr(
        runner,
        "fetch_url",
        lambda url, *a, **kw: {
            "url": url,
            "status_code": 200,
            "html": (
                "<html><head><title>Combined Solar Depot</title></head>"
                "<body>Wholesale solar inverter distributor in Berlin. "
                "<a href='mailto:purchasing@combined-solar.example.test'>Email</a></body></html>"
            ),
        },
    )
    orig_verify = runner.verify_email
    monkeypatch.setattr(
        runner,
        "verify_email",
        lambda em, check_mx=True, **kw: orig_verify(em, check_mx=False, **kw),
    )
    run_res = client.post(
        "/api/v1/pipeline/run",
        json={
            "profile_id": prof["id"],
            "keywords": ["solar inverter", "wholesaler", "importer"],
            "keyword_mode": "combined",
            "country": "Austria",
            "channel": "duckduckgo",
        },
    )
    assert run_res.status_code == 200, run_res.text
    assert captured_queries == ["solar inverter wholesaler importer Austria"]
    assert run_res.json()["stats"]["auto_send"] is False

    # 4) 非法 keyword_mode 返回 400
    bad_mode = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["solar"],
            "keyword_mode": "invalid_mode",
        },
    )
    assert bad_mode.status_code == 400


# ---------- 3. #5 RPA 组件状态 + 安装指引 API（默认无头 headless=True） ----------


def test_rpa_status_endpoint_channels_metadata_and_headless_guarantee(client, monkeypatch):
    # 静态确认 rpa.py 中 Playwright 启动参数固定 headless=True
    for fn in (rpa._playwright_scrape_google_search, rpa._playwright_scrape_google_maps):
        src = inspect.getsource(fn)
        assert '"headless": True' in src
        assert '"headless": False' not in src

    # 状态 A：未安装 Playwright / google-maps-scraper
    monkeypatch.setattr(rpa, "_playwright_available", lambda: False)
    monkeypatch.setattr(rpa, "_discover_gmaps_scraper_cli", lambda configured_path="": "")

    st_unready = client.get("/api/v1/channels/rpa/status")
    assert st_unready.status_code == 200, st_unready.text
    body = st_unready.json()
    assert body["headless"] is True
    assert body["playwright_installed"] is False
    assert body["google_maps_rpa_ready"] is False
    assert body["google_search_rpa_ready"] is False
    assert body["runtime_ready"] is False
    assert "pip install playwright && playwright install chromium" in body["install_guides"]["google_maps_rpa"]["pip_command"]
    assert "pip install playwright && playwright install chromium" in body["install_guides"]["google_search_rpa"]["pip_command"]
    assert "cli_alternative" in body["install_guides"]["google_maps_rpa"]

    ch_unready = client.get("/api/v1/channels").json()
    assert ch_unready["runtime_ready"] is False
    assert "google_maps_rpa" in ch_unready["install_guide"]
    by_id = {c["id"]: c for c in ch_unready["items"]}
    assert by_id["google_maps_rpa"]["runtime_ready"] is False
    assert "playwright" in by_id["google_maps_rpa"]["install_guide"]["pip_command"]
    assert by_id["google_search_rpa"]["runtime_ready"] is False
    assert "playwright" in by_id["google_search_rpa"]["install_guide"]["pip_command"]

    # 状态 B：已安装 Playwright
    monkeypatch.setattr(rpa, "_playwright_available", lambda: True)
    st_ready = client.get("/api/v1/channels/rpa/status").json()
    assert st_ready["playwright_installed"] is True
    assert st_ready["google_maps_rpa_ready"] is True
    assert st_ready["google_search_rpa_ready"] is True
    assert st_ready["runtime_ready"] is True
    assert "pip install playwright" in st_ready["copyable_commands"]["playwright"]

    ch_ready = client.get("/api/v1/channels").json()
    assert ch_ready["runtime_ready"] is True
    by_id_ready = {c["id"]: c for c in ch_ready["items"]}
    assert by_id_ready["google_maps_rpa"]["runtime_ready"] is True
    assert by_id_ready["google_search_rpa"]["runtime_ready"] is True


# ---------- 4. #6 常用搜索模板 CRUD 与同画像默认模板互斥 ----------


def test_search_templates_crud_and_per_profile_default_exclusivity(client):
    _clear_profiles(client)
    p1 = _create_solar_profile(client, "商用逆变器画像")
    p2 = _create_solar_profile(client, "户用储能电池画像")

    # 在画像 1 下创建默认模板 T1
    t1_res = client.post(
        "/api/v1/search-templates",
        json={
            "name": "欧洲逆变器批发商",
            "keywords": ["solar inverter", "wholesale distributor"],
            "keyword_mode": "combined",
            "countries": ["Germany", "Netherlands"],
            "channels": ["duckduckgo", "google_maps_rpa"],
            "profile_id": p1["id"],
            "is_default": True,
        },
    )
    assert t1_res.status_code == 200, t1_res.text
    t1 = t1_res.json()
    assert t1["is_default"] is True
    assert t1["keyword_mode"] == "combined"
    assert t1["keywords"] == ["solar inverter", "wholesale distributor"]
    assert t1["profile_id"] == p1["id"]

    # 在画像 2 下创建默认模板 T_other（不应取消画像 1 的 T1 默认）
    t_other = client.post(
        "/api/v1/search-templates",
        json={
            "name": "澳洲储能进口商",
            "keywords": ["battery storage importer"],
            "keyword_mode": "separate",
            "countries": ["Australia"],
            "channels": ["osm_overpass"],
            "profile_id": p2["id"],
            "is_default": True,
        },
    ).json()
    assert t_other["is_default"] is True

    # 创建无绑定画像（profile_id=None）的全局默认模板 T_global
    t_global = client.post(
        "/api/v1/search-templates",
        json={
            "name": "通用海外经销商检索",
            "keywords": ["importer", "distributor"],
            "keyword_mode": "separate",
            "countries": ["United States"],
            "channels": ["duckduckgo"],
            "profile_id": None,
            "is_default": True,
        },
    ).json()
    assert t_global["profile_id"] is None and t_global["is_default"] is True

    # 在画像 1 下再创建新默认模板 T2 -> 同画像的 T1 必须自动变为 is_default=False，而 T_other / T_global 保持 True
    t2 = client.post(
        "/api/v1/search-templates",
        json={
            "name": "德语区光伏经销商",
            "keywords": ["photovoltaik grosshandel", "wechselrichter"],
            "keyword_mode": "separate",
            "countries": ["Germany", "Austria"],
            "channels": ["duckduckgo", "bing"],
            "profile_id": p1["id"],
            "is_default": True,
        },
    ).json()
    assert t2["is_default"] is True

    p1_items = {x["id"]: x for x in client.get("/api/v1/search-templates", params={"profile_id": p1["id"]}).json()["items"]}
    assert set(p1_items.keys()) == {t1["id"], t2["id"]}
    assert p1_items[t1["id"]]["is_default"] is False
    assert p1_items[t2["id"]]["is_default"] is True

    # include_global=True 同时返回该画像模板与全局模板
    p1_with_global = client.get(
        "/api/v1/search-templates",
        params={"profile_id": p1["id"], "include_global": True},
    ).json()["items"]
    assert {x["id"] for x in p1_with_global} == {t1["id"], t2["id"], t_global["id"]}

    p2_items = client.get("/api/v1/search-templates", params={"profile_id": p2["id"]}).json()["items"]
    assert len(p2_items) == 1 and p2_items[0]["is_default"] is True

    # PUT 把 T1 重新设为默认并改 keyword_mode -> T2 自动降为 is_default=False
    upd_t1 = client.put(
        f"/api/v1/search-templates/{t1['id']}",
        json={"name": "欧洲逆变器核心模板", "keyword_mode": "separate", "is_default": True},
    )
    assert upd_t1.status_code == 200, upd_t1.text
    assert upd_t1.json()["name"] == "欧洲逆变器核心模板"
    assert upd_t1.json()["keyword_mode"] == "separate"
    assert upd_t1.json()["is_default"] is True

    p1_after_put = {x["id"]: x for x in client.get("/api/v1/search-templates", params={"profile_id": p1["id"]}).json()["items"]}
    assert p1_after_put[t1["id"]]["is_default"] is True
    assert p1_after_put[t2["id"]]["is_default"] is False

    # DELETE 删除模板与 404 校验
    del_res = client.delete(f"/api/v1/search-templates/{t2['id']}")
    assert del_res.status_code == 200 and del_res.json()["deleted_id"] == t2["id"]
    assert client.delete(f"/api/v1/search-templates/{t2['id']}").status_code == 404
    assert client.put(f"/api/v1/search-templates/{t2['id']}", json={"name": "不存在"}).status_code == 404


# ---------- 5. #7–#12 线索池手动导入 + 四阶段清洗深挖 + 勾选转入 CRM ----------


def test_leads_import_clean_enrich_four_stages_and_selective_promote(client, monkeypatch):
    _clear_profiles(client)

    # 验证无任何画像时 POST /api/v1/leads/import 也能导入 lifecycle=raw 线索且不崩溃
    no_prof_imp = client.post(
        "/api/v1/leads/import",
        json={"urls": ["https://unbound-solar.example.test"]},
    )
    assert no_prof_imp.status_code == 200, no_prof_imp.text
    unbound_id = no_prof_imp.json()["lead_ids"][0]
    assert no_prof_imp.json()["items"][0]["lifecycle_status"] == "raw"

    prof = _create_solar_profile(client, "欧洲储能逆变器买家画像")

    # 混合 urls + csv_text + rows 导入到画像下
    csv_payload = (
        "company_name,website,country,email,notes\n"
        "Ambiguous Hybrid Power GmbH,https://ambiguous-hybrid.example.test,Germany,info@ambiguous-hybrid.example.test,OEM & Distributor\n"
        "Shenzhen Rival Inverter Factory,https://rival-factory.example.test,China,sales@rival-factory.example.test,Factory direct\n"
    )
    imp = client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": prof["id"],
            "urls": ["https://nordic-solar-buyer.de"],
            "csv_text": csv_payload,
            "rows": [
                {
                    "company_name": "Dead Solar Link Co",
                    "website": "https://dead-solar.example.test",
                    "country": "United Kingdom",
                },
                {
                    "company_name": "Untouched Raw Buyer LLC",
                    "website": "https://untouched-raw.example.test",
                    "country": "United States",
                },
            ],
        },
    )
    assert imp.status_code == 200, imp.text
    imp_body = imp.json()
    assert imp_body["auto_send"] is False
    assert imp_body["requires_human_gate"] is True
    assert imp_body["created"] == 5

    by_domain = {item["domain"]: item for item in imp_body["items"]}
    for item in by_domain.values():
        assert item["lifecycle_status"] == "raw"
        assert item["crm_customer_id"] is None
        assert item["in_crm"] is False

    buyer_id = by_domain["nordic-solar-buyer.de"]["id"]
    ambig_id = by_domain["ambiguous-hybrid.example.test"]["id"]
    rival_id = by_domain["rival-factory.example.test"]["id"]
    dead_id = by_domain["dead-solar.example.test"]["id"]
    raw_keep_id = by_domain["untouched-raw.example.test"]["id"]

    # 模拟各站点公开页面内容以测试四阶段确定性清洗引擎（无 API Key 场景）
    pages_by_host = {
        "nordic-solar-buyer.de": {
            "status_code": 200,
            "html": (
                "<html><head><title>Nordic Solar Wholesale & Distribution</title>"
                "<meta name='description' content='Authorized wholesale distributor and importer of solar inverter and energy storage systems.'></head>"
                "<body><p>We import solar inverter products for retail installers across Germany. Tel: +49 30 99887766</p>"
                "<a href='mailto:purchasing@nordic-solar-buyer.de'>Purchasing</a>"
                "<a href='https://www.linkedin.com/company/nordic-solar-buyer'>LinkedIn</a>"
                "</body></html>"
            ),
        },
        "ambiguous-hybrid.example.test": {
            "status_code": 200,
            "html": (
                "<html><head><title>Ambiguous Hybrid Power</title></head>"
                "<body><p>We manufacture custom power modules and also serve as an authorized distributor. "
                "Brands we carry include major solar inverter lines for wholesale accounts.</p></body></html>"
            ),
        },
        "rival-factory.example.test": {
            "status_code": 200,
            "html": (
                "<html><head><title>Shenzhen Rival Inverter Factory</title></head>"
                "<body><p>Our factory in Shenzhen, Guangdong, China has 6 production lines. "
                "We manufacture OEM/ODM solar inverters factory direct. Tel: +86 755 88990011</p></body></html>"
            ),
        },
        "dead-solar.example.test": {
            "status_code": 404,
            "html": "<html><title>404</title><body>Error 404 - site not found</body></html>",
        },
        "unbound-solar.example.test": {
            "status_code": 200,
            "html": (
                "<html><head><title>Unbound Solar Importers</title></head>"
                "<body><p>Wholesale solar inverter importer and dealer network.</p>"
                "<a href='mailto:buyer@unbound-solar.example.test'>Contact</a></body></html>"
            ),
        },
    }

    def fake_fetch(url: str, *args, **kwargs) -> dict:
        if url.endswith("/robots.txt"):
            return {"url": url, "status_code": 404, "html": ""}
        for host, spec in pages_by_host.items():
            if host in url:
                return {"url": url, "status_code": spec["status_code"], "html": spec["html"]}
        return {"url": url, "status_code": 200, "html": "<html><title>Generic</title><body>Wholesale importer</body></html>"}

    monkeypatch.setattr(runner, "fetch_url", fake_fetch)
    orig_verify = runner.verify_email
    monkeypatch.setattr(
        runner,
        "verify_email",
        lambda em, check_mx=True, **kw: orig_verify(em, check_mx=False, **kw),
    )

    # 先显式清洗选中 4 条（保留 raw_keep_id 仍为 raw，用于验证未清洗线索禁止盲推转入 CRM）
    clean_res = client.post(
        "/api/v1/leads/clean-and-enrich",
        json={"lead_ids": [buyer_id, ambig_id, rival_id, dead_id], "profile_id": prof["id"]},
    )
    assert clean_res.status_code == 200, clean_res.text
    clean_body = clean_res.json()
    assert clean_body["auto_send"] is False
    assert clean_body["requires_human_gate"] is True
    assert clean_body["processed"] == 4

    cleaned_map = {x["id"]: x for x in clean_body["items"]}

    # (1) 明确海外批发买家 -> lifecycle=ready, ai_review_decision=pass, tier 分级与补全完整
    buyer = cleaned_map[buyer_id]
    assert buyer["lifecycle_status"] == "ready"
    assert buyer["ai_review_decision"] == "pass"
    assert buyer["tier"] in {"A", "B"}
    assert buyer["match_reason"] and "solar inverter" in buyer["match_reason"].lower()
    assert buyer["country"] == "Germany"
    assert "+49 30 99887766" in buyer["phone"]
    assert any("linkedin.com" in s for s in buyer["social_links"])
    assert any(c["email"] == "purchasing@nordic-solar-buyer.de" for c in buyer["contacts"])
    assert set(buyer["clean_stage"]["completed_stages"]) == {
        "a_enrichment",
        "b_compliance",
        "c_competitor_review",
        "d_research",
    }
    assert "purchasing@nordic-solar-buyer.de" in buyer["enrichment"]["discovered_emails"]

    # (2) 制造+经销混合模糊对象 -> 仅 ambiguous 进入 needs_review, ai_review_decision=needs_human_review
    ambig = cleaned_map[ambig_id]
    assert ambig["lifecycle_status"] == "needs_review"
    assert ambig["ai_review_decision"] == "needs_human_review"
    assert ambig["tier"] in {"A", "B", "C"}

    # (3) 明确同行工厂 -> 自动过滤为 rejected, ai_review_decision=suspected_competitor, 不进 needs_review
    rival = cleaned_map[rival_id]
    assert rival["lifecycle_status"] == "rejected"
    assert rival["ai_review_decision"] == "suspected_competitor"
    assert rival["tier"] == "excluded"

    # (4) 死链站点 -> rejected
    dead = cleaned_map[dead_id]
    assert dead["lifecycle_status"] == "rejected"
    assert dead["exclusion_flag"] == "dead_site"

    # ---------- 验证勾选转入 CRM 规则 ----------
    # 空 lead_ids 或缺省必须返回 400（禁止无选择全量盲推）
    assert client.post("/api/v1/leads/promote", json={}).status_code == 400
    assert client.post("/api/v1/leads/promote", json={"lead_ids": []}).status_code == 400

    # 混合传入 [buyer_id(ready), ambig_id(needs_review), raw_keep_id(raw), rival_id(rejected)]：
    # 仅 ready 与 needs_review 被转入 CRM；raw 与 rejected 被拦在 ineligible 中
    prom_res = client.post(
        "/api/v1/leads/promote",
        json={"lead_ids": [buyer_id, ambig_id, raw_keep_id, rival_id], "profile_id": prof["id"]},
    )
    assert prom_res.status_code == 200, prom_res.text
    prom_body = prom_res.json()
    assert prom_body["auto_send"] is False
    assert prom_body["requires_human_gate"] is True
    assert prom_body["promoted"] == 2
    assert set(prom_body["promoted_lead_ids"]) == {buyer_id, ambig_id}
    assert set(prom_body["ineligible_ids"]) == {raw_keep_id, rival_id}
    assert len(prom_body["customer_ids"]) == 2

    # 重复转入已 promoted 线索幂等不重复新建客户
    prom_again = client.post("/api/v1/leads/promote", json={"lead_ids": [buyer_id]})
    assert prom_again.status_code == 200
    assert prom_again.json()["promoted"] == 0
    assert prom_again.json()["already_promoted"] == [buyer_id]

    # ---------- 验证 GET /api/v1/leads 按 lifecycle_status / profile_id 过滤及 CRM 关联字段 ----------
    promoted_list = client.get(
        "/api/v1/leads",
        params={"profile_id": prof["id"], "lifecycle_status": "promoted"},
    ).json()["items"]
    assert {x["id"] for x in promoted_list} == {buyer_id, ambig_id}
    for p_item in promoted_list:
        assert p_item["crm_customer_id"] in prom_body["customer_ids"]
        assert p_item["promoted_at"]
        assert p_item["in_crm"] is True
        assert p_item["crm_stage"] == "lead"

    raw_list = client.get(
        "/api/v1/leads",
        params={"profile_id": prof["id"], "lifecycle_status": "raw"},
    ).json()["items"]
    assert [x["id"] for x in raw_list] == [raw_keep_id]
    assert raw_list[0]["in_crm"] is False

    rejected_list = client.get(
        "/api/v1/leads",
        params={"profile_id": prof["id"], "lifecycle_status": "rejected"},
    ).json()["items"]
    assert {x["id"] for x in rejected_list} == {rival_id, dead_id}

    # 验证 lead_ids=[] 时自动清洗剩余全部未清洗 raw 线索（含 raw_keep_id 与 unbound_id），不覆盖已 promoted 线索
    clean_remaining = client.post("/api/v1/leads/clean-and-enrich", json={"lead_ids": []})
    assert clean_remaining.status_code == 200, clean_remaining.text
    assert set(clean_remaining.json()["lead_ids"]) == {raw_keep_id, unbound_id}
    assert client.get(f"/api/v1/leads/{buyer_id}").json()["lifecycle_status"] == "promoted"
    assert client.get(f"/api/v1/leads/{raw_keep_id}").json()["lifecycle_status"] == "ready"


def test_clean_and_enrich_llm_fallback_and_suppression_guard(client, monkeypatch):
    _clear_profiles(client)
    prof = _create_solar_profile(client, "储能逆变器合规测试画像")

    # 添加一条域名黑名单抑制记录
    sup_res = client.post(
        "/api/v1/suppression",
        json={"profile_id": prof["id"], "domain": "blocked-solar.example.test", "reason": "manual_block"},
    )
    assert sup_res.status_code == 200, sup_res.text

    imp = client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": prof["id"],
            "rows": [
                {
                    "company_name": "Blocked Solar Corp",
                    "website": "https://blocked-solar.example.test",
                    "country": "Canada",
                },
                {
                    "company_name": "Fallback Resilient Solar Pty",
                    "website": "https://resilient-solar.example.test",
                    "country": "Australia",
                    "email": "purchasing@resilient-solar.example.test",
                },
            ],
        },
    )
    assert imp.status_code == 200, imp.text
    # 命中黑名单在导入层即被四层过滤第 1 层跳过，仅创建合法买家
    assert imp.json()["suppressed_skipped"] == 1
    assert imp.json()["created"] == 1
    resilient_id = imp.json()["lead_ids"][0]

    monkeypatch.setattr(
        runner,
        "fetch_url",
        lambda url, *a, **kw: {
            "url": url,
            "status_code": 200,
            "html": (
                "<html><title>Resilient Solar Wholesale</title>"
                "<body>Authorized solar inverter wholesale distributor in Sydney.</body></html>"
            ),
        },
    )
    # 模拟 LLM 已开启但上游调用报错 -> 必须平滑回退确定性规则引擎，不 500、不外发
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    monkeypatch.setattr(runner, "complete_json", lambda _prompt: (_ for _ in ()).throw(RuntimeError("upstream timeout")))

    cleaned = client.post("/api/v1/leads/clean-and-enrich", json={"lead_ids": [resilient_id], "check_mx": False})
    assert cleaned.status_code == 200, cleaned.text
    item = cleaned.json()["items"][0]
    assert item["lifecycle_status"] == "ready"
    assert item["ai_review_decision"] == "pass"
    assert item["clean_stage"]["stage_a_enrichment"]["engine"] == "deterministic_fallback"
    assert item["clean_stage"]["auto_send"] is False


def test_leads_import_ssrf_guard_no_website_csv_and_crm_merge_on_promote(client):
    _clear_profiles(client)
    prof = _create_solar_profile(client, "工商业储能合并测试画像")

    # 1) SSRF 防护：内网/回环 URL 必须拒绝 400
    bad_imp = client.post(
        "/api/v1/leads/import",
        json={"profile_id": prof["id"], "urls": ["http://127.0.0.1:8080/admin"]},
    )
    assert bad_imp.status_code == 400

    # 2) 预先在 CRM 中建好一个同域名老客户（无电话），测试勾选转入时非破坏性合并且不重复建档
    existing_cust = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": prof["id"],
            "company_name": "SunGrid Australia Pty Ltd",
            "website": "https://sungrid-au.example.test",
            "country": "Australia",
            "stage": "contacted",
            "notes": "老客户跟进备注不可覆盖",
        },
    ).json()

    # 3) 导入无官网的纯 CSV 买家 + 与已有 CRM 同域名的补全线索
    imp = client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": prof["id"],
            "rows": [
                {
                    "company_name": "NoWebsite Solar Wholesale Inc",
                    "email": "purchasing@nowebsite-solar.example.test",
                    "phone": "+1 415 555 0199",
                    "country": "United States",
                    "notes": "Wholesale solar inverter distributor in California",
                },
                {
                    "company_name": "SunGrid Australia Pty Ltd",
                    "website": "https://sungrid-au.example.test",
                    "phone": "+61 2 9988 1122",
                    "email": "buyer@sungrid-au.example.test",
                    "country": "Australia",
                    "notes": "Solar inverter importer",
                },
            ],
        },
    )
    assert imp.status_code == 200, imp.text
    lids = imp.json()["lead_ids"]
    assert len(lids) == 2

    # 4) 无需外部网络也可对无官网线索完成四阶段确定性清洗并产出 ready
    cleaned = client.post("/api/v1/leads/clean-and-enrich", json={"lead_ids": lids, "check_mx": False})
    assert cleaned.status_code == 200, cleaned.text
    for item in cleaned.json()["items"]:
        assert item["lifecycle_status"] == "ready"
        assert item["ai_review_decision"] == "pass"

    # 5) 勾选转入 CRM：一条新建客户，一条与已有客户合并且保留原 stage='contacted' 与人工备注
    promoted = client.post("/api/v1/leads/promote", json={"lead_ids": lids, "profile_id": prof["id"]})
    assert promoted.status_code == 200, promoted.text
    p_body = promoted.json()
    assert p_body["promoted"] == 2
    assert p_body["created_customers"] == 1
    assert p_body["merged_customers"] == 1
    assert existing_cust["id"] in p_body["customer_ids"]

    merged_cust = client.get(f"/api/v1/crm/customers/{existing_cust['id']}").json()["customer"]
    assert merged_cust["stage"] == "contacted"
    assert merged_cust["notes"] == "老客户跟进备注不可覆盖"
    assert "+61 2 9988 1122" in merged_cust["phone"]


