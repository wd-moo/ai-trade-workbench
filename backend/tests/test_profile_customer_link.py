"""客户画像（profile_id）与客户线索关联专项定向测试。

覆盖验收要求：
1. 按 profile_id 精确筛选客户（含 GET /api/v1/crm/customers 与 GET /api/v1/crm/overview）；
2. 不传 profile_id（或传 all / 0）查询「全部客户画像」下的客户，按最近更新排序，且不因未传 profile_id 返回空列表；同时支持 scope=current 向后兼容；
3. 每个客户画像的关联线索数统计准确（linked_customer_count / linked_lead_count / customer_count / lead_count，含线索转客户后不重复双计）；
4. 找客户运行（pipeline/discovery）、海关/客户名单导入、去重合并时非破坏性保留并追加多画像关联，绝不丢失原有画像关联；删除其中一个画像后仍保留其余画像关联；
5. 历史空 profile_id（profile_id IS NULL / profile_ids_json 为空）数据兼容不报错（列表、详情、改阶段、写纪要、去重合并、旧库 NOT NULL 升级）；
6. 客户画像列表按最近更新倒序排列，名称为空时由后端自动命名。
"""

from __future__ import annotations

import sqlite3

from app.db import get_conn, migrate_schema
from app.services.pipeline import runner
from app.timeutil import today_iso

BUYER_HTML = """
<html><head><title>Oceanic Outdoor Supply</title>
<meta name="description" content="Wholesale importer and distributor of outdoor equipment.">
</head><body>
<p>We import and distribute outdoor leisure products for retail chains across North America.</p>
<a href="mailto:purchasing@oceanic-outdoor.example.test">purchasing</a>
</body></html>
"""


def _fake_fetch(url: str) -> dict:
    if url.endswith("/robots.txt"):
        return {"url": url, "status_code": 404, "html": ""}
    return {"url": url, "status_code": 200, "html": BUYER_HTML}


def _clear_all_profiles(client) -> None:
    for item in client.get("/api/v1/profiles").json()["items"]:
        res = client.delete(f"/api/v1/profiles/{item['id']}")
        assert res.status_code == 200, res.text


def test_profile_list_sorted_by_updated_at_and_auto_naming(client):
    _clear_all_profiles(client)
    mmdd = today_iso()[5:10].replace("-", "")

    # 名称为空时由后端按「核心产品-目标市场-MMDD」自动命名，重名自动追加序号
    p1 = client.post(
        "/api/v1/profiles",
        json={
            "name": "",
            "product_lines": [{"name": "Outdoor Solar Light", "zh": "户外太阳能灯"}],
            "target_markets": [{"market": "Germany"}],
        },
    )
    assert p1.status_code == 200, p1.text
    prof1 = p1.json()
    assert prof1["name"] == f"户外太阳能灯-德国-{mmdd}"

    p2 = client.post(
        "/api/v1/profiles",
        json={
            "name": "   ",
            "product_lines": [{"name": "Outdoor Solar Light", "zh": "户外太阳能灯"}],
            "target_markets": [{"market": "Germany"}],
        },
    )
    assert p2.status_code == 200, p2.text
    prof2 = p2.json()
    assert prof2["name"] == f"户外太阳能灯-德国-{mmdd}-2"

    # 控制 updated_at 验证列表严格按最近更新排序
    with get_conn() as conn:
        conn.execute("UPDATE product_profiles SET updated_at = '2026-12-01T10:00:00Z' WHERE id = ?", (prof1["id"],))
        conn.execute("UPDATE product_profiles SET updated_at = '2026-12-02T10:00:00Z' WHERE id = ?", (prof2["id"],))

    listed_before = client.get("/api/v1/profiles").json()["items"]
    assert [x["id"] for x in listed_before[:2]] == [prof2["id"], prof1["id"]]

    # 更新 prof1 后，prof1 自动排到最前
    upd = client.put(f"/api/v1/profiles/{prof1['id']}", json={"moq": "500 pcs"})
    assert upd.status_code == 200, upd.text
    listed_after = client.get("/api/v1/profiles").json()["items"]
    assert [x["id"] for x in listed_after[:2]] == [prof1["id"], prof2["id"]]


