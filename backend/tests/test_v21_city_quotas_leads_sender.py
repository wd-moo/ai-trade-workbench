"""海鱼 V2.1 后端增量离线定向测试：
1. Schema v12 平滑迁移、城市参数（discovery / pipeline run / search_templates）与多关键词独立检索；
2. Google Maps 数据源优先级路由、多源密钥本地掩码存储（绝不回显明文）、基础额度计数与 RPA 占位默认禁用；
3. 同目标产品（target_product）跨国家归一化筛选、分组与去重合并（leads + CRM）；
4. 线索池多维筛选/排序、CSV(BOM)/XLSX 安全导出、历史搜索与清洗有效性 analytics、默认零 AI 调用与显式 AI 深挖、promote 汇总对象；
5. CRM direct_import=true（可选字段留白、tier=""、needs_cleaning=True）及新建/编辑客户完整字段校验与兼容；
6. 开发信轮次进度元数据（round / total_rounds / progress_label）与发件邮箱配置（GET/PUT /api/v1/settings/sender-email，零明文密码、auto_send=False、requires_human_gate=True）。

全部离线执行，所有外部 HTTP 均通过 mock 注入，零真实外网请求、零自动外发。
"""

from __future__ import annotations

import csv
import io
import sqlite3
import zipfile
from pathlib import Path

import httpx

from app.db import get_conn, migrate_schema
from app.logging_setup import redact_text
from app.services.pipeline import runner, search


def _clear_profiles(client) -> None:
    for item in client.get("/api/v1/profiles").json()["items"]:
        res = client.delete(f"/api/v1/profiles/{item['id']}")
        assert res.status_code == 200, res.text


