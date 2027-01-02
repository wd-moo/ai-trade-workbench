"""三期后端改造完整单测：
1. 多数据源 + 多国家批量找客 + 免 Key RPA / 白名单 CLI / OSM Overpass + 实时进度与上次结果
2. 三级主键去重 + 非破坏性智能合并 + 四层过滤 + 5 类状态标记
3. 客户画像自动命名（重名追加序号）+ AI 对话框 Skill 引导接口
4. AI 机器人自动运行模式（状态机、红灯人工介入与恢复、滚动日志、每日报告与 SSRF 防护 Webhook）
5. 模块注册表收敛（开发信 / 客户画像 embed_in=discovery / 退订黑名单 CRM 子功能）

全部外部请求、浏览器与子进程均通过离线 mock 验证，不发任何真实外网请求。
"""

from __future__ import annotations

import json
import os
import socket
import stat
from pathlib import Path

import httpx
import pytest

from app.services.crm import dedup
from app.services.pipeline import rpa, runner, search
from app.services.robot import validate_report_webhook_url
from app.timeutil import today_iso


def _make_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ---------- 1. 多数据源 + 多国家 + 免 Key RPA / Overpass + 实时进度与上次结果 ----------


def test_rpa_not_installed_returns_structured_install_guide_without_500_or_fake_data(client, monkeypatch):
    monkeypatch.setattr(rpa, "_playwright_available", lambda: False)
    monkeypatch.setattr(rpa, "_discover_gmaps_scraper_cli", lambda configured_path="": "")
    assert client.put("/api/v1/settings", json={"rpa_channels_enabled": True}).status_code == 200

    channels = {c["id"]: c for c in client.get("/api/v1/channels").json()["items"]}
    assert channels["google_maps_rpa"]["requires_api_key"] is False
    assert channels["google_maps_rpa"]["configured"] is False
    assert channels["google_maps_rpa"]["status"] == "needs_install"
    assert "playwright" in channels["google_maps_rpa"]["install_guide"]["pip_command"]
    assert channels["google_search_rpa"]["status"] == "needs_install"

    for ch in ("google_maps_rpa", "google_search_rpa"):
        res = client.post("/api/v1/pipeline/step/collect", json={"channel": ch, "keywords": "pool distributor"})
        assert res.status_code == 400, res.text
        detail = res.json()["detail"]
        assert detail["code"] == "rpa_not_installed"
        assert "pip install playwright && playwright install chromium" in detail["pip_command"]

    assert client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"] == []


def test_rpa_disabled_blocks_collect_even_when_runtime_ready(client, monkeypatch):
    monkeypatch.setattr(rpa, "_playwright_available", lambda: True)
    monkeypatch.setattr(
        runner,
        "search_google_maps_rpa",
        lambda q, limit=8: (_ for _ in ()).throw(AssertionError("RPA 禁用时不得真正抓取")),
    )
    channels = {c["id"]: c for c in client.get("/api/v1/channels").json()["items"]}
    assert channels["google_maps_rpa"]["enabled"] is False
    assert channels["google_maps_rpa"]["status"] != "ready"
    assert channels["google_maps_rpa"]["ui_status"] == "placeholder"
    for ch in ("google_maps_rpa", "google_search_rpa"):
        res = client.post("/api/v1/pipeline/step/collect", json={"channel": ch, "keywords": "pool distributor"})
        assert res.status_code == 400, res.text
        assert "启用" in str(res.json()["detail"])
    assert client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"] == []