def test_filter_customers_by_profile_id_and_all_profiles_default(client):
    _clear_all_profiles(client)
    p_cup = client.post("/api/v1/profiles", json={"name": "不锈钢保温杯买家画像"}).json()
    p_tent = client.post("/api/v1/profiles", json={"name": "户外露营帐篷买家画像"}).json()
    p_empty = client.post("/api/v1/profiles", json={"name": "尚未找客的新画像"}).json()

    # 在画像 1 下创建客户 A
    client.post(f"/api/v1/profiles/{p_cup['id']}/activate")
    c_a = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Nordic Drinkware AB", "website": "https://nordic-drinkware.example.test", "country": "Sweden"},
    ).json()
    assert c_a["profile_id"] == p_cup["id"]
    assert c_a["profile_ids"] == [p_cup["id"]]
    assert "不锈钢保温杯买家画像" in c_a["profile_names"]

    # 在画像 2 下创建客户 B
    client.post(f"/api/v1/profiles/{p_tent['id']}/activate")
    c_b = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Alpine Camp Gear GmbH", "website": "https://alpine-camp.example.test", "country": "Germany"},
    ).json()
    assert c_b["profile_id"] == p_tent["id"]
    assert c_b["profile_ids"] == [p_tent["id"]]

    # 激活没有任何客户的画像 3：不传 profile_id 时依然返回「全部客户画像」下的客户，绝不返回空列表！
    client.post(f"/api/v1/profiles/{p_empty['id']}/activate")

    with get_conn() as conn:
        conn.execute("UPDATE crm_customers SET updated_at = '2026-12-20T08:00:00Z' WHERE id = ?", (c_a["id"],))
        conn.execute("UPDATE crm_customers SET updated_at = '2026-12-25T09:00:00Z' WHERE id = ?", (c_b["id"],))

    all_res = client.get("/api/v1/crm/customers")
    assert all_res.status_code == 200, all_res.text
    all_body = all_res.json()
    assert all_body["auto_send"] is False
    assert all_body["profile_scope"] == "all"
    assert [x["id"] for x in all_body["items"]] == [c_b["id"], c_a["id"]]

    # overview 接口不传 profile_id 也返回全部画像客户与汇总漏斗
    ov_all = client.get("/api/v1/crm/overview").json()
    assert [x["id"] for x in ov_all["customers"]] == [c_b["id"], c_a["id"]]
    assert ov_all["funnel"]["total"] == 2

    # 显式传 profile_id=all 也返回全部
    explicit_all = client.get("/api/v1/crm/customers", params={"profile_id": "all"}).json()
    assert len(explicit_all["items"]) == 2

    # 按具体 profile_id 筛选客户
    only_cup = client.get("/api/v1/crm/customers", params={"profile_id": p_cup["id"]}).json()
    assert [x["id"] for x in only_cup["items"]] == [c_a["id"]]
    assert only_cup["funnel"]["total"] == 1

    only_tent = client.get("/api/v1/crm/customers", params={"profile_id": p_tent["id"]}).json()
    assert [x["id"] for x in only_tent["items"]] == [c_b["id"]]

    only_empty = client.get("/api/v1/crm/customers", params={"profile_id": p_empty["id"]}).json()
    assert only_empty["items"] == []
    assert only_empty["funnel"]["total"] == 0

    # scope=current 向后兼容按当前激活画像（p_empty）查询
    scoped_current = client.get("/api/v1/crm/customers", params={"scope": "current"}).json()
    assert scoped_current["profile_scope"] == "current"
    assert scoped_current["items"] == []