def _create_profile(
    client,
    *,
    name: str,
    target_product: str = "Solar Inverter",
    market: str = "Germany",
    company_name: str = "SunBridge Energy Tech Co., Ltd.",
    signature: str = "echo@sunbridge.example.test",
) -> dict:
    res = client.post(
        "/api/v1/profiles",
        json={
            "name": name,
            "target_product": target_product,
            "company_name": company_name,
            "website": "https://sunbridge-export.example.test",
            "location": "China",
            "sender_signature": signature,
            "product_lines": [{"name": target_product, "zh": "光伏逆变器"}],
            "buyer_types": ["wholesaler", "distributor", "importer"],
            "keywords": {"core": ["solar inverter", "pv distributor"]},
            "target_markets": [{"market": market}],
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


# ---------- 1. Schema v12 与城市参数 + 多关键词分别搜索 ----------


def test_schema_v12_migration_and_city_separate_keyword_discovery(client, tmp_path: Path, monkeypatch):
    with get_conn() as conn:
        ver = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        assert ver is not None and int(ver["value"]) == 12
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "provider_quota_usage" in tables
        tpl_cols = {r["name"] for r in conn.execute("PRAGMA table_info(search_templates)").fetchall()}
        assert "cities_json" in tpl_cols
        run_cols = {r["name"] for r in conn.execute("PRAGMA table_info(workflow_runs)").fetchall()}
        assert {"cities_json", "keywords_json", "keyword_mode"} <= run_cols
        crm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(crm_customers)").fetchall()}
        assert {
            "city",
            "contact_title",
            "whatsapp",
            "product_interest",
            "estimated_value",
            "next_followup_at",
            "needs_cleaning_override",
        } <= crm_cols

    # 模拟 v11 旧库平滑幂等升级到 v12
    legacy_db = tmp_path / "legacy_v11.db"
    raw_conn = sqlite3.connect(legacy_db)
    raw_conn.row_factory = sqlite3.Row
    raw_conn.executescript(
        """
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta VALUES ('schema_version', '11');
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
        CREATE TABLE search_templates (
            id INTEGER PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default', name TEXT NOT NULL,
            keywords_json TEXT NOT NULL DEFAULT '[]', keyword_mode TEXT NOT NULL DEFAULT 'separate',
            countries_json TEXT NOT NULL DEFAULT '[]', channels_json TEXT NOT NULL DEFAULT '[]',
            profile_id INTEGER, is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO search_templates (id, name, keywords_json, countries_json, channels_json, created_at, updated_at)
        VALUES (1, '旧版无城市模板', '["inverter"]', '["Germany"]', '["duckduckgo"]', '2026-12-01', '2026-12-01');
        """
    )
    migrate_schema(raw_conn)
    migrate_schema(raw_conn)
    assert raw_conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()["value"] == "12"
    upgraded_tpl = raw_conn.execute("SELECT cities_json FROM search_templates WHERE id = 1").fetchone()
    assert upgraded_tpl["cities_json"] == "[]"
    raw_conn.close()

    # Search templates CRUD 支持可选 cities（默认空列表 = 全部城市）
    _clear_profiles(client)
    prof = _create_profile(client, name="德国光伏买家画像")

    tpl_default_cities = client.post(
        "/api/v1/search-templates",
        json={
            "name": "全境默认模板",
            "keywords": ["solar inverter", "energy storage"],
            "countries": ["Germany"],
            "channels": ["duckduckgo"],
            "profile_id": prof["id"],
        },
    )
    assert tpl_default_cities.status_code == 200, tpl_default_cities.text
    assert tpl_default_cities.json()["cities"] == []
    assert tpl_default_cities.json()["keyword_mode"] == "separate"

    tpl_with_cities = client.post(
        "/api/v1/search-templates",
        json={
            "name": "南德北德重点城市模板",
            "keywords": ["solar inverter", "pv distributor"],
            "countries": ["Germany"],
            "cities": ["Munich", "Hamburg"],
            "channels": ["duckduckgo"],
            "profile_id": prof["id"],
            "is_default": True,
        },
    )
    assert tpl_with_cities.status_code == 200, tpl_with_cities.text
    tpl_body = tpl_with_cities.json()
    assert tpl_body["cities"] == ["Munich", "Hamburg"]
    assert tpl_body["keyword_mode"] == "separate"

    upd_tpl = client.put(
        f"/api/v1/search-templates/{tpl_body['id']}",
        json={"cities": ["Berlin"]},
    )
    assert upd_tpl.status_code == 200 and upd_tpl.json()["cities"] == ["Berlin"]

    # Discovery / pipeline run 指定 cities 时干净拼进搜索 query，并在 leads 上落库 city；keyword_mode 默认 separate 去重
    captured_queries: list[str] = []

    def fake_ddg(query: str, limit: int = 8):
        captured_queries.append(query)
        if "Munich" in query and "solar inverter" in query:
            return [
                {
                    "company_name": "Munich Solar Trade GmbH",
                    "website": "https://munich-solar.example.test/",
                    "domain": "munich-solar.example.test",
                },
                {
                    "company_name": "Bavaria Shared PV GmbH",
                    "website": "https://bavaria-shared.example.test/",
                    "domain": "bavaria-shared.example.test",
                },
            ]
        if "Munich" in query and "pv distributor" in query:
            return [
                {
                    "company_name": "Bavaria Shared PV GmbH",
                    "website": "https://bavaria-shared.example.test/",
                    "domain": "bavaria-shared.example.test",
                }
            ]
        if "Hamburg" in query:
            return [
                {
                    "company_name": "Hamburg Port Solar KG",
                    "website": "https://hamburg-solar.example.test/",
                    "domain": "hamburg-solar.example.test",
                }
            ]
        return []

    monkeypatch.setattr(runner, "search_public_web", fake_ddg)

    collect_res = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["solar inverter", "pv distributor"],
            "countries": ["Germany"],
            "cities": ["Munich", "Hamburg"],
            "channel": "duckduckgo",
        },
    )
    assert collect_res.status_code == 200, collect_res.text
    assert captured_queries == [
        "solar inverter Munich Germany",
        "pv distributor Munich Germany",
        "solar inverter Hamburg Germany",
        "pv distributor Hamburg Germany",
    ]
    c_json = collect_res.json()
    assert c_json["imported"]["created"] == 3  # Bavaria Shared 跨关键词自动去重
    assert c_json["run"]["cities"] == ["Munich", "Hamburg"]

    leads_by_dom = {
        x["domain"]: x
        for x in client.get("/api/v1/leads", params={"profile_id": prof["id"], "run_id": "latest"}).json()["items"]
    }
    assert leads_by_dom["munich-solar.example.test"]["city"] == "Munich"
    assert leads_by_dom["bavaria-shared.example.test"]["city"] == "Munich"
    assert leads_by_dom["hamburg-solar.example.test"]["city"] == "Hamburg"

    # 验证 POST /api/v1/pipeline/run 同样支持 cities 参数并落库
    captured_queries.clear()
    monkeypatch.setattr(
        runner,
        "fetch_url",
        lambda url, *a, **kw: {
            "url": url,
            "status_code": 200,
            "html": "<html><title>Solar Distributor</title><body>Wholesale solar inverter importer</body></html>",
        },
    )
    monkeypatch.setattr(
        runner,
        "search_public_web",
        lambda q, limit=8: captured_queries.append(q)
        or [
            {
                "company_name": "Cologne Solar Wholesale GmbH",
                "website": "https://cologne-solar.example.test/",
                "domain": "cologne-solar.example.test",
            }
        ],
    )
    pipe_run = client.post(
        "/api/v1/pipeline/run",
        json={
            "profile_id": prof["id"],
            "keywords": ["solar inverter"],
            "countries": ["Germany"],
            "cities": ["Cologne"],
            "channel": "duckduckgo",
        },
    )
    assert pipe_run.status_code == 200, pipe_run.text
    assert captured_queries == ["solar inverter Cologne Germany"]
    assert pipe_run.json()["run"]["cities"] == ["Cologne"]
    assert pipe_run.json()["stats"]["auto_send"] is False
    cologne_leads = client.get("/api/v1/leads", params={"city": "Cologne"}).json()["items"]
    assert len(cologne_leads) == 1 and cologne_leads[0]["city"] == "Cologne"


# ---------- 2. Google Maps 额度、优先级路由、密钥脱敏与 RPA 占位禁用 ----------