def test_gmaps_scraper_cli_whitelist_security_and_execution(client, tmp_path, monkeypatch):
    monkeypatch.setattr(rpa, "_playwright_available", lambda: False)
    trusted_dir = tmp_path / "trusted_gmaps_bin"
    trusted_dir.mkdir()
    monkeypatch.setenv("HAIYU_TEST_CLI_TRUSTED_DIRS", str(trusted_dir))

    # 1. 非法路径、命令注入、路径穿越、非标准文件名、指向通用解释器的符号链接全部拦截
    bad_paths = [
        "google-maps-scraper",
        "/tmp/evil/google-maps-scraper",
        "/bin/sh",
        f"{trusted_dir}/google-maps-scraper; id",
        f"{trusted_dir}/../trusted_gmaps_bin/google-maps-scraper",
        f"{trusted_dir}/other-binary",
    ]
    _make_exec(trusted_dir / "other-binary", "echo nope\n")
    for bp in bad_paths:
        r = client.put("/api/v1/settings", json={"gmaps_scraper_cli_path": bp})
        assert r.status_code == 400, f"应拦截非法路径: {bp}"

    if os.path.exists("/bin/sh"):
        sym = trusted_dir / "google-maps-scraper"
        sym.symlink_to("/bin/sh")
        assert client.put("/api/v1/settings", json={"gmaps_scraper_cli_path": str(sym)}).status_code == 400
        sym.unlink()

    # 2. 合法白名单 google-maps-scraper 二进制执行（验证无 shell=True，解析商家名/官网/电话/地址/评分）
    argv_record = tmp_path / "gmaps_argv.txt"
    cli_bin = _make_exec(
        trusted_dir / "google-maps-scraper",
        f'''printf "%s\\n" "$@" > "{argv_record}"
while [ "$#" -gt 0 ]; do
  if [ "$1" = "-results" ]; then OUT="$2"; shift 2; else shift; fi
done
cat <<'EOF' > "$OUT"
{{"title":"Pacific Leisure Pools","website":"https://pacificleisure.example.test","phone":"+1 713-555-0144","address":"800 Westheimer Rd, Houston, TX","review_rating":4.7,"category":"Swimming pool supply store"}}
{{"title":"Amazon Aggregator Noise","website":"https://www.amazon.com/dp/B001","phone":"","address":""}}
EOF
''',
    )
    save_ok = client.put("/api/v1/settings", json={"gmaps_scraper_cli_path": str(cli_bin), "rpa_channels_enabled": True})
    assert save_ok.status_code == 200

    res = client.post(
        "/api/v1/pipeline/step/collect",
        json={"channel": "google_maps_rpa", "keywords": "pool supply", "country": "United States"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["imported"]["created"] == 1
    assert body["imported"]["noise_filtered"] == 1  # Amazon 聚合链接已被第二层噪音过滤剔除
    recorded_args = argv_record.read_text(encoding="utf-8").splitlines()
    assert "-input" in recorded_args and "-results" in recorded_args and "-json" in recorded_args

    leads = client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"]
    assert len(leads) == 1
    assert leads[0]["company_name"] == "Pacific Leisure Pools"
    assert leads[0]["phone"] == "+1 713-555-0144"
    assert leads[0]["rating"] == 4.7
    assert leads[0]["acquisition_channel"] == "google_maps_rpa"


def test_rpa_captcha_triggers_needs_human_intervention_and_robot_red_light(client, monkeypatch):
    assert client.put("/api/v1/settings", json={"rpa_channels_enabled": True}).status_code == 200
    monkeypatch.setattr(rpa, "_playwright_available", lambda: True)
    monkeypatch.setattr(
        runner,
        "search_google_search_rpa",
        lambda q, limit=4: (_ for _ in ()).throw(
            rpa.HumanInterventionRequired(
                channel="google_search_rpa",
                kind="captcha",
                title="Google 搜索检测到验证码拦截",
                detail="发现 google.com/sorry 页面，需人工确认",
            )
        ),
    )

    res = client.post(
        "/api/v1/pipeline/step/collect",
        json={"channels": ["google_search_rpa"], "keywords": "pool equipment"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["needs_human_intervention"] is True
    assert data["status"] == "needs_human_intervention"
    intervention_id = data["intervention_id"]
    run_id = data["run_id"]

    # 实时进度接口反映 needs_human_intervention
    prog = client.get(f"/api/v1/pipeline/runs/{run_id}/progress").json()
    assert prog["needs_human_intervention"] is True
    assert any(ev["needs_human_intervention"] is True for ev in prog["events"])

    # AI 机器人服务已联动亮红灯并记录待处理介入项
    robot_st = client.get("/api/v1/robot/status").json()
    assert robot_st["status"] == "needs_human"
    assert robot_st["is_alert"] is True and robot_st["red_light"] is True
    assert robot_st["pending_interventions_count"] >= 1

    # 人工处理完成后一键恢复运行
    resolved = client.post(
        f"/api/v1/robot/interventions/{intervention_id}/resolve",
        json={"action": "resume", "resolution": "已在浏览器完成验证并放行"},
    )
    assert resolved.status_code == 200, resolved.text
    after_st = client.get("/api/v1/robot/status").json()
    assert after_st["status"] == "running"
    assert after_st["is_alert"] is False
    assert after_st["pending_interventions_count"] == 0


def test_multi_channel_multi_country_with_osm_overpass_customs_progress_and_latest(client, monkeypatch):
    # 0. 空库时 /pipeline/runs/latest 正常返回空态
    for p in client.get("/api/v1/profiles").json()["items"]:
        client.delete(f"/api/v1/profiles/{p['id']}")
    empty_latest = client.get("/api/v1/pipeline/runs/latest")
    assert empty_latest.status_code == 200 and empty_latest.json()["run"] is None

    prof = client.post("/api/v1/profiles", json={"name": "户外泳池测试"}).json()
    client.post(f"/api/v1/profiles/{prof['id']}/activate")

    # 1. 先导入一条海关提单买家（无电话，仅有官网与采购记录），验证后续多数据源联合检索 + 多源交叉验证
    client.post(
        "/api/v1/crm/import/customs",
        json={
            "target": "crm",
            "rows": [
                {
                    "buyer_name": "EuroPool Handel GmbH",
                    "hs_code": "9506.99",
                    "country": "Germany",
                    "product_desc": "Inflatable Swimming Pool",
                    "amount_usd": "25000",
                    "website": "https://europool-handel.example.test",
                }
            ]
        },
    )

    # 2. Mock DuckDuckGo 与 OpenStreetMap Overpass 官方接口（同时验证 Overpass 固定域名 SSRF 防护）
    with pytest.raises(search.SearchProviderError, match="SSRF"):
        search._assert_fixed_overpass_url("https://evil.example.com/api/interpreter")

    overpass_calls: list[str] = []

    class FakeOverpassClient:
        def __init__(self, *, follow_redirects=False, **kwargs):
            assert follow_redirects is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, *, data=None, **kwargs):
            assert url == "https://overpass-api.de/api/interpreter"
            overpass_calls.append(str((data or {}).get("data") or ""))
            ql = str((data or {}).get("data") or "")
            if "Germany" in ql:
                elements = [
                    {
                        "type": "node",
                        "id": 101,
                        "tags": {
                            "name": "EuroPool Handel",
                            "website": "https://www.europool-handel.example.test/contact",
                            "phone": "+49 30 5550199",
                            "addr:city": "Berlin",
                            "addr:country": "Germany",
                            "shop": "swimming_pool",
                        },
                    }
                ]
            else:
                elements = [
                    {
                        "type": "node",
                        "id": 102,
                        "tags": {
                            "name": "Austin Backyard Pools LLC",
                            "website": "https://austinbackyard.example.test",
                            "phone": "+1 512-555-0188",
                            "addr:city": "Austin",
                            "addr:country": "United States",
                            "shop": "swimming_pool",
                        },
                    }
                ]
            return httpx.Response(200, json={"elements": elements}, request=httpx.Request("POST", url))

    monkeypatch.setattr(search.httpx, "Client", FakeOverpassClient)
    monkeypatch.setattr(
        runner,
        "search_public_web",
        lambda q, limit=4: [
            {
                "company_name": "SunState Pool Distributors",
                "website": "https://sunstate-dist.example.test/",
                "domain": "sunstate-dist.example.test",
                "source_type": "public_search",
            },
            {
                "company_name": "Indeed Job Noise",
                "website": "https://www.indeed.com/jobs?q=pool",
                "domain": "indeed.com",
                "source_type": "public_search",
            },
        ]
        if "United States" in q
        else [],
    )

    # 3. 联合勾选 3 个数据源 × 2 个国家一次运行
    collect_res = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "channels": ["duckduckgo", "osm_overpass", "customs_import"],
            "countries": ["United States", "Germany"],
            "keywords": "pool",
        },
    )
    assert collect_res.status_code == 200, collect_res.text
    c_body = collect_res.json()
    run_id = c_body["run_id"]
    assert overpass_calls

    # 4. 校验实时进度接口 GET /api/v1/pipeline/runs/{run_id}/progress
    progress = client.get(f"/api/v1/pipeline/runs/{run_id}/progress").json()
    assert progress["run_id"] == run_id
    assert progress["progress_pct"] == 100
    assert set(progress["channels"]) == {"duckduckgo", "osm_overpass", "customs_import"}
    assert progress["countries"] == ["United States", "Germany"]
    assert len(progress["events"]) >= 4
    seqs = [e["seq"] for e in progress["events"]]
    assert seqs == sorted(seqs)

    # 5. 校验上次搜索结果接口 GET /api/v1/pipeline/runs/latest 与状态筛选
    latest = client.get("/api/v1/pipeline/runs/latest").json()
    assert latest["run_id"] == run_id
    by_domain = {item["domain"]: item for item in latest["items"]}
    assert "indeed.com" not in by_domain
    assert "sunstate-dist.example.test" in by_domain
    assert "austinbackyard.example.test" in by_domain
    # EuroPool 同时被 customs_import（已有客户库）和 osm_overpass 命中，且补全了缺失电话与城市！
    europool = by_domain["europool-handel.example.test"]
    assert europool["dedup_status"] == "merged_enriched"
    assert europool["multi_source_verified"] is True
    assert "phone" in europool["enriched_fields"]

    # hide_existing=true 只返回 new 新线索（隐藏已存在/已补全老客户 EuroPool）
    only_new = client.get("/api/v1/pipeline/runs/latest", params={"hide_existing": "true"}).json()["items"]
    assert all(item["dedup_status"] == "new" for item in only_new)
    assert "europool-handel.example.test" not in {i["domain"] for i in only_new}

    # 按 multi_source_verified=true 筛选
    only_multi = client.get("/api/v1/pipeline/runs/latest", params={"multi_source_verified": "true"}).json()["items"]
    assert [i["domain"] for i in only_multi] == ["europool-handel.example.test"]


# ---------- 2. 智能去重、非破坏性合并、四层过滤与 5 类状态标记 ----------


def test_three_level_dedup_nondestructive_merge_and_four_layer_filters(client):
    prof = client.post("/api/v1/profiles", json={"name": "去重引擎测试"}).json()
    pid = prof["id"]
    client.post(f"/api/v1/profiles/{pid}/activate")

    # 单元测试三级规范化函数
    assert dedup.normalize_dedup_domain("https://WWW.Blue-Wave.com:8443/catalog?p=1#top") == "blue-wave.com"
    assert dedup.normalize_dedup_email("  mailto:Sales@Blue-Wave.COM ") == "sales@blue-wave.com"
    assert dedup.normalize_company_key("Blue Wave Outdoor Supply Co., Ltd.") == dedup.normalize_company_key("BLUE WAVE OUTDOOR SUPPLY LLC")
    assert dedup.normalize_company_key("Nordic Pool GmbH") == "nordicpool"

    # 准备一条已人工跟进的 CRM 老客户（有自定义 stage、人工纪要备注、主邮箱，缺电话/地址/社交链接）
    cust = client.post(
        "/api/v1/crm/customers",
        json={
            "company_name": "Blue Wave Outdoor Supply LLC",
            "website": "https://blue-wave.example.test",
            "country": "United States",
            "email": "vip-boss@blue-wave.example.test",
            "stage": "quoting",
            "notes": "人工重要备注：已寄样报价中，切勿覆盖",
        },
    ).json()
    client.post(f"/api/v1/crm/customers/{cust['id']}/notes", json={"content": "人工沟通纪要第一条"})

    # 准备一条黑名单域名
    client.post(
        "/api/v1/crm/suppression",
        json={"domain": "blocked-spam.example.test", "reason": "unsubscribed", "note": "客户要求退订"},
    )

    # 导入批次涵盖：
    # (a) 命中老客户域名（带 www. + 路径 + 新电话 + 新地址 + 第二个不同邮箱 + LinkedIn 社交主页）-> merged_enriched，不覆盖人工状态/备注
    # (b) 命中黑名单域名 -> suppressed_skipped
    # (c) 无官网、无电话、无邮箱的残缺记录 -> new + low_completeness=True
    # (d) 同公司名（不同后缀 Co., Ltd. vs Inc）+ 同国家 -> 归并；不同国家（Germany）-> 独立保留为新线索！
    batch1 = runner.import_rows(
        pid,
        [
            {
                "company_name": "Blue Wave Outdoor Supply, Inc.",
                "website": "http://www.blue-wave.example.test/about-us?utm=1",
                "email": "purchasing@blue-wave.example.test",
                "phone": "+1 305-555-0100",
                "address": "200 Biscayne Blvd, Miami, FL",
                "social_links": ["https://www.linkedin.com/company/blue-wave"],
                "acquisition_channel": "osm_overpass",
                "_from_discovery": True,
            },
            {
                "company_name": "Blocked Co",
                "website": "https://blocked-spam.example.test/",
                "acquisition_channel": "duckduckgo",
                "_from_discovery": True,
            },
            {
                "company_name": "Incomplete Name Only Store",
                "country": "Canada",
                "acquisition_channel": "google_maps_rpa",
                "_from_discovery": True,
            },
            {
                "company_name": "Apex Aqua Trading Co., Ltd.",
                "country": "United States",
                "phone": "+1 212-555-0191",
                "acquisition_channel": "duckduckgo",
                "_from_discovery": True,
            },
            {
                "company_name": "Apex Aqua Trading GmbH",
                "country": "Germany",
                "phone": "+49 40 5550122",
                "acquisition_channel": "osm_overpass",
                "_from_discovery": True,
            },
        ],
        filter_noise=True,
    )
    assert batch1["suppressed_skipped"] == 1
    assert batch1["merged_enriched"] == 1
    assert batch1["created"] == 3  # Incomplete + Apex(US) + Apex(DE)

    # 校验老客户：stage、人工 notes、跟进纪要、主邮箱完好无损；缺失的电话/地址/社交链接已补全；不同新邮箱进入 extra_contacts
    detail = client.get(f"/api/v1/crm/customers/{cust['id']}").json()
    refreshed_cust = detail["customer"]
    assert refreshed_cust["stage"] == "quoting"
    assert refreshed_cust["notes"] == "人工重要备注：已寄样报价中，切勿覆盖"
    assert refreshed_cust["email"] == "vip-boss@blue-wave.example.test"
    assert refreshed_cust["phone"] == "+1 305-555-0100"
    assert refreshed_cust["address"] == "200 Biscayne Blvd, Miami, FL"
    assert "https://www.linkedin.com/company/blue-wave" in refreshed_cust["social_links"]
    assert any(ec["type"] == "email" and ec["value"] == "purchasing@blue-wave.example.test" for ec in refreshed_cust["extra_contacts"])
    assert any("人工沟通纪要第一条" in (a.get("content") or "") for a in detail["activities"])

    # 第二批：完全相同的数据再次命中 Apex(US)（公司名后缀变为 LLC，无新字段）-> duplicate_unchanged；
    # 另一渠道给 Incomplete Name Only Store 补上邮箱 -> merged_enriched 且 low_completeness 从 True 变为 False！
    leads_before = {l["company_name"]: l for l in client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"]}
    assert leads_before["Incomplete Name Only Store"]["low_completeness"] is True

    batch2 = runner.import_rows(
        pid,
        [
            {
                "company_name": "Apex Aqua Trading LLC",
                "country": "USA",
                "phone": "+1 212-555-0191",
                "acquisition_channel": "bing",
                "_from_discovery": True,
            },
            {
                "company_name": "Incomplete Name Only Store Ltd.",
                "country": "Canada",
                "email": "info@now-complete-store.ca",
                "acquisition_channel": "bing",
                "_from_discovery": True,
            },
        ],
        filter_noise=True,
    )
    assert batch2["duplicate_unchanged"] == 1
    assert batch2["merged_enriched"] == 1

    leads_after = {l["company_name"]: l for l in client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"]}
    apex_us = leads_after["Apex Aqua Trading Co., Ltd."]
    assert apex_us["dedup_status"] == "duplicate_unchanged"
    assert apex_us["multi_source_verified"] is True  # duckduckgo + bing 双源命中

    now_complete = leads_after["Incomplete Name Only Store"]
    assert now_complete["dedup_status"] == "merged_enriched"
    assert now_complete["low_completeness"] is False


# ---------- 3. 客户画像自动命名与 AI 对话框 Skill 引导接口 ----------


def test_profile_auto_naming_collision_suffix_and_ai_assistant_skill(client):
    mmdd = today_iso()[5:10].replace("-", "")

    # 1. 未填 name 时自动按「核心产品 + 目标市场 + 月日」命名，重名自动追加 -2 / -3
    p1 = client.post(
        "/api/v1/profiles",
        json={
            "name": "   ",
            "product_lines": [{"name": "Pool Equipment", "zh": "泳池设备"}],
            "target_markets": [{"market": "United States"}],
        },
    )
    assert p1.status_code == 200, p1.text
    assert p1.json()["name"] == f"泳池设备-美国-{mmdd}"

    p2 = client.post(
        "/api/v1/profiles",
        json={
            "product_lines": [{"name": "Pool Equipment", "zh": "泳池设备"}],
            "target_markets": [{"market": "USA"}],
        },
    )
    assert p2.status_code == 200
    assert p2.json()["name"] == f"泳池设备-美国-{mmdd}-2"

    # 自定义重名也自动追加序号避免冲突
    c1 = client.post("/api/v1/profiles", json={"name": "欧洲商超买家画像"}).json()
    c2 = client.post("/api/v1/profiles", json={"name": "欧洲商超买家画像"}).json()
    assert c1["name"] == "欧洲商超买家画像" and c2["name"] == "欧洲商超买家画像-2"

    # 2. AI 客户画像梳理对话 Skill（离线无 Key 多轮引导 -> 100% 完成并一键保存）
    t0 = client.post("/api/v1/profiles/ai-assistant/chat", json={"mode": "offline"}).json()
    sid = t0["session_id"]
    assert t0["next_step"] == "product_lines" and t0["completion_pct"] == 0

    t1 = client.post(
        "/api/v1/profiles/ai-assistant/chat",
        json={"session_id": sid, "message": "我们主要做充气泳池和户外浮排", "mode": "offline"},
    ).json()
    assert "product_lines" in t1["completed_steps"]
    assert t1["next_step"] == "selling_points"

    t2 = client.post(
        "/api/v1/profiles/ai-assistant/chat",
        json={"session_id": sid, "message": "支持 OEM/ODM 贴牌定制，有 CE、EN71 和 ASTM 认证，MOQ 500 件，交期 20 天", "mode": "offline"},
    ).json()
    assert "selling_points" in t2["completed_steps"]
    assert {c["name"] for c in t2["draft_profile"]["certifications"]} >= {"CE", "EN71", "ASTM"}
    assert t2["draft_profile"]["moq"] == "500 件"

    t3 = client.post(
        "/api/v1/profiles/ai-assistant/chat",
        json={"session_id": sid, "message": "重点做美国、德国和澳大利亚市场", "mode": "offline"},
    ).json()
    assert "target_markets" in t3["completed_steps"]

    t4 = client.post(
        "/api/v1/profiles/ai-assistant/chat",
        json={"session_id": sid, "message": "目标客户是进口商、批发分销商和连锁零售商", "mode": "offline"},
    ).json()
    assert "buyer_types" in t4["completed_steps"]
    assert t4["next_step"] == "keywords"
    assert t4["draft_profile"]["keywords"]

    t5 = client.post(
        "/api/v1/profiles/ai-assistant/chat",
        json={"session_id": sid, "message": "关键词加上 outdoor pool float importer，排除工厂和货代，确认完成", "mode": "offline"},
    ).json()
    assert t5["is_complete"] is True and t5["completion_pct"] == 100
    draft_profile = t5["draft_profile"]
    assert draft_profile["name"].startswith("充气泳池-美国-")

    saved_from_skill = client.post("/api/v1/profiles", json=draft_profile)
    assert saved_from_skill.status_code == 200, saved_from_skill.text
    assert saved_from_skill.json()["target_markets"]


# ---------- 4. AI 机器人自动运行模式、每日报告、Webhook SSRF 防护与零自动发信红线 ----------


def test_robot_lifecycle_logs_daily_report_human_gate_and_webhook_ssrf(client, monkeypatch):
    # 1. 严禁开启 auto_send=True
    denied = client.post("/api/v1/robot/start", json={"auto_send": True})
    assert denied.status_code == 400 and "自动发信" in denied.json()["detail"]

    # 2. 启动机器人并配合离线搜索执行一轮自动流程，验证草稿停在人工确认门禁（requires_human_gate=True）
    monkeypatch.setattr(
        runner,
        "search_public_web",
        lambda q, limit=4: [
            {
                "company_name": "Harbor Pool Wholesale",
                "website": "https://harbor-pool.example.test/",
                "domain": "harbor-pool.example.test",
                "source_type": "public_search",
            }
        ],
    )
    monkeypatch.setattr(
        runner,
        "fetch_url",
        lambda url: {"url": url, "status_code": 404, "html": ""}
        if url.endswith("robots.txt")
        else {
            "url": url,
            "status_code": 200,
            "html": '<html><head><title>Harbor Pool Wholesale</title></head>'
            '<body>Wholesale distributor of inflatable pool and outdoor floats. <a href="mailto:buyer@harbor-pool.example.test">mail</a></body></html>',
        },
    )
    orig_verify = runner.verify_email
    monkeypatch.setattr(runner, "verify_email", lambda em, check_mx=True, **kw: orig_verify(em, check_mx=False, **kw))

    started = client.post(
        "/api/v1/robot/start",
        json={
            "keywords": ["inflatable pool"],
            "channels": ["duckduckgo"],
            "countries": ["United States"],
            "execute_now": True,
        },
    )
    assert started.status_code == 200, started.text
    st = started.json()
    assert st["status"] == "running"
    assert st["compliance"]["auto_send"] is False
    assert st["compliance"]["requires_human_gate"] is True

    # 检查生成的开发信全部停在待人工审核门禁，绝无已发送状态
    queue = client.get("/api/v1/review-queue").json()
    assert queue["auto_send"] is False
    assert len(queue["items"]) >= 1

    # 滚动日志增量拉取
    logs1 = client.get("/api/v1/robot/logs", params={"limit": 10}).json()
    assert logs1["items"]
    after_logs = client.get("/api/v1/robot/logs", params={"after_id": logs1["latest_id"]}).json()
    assert after_logs["items"] == []

    # 停止/暂停
    stopped = client.post("/api/v1/robot/stop", json={"mode": "paused", "reason": "下班暂停"}).json()
    assert stopped["status"] == "paused"

    # 每日工作报告
    report = client.get("/api/v1/robot/daily-report").json()
    assert report["batches_count"] >= 1
    assert report["new_leads_count"] >= 1
    assert report["pending_review_drafts_count"] >= 1
    assert report["compliance"]["auto_send"] is False
    assert "零自动发信" in report["summary_text"]

    # 3. Webhook 报告推送配置严格 SSRF 防护与密钥脱敏不回显
    ssrf_urls = [
        "http://hooks.example.com/webhook/abc",  # 非 HTTPS
        "https://localhost/hook/secret",
        "https://127.0.0.1/hook/secret",
        "https://10.0.0.8/hook/secret",
        "https://172.16.10.5/hook/secret",
        "https://192.168.1.100/hook/secret",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/hook/secret",
        "https://[fc00::1]/hook/secret",
        "https://[fe80::1]/hook/secret",
        "https://user:pass@open.feishu.cn/hook/secret",
    ]
    for evil_url in ssrf_urls:
        r_bad = client.put("/api/v1/robot/report-config", json={"webhook_url": evil_url})
        assert r_bad.status_code == 400, f"SSRF 未拦截: {evil_url}"

    # 域名 DNS 解析指向内网 IP（DNS Rebinding 场景）同样必须被拦截
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))],
    )
    dns_rebind = client.put(
        "/api/v1/robot/report-config",
        json={"webhook_url": "https://rebind.attacker.example/hook/tok_secret_999"},
    )
    assert dns_rebind.status_code == 400

    # Mock 公网解析保存合法 HTTPS Webhook，验证 GET 绝不回显明文 token，备份 zip 亦不含明文
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    secret_hook = "https://open.feishu.cn/open-apis/bot/v2/hook/super_secret_webhook_token_8899?sig=hidden123"
    saved_cfg = client.put(
        "/api/v1/robot/report-config",
        json={
            "enabled": True,
            "webhook_type": "feishu",
            "webhook_url": secret_hook,
            "recipient_email": "boss@company.example.com",
            "push_time": "18:30",
        },
    )
    assert saved_cfg.status_code == 200, saved_cfg.text
    get_cfg = client.get("/api/v1/robot/report-config")
    assert "super_secret_webhook_token_8899" not in get_cfg.text
    assert "hidden123" not in get_cfg.text
    cfg_body = get_cfg.json()
    assert cfg_body["webhook_configured"] is True
    assert cfg_body["webhook_url_masked"].startswith("https://open.feishu.cn/")
    assert "****" in cfg_body["webhook_url_masked"]

    backup_zip = client.get("/api/v1/backup/export")
    assert b"super_secret_webhook_token_8899" not in backup_zip.content


