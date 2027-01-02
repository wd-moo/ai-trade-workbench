"""全局模块显示开关、多数据源可插拔获客层、海关/客户名录导入与 Mac mini 部署脚本测试。

全部离线运行，外部 HTTP 请求均通过 mock 拦截，不访问外网。
"""

from __future__ import annotations

import csv
import io
import os
import stat
import subprocess
import zipfile
from pathlib import Path

import httpx
import pytest

from app.config import REPO_ROOT
from app.logging_setup import redact_text
from app.services.export import to_xlsx_bytes
from app.services.pipeline import runner, search


# ---------- 需求 1：全局模块独立显示开关 ----------


def test_modules_registry_defaults_and_locked_protection(client):
    res = client.get("/api/v1/settings/modules")
    assert res.status_code == 200, res.text
    body = res.json()
    items = {item["id"]: item for item in body["items"]}
    expected_ids = {
        "overview",
        "quick_acquire",
        "profiles",
        "lead_pool",
        "review",
        "followups",
        "suppression",
        "crm",
        "samples",
        "inquiry_quote",
        "settings",
    }
    assert expected_ids <= set(items.keys())
    assert all(item["enabled"] is True for item in items.values())
    assert items["settings"]["locked"] is True

    # 未知模块 key -> 400
    bad_key = client.put("/api/v1/settings/modules", json={"unknown_mod": False})
    assert bad_key.status_code == 400 and "未知功能模块" in bad_key.json()["detail"]

    # 非布尔值 -> 400
    bad_val = client.put("/api/v1/settings/modules", json={"crm": "off"})
    assert bad_val.status_code == 400

    # 尝试关闭 locked 模块（三种请求格式）-> 400
    for locked_payload in (
        {"settings": False},
        {"modules": {"settings": False}},
        {"items": [{"id": "settings", "enabled": False}]},
    ):
        denied = client.put("/api/v1/settings/modules", json=locked_payload)
        assert denied.status_code == 400 and "锁定" in denied.json()["detail"]

    # 正常局部更新并持久化
    updated = client.put("/api/v1/settings/modules", json={"crm": False, "samples": False})
    assert updated.status_code == 200, updated.text
    assert updated.json()["enabled_map"]["crm"] is False
    assert updated.json()["enabled_map"]["samples"] is False
    assert updated.json()["enabled_map"]["settings"] is True

    # GET /api/v1/settings/modules 与 GET /api/v1/settings 持久化一致
    persisted = client.get("/api/v1/settings/modules").json()["enabled_map"]
    assert persisted["crm"] is False and persisted["samples"] is False and persisted["lead_pool"] is True
    assert client.get("/api/v1/settings").json()["module_toggles"]["crm"] is False

    # 支持 items 列表格式重新开启
    reopen = client.put("/api/v1/settings/modules", json={"items": [{"id": "crm", "enabled": True}]})
    assert reopen.status_code == 200 and reopen.json()["enabled_map"]["crm"] is True


def test_disabling_display_modules_does_not_break_any_backend_apis(client):
    mods = client.get("/api/v1/settings/modules").json()["items"]
    disable_all_unlocked = {m["id"]: False for m in mods if not m["locked"]}
    res = client.put("/api/v1/settings/modules", json={"modules": disable_all_unlocked})
    assert res.status_code == 200

    # 所有业务模块接口互相独立，全部正常响应 200
    for endpoint in (
        "/api/v1/dashboard",
        "/api/v1/profiles",
        "/api/v1/pipeline/overview",
        "/api/v1/leads",
        "/api/v1/peer-review-queue",
        "/api/v1/review-queue",
        "/api/v1/followups/workbench",
        "/api/v1/suppression",
        "/api/v1/crm/overview",
        "/api/v1/crm/customers",
        "/api/v1/crm/samples",
        "/api/v1/inquiries/overview",
        "/api/v1/settings",
        "/api/v1/channels",
    ):
        r = client.get(endpoint)
        assert r.status_code == 200, f"{endpoint} 失败: {r.text}"


# ---------- 需求 4：可插拔渠道元数据、Serper 安全配置与多渠道搜索 ----------