def test_gmaps_priority_quotas_secret_masking_and_rpa_placeholder(client, monkeypatch):
    # 1) RPA 默认标记为 placeholder 且默认禁用
    rpa_st = client.get("/api/v1/channels/rpa/status").json()
    assert rpa_st["status"] == "placeholder"
    assert rpa_st["enabled"] is False
    assert rpa_st["default_enabled"] is False
    assert rpa_st["channels"]["google_maps_rpa"]["status"] == "placeholder"
    assert rpa_st["channels"]["google_search_rpa"]["status"] == "placeholder"

    pipe_chs = {c["key"]: c for c in client.get("/api/v1/pipeline/channels").json()["items"]}
    assert pipe_chs["google_maps_rpa"]["status"] == "placeholder"
    assert pipe_chs["google_maps_rpa"]["enabled"] is False

    ch_overview = client.get("/api/v1/channels").json()
    assert ch_overview["rpa_status"] == "placeholder"
    assert ch_overview["rpa_enabled"] is False
    ch_items = {c["id"]: c for c in ch_overview["items"]}
    assert ch_items["google_maps_rpa"]["enabled"] is False
    assert ch_items["google_maps_rpa"]["ui_status"] == "placeholder"
    assert ch_items["google_search_rpa"]["enabled"] is False

    # 2) 默认 Google Maps 优先级与默认免费额度常量（Serper 2500 / SerpApi 500）
    gmaps_cfg = client.get("/api/v1/settings/google-maps").json()
    assert gmaps_cfg["priority"] == ["free_first", "serper", "serpapi", "dataforseo", "gosom"]
    assert gmaps_cfg["quotas"]["serper"]["free_quota_limit"] == 2500
    assert gmaps_cfg["quotas"]["serper"]["free_quota_remaining"] == 2500
    assert gmaps_cfg["quotas"]["serpapi"]["free_quota_limit"] == 500
    assert gmaps_cfg["quotas"]["serpapi"]["free_quota_remaining"] == 500
    assert gmaps_cfg["browser_rpa"]["status"] == "placeholder"
    assert gmaps_cfg["browser_rpa"]["enabled"] is False

    # 3) 配置多源密钥 + 自定义优先级与额度上限；验证任何 GET / 备份 / 日志均不泄露明文
    sec_serper = "serper_live_secret_key_alpha9876"
    sec_serpapi = "serpapi_live_secret_key_beta5432"
    sec_dfs_login = "dfs_account_secret@example.test"
    sec_dfs_pwd = "dfs_super_secret_pwd_778899"

    upd = client.put(
        "/api/v1/settings/google-maps",
        json={
            "priority": ["serpapi", "serper", "dataforseo", "gosom"],
            "quota_limits": {"serper": 2500, "serpapi": 400},
            "serper_api_key": sec_serper,
            "serpapi_api_key": sec_serpapi,
            "dataforseo_login": sec_dfs_login,
            "dataforseo_password": sec_dfs_pwd,
        },
    )
    assert upd.status_code == 200, upd.text

    for endpoint in ("/api/v1/settings", "/api/v1/settings/google-maps", "/api/v1/channels"):
        resp = client.get(endpoint)
        assert resp.status_code == 200
        for plain in (sec_serper, sec_serpapi, sec_dfs_login, sec_dfs_pwd):
            assert plain not in resp.text

    st_body = client.get("/api/v1/settings").json()
    assert st_body["serper_api_key_configured"] is True
    assert st_body["serper_api_key_masked"] == "ser****9876"
    assert st_body["serpapi_api_key_configured"] is True
    assert st_body["serpapi_api_key_masked"] == "ser****5432"
    assert st_body["dataforseo_configured"] is True
    assert st_body["dataforseo_login_configured"] is True
    assert st_body["dataforseo_password_configured"] is True
    assert "serpapi_api_key" not in st_body
    assert "dataforseo_password" not in st_body

    backup_zip = client.get("/api/v1/backup/export")
    assert backup_zip.status_code == 200
    for plain in (sec_serper, sec_serpapi, sec_dfs_login, sec_dfs_pwd):
        assert plain.encode("utf-8") not in backup_zip.content
        assert plain not in redact_text(f"credential_leak={plain}")

    # 4) 按优先级路由执行 Google Maps（此时 serpapi 排在 serper 前面）并验证月度/累计请求次数与剩余免费额度扣减
    called_urls: list[str] = []

    class FakeMapsHttpClient:
        def __init__(self, *, follow_redirects=False, timeout=None, **kwargs):
            self.follow_redirects = follow_redirects

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, *, params=None, headers=None, **kwargs):
            called_urls.append(url)
            assert self.follow_redirects is False
            req = httpx.Request("GET", url)
            return httpx.Response(
                200,
                json={
                    "local_results": [
                        {
                            "title": "Lyon Solar Distribution SARL",
                            "website": "https://lyon-solar.example.test/",
                            "address": "Lyon, France",
                            "type": "Solar energy equipment supplier",
                        }
                    ]
                },
                request=req,
            )

        def post(self, url, *, json=None, headers=None, auth=None, **kwargs):
            called_urls.append(url)
            req = httpx.Request("POST", url)
            return httpx.Response(200, json={"places": []}, request=req)

    monkeypatch.setattr(search.httpx, "Client", FakeMapsHttpClient)

    _clear_profiles(client)
    prof = _create_profile(client, name="法国地图渠道测试", market="France")
    m_res = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "channel": "google_maps",
            "keywords": ["solar distributor"],
            "countries": ["France"],
            "cities": ["Lyon"],
        },
    )
    assert m_res.status_code == 200, m_res.text
    assert called_urls == ["https://serpapi.com/search.json"]
    assert m_res.json()["imported"]["created"] == 1

    quotas_after = client.get("/api/v1/settings/google-maps").json()["quotas"]
    assert quotas_after["serpapi"]["monthly_requests"] == 1
    assert quotas_after["serpapi"]["total_requests"] == 1
    assert quotas_after["serpapi"]["free_quota_limit"] == 400
    assert quotas_after["serpapi"]["free_quota_remaining"] == 399
    assert quotas_after["serper"]["total_requests"] == 0
    assert quotas_after["serper"]["free_quota_remaining"] == 2500

    # 切换优先级为 dataforseo 第一位并执行一次，确认 dataforseo 路由与计数生效
    called_urls.clear()

    class FakeDfsClient(FakeMapsHttpClient):
        def post(self, url, *, json=None, headers=None, auth=None, **kwargs):
            called_urls.append(url)
            assert auth == (sec_dfs_login, sec_dfs_pwd)
            req = httpx.Request("POST", url)
            return httpx.Response(
                200,
                json={
                    "tasks": [
                        {
                            "result": [
                                {
                                    "items": [
                                        {
                                            "title": "Marseille PV Supply SAS",
                                            "url": "https://marseille-pv.example.test/",
                                            "address": "Marseille, France",
                                            "category": "Solar supplier",
                                        }
                                    ]
                                }
                            ]
                        }
                    ]
                },
                request=req,
            )

    monkeypatch.setattr(search.httpx, "Client", FakeDfsClient)
    client.put("/api/v1/settings/google-maps", json={"priority": ["dataforseo", "serper"]})
    dfs_res = client.post(
        "/api/v1/pipeline/step/collect",
        json={"profile_id": prof["id"], "channel": "google_maps", "keywords": ["pv supply"], "countries": ["France"]},
    )
    assert dfs_res.status_code == 200, dfs_res.text
    assert called_urls == ["https://api.dataforseo.com/v3/serp/google/maps/live/advanced"]
    assert client.get("/api/v1/settings/google-maps").json()["quotas"]["dataforseo"]["total_requests"] == 1