# ---------- 5. 模块注册表同步收敛 ----------


def test_module_registry_converged_names_and_subfeature_metadata(client):
    mods = {m["id"]: m for m in client.get("/api/v1/settings/modules").json()["items"]}
    assert mods["review"]["name"] == "开发信"
    assert mods["profiles"]["name"] == "客户画像"
    assert mods["profiles"]["embed_in"] == "discovery"
    assert mods["profiles"]["tab_parent"] == "discovery"
    assert mods["suppression"]["is_sub_feature"] is True
    assert mods["suppression"]["parent_module"] == "crm"
    assert mods["suppression"]["nav_visible"] is False

    # /api/v1/crm/suppression 向后兼容接口可用
    crm_sup = client.get("/api/v1/crm/suppression")
    assert crm_sup.status_code == 200 and "items" in crm_sup.json()


# ---------- 6. 独立审查 Must-Fix (MF-1 ~ MF-4) 专项回归单测 ----------


def test_mf1_robot_start_channel_whitelist_type_safety_and_dirty_state_rollback(client, monkeypatch):
    from app.services.pipeline.channels import ChannelConfigError

    client.put("/api/v1/settings", json={"serper_api_key": ""})
    monkeypatch.setattr(
        rpa,
        "detect_rpa_runtime",
        lambda: {
            "playwright_installed": False,
            "browser_ready": False,
            "gmaps_scraper_cli_ready": False,
            "gmaps_scraper_cli_path": "",
            "google_maps_rpa_ready": False,
            "google_search_rpa_ready": False,
        },
    )

    ddg_calls: list[str] = []
    monkeypatch.setattr(
        runner,
        "search_public_web",
        lambda q, limit=4: ddg_calls.append(q) or [],
    )

    # 1) _search_single_channel_query 对非就绪/未知渠道显式拒绝，绝不静默降级到 DuckDuckGo
    with pytest.raises(ChannelConfigError):
        runner._search_single_channel_query(
            "linkedin_search",
            query="pool",
            country="United States",
            profile_id=None,
            serper_key="",
            limit=4,
        )
    assert ddg_calls == []

    # 2) 待接入/未配 Key/解耦导入/未知渠道调用 robot/start 必须返回 400，绝不冒充发起 DuckDuckGo，且状态保持 idle
    for bad_ch in ("linkedin_search", "b2b_directory", "customer_import", "google_search", "unknown_xyz"):
        r = client.post(
            "/api/v1/robot/start",
            json={"channels": [bad_ch], "keywords": ["pool"], "execute_now": True},
        )
        assert r.status_code == 400, f"{bad_ch} 必须被拦截返回 400"
        assert ddg_calls == []
        assert client.get("/api/v1/robot/status").json()["status"] == "idle"

    # 3) 未安装 RPA 渠道返回 400 且保留结构化 install_guide 字典，状态保持 idle
    assert client.put("/api/v1/settings", json={"rpa_channels_enabled": True}).status_code == 200
    r_rpa = client.post(
        "/api/v1/robot/start",
        json={"channels": ["google_maps_rpa"], "keywords": ["pool"], "execute_now": True},
    )
    assert r_rpa.status_code == 400
    assert isinstance(r_rpa.json()["detail"], dict)
    assert r_rpa.json()["detail"]["code"] == "rpa_not_installed"
    assert client.get("/api/v1/robot/status").json()["status"] == "idle"

    # 4) 不存在的 profile_id 与各类非法参数类型均返回 400（绝不 500），且不遗留 running 脏状态
    bad_payloads = [
        {"profile_id": 999999, "execute_now": True},
        {"profile_id": [1], "execute_now": True},
        {"profile_id": True, "execute_now": True},
        {"channels": 123},
        {"channels": [123]},
        {"channel": 456},
        {"countries": 123},
        {"countries": [123]},
        {"target_market": 789},
        {"keywords": 123},
        {"keywords": [123]},
        {"task_name": ["bad"]},
    ]
    for bad in bad_payloads:
        res = client.post("/api/v1/robot/start", json=bad)
        assert res.status_code == 400, f"非法负载应返回 400 而非 {res.status_code}: {bad}"
        assert client.get("/api/v1/robot/status").json()["status"] == "idle"

    res_non_dict = client.post("/api/v1/robot/start", json=["not", "an", "object"])
    assert res_non_dict.status_code == 400
    assert client.get("/api/v1/robot/status").json()["status"] == "idle"

    # 5) execute_now 运行期抛错（如上游搜索源异常）必须回滚状态为 idle，不残留 running
    def boom_search(q: str, limit: int = 4):
        raise search.SearchProviderError("模拟上游检索服务超时")

    monkeypatch.setattr(runner, "search_public_web", boom_search)
    res_boom = client.post(
        "/api/v1/robot/start",
        json={"channels": ["duckduckgo"], "keywords": ["pool"], "execute_now": True},
    )
    assert res_boom.status_code == 400
    assert client.get("/api/v1/robot/status").json()["status"] == "idle"

    # 6) 合法单字符串 channels / countries 正确按渠道名解析，绝不按字符拆解成 ['d','u','c',...]
    res_str = client.post(
        "/api/v1/robot/start",
        json={"channels": "duckduckgo, osm_overpass", "countries": "United States, Germany", "execute_now": False},
    )
    assert res_str.status_code == 200, res_str.text
    cfg = res_str.json()["config"]
    assert cfg["channels"] == ["duckduckgo", "osm_overpass"]
    assert cfg["countries"] == ["United States", "Germany"]