def test_channels_endpoint_metadata_and_serper_key_security(client):
    # 初始未配置 serper_api_key
    ch_res = client.get("/api/v1/channels")
    assert ch_res.status_code == 200, ch_res.text
    channels = {c["id"]: c for c in ch_res.json()["items"]}
    required_ids = {
        "google_search",
        "google_maps",
        "google_maps_rpa",
        "google_search_rpa",
        "osm_overpass",
        "duckduckgo",
        "bing",
        "customs_import",
        "customer_import",
        "linkedin_search",
        "b2b_directory",
    }
    assert required_ids == set(channels.keys())
    required_fields = {
        "id",
        "name",
        "category",
        "requires_api_key",
        "configured",
        "status",
        "quality_note",
        "recommended",
        "config_hint",
    }
    for item in channels.values():
        assert required_fields <= set(item.keys())

    assert channels["google_search"]["configured"] is False and channels["google_search"]["status"] == "needs_config"
    assert channels["google_maps"]["configured"] is True and channels["google_maps"]["status"] == "ready"
    assert "OpenStreetMap" in channels["google_maps"]["config_hint"]
    assert channels["duckduckgo"]["configured"] is True and channels["duckduckgo"]["status"] == "ready"
    assert channels["bing"]["configured"] is True and channels["bing"]["status"] == "ready"
    assert channels["customs_import"]["configured"] is True and channels["customs_import"]["status"] == "ready"
    assert channels["customer_import"]["configured"] is True and channels["customer_import"]["status"] == "ready"
    assert channels["linkedin_search"]["status"] == "pending" and channels["linkedin_search"]["configured"] is False
    assert channels["b2b_directory"]["status"] == "pending" and channels["b2b_directory"]["configured"] is False

    # 保存 serper_api_key：GET 绝不回显明文，备份 zip 绝不含明文，日志自动脱敏
    fake_secret = "serper_test_secret_key_9988776655"
    saved = client.put("/api/v1/settings", json={"serper_api_key": fake_secret})
    assert saved.status_code == 200
    st = client.get("/api/v1/settings")
    assert fake_secret not in st.text
    st_json = st.json()
    assert "serper_api_key" not in st_json
    assert st_json["serper_api_key_configured"] is True
    assert st_json["serper_api_key_masked"] == "ser****6655"

    assert fake_secret not in redact_text(f"调用失败 serper_api_key={fake_secret}")
    backup = client.get("/api/v1/backup/export")
    assert backup.status_code == 200
    assert fake_secret.encode("utf-8") not in backup.content

    # 配置 Key 后 google_search / google_maps 变为 configured=True, status=ready
    ready_channels = {c["id"]: c for c in client.get("/api/v1/channels").json()["items"]}
    assert ready_channels["google_search"]["configured"] is True and ready_channels["google_search"]["status"] == "ready"
    assert ready_channels["google_maps"]["configured"] is True and ready_channels["google_maps"]["status"] == "ready"

    # 清空 serper_api_key
    client.put("/api/v1/settings", json={"serper_api_key": ""})
    assert client.get("/api/v1/settings").json()["serper_api_key_configured"] is False


def test_unconfigured_or_pending_channels_never_fabricate_leads(client):
    client.put("/api/v1/settings", json={"serper_api_key": ""})
    for bad_channel in ("google_search", "linkedin_search", "b2b_directory", "customer_import", "nonexistent"):
        r1 = client.post("/api/v1/pipeline/step/collect", json={"channel": bad_channel, "keywords": "pool"})
        assert r1.status_code == 400, f"{bad_channel} 应返回 400"
        r2 = client.post("/api/v1/pipeline/run", json={"channel": bad_channel, "keywords": "pool"})
        assert r2.status_code == 400
    # customs_import 作为可勾选本地海关库检索源：未导入任何海关数据时真实返回 0 条，绝不造假
    r_customs = client.post("/api/v1/pipeline/step/collect", json={"channel": "customs_import", "keywords": "pool"})
    assert r_customs.status_code == 200 and r_customs.json()["imported"]["created"] == 0
    assert client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"] == []