def test_accurate_linked_lead_counts_per_profile_without_double_counting(client):
    _clear_all_profiles(client)
    p1 = client.post("/api/v1/profiles", json={"name": "商用咖啡机画像", "keywords": {"coffee": ["espresso importer"]}}).json()
    p2 = client.post("/api/v1/profiles", json={"name": "酒店厨房设备画像", "keywords": {"kitchen": ["kitchen equipment distributor"]}}).json()

    # 1. p1 通过找客户流水线发现 2 条线索，并将其中 1 条转入 CRM 客户库，另 1 条仅留在线索池；再手动新建 1 条纯 CRM 客户
    # 期望 p1 的去重关联总数 linked_customer_count / linked_lead_count == 3（绝不把同源已转客户的线索算成 2 条）
    run_res = runner.run_pipeline(
        p1["id"],
        rows=[
            {"company_name": "Oceanic Outdoor Supply", "website": "https://oceanic-outdoor.example.test", "country": "United States"},
            {"company_name": "Bistro Roasters Co", "website": "https://bistro-roasters.example.test", "country": "Canada"},
        ],
        fetch_fn=_fake_fetch,
        check_mx=False,
    )
    assert run_res["stats"]["auto_send"] is False

    # 只把第一条线索导入为 CRM 客户（先将第二条标为未达转入条件，验证未转入线索也计入画像关联线索数）
    p1_leads = client.get("/api/v1/leads", params={"profile_id": p1["id"], "run_id": "all"}).json()["items"]
    assert len(p1_leads) == 2
    bistro_lead = next(l for l in p1_leads if "bistro-roasters" in (l.get("domain") or ""))
    with get_conn() as conn:
        conn.execute("UPDATE leads SET pipeline_status = 'queued', status = 'new' WHERE id = ?", (bistro_lead["id"],))

    imp = client.post("/api/v1/crm/import-leads", params={"profile_id": p1["id"]})
    assert imp.status_code == 200 and imp.json()["created"] == 1

    client.post(f"/api/v1/profiles/{p1['id']}/activate")
    client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Direct Cafe Chain LLC", "website": "https://direct-cafe.example.test", "country": "United States"},
    )

    # 校验列表与详情接口返回的统计字段
    p1_detail = client.get(f"/api/v1/profiles/{p1['id']}").json()
    assert p1_detail["customer_count"] == 2
    assert p1_detail["lead_count"] == 2
    assert p1_detail["linked_customer_count"] == 3
    assert p1_detail["linked_lead_count"] == 3
    assert p1_detail["associated_leads_count"] == 3

    p2_detail = client.get(f"/api/v1/profiles/{p2['id']}").json()
    assert p2_detail["linked_customer_count"] == 0
    assert p2_detail["linked_lead_count"] == 0

    profiles_list = {p["id"]: p for p in client.get("/api/v1/profiles").json()["items"]}
    assert profiles_list[p1["id"]]["linked_customer_count"] == 3
    assert profiles_list[p2["id"]]["linked_customer_count"] == 0


def test_dedup_merge_preserves_and_appends_multiple_profile_links_across_discovery_and_imports(client, monkeypatch):
    _clear_all_profiles(client)
    p_alpha = client.post("/api/v1/profiles", json={"name": "北美户外用品画像"}).json()
    p_beta = client.post("/api/v1/profiles", json={"name": "花园庭院采购画像"}).json()
    p_gamma = client.post("/api/v1/profiles", json={"name": "海关大买家画像"}).json()

    # Step 1: 在 p_alpha 下通过客户名录导入创建客户（有人工推进状态与备注，缺电话）
    r_dir = client.post(
        "/api/v1/crm/import/customers",
        json={
            "profile_id": p_alpha["id"],
            "target": "crm",
            "rows": [
                {
                    "company_name": "Sunbelt Patio & Pool LLC",
                    "website": "https://sunbelt-patio.example.test",
                    "country": "United States",
                    "email": "buyer@sunbelt-patio.example.test",
                }
            ],
        },
    )
    assert r_dir.status_code == 200 and r_dir.json()["created"] == 1
    cid = r_dir.json()["customer_ids"][0]
    client.post(f"/api/v1/crm/customers/{cid}/stage", json={"stage": "quoting"})
    client.patch(f"/api/v1/crm/customers/{cid}", json={"notes": "人工核心跟进备注：切勿丢失"})

    # Step 2: 选定画像 p_beta 执行找客户（collect），再次发现同一域名买家并带出电话
    monkeypatch.setattr(
        runner,
        "search_public_web",
        lambda q, limit=4: [
            {
                "company_name": "Sunbelt Patio & Pool, Inc.",
                "website": "https://www.sunbelt-patio.example.test/contact",
                "phone": "+1 404-555-0177",
                "city": "Atlanta",
                "country": "United States",
                "source_type": "public_search",
            }
        ],
    )
    collect_res = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": p_beta["id"],
            "channels": ["duckduckgo"],
            "countries": ["United States"],
            "keywords": "patio distributor",
        },
    )
    assert collect_res.status_code == 200, collect_res.text
    assert collect_res.json()["imported"]["merged_enriched"] == 1

    # Step 3: 在画像 p_gamma 下导入海关数据再次命中同一买家
    r_customs = client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": p_gamma["id"],
            "target": "crm",
            "rows": [
                {
                    "buyer_name": "SUNBELT PATIO & POOL LLC",
                    "hs_code": "9403.20",
                    "country": "USA",
                    "product_desc": "Outdoor Patio Furniture",
                    "amount_usd": "48000",
                    "website": "https://sunbelt-patio.example.test",
                }
            ],
        },
    )
    assert r_customs.status_code == 200 and r_customs.json()["updated"] == 1

    # 验证：只存在 1 条合并后的客户记录，但同时关联了 p_alpha、p_beta、p_gamma 三个画像，且人工 stage / notes 未被破坏！
    all_custs = client.get("/api/v1/crm/customers").json()["items"]
    assert len(all_custs) == 1
    merged_cust = all_custs[0]
    assert merged_cust["id"] == cid
    assert merged_cust["stage"] == "quoting"
    assert merged_cust["notes"] == "人工核心跟进备注：切勿丢失"
    assert merged_cust["phone"] == "+1 404-555-0177"
    assert set(merged_cust["profile_ids"]) == {p_alpha["id"], p_beta["id"], p_gamma["id"]}
    assert set(merged_cust["profile_names"]) == {"北美户外用品画像", "花园庭院采购画像", "海关大买家画像"}

    # 按三个画像分别筛选都能查到该客户！且每个画像的关联线索数均为 1
    for pid in (p_alpha["id"], p_beta["id"], p_gamma["id"]):
        filtered = client.get("/api/v1/crm/customers", params={"profile_id": pid}).json()["items"]
        assert [c["id"] for c in filtered] == [cid]
        prof_info = client.get(f"/api/v1/profiles/{pid}").json()
        assert prof_info["linked_customer_count"] == 1

    # 删除初始主画像 p_alpha 后，客户不会被误删，且仍保留 p_beta 与 p_gamma 的关联！
    del_res = client.delete(f"/api/v1/profiles/{p_alpha['id']}")
    assert del_res.status_code == 200
    after_del = client.get(f"/api/v1/crm/customers/{cid}").json()["customer"]
    assert set(after_del["profile_ids"]) == {p_beta["id"], p_gamma["id"]}
    assert after_del["profile_id"] in {p_beta["id"], p_gamma["id"]}