# ---------- 3. 同目标产品跨国家自动合并（Leads & CRM） ----------


def test_cross_country_same_target_product_normalization_grouping_and_dedup(client):
    _clear_profiles(client)
    p_de = _create_profile(client, name="德国逆变器画像", target_product="Solar Inverter", market="Germany")
    p_au = _create_profile(client, name="澳洲逆变器画像", target_product="solar-inverters", market="Australia")
    p_valve = _create_profile(client, name="美国工业阀门画像", target_product="Industrial Ball Valve", market="USA")

    assert p_de["normalized_target_product"] == "solar inverter"
    assert p_au["normalized_target_product"] == "solar inverter"
    assert p_valve["normalized_target_product"] == "industrial ball valve"

    # 分别在德国与澳洲画像下导入线索（含跨国家同域名集团买家以测试跨国家合并去重）
    client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": p_de["id"],
            "rows": [
                {
                    "company_name": "EuroSun Power GmbH",
                    "website": "https://eurosun.example.test",
                    "country": "Germany",
                    "city": "Munich",
                },
                {
                    "company_name": "Global Solar Group",
                    "website": "https://globalsolar-group.example.test",
                    "country": "Germany",
                    "city": "Berlin",
                },
            ],
        },
    )
    client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": p_au["id"],
            "rows": [
                {
                    "company_name": "Outback Solar Pty Ltd",
                    "website": "https://outback-solar.example.test",
                    "country": "Australia",
                    "city": "Sydney",
                },
                {
                    "company_name": "Global Solar Group AU",
                    "website": "https://globalsolar-group.example.test",
                    "country": "Australia",
                    "city": "Melbourne",
                },
            ],
        },
    )
    client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": p_valve["id"],
            "rows": [
                {
                    "company_name": "Texas Valve Supply LLC",
                    "website": "https://texas-valve.example.test",
                    "country": "United States",
                    "city": "Houston",
                }
            ],
        },
    )

    # 1) Leads 按 product 过滤自动跨德国+澳洲两套同产品画像合并，且跨国家同域名保持去重（共 3 条而非 4 条）
    solar_leads = client.get(
        "/api/v1/leads",
        params={"product": "SOLAR INVERTERS", "group_by_product": "true"},
    ).json()
    assert solar_leads["total"] == 3
    assert {x["domain"] for x in solar_leads["items"]} == {
        "eurosun.example.test",
        "outback-solar.example.test",
        "globalsolar-group.example.test",
    }
    assert len(solar_leads["product_groups"]) == 1
    grp = solar_leads["product_groups"][0]
    assert grp["normalized_product"] == "solar inverter"
    assert set(grp["profile_ids"]) == {p_de["id"], p_au["id"]}
    assert {"Germany", "Australia"} <= set(grp["countries"])
    assert grp["count"] == 3

    # 2) CRM 客户跨国家同产品筛选与 group_by_product
    client.post(f"/api/v1/profiles/{p_de['id']}/activate")
    client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p_de["id"],
            "company_name": "Berlin Inverter Wholesale GmbH",
            "website": "https://berlin-inv.example.test",
            "country": "Germany",
            "city": "Berlin",
        },
    )
    client.post(f"/api/v1/profiles/{p_au['id']}/activate")
    client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p_au["id"],
            "company_name": "Brisbane Inverter Wholesale Pty",
            "website": "https://brisbane-inv.example.test",
            "country": "Australia",
            "city": "Brisbane",
        },
    )
    client.post(f"/api/v1/profiles/{p_valve['id']}/activate")
    client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p_valve["id"],
            "company_name": "Chicago Valve Corp",
            "website": "https://chicago-valve.example.test",
            "country": "United States",
            "city": "Chicago",
        },
    )

    crm_solar = client.get(
        "/api/v1/crm/customers",
        params={"product": "solar inverter", "group_by_product": "true"},
    ).json()
    assert crm_solar["total"] == 2
    assert {x["country"] for x in crm_solar["items"]} == {"Germany", "Australia"}
    assert len(crm_solar["product_groups"]) == 1
    assert crm_solar["product_groups"][0]["normalized_product"] == "solar inverter"

    crm_ov_solar = client.get(
        "/api/v1/crm/overview",
        params={"product": "solar-inverters", "group_by_product": "true"},
    ).json()
    assert len(crm_ov_solar["customers"]) == 2
    assert crm_ov_solar["product_groups"][0]["count"] == 2


# ---------- 4. 线索池改造：run_id/筛选/排序、CSV&XLSX 导出、Analytics、默认零 AI、Promote 汇总 ----------


