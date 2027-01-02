"""Haiyu V2 Batch B 定向测试：
1. Schema v11 升级与 outreach_templates 建表及 3 条通用外贸预置模板幂等种子；
2. CRM 多维筛选（profile_id / country / stage / tier / source_channel+channel / has_email / outreach_status / needs_cleaning / q）与任意阶段直跳；
3. CRM 导入（/import/customs、/import/customers、/import-leads）返回 customer_ids / lead_ids 与 cleaning_recommended=True；
4. 开发信模板 CRUD + set-default + template_id 驱动生成 + 逐客户人工改稿（auto_send=False / requires_human_gate=True）；
5. CRM 多维真实聚合分析（空库空结构零伪造 + 多画像多渠道多阶段聚合）；
6. AI 模式编号统一元数据（A/B/C 字段结构、C 与 local_cli 双向兼容且不破坏旧库存值）。

全部离线执行，零外网请求、零自动外发。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.db import dumps, get_conn, migrate_schema
from app.services.ai.providers import build_provider, normalize_mode
from app.services.pipeline.outreach import build_drafts


def _clear_profiles(client) -> None:
    for item in client.get("/api/v1/profiles").json()["items"]:
        res = client.delete(f"/api/v1/profiles/{item['id']}")
        assert res.status_code == 200, res.text


def _create_profile(
    client,
    *,
    name: str = "工业阀门外贸画像",
    product_name: str = "Industrial Ball Valve",
    company_name: str = "FlowTech Valve Co., Ltd.",
    signature: str = "Alex Chen | Export Sales",
) -> dict:
    res = client.post(
        "/api/v1/profiles",
        json={
            "name": name,
            "company_name": company_name,
            "website": "https://flowtech-valves.example.test",
            "location": "China",
            "sender_signature": signature,
            "product_lines": [{"name": product_name, "zh": "工业球阀"}],
            "selling_points": [{"text": "CNC machined stainless steel bodies with OEM branding", "status": "verified"}],
            "buyer_types": ["wholesaler", "distributor", "importer"],
            "keywords": {"core": ["industrial ball valve", "valve distributor"]},
            "target_markets": [{"market": "Germany"}, {"market": "Australia"}],
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


# ---------- 1. Schema v11 与通用开发信模板幂等升级 ----------


def test_schema_v11_outreach_templates_table_seeds_and_v10_migration(client, tmp_path: Path):
    forbidden_legacy = "\u5b9d" + "\u6d0b"
    forbidden_hardcoded_seed = "\u4fdd\u6d0b" + "\u6cf3\u6c60"

    with get_conn() as conn:
        ver = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        assert ver is not None and int(ver["value"]) >= 11
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(outreach_templates)").fetchall()}
        assert {
            "id",
            "workspace_id",
            "name",
            "subject_template",
            "body_en_template",
            "body_zh_template",
            "is_default",
            "is_builtin",
            "created_at",
            "updated_at",
        } <= cols
        draft_cols = {r["name"] for r in conn.execute("PRAGMA table_info(email_drafts)").fetchall()}
        assert "template_id" in draft_cols

    listed = client.get("/api/v1/outreach-templates")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["auto_send"] is False
    assert body["requires_human_gate"] is True
    items = body["items"]
    assert len(items) == 3
    names = {x["name"] for x in items}
    assert names == {"简洁破冰开发信", "产品目录与样品邀请", "官网切入定制开发信"}
    defaults = [x for x in items if x["is_default"]]
    assert len(defaults) == 1 and defaults[0]["name"] == "简洁破冰开发信"
    for tpl in items:
        assert tpl["is_builtin"] is True
        blob = " ".join([tpl["name"], tpl["subject_template"], tpl["body_en_template"], tpl["body_zh_template"]])
        assert forbidden_legacy not in blob
        assert forbidden_hardcoded_seed not in blob

    # 模拟 v10 旧库平滑幂等升级到 v11
    legacy_db = tmp_path / "legacy_v10.db"
    raw_conn = sqlite3.connect(legacy_db)
    raw_conn.row_factory = sqlite3.Row
    raw_conn.executescript(
        """
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta VALUES ('schema_version', '10');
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
        """
    )
    migrate_schema(raw_conn)
    migrate_schema(raw_conn)  # 二次调用验证幂等，不重复插入种子模板
    assert int(raw_conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()["value"]) >= 11
    cnt = raw_conn.execute("SELECT COUNT(*) AS cnt FROM outreach_templates").fetchone()["cnt"]
    assert cnt == 3
    raw_conn.close()


# ---------- 2. CRM 多维筛选与任意阶段直跳 ----------


def test_crm_multidimensional_filters_and_direct_stage_jump(client):
    _clear_profiles(client)
    p1 = _create_profile(client, name="欧洲工业阀门画像", product_name="Industrial Ball Valve")
    p2 = _create_profile(client, name="澳洲管件法兰画像", product_name="Stainless Pipe Fitting")

    # 客户 1：德国、A 级、有邮箱、完整（needs_cleaning=False）、duckduckgo 渠道
    client.post(f"/api/v1/profiles/{p1['id']}/activate")
    c1 = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p1["id"],
            "company_name": "Rhein Valve Wholesale GmbH",
            "website": "https://rhein-valve.example.test",
            "country": "Germany",
            "tier": "A",
            "email": "hans.mueller@rhein-valve.example.test",
            "contact_name": "Hans Mueller",
            "source_channel": "duckduckgo",
            "stage": "lead",
            "expected_amount_usd": 28000,
            "notes": "Met at Frankfurt flow control expo, interested in DN50 ball valves",
        },
    ).json()

    # 客户 2：澳大利亚、无邮箱、未分级（needs_cleaning=True）、customs_import 渠道
    client.post(f"/api/v1/profiles/{p2['id']}/activate")
    c2 = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p2["id"],
            "company_name": "Sydney Fluid Systems Pty Ltd",
            "website": "",
            "country": "Australia",
            "tier": "",
            "email": "",
            "contact_name": "Liam Carter",
            "source_channel": "customs_import",
            "stage": "lead",
            "expected_amount_usd": 14000,
            "notes": "Imported 4 shipments of stainless fittings",
        },
    ).json()

    # 客户 3：德国、C 级、有邮箱、完整（needs_cleaning=False）、customer_import 渠道、直接设为 replied
    client.post(f"/api/v1/profiles/{p1['id']}/activate")
    c3 = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p1["id"],
            "company_name": "Bavaria Plumbing Supply KG",
            "website": "https://bavaria-plumbing.example.test",
            "country": "Germany",
            "tier": "C",
            "email": "anna@bavaria-plumbing.example.test",
            "contact_name": "Anna Weber",
            "source_channel": "customer_import",
            "stage": "replied",
            "expected_amount_usd": 9500,
            "notes": "Requested regional distributor catalog",
        },
    ).json()

    # 为 c1 生成一封待审核开发信草稿，使其 outreach_status 变为 draft
    gen_c1 = client.post(
        "/api/v1/review-queue/generate",
        json={"profile_id": p1["id"], "customer_ids": [c1["id"]]},
    )
    assert gen_c1.status_code == 200, gen_c1.text
    assert gen_c1.json()["auto_send"] is False
    assert gen_c1.json()["requires_human_gate"] is True

    # 1) profile_id 过滤
    res_p1 = client.get("/api/v1/crm/customers", params={"profile_id": p1["id"]}).json()
    assert {x["id"] for x in res_p1["items"]} == {c1["id"], c3["id"]}
    res_p2 = client.get("/api/v1/crm/customers", params={"profile_id": p2["id"]}).json()
    assert [x["id"] for x in res_p2["items"]] == [c2["id"]]

    # 2) country 过滤（支持全称及代码别名如 DE）
    res_de = client.get("/api/v1/crm/customers", params={"country": "Germany"}).json()
    assert {x["id"] for x in res_de["items"]} == {c1["id"], c3["id"]}
    res_de_code = client.get("/api/v1/crm/customers", params={"country": "DE"}).json()
    assert {x["id"] for x in res_de_code["items"]} == {c1["id"], c3["id"]}

    # 3) tier 过滤
    res_tier_a = client.get("/api/v1/crm/customers", params={"tier": "A"}).json()
    assert [x["id"] for x in res_tier_a["items"]] == [c1["id"]]
    res_tier_c = client.get("/api/v1/crm/customers", params={"tier": "C"}).json()
    assert [x["id"] for x in res_tier_c["items"]] == [c3["id"]]

    # 4) source_channel 与旧参数 channel 兼容过滤
    res_sc = client.get("/api/v1/crm/customers", params={"source_channel": "customs_import"}).json()
    assert [x["id"] for x in res_sc["items"]] == [c2["id"]]
    res_legacy_ch = client.get("/api/v1/crm/customers", params={"channel": "duckduckgo"}).json()
    assert [x["id"] for x in res_legacy_ch["items"]] == [c1["id"]]

    # 5) has_email 过滤
    res_has_em = client.get("/api/v1/crm/customers", params={"has_email": "true"}).json()
    assert {x["id"] for x in res_has_em["items"]} == {c1["id"], c3["id"]}
    res_no_em = client.get("/api/v1/crm/customers", params={"has_email": "false"}).json()
    assert [x["id"] for x in res_no_em["items"]] == [c2["id"]]

    # 6) outreach_status 过滤（draft / replied / none）
    res_draft = client.get("/api/v1/crm/customers", params={"outreach_status": "draft"}).json()
    assert [x["id"] for x in res_draft["items"]] == [c1["id"]]
    res_replied = client.get("/api/v1/crm/customers", params={"outreach_status": "replied"}).json()
    assert [x["id"] for x in res_replied["items"]] == [c3["id"]]
    res_none = client.get("/api/v1/crm/customers", params={"outreach_status": "none"}).json()
    assert [x["id"] for x in res_none["items"]] == [c2["id"]]

    # 7) needs_cleaning 过滤
    res_dirty = client.get("/api/v1/crm/customers", params={"needs_cleaning": "true"}).json()
    assert [x["id"] for x in res_dirty["items"]] == [c2["id"]]
    res_clean = client.get("/api/v1/crm/customers", params={"needs_cleaning": "false"}).json()
    assert {x["id"] for x in res_clean["items"]} == {c1["id"], c3["id"]}

    # 8) q 跨 company / contact / email / notes 关键词过滤
    assert [x["id"] for x in client.get("/api/v1/crm/customers", params={"q": "Rhein Valve"}).json()["items"]] == [c1["id"]]
    assert [x["id"] for x in client.get("/api/v1/crm/customers", params={"q": "Liam Carter"}).json()["items"]] == [c2["id"]]
    assert [x["id"] for x in client.get("/api/v1/crm/customers", params={"q": "anna@bavaria"}).json()["items"]] == [c3["id"]]
    assert [x["id"] for x in client.get("/api/v1/crm/customers", params={"q": "Frankfurt DN50"}).json()["items"]] == [c1["id"]]

    # 9) 直接改状态：无需线性推进，通过 PATCH /customers/{id} 和 POST /customers/{id}/stage 直接跳到任意合法阶段
    patch_jump = client.patch(
        f"/api/v1/crm/customers/{c1['id']}",
        json={"stage": "quoting", "notes": "Sent formal quotation sheet", "expected_amount_usd": 35000},
    )
    assert patch_jump.status_code == 200, patch_jump.text
    assert patch_jump.json()["stage"] == "quoting"
    assert patch_jump.json()["notes"] == "Sent formal quotation sheet"
    assert patch_jump.json()["expected_amount_usd"] == 35000.0

    stage_jump_won = client.post(f"/api/v1/crm/customers/{c1['id']}/stage", json={"stage": "won"})
    assert stage_jump_won.status_code == 200, stage_jump_won.text
    assert stage_jump_won.json()["stage"] == "won"

    # 支持从 won 回跳到 sampling 或跳到 dormant
    stage_jump_back = client.patch(f"/api/v1/crm/customers/{c1['id']}", json={"stage": "sampling"})
    assert stage_jump_back.status_code == 200 and stage_jump_back.json()["stage"] == "sampling"
    stage_jump_dormant = client.post(f"/api/v1/crm/customers/{c2['id']}/stage", json={"stage": "dormant"})
    assert stage_jump_dormant.status_code == 200 and stage_jump_dormant.json()["stage"] == "dormant"

    # stage 参数过滤校验
    res_sampling = client.get("/api/v1/crm/customers", params={"stage": "sampling"}).json()
    assert [x["id"] for x in res_sampling["items"]] == [c1["id"]]
    res_multi_stage = client.get("/api/v1/crm/customers", params={"stage": "sampling,dormant"}).json()
    assert {x["id"] for x in res_multi_stage["items"]} == {c1["id"], c2["id"]}

    # 非法 stage 返回 400
    assert client.patch(f"/api/v1/crm/customers/{c1['id']}", json={"stage": "invalid_stage"}).status_code == 400
    assert client.post(f"/api/v1/crm/customers/{c1['id']}/stage", json={"stage": "invalid_stage"}).status_code == 400


# ---------- 3. CRM 三类导入接口 cleaning_recommended 与 IDs 列表 ----------


def test_crm_imports_return_ids_and_cleaning_recommended(client):
    _clear_profiles(client)
    prof = _create_profile(client, name="海关与名录导入画像")
    client.post(f"/api/v1/profiles/{prof['id']}/activate")

    # 1) /api/v1/crm/import/customs
    customs_res = client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": prof["id"],
            "target": "crm",
            "rows": [
                {
                    "buyer_name": "Pacific Flow Controls Inc",
                    "hs_code": "848180",
                    "country": "United States",
                    "amount_usd": "19500",
                    "product_desc": "Stainless Steel Ball Valves",
                }
            ],
        },
    )
    assert customs_res.status_code == 200, customs_res.text
    customs_body = customs_res.json()
    assert customs_body["cleaning_recommended"] is True
    assert len(customs_body["customer_ids"]) == 1
    assert isinstance(customs_body["lead_ids"], list)
    assert customs_body["auto_send"] is False

    # 2) /api/v1/crm/import/customers
    dir_res = client.post(
        "/api/v1/crm/import/customers",
        json={
            "profile_id": prof["id"],
            "target": "crm",
            "rows": [
                {
                    "company_name": "Nordic Industrial Piping AB",
                    "website": "https://nordic-piping.example.test",
                    "country": "Sweden",
                    "email": "info@nordic-piping.example.test",
                }
            ],
        },
    )
    assert dir_res.status_code == 200, dir_res.text
    dir_body = dir_res.json()
    assert dir_body["cleaning_recommended"] is True
    assert len(dir_body["customer_ids"]) == 1
    assert isinstance(dir_body["lead_ids"], list)
    assert dir_body["auto_send"] is False

    # 3) /api/v1/crm/import-leads
    lead_imp = client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": prof["id"],
            "rows": [
                {
                    "company_name": " Rotterdam Valve Depot BV",
                    "website": "https://rotterdam-valve.example.test",
                    "country": "Netherlands",
                    "email": "purchasing@rotterdam-valve.example.test",
                }
            ],
        },
    ).json()
    lid = lead_imp["lead_ids"][0]

    crm_from_leads = client.post(
        "/api/v1/crm/import-leads",
        params={"profile_id": prof["id"], "include_all": True},
    )
    assert crm_from_leads.status_code == 200, crm_from_leads.text
    from_leads_body = crm_from_leads.json()
    assert from_leads_body["cleaning_recommended"] is True
    assert lid in from_leads_body["lead_ids"]
    assert len(from_leads_body["customer_ids"]) == 1
    assert from_leads_body["auto_send"] is False


# ---------- 4. 开发信模板 CRUD + 默认切换 + template_id 生成 + 逐客户人工编辑 ----------


def test_outreach_templates_crud_default_and_template_driven_generation(client):
    _clear_profiles(client)
    prof = _create_profile(
        client,
        name="精密球阀出口画像",
        product_name="Sanitary Butterfly Valve",
        company_name="Apex Flow Equipment Ltd.",
        signature="Sarah Lin | International Sales",
    )
    client.post(f"/api/v1/profiles/{prof['id']}/activate")

    initial_tpls = client.get("/api/v1/outreach-templates").json()["items"]
    assert len(initial_tpls) == 3
    builtin_default = next(t for t in initial_tpls if t["is_default"])
    builtin_catalog = next(t for t in initial_tpls if t["name"] == "产品目录与样品邀请")

    # 预置模板不允许删除（保护内置种子），返回 400
    del_builtin = client.delete(f"/api/v1/outreach-templates/{builtin_default['id']}")
    assert del_builtin.status_code == 400

    # 新建自定义模板（初始非默认）
    created_res = client.post(
        "/api/v1/outreach-templates",
        json={
            "name": "展会老客回访模板",
            "subject_template": "[CustomSpec] {{product}} specification for {{company_name}}",
            "body_en_template": (
                "Dear {{contact_name}},\n\n"
                "Regarding {{hook}}, our team prepared tailored {{product}} datasheets for {{country}} buyers. "
                "We support {{selling_point}}.\n\n"
                "Warm regards,\n{{signature}}"
            ),
            "body_zh_template": "您好，针对贵司「{{hook}}」，我们整理了适用于{{country}}市场的{{product}}技术规格书。",
            "is_default": False,
        },
    )
    assert created_res.status_code == 200, created_res.text
    custom_tpl = created_res.json()
    assert custom_tpl["is_builtin"] is False
    assert custom_tpl["is_default"] is False
    assert custom_tpl["auto_send"] is False
    assert custom_tpl["requires_human_gate"] is True

    # PUT 更新自定义模板
    upd_res = client.put(
        f"/api/v1/outreach-templates/{custom_tpl['id']}",
        json={"name": "展会与技术规格切入模板"},
    )
    assert upd_res.status_code == 200, upd_res.text
    assert upd_res.json()["name"] == "展会与技术规格切入模板"

    # 导入两条买家线索用于验证默认模板生成、指定 template_id 生成与逐客户手工改稿
    imp = client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": prof["id"],
            "rows": [
                {
                    "company_name": "Hamburg Hygienic Process GmbH",
                    "website": "https://hamburg-hygienic.example.test",
                    "country": "Germany",
                    "contact_name": "Klaus Richter",
                    "email": "purchasing@hamburg-hygienic.example.test",
                },
                {
                    "company_name": "Melbourne Dairy Engineering Pty",
                    "website": "https://melbourne-dairy.example.test",
                    "country": "Australia",
                    "contact_name": " Emma Wilson",
                    "email": "sourcing@melbourne-dairy.example.test",
                },
            ],
        },
    ).json()
    lead1_id, lead2_id = imp["lead_ids"]

    # (A) 不传 template_id 生成 -> 自动采用当前 is_default 模板（简洁破冰开发信）
    gen_default = client.post(
        "/api/v1/review-queue/generate",
        json={"profile_id": prof["id"], "lead_ids": [lead1_id]},
    )
    assert gen_default.status_code == 200, gen_default.text
    gen_def_body = gen_default.json()
    assert gen_def_body["auto_send"] is False
    assert gen_def_body["requires_human_gate"] is True
    assert gen_def_body["template_id"] == builtin_default["id"]
    item1 = gen_def_body["items"][0]
    assert item1["template_id"] == builtin_default["id"]
    assert "Sanitary Butterfly Valve supply inquiry for Hamburg Hygienic Process GmbH" == item1["subject"]
    assert item1["requires_human_gate"] is True
    assert item1["auto_send"] is False

    # (B) 显式指定 custom_tpl 的 template_id 为客户 2 生成草稿
    gen_custom = client.post(
        "/api/v1/review-queue/generate",
        json={"profile_id": prof["id"], "lead_ids": [lead2_id], "template_id": custom_tpl["id"]},
    )
    assert gen_custom.status_code == 200, gen_custom.text
    gen_cus_body = gen_custom.json()
    assert gen_cus_body["template_id"] == custom_tpl["id"]
    item2 = gen_cus_body["items"][0]
    assert item2["template_id"] == custom_tpl["id"]
    assert item2["subject"] == "[CustomSpec] Sanitary Butterfly Valve specification for Melbourne Dairy Engineering Pty"
    assert "Dear Emma Wilson," in item2["body_en"]
    assert "Australia buyers" in item2["body_en"]
    assert "Sarah Lin | International Sales" in item2["body_en"]

    # 不存在的 template_id 返回 404
    bad_gen = client.post(
        "/api/v1/review-queue/generate",
        json={"profile_id": prof["id"], "lead_ids": [lead1_id], "template_id": 999999},
    )
    assert bad_gen.status_code == 404

    # (C) POST /{id}/set-default 切换默认模板为「产品目录与样品邀请」，随后缺省调用 build_drafts 自动使用新默认模板
    set_def = client.post(f"/api/v1/outreach-templates/{builtin_catalog['id']}/set-default")
    assert set_def.status_code == 200, set_def.text
    assert set_def.json()["is_default"] is True
    all_after_set = {x["id"]: x for x in client.get("/api/v1/outreach-templates").json()["items"]}
    assert all_after_set[builtin_catalog["id"]]["is_default"] is True
    assert all_after_set[builtin_default["id"]]["is_default"] is False

    direct_draft = build_drafts(
        {"company_name": "Toronto Flow Depot", "website": "https://toronto-flow.example.test", "country": "Canada"},
        prof,
        {"hook": {"text": "food grade process valves", "source_url": "https://toronto-flow.example.test"}},
    )
    assert direct_draft["template_id"] == builtin_catalog["id"]
    assert "catalog & sample options for Toronto Flow Depot" in direct_draft["subject"]
    assert direct_draft["auto_send"] is False
    assert direct_draft["requires_human_gate"] is True

    # (D) 逐客户手工改稿：编辑客户 1 的草稿不影响客户 2 的草稿和原模板，且继续保持 requires_human_gate=True
    edited_res = client.post(
        f"/api/v1/review-queue/{item1['draft_id']}/save",
        json={
            "subject": "Tailored note for Hamburg Hygienic team",
            "body_en": "Hello Klaus,\n\nSharing our sanitary butterfly valve overview for your review.\n\nBest,\nSarah Lin",
        },
    )
    assert edited_res.status_code == 200, edited_res.text
    edited_item = edited_res.json()
    assert edited_item["subject"] == "Tailored note for Hamburg Hygienic team"
    assert edited_item["requires_human_gate"] is True
    assert edited_item["auto_send"] is False

    queue_map = {
        x["lead_id"]: x
        for x in client.get("/api/v1/review-queue", params={"profile_id": prof["id"]}).json()["items"]
    }
    assert queue_map[lead1_id]["subject"] == "Tailored note for Hamburg Hygienic team"
    assert queue_map[lead2_id]["subject"] == "[CustomSpec] Sanitary Butterfly Valve specification for Melbourne Dairy Engineering Pty"

    # (E) 验证 POST /api/v1/pipeline/step/draft 与 POST /api/v1/outreach-templates/generate 均支持 template_id
    step_draft_res = client.post(
        "/api/v1/pipeline/step/draft",
        json={"profile_id": prof["id"], "lead_ids": [lead1_id], "template_id": custom_tpl["id"]},
    )
    assert step_draft_res.status_code == 200, step_draft_res.text
    q_after_step = {
        x["lead_id"]: x
        for x in client.get("/api/v1/review-queue", params={"profile_id": prof["id"]}).json()["items"]
    }
    assert q_after_step[lead1_id]["template_id"] == custom_tpl["id"]
    assert q_after_step[lead1_id]["subject"].startswith("[CustomSpec]")
    assert q_after_step[lead1_id]["requires_human_gate"] is True

    alias_gen = client.post(
        "/api/v1/outreach-templates/generate",
        json={"profile_id": prof["id"], "lead_ids": [lead1_id], "template_id": builtin_catalog["id"]},
    )
    assert alias_gen.status_code == 200, alias_gen.text
    assert alias_gen.json()["template_id"] == builtin_catalog["id"]
    assert alias_gen.json()["auto_send"] is False
    assert alias_gen.json()["requires_human_gate"] is True

    # (F) 将自定义模板设为默认后删除自定义模板 -> 成功删除并自动回退保留一个默认模板
    client.post(f"/api/v1/outreach-templates/{custom_tpl['id']}/set-default")
    del_custom = client.delete(f"/api/v1/outreach-templates/{custom_tpl['id']}")
    assert del_custom.status_code == 200 and del_custom.json()["deleted_id"] == custom_tpl["id"]
    remaining = client.get("/api/v1/outreach-templates").json()["items"]
    assert len(remaining) == 3
    assert sum(1 for x in remaining if x["is_default"]) == 1


# ---------- 5. CRM 多维分析（空库空结构 + 真实 SQLite 聚合） ----------


def test_crm_analytics_empty_structure_and_real_sqlite_aggregation(client):
    _clear_profiles(client)

    # 1) 空库：所有聚合必须返回真实空/0 结构，绝不伪造任何业务数字
    empty_res = client.get("/api/v1/crm/analytics")
    assert empty_res.status_code == 200, empty_res.text
    empty = empty_res.json()
    assert empty["auto_send"] is False
    assert empty["requires_human_gate"] is True
    assert empty["total_customers"] == 0
    assert empty["won_count"] == 0
    assert empty["won_rate"] == 0.0
    assert empty["expected_amount_usd"] == 0.0
    assert empty["country_distribution"] == []
    assert empty["tier_distribution"] == []
    assert empty["tier_counts"] == {"A": 0, "B": 0, "C": 0, "unrated": 0}
    assert empty["source_channel_conversion"] == []
    assert empty["profile_comparison"] == []
    assert empty["recent_activity_trend"] == []
    assert empty["stage_funnel"]["total"] == 0
    assert all(s["count"] == 0 for s in empty["stage_funnel"]["stages"])

    # 2) 写入跨 2 个画像、多国家、多阶段、多等级、多来源渠道的真实客户与活动记录
    p_eu = _create_profile(client, name="欧洲流体设备画像")
    p_na = _create_profile(client, name="北美暖通配件画像")

    client.post(f"/api/v1/profiles/{p_eu['id']}/activate")
    c_de_won = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p_eu["id"],
            "company_name": "Berlin Flow Tech GmbH",
            "website": "https://berlin-flow.example.test",
            "country": "Germany",
            "tier": "A",
            "email": "buy@berlin-flow.example.test",
            "source_channel": "duckduckgo",
            "stage": "lead",
            "expected_amount_usd": 20000,
        },
    ).json()
    client.post(f"/api/v1/crm/customers/{c_de_won['id']}/stage", json={"stage": "won"})
    client.post(f"/api/v1/crm/customers/{c_de_won['id']}/notes", json={"content": "First container PO confirmed"})

    c_de_replied = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p_eu["id"],
            "company_name": "Munich Valve Distribution GmbH",
            "website": "https://munich-valve.example.test",
            "country": "Germany",
            "tier": "B",
            "email": "info@munich-valve.example.test",
            "source_channel": "duckduckgo",
            "stage": "replied",
            "expected_amount_usd": 10000,
        },
    ).json()
    assert c_de_replied["id"]

    client.post(f"/api/v1/profiles/{p_na['id']}/activate")
    c_us_lead = client.post(
        "/api/v1/crm/customers",
        json={
            "profile_id": p_na["id"],
            "company_name": "Texas HVAC Supply LLC",
            "website": "https://texas-hvac.example.test",
            "country": "United States",
            "tier": "C",
            "email": "orders@texas-hvac.example.test",
            "source_channel": "customs_import",
            "stage": "lead",
            "expected_amount_usd": 15000,
        },
    ).json()
    assert c_us_lead["id"]

    # 全局聚合断言
    full = client.get("/api/v1/crm/analytics").json()
    assert full["total_customers"] == 3
    assert full["won_count"] == 1
    assert full["won_rate"] == 33.3
    assert full["expected_amount_usd"] == 45000.0

    by_country = {x["country"]: x for x in full["country_distribution"]}
    assert by_country["Germany"]["count"] == 2
    assert by_country["Germany"]["won_count"] == 1
    assert by_country["United States"]["count"] == 1

    assert full["stage_funnel"]["counts"]["won"] == 1
    assert full["stage_funnel"]["counts"]["replied"] == 1
    assert full["stage_funnel"]["counts"]["lead"] == 1
    # 漏斗累计转化：3 个客户均到达 lead，2 个到达 replied/won（contacted_or_beyond=2 -> lead->contacted = 66.7%）
    conv_map = {(c["from"], c["to"]): c["rate"] for c in full["stage_funnel"]["conversions"]}
    assert conv_map[("lead", "contacted")] == 66.7
    assert conv_map[("quoting", "won")] == 100.0

    by_tier = {x["tier"]: x for x in full["tier_distribution"]}
    assert by_tier["A"]["count"] == 1 and by_tier["A"]["won_count"] == 1
    assert by_tier["B"]["count"] == 1
    assert by_tier["C"]["count"] == 1
    assert by_tier["unrated"]["count"] == 0

    by_ch = {x["source_channel"]: x for x in full["source_channel_conversion"]}
    assert by_ch["duckduckgo"]["total"] == 2
    assert by_ch["duckduckgo"]["contacted_or_beyond"] == 2
    assert by_ch["duckduckgo"]["won_count"] == 1
    assert by_ch["duckduckgo"]["won_rate"] == 50.0
    assert by_ch["customs_import"]["total"] == 1
    assert by_ch["customs_import"]["won_count"] == 0

    by_prof = {x["profile_id"]: x for x in full["profile_comparison"]}
    assert by_prof[p_eu["id"]]["customer_count"] == 2
    assert by_prof[p_eu["id"]]["won_count"] == 1
    assert by_prof[p_eu["id"]]["tier_a_count"] == 1
    assert by_prof[p_na["id"]]["customer_count"] == 1
    assert by_prof[p_na["id"]]["won_count"] == 0

    assert len(full["recent_activity_trend"]) >= 1
    total_events = sum(d["count"] for d in full["recent_activity_trend"])
    assert total_events >= 5  # 3 create + 1 stage_change + 1 note

    # 按单画像筛选 analytics (?profile_id=p_eu)
    scoped_eu = client.get("/api/v1/crm/analytics", params={"profile_id": p_eu["id"]}).json()
    assert scoped_eu["selected_profile_id"] == p_eu["id"]
    assert scoped_eu["total_customers"] == 2
    assert scoped_eu["won_rate"] == 50.0
    assert [x["country"] for x in scoped_eu["country_distribution"]] == ["Germany"]
    assert [x["profile_id"] for x in scoped_eu["profile_comparison"]] == [p_eu["id"]]


# ---------- 6. AI 模式编号统一元数据（A / B / C 兼容 local_cli 且不破坏旧库存值） ----------


def test_unified_ai_modes_metadata_and_legacy_local_cli_storage_compatibility(client, tmp_path: Path, monkeypatch):
    # normalize_mode 将 C 与 local_cli 统一映射到同一展示位 "C"
    assert normalize_mode("A") == "A"
    assert normalize_mode("b") == "B"
    assert normalize_mode("C") == "C"
    assert normalize_mode("c") == "C"
    assert normalize_mode("local_cli") == "C"
    assert normalize_mode("LOCAL_CLI") == "C"

    st = client.get("/api/v1/settings").json()
    assert st["ai_mode"] == "A"
    assert st["ai_mode_code"] == "A"
    assert "M1 尚未启用" not in st["mode_c_note"]
    assert "模式 C" in st["mode_c_note"] and "CLI" in st["mode_c_note"]

    modes = st["ai_modes"]
    assert [m["code"] for m in modes] == ["A", "B", "C"]
    mode_map = {m["code"]: m for m in modes}
    assert mode_map["A"]["name"] == "网页联动" and mode_map["A"]["value"] == "A"
    assert mode_map["B"]["name"] == "API 直连" and mode_map["B"]["value"] == "B"
    assert mode_map["C"]["name"] == "本机 CLI" and mode_map["C"]["value"] == "C"
    assert set(mode_map["C"]["aliases"]) == {"C", "local_cli"}
    for code in ("A", "B", "C"):
        assert isinstance(mode_map[code]["fields"], list) and len(mode_map[code]["fields"]) >= 2

    # 1) 直接模拟旧库已存 settings.ai_mode = "local_cli"：读取不得篡改旧库存值，且对外展示位统一映射为 "C"
    with get_conn() as conn:
        conn.execute(
            "UPDATE settings SET value = ? WHERE key = 'ai_mode'",
            (dumps("local_cli"),),
        )
    legacy_read = client.get("/api/v1/settings").json()
    assert legacy_read["ai_mode"] == "local_cli"  # 旧库存值完好保留
    assert legacy_read["ai_mode_code"] == "C"
    assert legacy_read["ai_mode_display"] == "C"

    with get_conn() as conn:
        raw_db_val = json.loads(conn.execute("SELECT value FROM settings WHERE key = 'ai_mode'").fetchone()["value"])
    assert raw_db_val == "local_cli"

    # 2) PUT /api/v1/settings 支持传 "C" 与 "local_cli"，两者均路由到统一 LocalCliProvider
    fake_cli_dir = tmp_path / "trusted_cli"
    fake_cli_dir.mkdir()
    fake_gemini = fake_cli_dir / "gemini"
    fake_gemini.write_text("#!/bin/sh\necho '{\"ok\": true}'\n", encoding="utf-8")
    fake_gemini.chmod(0o755)
    monkeypatch.setenv("HAIYU_TEST_CLI_TRUSTED_DIRS", str(fake_cli_dir))

    put_c = client.put(
        "/api/v1/settings",
        json={
            "ai_mode": "C",
            "local_cli_provider": "gemini",
            "local_cli_custom_paths": {"gemini": str(fake_gemini)},
        },
    )
    assert put_c.status_code == 200, put_c.text
    assert put_c.json()["ai_mode"] == "C"
    assert put_c.json()["ai_mode_code"] == "C"

    provider_c = build_provider("C")
    provider_legacy = build_provider("local_cli")
    assert provider_c.mode == "C"
    assert provider_legacy.mode == "C"
    assert '"ok": true' in provider_c.complete("ping")
    assert '"ok": true' in provider_legacy.complete("ping")

    # 3) 显式 PUT "local_cli" 仍兼容保存且展示码仍为 "C"
    put_legacy = client.put("/api/v1/settings", json={"ai_mode": "local_cli"})
    assert put_legacy.status_code == 200, put_legacy.text
    assert put_legacy.json()["ai_mode"] == "local_cli"
    assert put_legacy.json()["ai_mode_code"] == "C"

    # 4) 云端发布环境（CURSOR_APP_ID=1）下统一禁用 C 与 local_cli，并同步反映在 mode_c_available 元数据中
    monkeypatch.setenv("CURSOR_APP_ID", "published-demo")
    monkeypatch.setattr("app.main.require_request_viewer", lambda _req: {"sub": "test-user"})
    pub_res = client.get("/api/v1/settings")
    assert pub_res.status_code == 200, pub_res.text
    pub_st = pub_res.json()
    assert pub_st["mode_c_available"] is False
    pub_modes = {m["code"]: m for m in pub_st["ai_modes"]}
    assert pub_modes["C"]["available"] is False
    assert client.put("/api/v1/settings", json={"ai_mode": "C"}).status_code == 400
    assert client.put("/api/v1/settings", json={"ai_mode": "local_cli"}).status_code == 400