def test_legacy_null_profile_id_compatibility_and_schema_migration(client, tmp_path):
    _clear_all_profiles(client)
    p_new = client.post("/api/v1/profiles", json={"name": "现代客户画像"}).json()

    # 1. 直接在数据库插入历史遗留 profile_id IS NULL 且 profile_ids_json IS NULL 的老客户与老线索
    with get_conn() as conn:
        cur_c = conn.execute(
            """
            INSERT INTO crm_customers (
                workspace_id, profile_id, profile_ids_json, company_name, domain, website,
                country, email, stage, created_at, updated_at
            ) VALUES ('default', NULL, NULL, 'Legacy Orphan Importer Ltd', 'legacy-orphan.example.test',
                      'https://legacy-orphan.example.test', 'United Kingdom', 'info@legacy-orphan.example.test',
                      'lead', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z')
            """
        )
        legacy_cid = int(cur_c.lastrowid)
        cur_l = conn.execute(
            """
            INSERT INTO leads (
                profile_id, profile_ids_json, company_name, normalized_name, domain, website,
                country, exclusion_flag, status, workspace_id, pipeline_status,
                created_at, updated_at
            ) VALUES (NULL, NULL, 'Legacy Lead Only Co', 'legacy lead only', 'legacy-lead.example.test',
                      'https://legacy-lead.example.test', 'Australia', 'none', 'approved',
                      'default', 'approved', '2025-01-02T00:00:00Z', '2025-01-02T00:00:00Z')
            """
        )
        legacy_lid = int(cur_l.lastrowid)

    # 2. 不传 profile_id 查询客户列表、概览、导出、详情、改阶段、写纪要、线索详情均兼容不报错
    cust_list = client.get("/api/v1/crm/customers")
    assert cust_list.status_code == 200, cust_list.text
    items = cust_list.json()["items"]
    orphan = next(c for c in items if c["id"] == legacy_cid)
    assert orphan["profile_id"] is None
    assert orphan["profile_ids"] == []
    assert orphan["profile_names"] == []

    # 按特定画像筛选时不会混入无画像历史孤儿记录
    filtered_new = client.get("/api/v1/crm/customers", params={"profile_id": p_new["id"]}).json()["items"]
    assert all(c["id"] != legacy_cid for c in filtered_new)

    # 对历史无画像客户查看详情、推进漏斗阶段、添加沟通纪要均正常成功（不会因 profile_id 为 None 触发 NOT NULL 报错）
    det = client.get(f"/api/v1/crm/customers/{legacy_cid}")
    assert det.status_code == 200, det.text
    st_res = client.post(f"/api/v1/crm/customers/{legacy_cid}/stage", json={"stage": "contacted"})
    assert st_res.status_code == 200 and st_res.json()["stage"] == "contacted"
    note_res = client.post(f"/api/v1/crm/customers/{legacy_cid}/notes", json={"content": "历史空画像客户回访记录"})
    assert note_res.status_code == 200

    lead_det = client.get(f"/api/v1/leads/{legacy_lid}")
    assert lead_det.status_code == 200 and lead_det.json()["profile_ids"] == []
    all_leads = client.get("/api/v1/leads", params={"profile_id": "all"})
    assert all_leads.status_code == 200
    assert any(l["id"] == legacy_lid for l in all_leads.json()["items"])

    # 当后续使用新画像 p_new 找客命中该历史无画像客户时，自动为其补挂上 p_new 的画像关联！
    runner.import_rows(
        p_new["id"],
        [
            {
                "company_name": "Legacy Orphan Importer Ltd",
                "website": "https://legacy-orphan.example.test",
                "phone": "+44 20 7946 0999",
                "acquisition_channel": "bing",
                "_from_discovery": True,
            }
        ],
        filter_noise=True,
    )
    upgraded_orphan = client.get(f"/api/v1/crm/customers/{legacy_cid}").json()["customer"]
    assert upgraded_orphan["profile_id"] == p_new["id"]
    assert upgraded_orphan["profile_ids"] == [p_new["id"]]
    assert upgraded_orphan["phone"] == "+44 20 7946 0999"

    # 3. 模拟旧版 SQLite 表结构（crm_customers.profile_id 与 crm_activities.profile_id 为 NOT NULL）执行 migrate_schema 平滑升级
    legacy_db_file = tmp_path / "legacy_notnull.db"
    raw_conn = sqlite3.connect(legacy_db_file)
    raw_conn.row_factory = sqlite3.Row
    raw_conn.executescript(
        """
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta VALUES ('schema_version', '5');
        CREATE TABLE product_profiles (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, product_lines_json TEXT NOT NULL DEFAULT '[]',
            selling_points_json TEXT NOT NULL DEFAULT '[]', certifications_json TEXT NOT NULL DEFAULT '[]',
            target_markets_json TEXT NOT NULL DEFAULT '[]', buyer_types_json TEXT NOT NULL DEFAULT '[]',
            keywords_json TEXT NOT NULL DEFAULT '{}', hs_codes_json TEXT NOT NULL DEFAULT '[]',
            exclusion_rules_json TEXT NOT NULL DEFAULT '{}', pending_fields_json TEXT NOT NULL DEFAULT '[]',
            extra_json TEXT NOT NULL DEFAULT '{}', is_seed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO product_profiles (id, name, created_at, updated_at) VALUES (7, '旧版档案', '2025-01-01', '2025-01-01');
        CREATE TABLE leads (
            id INTEGER PRIMARY KEY, profile_id INTEGER NOT NULL, company_name TEXT NOT NULL,
            source_count INTEGER NOT NULL DEFAULT 0, cross_verified INTEGER NOT NULL DEFAULT 0,
            exclusion_flag TEXT NOT NULL DEFAULT 'none', tier TEXT NOT NULL DEFAULT 'unrated',
            status TEXT NOT NULL DEFAULT 'new', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE contacts (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE research_cards (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE email_drafts (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, round INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE follow_up_tasks (id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, round INTEGER NOT NULL, offset_days INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE source_records (id INTEGER PRIMARY KEY, lead_id INTEGER, source_type TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE prompt_templates (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, node TEXT NOT NULL, name TEXT NOT NULL, body TEXT NOT NULL, json_schema TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE ai_jobs (id INTEGER PRIMARY KEY, node TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE import_batches (id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
        CREATE TABLE activity_log (id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, action TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE crm_customers (
            id INTEGER PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL, company_name TEXT NOT NULL, domain TEXT,
            stage TEXT NOT NULL DEFAULT 'lead', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO crm_customers (id, workspace_id, profile_id, company_name, domain, stage, created_at, updated_at)
        VALUES (1, 'default', 7, 'Old Schema Buyer', 'old-schema.test', 'lead', '2025-01-01', '2025-01-01');
        CREATE TABLE crm_activities (
            id INTEGER PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
            profile_id INTEGER NOT NULL, customer_id INTEGER NOT NULL,
            activity_type TEXT NOT NULL, title TEXT, content TEXT, created_at TEXT NOT NULL
        );
        """
    )
    migrate_schema(raw_conn)
    cust_cols = {r["name"]: r for r in raw_conn.execute("PRAGMA table_info(crm_customers)").fetchall()}
    act_cols = {r["name"]: r for r in raw_conn.execute("PRAGMA table_info(crm_activities)").fetchall()}
    assert int(cust_cols["profile_id"]["notnull"]) == 0
    assert int(act_cols["profile_id"]["notnull"]) == 0
    backfilled = raw_conn.execute("SELECT profile_id FROM customer_profile_links WHERE customer_id = 1").fetchall()
    assert [int(r["profile_id"]) for r in backfilled] == [7]
    raw_conn.close()