def test_leads_filters_sorting_export_analytics_default_no_ai_and_promote_summary(client, monkeypatch):
    _clear_profiles(client)
    prof = _create_profile(client, name="储能设备线索池测试画像", target_product="Energy Storage Battery")

    # 尚无任何已完成搜索 run 时，run_id=latest 默认回退返回全部导入线索
    imp = client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": prof["id"],
            "rows": [
                {
                    "company_name": "=CMD() Munich Storage A",
                    "website": "https://munich-storage-buyer.de",
                    "country": "Germany",
                    "city": "Munich",
                    "email": "purchasing@munich-storage-buyer.de",
                    "notes": "Wholesale energy storage battery distributor",
                },
                {
                    "company_name": "Lyon Battery Importer B",
                    "website": "https://lyon-battery-buyer.fr",
                    "country": "France",
                    "city": "Lyon",
                    "email": "info@lyon-battery-buyer.fr",
                    "notes": "Importer of commercial battery systems",
                },
            ],
        },
    )
    assert imp.status_code == 200
    fallback_latest = client.get("/api/v1/leads", params={"run_id": "latest"}).json()
    assert fallback_latest["run_scope"] == "all"
    assert fallback_latest["total"] == 2

    # 执行一次搜索 collect run，验证 run_id=latest 精确命中最新搜索，run_id=all 返回全部
    monkeypatch.setattr(
        runner,
        "search_public_web",
        lambda q, limit=8: [
            {
                "company_name": "rotterdam-ess\x01 Buyer BV",
                "website": "https://rotterdam-ess-buyer.nl/",
                "domain": "rotterdam-ess-buyer.nl",
            }
        ],
    )
    run_collect = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["energy storage battery"],
            "countries": ["Netherlands"],
            "cities": ["Rotterdam"],
            "channel": "duckduckgo",
        },
    ).json()
    rid = run_collect["run_id"]

    latest_only = client.get("/api/v1/leads", params={"run_id": "latest"}).json()
    assert latest_only["run_scope"] == "latest"
    assert latest_only["selected_run_id"] == rid
    assert [x["domain"] for x in latest_only["items"]] == ["rotterdam-ess-buyer.nl"]
    assert client.get("/api/v1/leads", params={"run_id": "all"}).json()["total"] == 3

    # ---------- 默认不跑 AI：POST /api/v1/leads/clean-and-enrich 默认 enable_ai_deep=False 零 LLM 调用 ----------
    monkeypatch.setattr(
        runner,
        "fetch_url",
        lambda url, *a, **kw: {
            "url": url,
            "status_code": 200,
            "html": (
                "<html><head><title>Wholesale Energy Storage Battery Distributor</title></head>"
                "<body><p>Authorized wholesale importer and distributor of energy storage battery systems.</p>"
                "<a href='mailto:buyer@rotterdam-ess-buyer.nl'>Email</a></body></html>"
            ),
        },
    )
    orig_verify = runner.verify_email
    monkeypatch.setattr(
        runner,
        "verify_email",
        lambda em, check_mx=True, **kw: orig_verify(em, check_mx=False, **kw),
    )

    llm_call_log: list[str] = []
    monkeypatch.setattr(runner, "llm_available", lambda: True)

    def spy_complete_json(prompt: str):
        llm_call_log.append(prompt)
        return {
            "business_focus": "AI 深度提取的储能批发业务摘要",
            "decision": "pass",
            "reason": "AI 确认为海外批发采购商",
            "summary": "AI 背调摘要",
            "score": 92,
            "tier": "A",
        }

    monkeypatch.setattr(runner, "complete_json", spy_complete_json)

    clean_default = client.post(
        "/api/v1/leads/clean-and-enrich",
        json={"profile_id": prof["id"], "check_mx": False},
    )
    assert clean_default.status_code == 200, clean_default.text
    clean_default_body = clean_default.json()
    assert clean_default_body["enable_ai_deep"] is False
    assert clean_default_body["llm_calls"] == 0
    assert llm_call_log == []  # 严格零大模型调用！
    assert clean_default_body["processed"] == 3
    assert clean_default_body["auto_send"] is False

    # 显式调用 clean-and-enrich 且 enable_ai_deep=True 或调用 POST /api/v1/leads/ai-deep-enrich 才触发 LLM
    rotterdam_id = latest_only["items"][0]["id"]
    munich_id = next(x["id"] for x in fallback_latest["items"] if x["city"] == "Munich")
    explicit_ai_res = client.post(
        "/api/v1/leads/clean-and-enrich",
        json={"lead_ids": [munich_id], "profile_id": prof["id"], "check_mx": False, "enable_ai_deep": True},
    )
    assert explicit_ai_res.status_code == 200
    assert explicit_ai_res.json()["enable_ai_deep"] is True
    assert explicit_ai_res.json()["llm_calls"] >= 1
    llm_call_log.clear()

    deep_res = client.post(
        "/api/v1/leads/ai-deep-enrich",
        json={"lead_ids": [rotterdam_id], "profile_id": prof["id"], "check_mx": False},
    )
    assert deep_res.status_code == 200, deep_res.text
    deep_body = deep_res.json()
    assert deep_body["enable_ai_deep"] is True
    assert deep_body["llm_calls"] >= 1
    assert len(llm_call_log) >= 1
    assert deep_body["items"][0]["tier"] == "A"
    assert deep_body["items"][0]["score"] == 92

    # ---------- 筛选（city / country / tier / lifecycle_status / q）与全部 4 类排序（sort_by / sort_order） ----------
    city_filtered = client.get("/api/v1/leads", params={"city": "Munich"}).json()["items"]
    assert len(city_filtered) == 1 and city_filtered[0]["country"] == "Germany"

    country_filtered = client.get("/api/v1/leads", params={"country": "Netherlands"}).json()["items"]
    assert [x["id"] for x in country_filtered] == [rotterdam_id]

    q_filtered = client.get("/api/v1/leads", params={"q": "rotterdam-ess"}).json()["items"]
    assert [x["id"] for x in q_filtered] == [rotterdam_id]

    for sb in ("tier", "lifecycle_status", "created_at", "score"):
        for so in ("asc", "desc"):
            sr = client.get("/api/v1/leads", params={"run_id": "all", "sort_by": sb, "sort_order": so})
            assert sr.status_code == 200, f"sort_by={sb} sort_order={so} 失败: {sr.text}"

    sorted_desc = client.get(
        "/api/v1/leads",
        params={"run_id": "all", "sort_by": "score", "sort_order": "desc"},
    ).json()["items"]
    scores = [x["score"] for x in sorted_desc]
    assert scores == sorted(scores, reverse=True)

    sorted_tier_asc = client.get(
        "/api/v1/leads",
        params={"run_id": "all", "sort_by": "tier", "sort_order": "asc"},
    ).json()["items"]
    assert sorted_tier_asc[0]["tier"] == "A"
    assert client.get("/api/v1/leads", params={"sort_by": "invalid_col"}).status_code == 400
    assert client.get("/api/v1/leads", params={"sort_by": "score", "sort_order": "sideways"}).status_code == 400

    # ---------- 导出 CSV（UTF-8 BOM + 公式注入防护）与 XLSX（XML 控制字符清洗 + 同筛选条件） ----------
    csv_exp = client.get("/api/v1/leads/export", params={"format": "csv", "city": "Munich"})
    assert csv_exp.status_code == 200
    assert csv_exp.content.startswith(b"\xef\xbb\xbf")
    csv_rows = list(csv.reader(io.StringIO(csv_exp.content.decode("utf-8-sig"))))
    assert len(csv_rows) == 2
    assert csv_rows[1][0].startswith("'=CMD()")

    xlsx_exp = client.get("/api/v1/leads/export", params={"format": "xlsx", "run_id": "latest"})
    assert xlsx_exp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(xlsx_exp.content)) as zf:
        assert zf.testzip() is None
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "\x01" not in sheet_xml
        assert "rotterdam-ess Buyer BV" in sheet_xml

    # ---------- Promote 返回汇总对象（selected_count / created_count / merged_count / skipped_count / customer_ids） ----------
    # 先在 CRM 建一个同域名老客户（Lyon），使 promote 同时覆盖 created + merged + skipped
    client.post(f"/api/v1/profiles/{prof['id']}/activate")
    existing_lyon = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": prof["id"],
            "company_name": "Lyon Battery Importer B",
            "website": "https://lyon-battery-buyer.fr",
            "country": "France",
            "city": "Lyon",
        },
    ).json()

    all_ids = [x["id"] for x in client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"]]
    prom = client.post(
        "/api/v1/leads/promote",
        json={"lead_ids": [*all_ids, 999999], "profile_id": prof["id"]},
    )
    assert prom.status_code == 200, prom.text
    p_json = prom.json()
    assert p_json["selected_count"] == 4
    assert p_json["created_count"] == 2
    assert p_json["merged_count"] == 1
    assert p_json["skipped_count"] == 1
    assert existing_lyon["id"] in p_json["customer_ids"]
    assert len(p_json["customer_ids"]) == 3
    assert p_json["summary"]["selected_count"] == 4
    assert p_json["auto_send"] is False
    assert p_json["requires_human_gate"] is True

    # ---------- GET /api/v1/leads/analytics（不被 /leads/{lead_id} 抢走） ----------
    analytics = client.get("/api/v1/leads/analytics", params={"profile_id": prof["id"]})
    assert analytics.status_code == 200, analytics.text
    a_body = analytics.json()
    assert a_body["auto_send"] is False
    assert len(a_body["history"]) == 1
    h0 = a_body["history"][0]
    assert h0["run_id"] == rid
    assert h0["keywords"] == ["energy storage battery"]
    assert h0["countries"] == ["Netherlands"]
    assert h0["cities"] == ["Rotterdam"]
    assert h0["raw_count"] == 1
    assert h0["cleaned_count"] == 1
    assert h0["valid_email_count"] == 1
    assert h0["promoted_count"] == 1
    assert h0["effective_rate_pct"] == 100.0
    assert a_body["summary"]["total_leads"] == 3
    assert a_body["summary"]["cleaned_count"] == 3
    assert a_body["summary"]["promoted_count"] == 3


# ---------- 5. CRM direct_import=true 与新建/更新客户完整字段 ----------


def test_crm_direct_import_and_full_customer_create_patch_fields(client):
    _clear_profiles(client)
    prof = _create_profile(client, name="欧洲热泵买家画像", target_product="Heat Pump")
    client.post(f"/api/v1/profiles/{prof['id']}/activate")

    # 1) direct_import=true：可选字段允许全部留白，强制 tier="" 且 needs_cleaning=True
    dir_res = client.post(
        "/api/v1/crm/import/customers",
        params={"direct_import": "true"},
        json={
            "profile_id": prof["id"],
            "rows": [
                {"company_name": "Nordic Heat Distribution AB"},
                {
                    "company_name": "Alpine Klima AG",
                    "website": "https://alpine-klima.example.test",
                    "email": "contact@alpine-klima.example.test",
                    "country": "Switzerland",
                },
            ],
        },
    )
    assert dir_res.status_code == 200, dir_res.text
    dir_body = dir_res.json()
    assert dir_body["direct_import"] is True
    assert dir_body["needs_cleaning"] is True
    assert dir_body["created"] == 2
    for item in dir_body["items"]:
        assert item["tier"] == ""
        assert item["needs_cleaning"] is True

    # 列表查询同样确认两笔 direct_import 客户均显示 needs_cleaning=True
    dirty_items = client.get("/api/v1/crm/customers", params={"needs_cleaning": "true"}).json()["items"]
    assert len(dirty_items) == 2

    # 兼容历史旧调用（仅传 company_name + website，未传 country 字段）不报错
    legacy_ok = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Legacy Compatible Buyer", "website": "https://legacy-compat.example.test"},
    )
    assert legacy_ok.status_code == 200, legacy_ok.text

    # 2) POST /api/v1/crm/customers 必填 company_name 与 country 校验
    assert client.post("/api/v1/crm/customers", json={"company_name": "", "country": "Germany"}).status_code == 400
    assert client.post("/api/v1/crm/customers", json={"company_name": "No Country Buyer"}).status_code == 400
    assert (
        client.post(
            "/api/v1/crm/customers",
            json={"company_name": "Blank Country Buyer", "website": "https://blank-ctry.example.test", "country": "  "},
        ).status_code
        == 400
    )

    # 完整字段新建客户
    created = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": prof["id"],
            "company_name": "Bavaria Heat Solutions GmbH",
            "country": "Germany",
            "city": "Munich",
            "website": "https://bavaria-heat.example.test",
            "contact_name": "Klaus Weber",
            "contact_title": "Head of Procurement",
            "email": "klaus.weber@bavaria-heat.example.test",
            "phone": "+49 89 1234567",
            "whatsapp": "+49 170 9876543",
            "source_channel": "trade_show",
            "tier": "A",
            "stage": "quoting",
            "product_interest": "R290 Inverter Heat Pump 12kW",
            "estimated_value": 65000.0,
            "next_followup_at": "2027-01-15",
            "notes": "Met at ISH Frankfurt, requested OEM quotation",
        },
    )
    assert created.status_code == 200, created.text
    cust = created.json()
    assert cust["company_name"] == "Bavaria Heat Solutions GmbH"
    assert cust["country"] == "Germany"
    assert cust["city"] == "Munich"
    assert cust["contact_name"] == "Klaus Weber"
    assert cust["contact_title"] == "Head of Procurement"
    assert cust["whatsapp"] == "+49 170 9876543"
    assert cust["product_interest"] == "R290 Inverter Heat Pump 12kW"
    assert cust["estimated_value"] == 65000.0
    assert cust["expected_amount_usd"] == 65000.0
    assert cust["next_followup_at"] == "2027-01-15"
    assert cust["stage"] == "quoting"
    assert cust["tier"] == "A"
    assert cust["needs_cleaning"] is False

    # PATCH 更新新字段及必填字段防清空保护
    assert client.patch(f"/api/v1/crm/customers/{cust['id']}", json={"country": ""}).status_code == 400
    assert client.patch(f"/api/v1/crm/customers/{cust['id']}", json={"company_name": "  "}).status_code == 400

    patched = client.patch(
        f"/api/v1/crm/customers/{cust['id']}",
        json={
            "city": "Stuttgart",
            "contact_title": "VP Supply Chain",
            "whatsapp": "+49 171 0001112",
            "product_interest": "R290 Heat Pump 18kW + Buffer Tank",
            "estimated_value": 88000.0,
            "next_followup_at": "2027-01-22",
            "stage": "won",
        },
    )
    assert patched.status_code == 200, patched.text
    p_cust = patched.json()
    assert p_cust["city"] == "Stuttgart"
    assert p_cust["contact_title"] == "VP Supply Chain"
    assert p_cust["whatsapp"] == "+49 171 0001112"
    assert p_cust["product_interest"] == "R290 Heat Pump 18kW + Buffer Tank"
    assert p_cust["estimated_value"] == 88000.0
    assert p_cust["next_followup_at"] == "2027-01-22"
    assert p_cust["stage"] == "won"