def test_serper_google_search_and_maps_mocked_execution_and_ssrf_guard(client, monkeypatch):
    fake_secret = "serper_mock_key_1234567890"
    client.put("/api/v1/settings", json={"serper_api_key": fake_secret})

    calls: list[tuple[str, dict, dict, bool]] = []

    class FakeClient:
        def __init__(self, *, follow_redirects=False, timeout=None, **kwargs):
            self.follow_redirects = follow_redirects
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, *, json=None, headers=None, **kwargs):
            calls.append((url, dict(json or {}), dict(headers or {}), self.follow_redirects))
            req = httpx.Request("POST", url)
            if url == "https://google.serper.dev/search":
                return httpx.Response(
                    200,
                    json={
                        "organic": [
                            {
                                "title": "Aqua Leisure Importers",
                                "link": "https://aqualeisure-buyer.example.test/products",
                                "snippet": "Importer and distributor of outdoor pools.",
                            },
                            {
                                "title": "LinkedIn Noise",
                                "link": "https://www.linkedin.com/company/aqua",
                                "snippet": "skip social",
                            },
                        ]
                    },
                    request=req,
                )
            if url == "https://google.serper.dev/maps":
                return httpx.Response(
                    200,
                    json={
                        "places": [
                            {
                                "title": "Sunbelt Pool Supply",
                                "website": "https://sunbelt-pools.example.test/",
                                "address": "Houston, TX",
                                "category": "Swimming pool supply store",
                            },
                            {
                                "title": "Local Patio Store No Site",
                                "address": "Dallas, TX",
                                "category": "Outdoor store",
                            },
                        ]
                    },
                    request=req,
                )
            raise AssertionError(f"意外外发地址: {url}")

    monkeypatch.setattr(search.httpx, "Client", FakeClient)

    r_search = client.post(
        "/api/v1/pipeline/step/collect",
        json={"channel": "google_search", "keywords": "inflatable pool", "target_market": "USA"},
    )
    assert r_search.status_code == 200, r_search.text
    assert r_search.json()["imported"]["created"] == 1
    assert calls[0][0] == "https://google.serper.dev/search"
    assert calls[0][2]["X-API-KEY"] == fake_secret
    assert calls[0][3] is False  # 严禁跟随重定向，防 SSRF 与密钥泄露

    r_maps = client.post(
        "/api/v1/pipeline/step/collect",
        json={"channel": "google_maps", "keywords": "pool distributor", "target_market": "Texas"},
    )
    assert r_maps.status_code == 200, r_maps.text
    assert r_maps.json()["imported"]["created"] == 2
    assert calls[1][0] == "https://google.serper.dev/maps"
    assert calls[1][3] is False

    leads = client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"]
    by_ch = {l["company_name"]: (l["acquisition_channel"], l["acquisition_channel_label"]) for l in leads}
    assert by_ch["Aqua Leisure Importers"] == ("google_search", "Google 搜索")
    assert by_ch["Sunbelt Pool Supply"] == ("google_maps", "Google Maps")
    assert by_ch["Local Patio Store No Site"] == ("google_maps", "Google Maps")

    # SSRF 防护与错误脱敏兜底
    with pytest.raises(search.SearchProviderError, match="SSRF"):
        search._assert_fixed_serper_url("https://evil.example.com/search")
    with pytest.raises(search.SearchProviderError, match="SSRF"):
        search._assert_fixed_serper_url("http://google.serper.dev/search")

    class ErrorClient(FakeClient):
        def post(self, url, *, json=None, headers=None, **kwargs):
            return httpx.Response(401, text=f"unauthorized key={fake_secret}", request=httpx.Request("POST", url))

    monkeypatch.setattr(search.httpx, "Client", ErrorClient)
    err_res = client.post("/api/v1/pipeline/step/collect", json={"channel": "google_search", "keywords": "pool"})
    assert err_res.status_code == 400
    assert fake_secret not in err_res.text


def test_bing_and_duckduckgo_channels_and_anti_challenge_safety(client, monkeypatch):
    bing_html = """
    <html><body><ul>
      <li class="b_algo"><h2><a href="https://nordic-outdoor.example.test/shop">Nordic Outdoor Retail</a></h2></li>
      <li class="b_algo"><h2><a href="https://www.facebook.com/nordic">Skip FB</a></h2></li>
    </ul></body></html>
    """
    parsed = search.parse_bing_results(bing_html)
    assert len(parsed) == 1
    assert parsed[0]["domain"] == "nordic-outdoor.example.test"
    assert parsed[0]["acquisition_channel"] == "bing"

    # 若页面为验证码挑战页，必须安全返回空列表，不绕过
    class ChallengeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **kwargs):
            return httpx.Response(200, text="<html><body>Please verify you are human - Turnstile</body></html>", request=httpx.Request("GET", url))

    monkeypatch.setattr(search.httpx, "Client", ChallengeClient)
    assert search.search_bing_public_web("pool importer") == []

    # 通过流水线调用 bing 渠道
    monkeypatch.setattr(runner, "search_bing_public_web", lambda q, limit=4: parsed)
    res = client.post("/api/v1/pipeline/step/collect", json={"channel": "bing", "keywords": "outdoor pool"})
    assert res.status_code == 200 and res.json()["imported"]["created"] == 1
    items = client.get("/api/v1/leads", params={"run_id": "all", "channel": "bing"}).json()["items"]
    assert len(items) == 1 and items[0]["acquisition_channel_label"] == "Bing 搜索"


# ---------- 需求 4：海关数据导入（按采购商 + HS 归并）与客户名录批量导入 ----------