def test_mf2_webhook_url_blocks_nonstandard_ports_empty_userinfo_and_preserves_ipv6_brackets(client, monkeypatch):
    from urllib.parse import urlparse

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    # 1) 非标准端口与空用户名/密码 @ 凭证语法必须全部拒绝返回 400
    rejected_urls = [
        "https://93.184.216.34:22/hook/secret",
        "https://93.184.216.34:6379/hook/secret",
        "https://93.184.216.34:8080/hook/secret",
        "https://open.feishu.cn:8443/hook/secret",
        "https://@93.184.216.34/hook/secret",
        "https://:@93.184.216.34/hook/secret",
        "https://user@93.184.216.34/hook/secret",
        "https://@open.feishu.cn/hook/secret",
    ]
    for bad_url in rejected_urls:
        r = client.put("/api/v1/robot/report-config", json={"webhook_url": bad_url})
        assert r.status_code == 400, f"应拦截非法端口或 @ 凭证语法: {bad_url}"

    # 2) 标准 443 端口允许并规范化
    norm_v4 = validate_report_webhook_url("https://93.184.216.34:443/hook/tok123456789", resolve_dns=False)
    assert norm_v4 == "https://93.184.216.34/hook/tok123456789"

    # 3) 公网字面量 IPv6 规范化必须保留方括号 [ ]，且接口保存与脱敏展示均合法且不泄漏密钥
    ipv6_hook = "https://[2606:4700:4700::1111]/hook/ipv6_secret_token_9988"
    norm_v6 = validate_report_webhook_url(ipv6_hook, resolve_dns=False)
    assert norm_v6 == ipv6_hook
    assert urlparse(norm_v6).hostname == "2606:4700:4700::1111"

    r_ok = client.put("/api/v1/robot/report-config", json={"webhook_url": ipv6_hook})
    assert r_ok.status_code == 200, r_ok.text
    body = client.get("/api/v1/robot/report-config").json()
    assert body["webhook_configured"] is True
    assert body["webhook_url_masked"].startswith("https://[2606:4700:4700::1111]/")
    assert "ipv6_secret_token_9988" not in json.dumps(body)