# ---------- 6. 开发信轮次进度元数据 + 发件邮箱配置 ----------


def test_outreach_round_progress_labels_and_sender_email_security(client):
    _clear_profiles(client)
    prof = _create_profile(client, name="户外储能开发信轮次测试画像", target_product="Portable Power Station")
    client.post(f"/api/v1/profiles/{prof['id']}/activate")

    cust = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": prof["id"],
            "company_name": "Pacific Outdoor Gear Inc",
            "country": "United States",
            "city": "Seattle",
            "website": "https://pacific-outdoor.example.test",
            "email": "buying@pacific-outdoor.example.test",
            "tier": "A",
        },
    ).json()

    # 1) 生成首封开发信草稿 -> 第 1 轮 · 首封开发信
    gen = client.post(
        "/api/v1/review-queue/generate",
        json={"profile_id": prof["id"], "customer_ids": [cust["id"]]},
    )
    assert gen.status_code == 200, gen.text
    item0 = gen.json()["items"][0]
    assert item0["round"] == 1
    assert item0["total_rounds"] == 4
    assert item0["progress_label"] == "第 1 轮 · 首封开发信"
    assert item0["auto_send"] is False
    assert item0["requires_human_gate"] is True

    q_items = client.get("/api/v1/review-queue", params={"profile_id": prof["id"]}).json()["items"]
    assert q_items[0]["progress_label"] == "第 1 轮 · 首封开发信"

    # 2) 人工审核通过并标记首封人工已发 -> 推进到 第 2 轮 · 跟进
    draft_id = item0["draft_id"]
    lead_id = item0["lead_id"]
    app_res = client.post(f"/api/v1/review-queue/{draft_id}/approve", json={})
    assert app_res.status_code == 200, app_res.text

    sent_res = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_ids": [draft_id], "channel_note": "manual client"},
    )
    assert sent_res.status_code == 200, sent_res.text

    q_round2 = client.get("/api/v1/review-queue", params={"profile_id": prof["id"]}).json()["items"][0]
    assert q_round2["round"] == 2
    assert q_round2["total_rounds"] == 4
    assert q_round2["progress_label"] == "第 2 轮 · 跟进"

    # 3) 标记客户已回复（不进抑制表以保留在队列核验标签） -> progress_label == "已回复"
    rep_res = client.post(
        f"/api/v1/followups/leads/{lead_id}/mark-replied",
        json={"add_suppression": False, "note": "Buyer replied asking for MOQ"},
    )
    assert rep_res.status_code == 200, rep_res.text
    q_replied = client.get("/api/v1/review-queue", params={"profile_id": prof["id"]}).json()["items"][0]
    assert q_replied["progress_label"] == "已回复"

    # 4) 发件邮箱配置 GET/PUT /api/v1/settings/sender-email
    init_sender = client.get("/api/v1/settings/sender-email")
    assert init_sender.status_code == 200
    assert init_sender.json()["configured"] is False
    assert init_sender.json()["auto_send"] is False
    assert init_sender.json()["requires_human_gate"] is True

    smtp_secret = "smtp_app_secret_pass_XyZ987654"
    # 即使请求体恶意传入 auto_send=True / requires_human_gate=False，服务端也必须强制固定返回 False / True
    put_sender = client.put(
        "/api/v1/settings/sender-email",
        json={
            "display_name": "Alex Export Sales",
            "email": "alex@sunbridge.example.test",
            "smtp_host": "smtp.sunbridge.example.test",
            "smtp_port": 587,
            "smtp_tls": True,
            "smtp_password": smtp_secret,
            "auto_send": True,
            "requires_human_gate": False,
        },
    )
    assert put_sender.status_code == 200, put_sender.text
    assert smtp_secret not in put_sender.text

    get_sender = client.get("/api/v1/settings/sender-email")
    assert get_sender.status_code == 200
    assert smtp_secret not in get_sender.text
    s_body = get_sender.json()
    assert s_body["display_name"] == "Alex Export Sales"
    assert s_body["email"] == "alex@sunbridge.example.test"
    assert s_body["smtp_host"] == "smtp.sunbridge.example.test"
    assert s_body["smtp_port"] == 587
    assert s_body["smtp_tls"] is True
    assert s_body["smtp_password_configured"] is True
    assert s_body["smtp_password_masked"] == "smt****7654"
    assert "smtp_password" not in s_body
    assert s_body["configured"] is True
    assert s_body["auto_send"] is False
    assert s_body["requires_human_gate"] is True

    # GET /api/v1/settings 与备份导出同样绝不泄露 SMTP 密码明文
    assert smtp_secret not in client.get("/api/v1/settings").text
    assert smtp_secret.encode("utf-8") not in client.get("/api/v1/backup/export").content
    assert smtp_secret not in redact_text(f"smtp_password={smtp_secret}")

    # 非法邮箱或端口返回 400
    assert client.put("/api/v1/settings/sender-email", json={"email": "invalid-email"}).status_code == 400
    assert client.put("/api/v1/settings/sender-email", json={"smtp_port": 70000}).status_code == 400