def test_customs_import_gbk_csv_xlsx_merging_and_formula_guard(client):
    # GB18030 编码中文表头 CSV：同一采购商同 HS 编码（带点/不带点）自动归并 + 不同 HS 编码汇总 + 公式注入载荷清洗
    gbk_csv = (
        "采购商,HS编码,国家,产品描述,采购金额,提单日期,官网\n"
        "Pacific Pool Supply LLC,9506.99,United States,Inflatable Pool,18000,2026-03-10,https://pacific-pool.example.test\n"
        "Pacific Pool Supply LLC,950699,United States, Kiddie Pool ,12500.5,2026-04-15,https://pacific-pool.example.test\n"
        "Pacific Pool Supply LLC,3926.90,United States,PVC Repair Patch,4000,2026-04-20,\n"
        " =HYPERLINK(\"http://evil\") ,950699,\x00+Germany,=CMD() product,1000,2026-02-01,javascript:alert(1)\n"
    ).encode("gb18030")

    res = client.post(
        "/api/v1/crm/import/customs",
        files={"file": ("customs_gbk.csv", gbk_csv, "text/csv")},
        data={"source_label": "2026 北美海关提单", "target": "crm"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["channel"] == "customs_import"
    assert body["input_rows"] == 4
    assert body["merged_groups"] == 3  # Pacific(950699) + Pacific(392690) + Evil(950699)
    assert body["created"] == 2
    assert body["auto_send"] is False

    groups_by_hs = {(g["company_name"], g["hs_key"]): g for g in body["groups"]}
    pacific_9506 = groups_by_hs[("Pacific Pool Supply LLC", "950699")]
    assert pacific_9506["shipment_count"] == 2
    assert pacific_9506["total_amount_usd"] == 30500.5
    assert pacific_9506["latest_date"] == "2026-04-15"

    # 再通过 .xlsx 上传追加一笔同采购商提单，应归并更新既有客户而非重复新建
    xlsx_bytes = to_xlsx_bytes(
        ["buyer_name", "hs_code", "country", "amount_usd", "date"],
        [["Pacific Pool Supply LLC", "9506.99", "United States", "9499.5", "2026-05-01"]],
    )
    res_xlsx = client.post(
        "/api/v1/crm/import/customs",
        files={"file": ("customs.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"target": "crm"},
    )
    assert res_xlsx.status_code == 200, res_xlsx.text
    assert res_xlsx.json()["created"] == 0 and res_xlsx.json()["updated"] == 1

    customers = client.get("/api/v1/crm/overview", params={"channel": "customs_import"}).json()["customers"]
    assert len(customers) == 2
    by_name = {c["company_name"]: c for c in customers}
    pacific = by_name["Pacific Pool Supply LLC"]
    assert pacific["acquisition_channel"] == "customs_import"
    assert pacific["acquisition_channel_label"] == "海关数据导入"
    assert pacific["expected_amount_usd"] == 44000.0  # 30500.5 + 4000 + 9499.5
    assert set(pacific["hs_codes"]) >= {"9506.99", "3926.90"}

    # 公式注入防护验证：恶意采购商名与国家均已前置单引号，恶意 javascript: URL 被丢弃
    guarded_customer = next(c for name, c in by_name.items() if "HYPERLINK" in name)
    assert guarded_customer["company_name"].startswith("'")
    assert guarded_customer["country"].startswith("'")
    assert guarded_customer["website"] == ""


def test_customs_and_customer_import_security_limits_and_source_annotation(client):
    # 1. 超大文件（> 2MB）拒绝
    too_big = b"company_name,country\n" + (b"A,US\n" * 500_000)
    r_big = client.post("/api/v1/crm/import/customers", files={"file": ("huge.csv", too_big, "text/csv")})
    assert r_big.status_code == 400 and "2MB" in r_big.json()["detail"]

    # 2. 旧版二进制 .xls 明确提示另存为 .xlsx/.csv
    r_xls = client.post("/api/v1/crm/import/customs", files={"file": ("old.xls", b"\xd0\xcf\x11\xe0dummy", "application/vnd.ms-excel")})
    assert r_xls.status_code == 400 and ".xlsx" in r_xls.json()["detail"]

    # 3. 含 XML ENTITY 声明的恶意 .xlsx 被拒绝（防 XXE / Billion Laughs）
    evil_zip = io.BytesIO()
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">]><worksheet/>',
        )
    r_xxe = client.post(
        "/api/v1/crm/import/customs",
        files={"file": ("evil.xlsx", evil_zip.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_xxe.status_code == 400 and "ENTITY" in r_xxe.json()["detail"]

    # 4. 客户名单 / 展会名录 / 黄页批量导入并标注来源渠道
    dir_res = client.post(
        "/api/v1/crm/import/customers",
        json={
            "source_label": "2026 春季广交会名片",
            "target": "crm",
            "rows": [
                {
                    "客户名称": "EuroGarden Handels GmbH",
                    "官网": "https://eurogarden.example.test",
                    "国家": "Germany",
                    "联系人": "Hans Meyer",
                    "邮箱": "hans@eurogarden.example.test",
                    "展位号": "Hall 11.2 B15",
                },
                {
                    "company_name": "Kompass Listed Distributor",
                    "country": "France",
                    "source": "Kompass 行业黄页",
                },
            ],
        },
    )
    assert dir_res.status_code == 200, dir_res.text
    assert dir_res.json()["created"] == 2 and dir_res.json()["channel"] == "customer_import"

    exported = client.get("/api/v1/crm/customers/export", params={"format": "csv", "channel": "customer_import"})
    rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert len(rows) == 3
    by_company = {r[0]: r for r in rows[1:]}
    assert by_company["EuroGarden Handels GmbH"][8] == "名单/展会/黄页导入"
    assert by_company["EuroGarden Handels GmbH"][9] == "2026 春季广交会名片"
    assert by_company["Kompass Listed Distributor"][9] == "Kompass 行业黄页"


# ---------- 需求 2 & 3：部署脚本安全加固、git bundle 更新与保洋更名校验 ----------


def test_macmini_deploy_scripts_loopback_guard_python_check_and_bundle_ff(tmp_path):
    start_sh = REPO_ROOT / "deploy/macmini/start-macmini.sh"
    update_sh = REPO_ROOT / "deploy/macmini/install-or-update.sh"
    assert os.access(start_sh, os.X_OK) and os.access(update_sh, os.X_OK)

    # 1. 严禁绑定 0.0.0.0 或局域网地址
    for script in (start_sh, update_sh):
        env = {**os.environ, "HAIYU_BIND_HOST": "0.0.0.0"}
        proc = subprocess.run(["/bin/bash", str(script), "--skip-git", "--no-restart"] if script == update_sh else ["/bin/bash", str(script)], env=env, capture_output=True, text=True)
        assert proc.returncode != 0
        assert "0.0.0.0" in proc.stderr or "127.0.0.1" in proc.stderr

    # 2. 拒绝低于 3.11 的 Python（模拟 macOS /usr/bin/python3 3.9）
    fake_py39 = tmp_path / "python3.9-mock"
    fake_py39.write_text("#!/bin/sh\nexit 1\n")
    fake_py39.chmod(fake_py39.stat().st_mode | stat.S_IXUSR)
    proc_py = subprocess.run(
        ["/bin/bash", str(update_sh), "--skip-git", "--no-restart"],
        env={**os.environ, "HAIYU_PYTHON": str(fake_py39)},
        capture_output=True,
        text=True,
    )
    assert proc_py.returncode != 0 and "3.11" in proc_py.stderr

    # 3. 验证离线 --bundle 快进合并与 .requirements.sha 免重装逻辑（完全在 tmp_path 隔离沙箱内验证）
    origin_repo = tmp_path / "origin_repo"
    origin_repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=origin_repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@haiyu.local"], cwd=origin_repo, check=True)
    subprocess.run(["git", "config", "user.name", "Haiyu Test"], cwd=origin_repo, check=True)
    (origin_repo / "requirements.txt").write_text("pytest>=8.0\n", encoding="utf-8")
    (origin_repo / "deploy/macmini").mkdir(parents=True)
    (origin_repo / "deploy/macmini/install-or-update.sh").write_bytes(update_sh.read_bytes())
    (origin_repo / "deploy/macmini/start-macmini.sh").write_bytes(start_sh.read_bytes())
    (origin_repo / "frontend/dist").mkdir(parents=True)
    (origin_repo / "frontend/dist/index.html").write_text("<html>ok</html>", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=origin_repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=origin_repo, check=True, capture_output=True)

    target_repo = tmp_path / "macmini_clone"
    subprocess.run(["git", "clone", str(origin_repo), str(target_repo)], check=True, capture_output=True)

    # 在 origin_repo 新增提交并导出离线 bundle
    (origin_repo / "VERSION.txt").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "add", "VERSION.txt"], cwd=origin_repo, check=True)
    subprocess.run(["git", "commit", "-m", "v2 update"], cwd=origin_repo, check=True, capture_output=True)
    expected_commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=origin_repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    bundle_file = tmp_path / "haiyu update.bundle"  # 含空格路径，测试脚本参数引用安全
    subprocess.run(["git", "bundle", "create", str(bundle_file), "main"], cwd=origin_repo, check=True, capture_output=True)

    # 预先放入伪造 .venv 与匹配的 .requirements.sha，验证 requirements 未变时不联网调 pip
    real_py = "/workspace/haiyu-audit-e60-venv/bin/python"
    venv_bin = target_repo / ".venv/bin"
    venv_bin.mkdir(parents=True)
    pip_called = tmp_path / "pip_called.flag"
    fake_venv_py = venv_bin / "python"
    fake_venv_py.write_text(
        f'#!/bin/sh\nif [ "$1" = "-m" ] && [ "$2" = "pip" ]; then echo called > "{pip_called}"; exit 1; fi\nexec "{real_py}" "$@"\n'
    )
    fake_venv_py.chmod(fake_venv_py.stat().st_mode | stat.S_IXUSR)
    import hashlib

    req_sha = hashlib.sha256((target_repo / "requirements.txt").read_bytes()).hexdigest()
    (target_repo / ".venv/.requirements.sha").write_text(req_sha + "\n", encoding="utf-8")

    run_bundle = subprocess.run(
        [
            "/bin/bash",
            str(target_repo / "deploy/macmini/install-or-update.sh"),
            "--bundle",
            str(bundle_file),
            "--no-restart",
        ],
        env={**os.environ, "HAIYU_DATA_DIR": str(tmp_path / "data")},
        capture_output=True,
        text=True,
    )
    assert run_bundle.returncode == 0, run_bundle.stderr + "\n" + run_bundle.stdout
    assert (target_repo / "VERSION.txt").read_text(encoding="utf-8") == "v2\n"
    assert expected_commit in run_bundle.stdout
    assert not pip_called.exists(), "requirements.txt 未变化时不应触发 pip install"


def test_baoyang_renamed_to_baoyang_baoyang_pool_with_no_legacy_typo(client):
    profiles = client.get("/api/v1/profiles").json()["items"]
    names = {p["name"] for p in profiles}
    assert "保洋泳池" in names
    assert "宝" + "洋泳池" not in names


# ---------- 二审回归：MF-1 (.xlsx Zip Bomb / UTF-16 DTD / 畸形加密表格防 500) 与建议项 ----------


def _tamper_zip_uncompressed_sizes(zip_bytes: bytes, fake_size: int) -> bytes:
    """将 ZIP 二进制流中所有 Local File Header 与 Central Directory 的 uncompressed_size 篡改为 fake_size。"""
    import struct as st

    buf = bytearray(zip_bytes)
    fake_packed = st.pack("<I", fake_size)
    idx = 0
    while True:
        pos = buf.find(b"PK\x03\x04", idx)
        if pos == -1:
            break
        buf[pos + 22 : pos + 26] = fake_packed
        idx = pos + 4
    idx = 0
    while True:
        pos = buf.find(b"PK\x01\x02", idx)
        if pos == -1:
            break
        buf[pos + 24 : pos + 28] = fake_packed
        idx = pos + 4
    return bytes(buf)


def test_mf1_spoofed_zip_header_bomb_and_shared_strings_amplification_blocked(client):
    import tracemalloc
    from fastapi.testclient import TestClient

    no_raise_client = TestClient(client.app, raise_server_exceptions=False)

    # 1. 构造实际解压约 20MB、压缩后仅 ~25KB 的 .xlsx，并把 ZIP 头部 file_size 篡改为 100 字节
    giant_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        b'<row r="1"><c r="A1" t="inlineStr"><is><t>company_name</t></is></c></row>'
        b'<row r="2"><c r="A2" t="inlineStr"><is><t>' + (b"A" * (20 * 1024 * 1024)) + b"</t></is></c></row>"
        b"</sheetData></worksheet>"
    )
    raw_bomb = io.BytesIO()
    with zipfile.ZipFile(raw_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", giant_xml)
    del giant_xml
    assert len(raw_bomb.getvalue()) < 100 * 1024  # 远小于 2MB 上传上限
    spoofed_bomb = _tamper_zip_uncompressed_sizes(raw_bomb.getvalue(), 100)

    tracemalloc.start()
    try:
        res_bomb = no_raise_client.post(
            "/api/v1/crm/import/customs",
            files={"file": ("spoofed_bomb.xlsx", spoofed_bomb, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert res_bomb.status_code == 400, res_bomb.text
    assert peak_bytes < 5 * 1024 * 1024, f"流式有界读取失效，峰值内存过高: {peak_bytes} bytes"

    # 2. 多条目累计超 8MB（单条目各自 5MB < 8MB，合计 10MB > 8MB）必须被有界累计预算拦截
    chunk_5mb = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<si><t>" + (b"B" * (5 * 1024 * 1024)) + b"</t></si></sst>"
    )
    sheet_5mb = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        b'<row r="1"><c r="A1" t="inlineStr"><is><t>' + (b"C" * (5 * 1024 * 1024)) + b"</t></is></c></row>"
        b"</sheetData></worksheet>"
    )
    multi_bomb = io.BytesIO()
    with zipfile.ZipFile(multi_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", chunk_5mb)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_5mb)
    del chunk_5mb, sheet_5mb
    res_multi = no_raise_client.post(
        "/api/v1/crm/import/customers",
        files={"file": ("multi_bomb.xlsx", multi_bomb.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert res_multi.status_code == 400 and "8MB" in res_multi.json()["detail"]

    # 3. sharedStrings 二次内存放大防护：单条 500KB 共享字符串被 300 行 × 16 列重复引用
    big_ss = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<si><t>company_name</t></si>"
        f"<si><t>MegaBuyer_{'X' * 500_000}</t></si>"
        "</sst>"
    ).encode("utf-8")
    header_cells = "".join(f'<c t="s"><v>0</v></c>' if i == 0 else '<c t="inlineStr"><is><t>col</t></is></c>' for i in range(16))
    body_row_cells = "".join('<c t="s"><v>1</v></c>' for _ in range(16))
    rows_xml = [f'<row r="1">{header_cells}</row>'] + [f'<row r="{r}">{body_row_cells}</row>' for r in range(2, 302)]
    amp_sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(rows_xml)}</sheetData></worksheet>"
    ).encode("utf-8")
    amp_zip = io.BytesIO()
    with zipfile.ZipFile(amp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", big_ss)
        zf.writestr("xl/worksheets/sheet1.xml", amp_sheet)

    res_amp = no_raise_client.post(
        "/api/v1/crm/import/customers",
        files={"file": ("shared_amp.xlsx", amp_zip.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"target": "crm"},
    )
    assert res_amp.status_code == 200, res_amp.text
    customers = client.get("/api/v1/crm/customers", params={"channel": "customer_import"}).json()["items"]
    mega = next(c for c in customers if c["company_name"].startswith("MegaBuyer_"))
    assert len(mega["company_name"]) <= 160


def test_mf1_utf16_utf32_and_padded_xml_dtd_entity_blocked(client):
    from fastapi.testclient import TestClient

    no_raise_client = TestClient(client.app, raise_server_exceptions=False)

    xml_template = (
        '{prolog}{padding}<!DOCTYPE lolz [<!ENTITY lol "TRIGGERED_ENTITY_BYPASS">]>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="inlineStr"><is><t>company_name</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>&lol;</t></is></c></row>'
        "</sheetData></worksheet>"
    )

    variants: list[tuple[str, bytes]] = [
        (
            "utf16_bom",
            xml_template.format(prolog='<?xml version="1.0" encoding="UTF-16"?>', padding="").encode("utf-16"),
        ),
        (
            "utf16le_bom",
            b"\xff\xfe" + xml_template.format(prolog='<?xml version="1.0"?>', padding="").encode("utf-16-le"),
        ),
        (
            "utf16be_bom",
            b"\xfe\xff" + xml_template.format(prolog='<?xml version="1.0"?>', padding="").encode("utf-16-be"),
        ),
        (
            "utf32_bom",
            xml_template.format(prolog='<?xml version="1.0" encoding="UTF-32"?>', padding="").encode("utf-32"),
        ),
        (
            "utf8_8kb_leading_whitespace",
            xml_template.format(prolog='<?xml version="1.0" encoding="UTF-8"?>', padding=" " * 10000).encode("utf-8"),
        ),
    ]

    for label, xml_payload in variants:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("xl/worksheets/sheet1.xml", xml_payload)
        for endpoint in ("/api/v1/crm/import/customs", "/api/v1/crm/import/customers"):
            res = no_raise_client.post(
                endpoint,
                files={"file": (f"{label}.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )
            assert res.status_code == 400, f"{label} 在 {endpoint} 未被拦截: {res.status_code} {res.text}"
            detail = res.json()["detail"]
            assert "DTD" in detail or "ENTITY" in detail or "XML" in detail

    all_names = {c["company_name"] for c in client.get("/api/v1/crm/customers").json()["items"]}
    assert "TRIGGERED_ENTITY_BYPASS" not in all_names


def test_mf1_corrupted_encrypted_malformed_xlsx_and_csv_return_400_never_500(client):
    import struct as st
    from fastapi.testclient import TestClient

    no_raise_client = TestClient(client.app, raise_server_exceptions=False)

    # 1. 非 ZIP 乱码伪装 .xlsx
    bad_raw = b"not-a-valid-zip-at-all"

    # 2. XML 语法未闭合的畸形 .xlsx
    malformed_xml_buf = io.BytesIO()
    with zipfile.ZipFile(malformed_xml_buf, "w") as zf:
        zf.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData><row><c>broken")

    # 3. 篡改压缩体字节导致 CRC32 / zlib 解压损坏的 .xlsx
    valid_xlsx = bytearray(to_xlsx_bytes(["company_name"], [["Valid Co"]]))
    # 破坏最后一个条目数据区字节
    cd_pos = valid_xlsx.find(b"PK\x01\x02")
    if cd_pos > 12:
        valid_xlsx[cd_pos - 6] ^= 0xFF
    corrupted_crc_xlsx = bytes(valid_xlsx)

    # 4. 置位加密标志位（flag_bits |= 0x1）模拟带密码保护的 Excel
    enc_buf = bytearray(to_xlsx_bytes(["company_name"], [["Secret Co"]]))
    lfh = enc_buf.find(b"PK\x03\x04")
    cdh = enc_buf.find(b"PK\x01\x02")
    enc_buf[lfh + 6 : lfh + 8] = st.pack("<H", st.unpack("<H", enc_buf[lfh + 6 : lfh + 8])[0] | 0x1)
    enc_buf[cdh + 8 : cdh + 10] = st.pack("<H", st.unpack("<H", enc_buf[cdh + 8 : cdh + 10])[0] | 0x1)
    encrypted_xlsx = bytes(enc_buf)

    # 5. 无任何工作表的 ZIP
    no_sheet_buf = io.BytesIO()
    with zipfile.ZipFile(no_sheet_buf, "w") as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')

    samples = [
        ("garbage.xlsx", bad_raw, ""),
        ("malformed_xml.xlsx", malformed_xml_buf.getvalue(), "XML"),
        ("corrupted_crc.xlsx", corrupted_crc_xlsx, "损坏"),
        ("encrypted.xlsx", encrypted_xlsx, "密码"),
        ("no_sheet.xlsx", no_sheet_buf.getvalue(), "工作表"),
    ]

    for fname, payload, keyword in samples:
        for endpoint in ("/api/v1/crm/import/customs", "/api/v1/crm/import/customers"):
            r = no_raise_client.post(
                endpoint,
                files={"file": (fname, payload, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )
            assert r.status_code == 400, f"{fname} -> {endpoint} 返回了 {r.status_code}: {r.text}"
            if keyword:
                assert keyword in r.json()["detail"], f"{fname} 错误提示不清晰: {r.json()['detail']}"


def test_should_fix_ipv6_deploy_legacy_seed_rename_and_backup_readme(client):
    from app.db import get_conn, init_db

    # 1. backup.py BACKUP_README.txt 包含 Serper Key 说明
    backup_res = client.get("/api/v1/backup/export")
    assert backup_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(backup_res.content)) as zf:
        readme_text = zf.read("BACKUP_README.txt").decode("utf-8")
    assert "Serper Key" in readme_text

    # 2. 旧库/试跑快照升级时，目标工作库中旧种子显示名幂等更名为「保洋泳池」，且不影响用户自建档案
    legacy_word = "\u5b9d" + "\u6d0b"
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM product_profiles WHERE is_seed = 1 LIMIT 1").fetchone()
        assert row is not None
        seed_id = int(row["id"])
        conn.execute(
            "UPDATE product_profiles SET name = ?, pending_fields_json = ? WHERE id = ?",
            (legacy_word + "泳池", f'["待确认：开发信署名主体（{legacy_word}塑业 / 阳辰进出口）"]', seed_id),
        )
    custom = client.post("/api/v1/profiles", json={"name": "用户自定义品类"}).json()

    init_db()
    refreshed_seed = client.get(f"/api/v1/profiles/{seed_id}").json()
    assert refreshed_seed["name"] == "保洋泳池"
    assert "保洋塑业" in " ".join(refreshed_seed["pending_fields"])
    assert legacy_word not in refreshed_seed["name"]
    assert legacy_word not in " ".join(refreshed_seed["pending_fields"])
    assert client.get(f"/api/v1/profiles/{custom['id']}").json()["name"] == "用户自定义品类"

    # 3. 部署脚本对 ::1 使用带方括号的 http://[::1]:PORT，且仍禁止 0.0.0.0
    start_text = (REPO_ROOT / "deploy/macmini/start-macmini.sh").read_text(encoding="utf-8")
    update_text = (REPO_ROOT / "deploy/macmini/install-or-update.sh").read_text(encoding="utf-8")
    assert "http://[::1]:$PORT" in start_text
    assert 'HEALTH_HOST="[::1]"' in update_text
    proc_ipv6 = subprocess.run(
        ["/bin/bash", str(REPO_ROOT / "deploy/macmini/install-or-update.sh"), "--skip-git", "--no-restart"],
        env={**os.environ, "HAIYU_BIND_HOST": "::1"},
        capture_output=True,
        text=True,
    )
    assert proc_ipv6.returncode == 0, proc_ipv6.stderr