def test_mf3_crm_suppression_invalid_payload_returns_4xx_not_500(client):
    # 非法字段类型必须返回 4xx（422），绝不抛未捕获 ValidationError 导致 500
    for invalid_body in (
        {"domain": ["not-a-string"]},
        {"profile_id": "bad"},
        {"email": {"nested": 1}},
    ):
        res = client.post("/api/v1/crm/suppression", json=invalid_body)
        assert 400 <= res.status_code < 500, f"应返回 4xx 而非 {res.status_code}: {invalid_body}"

    bad_imp = client.post("/api/v1/crm/suppression/import", json={"csv_text": ["not-a-string"]})
    assert 400 <= bad_imp.status_code < 500

    # 合法请求正常入库与导入
    ok_add = client.post(
        "/api/v1/crm/suppression",
        json={"domain": "compat-block.example.test", "reason": "unsubscribed", "note": "兼容路由测试"},
    )
    assert ok_add.status_code == 200 and ok_add.json()["ok"] is True

    ok_imp = client.post(
        "/api/v1/crm/suppression/import",
        json={"csv_text": "email,reason\nnoreply@compat-imp.example.test,unsubscribed\n"},
    )
    assert ok_imp.status_code == 200 and ok_imp.json()["created"] == 1


def test_mf4_daily_report_does_not_double_count_enriched_or_multi_source_customer(client):
    prof = client.post("/api/v1/profiles", json={"name": "日报防双计回归画像"}).json()
    pid = prof["id"]
    client.post(f"/api/v1/profiles/{pid}/activate")

    # 1) 先导入 1 家海关提单 CRM 老客户（无电话，lead_id 为 NULL，sources=['customs_import']）
    c_imp = client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": pid,
            "target": "crm",
            "rows": [
                {
                    "buyer_name": "Nordic Leisure Supply GmbH",
                    "hs_code": "9506.99",
                    "website": "https://nordic-leisure.example.test",
                    "country": "Germany",
                    "product_desc": "Inflatable Pool",
                    "amount_usd": "18000",
                }
            ],
        },
    )
    assert c_imp.status_code == 200 and c_imp.json()["created"] == 1

    # 2) 通过找客入库（osm_overpass）非破坏性补全该客户 1 个电话（同时写入 leads.matched_customer_id 与更新 crm_customers）
    imp = runner.import_rows(
        pid,
        [
            {
                "company_name": "Nordic Leisure Supply GmbH",
                "website": "https://www.nordic-leisure.example.test/contact",
                "phone": "+49 30 99887766",
                "country": "Germany",
                "acquisition_channel": "osm_overpass",
                "_from_discovery": True,
            }
        ],
        filter_noise=True,
    )
    assert imp["merged_enriched"] == 1

    # 日报统计中该老客户只能计为 1 家补全、1 家多源交叉验证，绝不能跨表翻倍计为 2！
    report1 = client.get("/api/v1/robot/daily-report", params={"profile_id": pid}).json()
    assert report1["enriched_customers_count"] == 1
    assert report1["multi_source_verified_count"] == 1

    # 3) 再通过纯 CRM 海关+名录双导入新建并补全另 1 家无关联 lead 的客户，验证纯 CRM 补全与多源验证也能准确计入 +1（总计 2）
    client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": pid,
            "target": "crm",
            "rows": [
                {
                    "buyer_name": "Pacific Decking Pty Ltd",
                    "hs_code": "9506.99",
                    "website": "https://pacific-deck.example.test",
                    "country": "Australia",
                }
            ],
        },
    )
    client.post(
        "/api/v1/crm/import/customers",
        json={
            "profile_id": pid,
            "target": "crm",
            "source_channel": "yellowpages",
            "rows": [
                {
                    "company_name": "Pacific Decking Pty Ltd",
                    "website": "https://pacific-deck.example.test",
                    "phone": "+61 2 5550 1234",
                    "country": "Australia",
                }
            ],
        },
    )
    report2 = client.get("/api/v1/robot/daily-report", params={"profile_id": pid}).json()
    assert report2["enriched_customers_count"] == 2
    assert report2["multi_source_verified_count"] == 2