def test_leads_import_file_and_ai_deep_modules_contract(client, monkeypatch):
    _clear_profiles(client)
    prof = _create_profile(client, name="线索文件导入联调画像", target_product="Solar Garden Light")
    csv_bytes = (
        "公司名称,官网,邮箱,国家,城市\n"
        "Nordic Solar Retail AB,https://nordic-solar.example.test,buying@nordic-solar.example.test,Sweden,Stockholm\n"
    ).encode("utf-8-sig")

    imp = client.post(
        f"/api/v1/leads/import-file?profile_id={prof['id']}",
        files={"file": ("leads.csv", csv_bytes, "text/csv")},
    )
    assert imp.status_code == 200, imp.text
    imp_body = imp.json()
    assert imp_body["created"] == 1
    assert imp_body["auto_send"] is False
    lead_id = imp_body["lead_ids"][0]

    deep = client.post(
        "/api/v1/leads/ai-deep-enrich",
        json={
            "lead_ids": [lead_id],
            "profile_id": prof["id"],
            "check_mx": False,
            "modules": ["crawl_products", "peer_review", "tier_pitch"],
        },
    )
    assert deep.status_code == 200, deep.text
    deep_body = deep.json()
    assert deep_body["processed"] == 1
    assert deep_body["selected_modules"] == ["crawl_products", "peer_review", "tier_pitch"]
    assert "crawl_products" in deep_body["executed_modules"]
    assert "peer_review" in deep_body["executed_modules"]
    assert "tier_pitch" in deep_body["executed_modules"]
    assert "decision_contacts" in deep_body["skipped_modules"]
    assert "buying_signals" in deep_body["skipped_modules"]
    assert deep_body["auto_send"] is False
    assert deep_body["requires_human_gate"] is True

    unknown = client.post(
        "/api/v1/leads/ai-deep-enrich",
        json={"lead_ids": [lead_id], "profile_id": prof["id"], "check_mx": False, "modules": ["not_a_module"]},
    )
    assert unknown.status_code == 400

    from app.services.pipeline import runner as pipeline_runner

    llm_calls_seen: list[str] = []
    monkeypatch.setattr(pipeline_runner, "llm_available", lambda: True)

    def spy(prompt: str):
        llm_calls_seen.append(prompt)
        return {"business_focus": "x", "decision": "pass", "summary": "s", "score": 80, "tier": "A"}

    monkeypatch.setattr(pipeline_runner, "complete_json", spy)
    contacts_only = client.post(
        "/api/v1/leads/ai-deep-enrich",
        json={
            "lead_ids": [lead_id],
            "profile_id": prof["id"],
            "check_mx": False,
            "modules": ["decision_contacts"],
        },
    )
    assert contacts_only.status_code == 200, contacts_only.text
    contacts_body = contacts_only.json()
    assert contacts_body["selected_modules"] == ["decision_contacts"]
    assert contacts_body["executed_modules"] == ["decision_contacts"]
    assert "peer_review" in contacts_body["skipped_modules"]
    assert "tier_pitch" in contacts_body["skipped_modules"]
    assert "buying_signals" in contacts_body["skipped_modules"]
    assert contacts_body["llm_calls"] == 0
    assert llm_calls_seen == []

    signals = client.post(
        "/api/v1/leads/ai-deep-enrich",
        json={
            "lead_ids": [lead_id],
            "profile_id": prof["id"],
            "check_mx": False,
            "modules": ["buying_signals"],
        },
    )
    assert signals.status_code == 200, signals.text
    signals_body = signals.json()
    assert signals_body["selected_modules"] == ["buying_signals"]
    assert "buying_signals" in signals_body["skipped_modules"]
    assert "buying_signals" not in signals_body["executed_modules"]
    assert signals_body["llm_calls"] == 0
