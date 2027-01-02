"""快速获客、单步流水线、导出、获客途径与 Orca 风格 CLI 发现。全部离线，网络搜索与抓取均被 mock。"""

from __future__ import annotations

import csv
import io
import os
import stat
import tempfile
import zipfile
from pathlib import Path

import pytest

from app.services.ai import local_cli as lc
from app.services.pipeline import runner

HTML_HOME = """
<html><head><title>Blue Wave Wholesale Pools</title>
<meta name="description" content="Wholesale distributor of inflatable pool and outdoor products."></head>
<body><p>We are a wholesale distributor of inflatable pool toys for retailers.</p>
<a href="mailto:sales@buyer-example.test">sales</a></body></html>
"""


def fake_fetch(url: str) -> dict:
    if url.rstrip("/").endswith("robots.txt"):
        return {"url": url, "status_code": 404, "html": "not found"}
    return {"url": url, "status_code": 200, "html": HTML_HOME}


@pytest.fixture()
def offline(monkeypatch):
    queries: list[str] = []

    def fake_search(query: str, limit: int = 4):
        queries.append(query)
        return [
            {
                "company_name": f"Found {i}",
                "website": f"https://found{i}.example.test/",
                "domain": f"found{i}.example.test",
                "source_type": "public_search",
                "source_name": "DuckDuckGo HTML",
            }
            for i in range(2)
        ]

    orig_verify = runner.verify_email
    monkeypatch.setattr(runner, "search_public_web", fake_search)
    monkeypatch.setattr(runner, "fetch_url", fake_fetch)
    monkeypatch.setattr(runner, "verify_email", lambda email, check_mx=True, **kw: orig_verify(email, check_mx=False, **kw))
    return queries


def _delete_profiles(client):
    for item in client.get("/api/v1/profiles").json()["items"]:
        assert client.delete(f"/api/v1/profiles/{item['id']}").status_code == 200


def _leads(client, **params):
    return client.get("/api/v1/leads", params={"run_id": "all", **params}).json()["items"]


def test_keywords_quick_acquisition_without_profile(client, offline):
    _delete_profiles(client)
    res = client.post(
        "/api/v1/pipeline/run",
        json={"keywords": "inflatable pool, pool float", "target_market": "United States"},
    )
    assert res.status_code == 200, res.text
    assert offline and all("United States" in q for q in offline)
    profiles = client.get("/api/v1/profiles").json()["items"]
    quick = [p for p in profiles if p["name"] == "快速获客"]
    assert len(quick) == 1 and quick[0]["extra"]["ad_hoc"] is True
    items = _leads(client)
    assert items and {i["acquisition_channel"] for i in items} == {"web_search"}
    assert items[0]["acquisition_channel_label"] == "网页搜索"
    client.post("/api/v1/pipeline/run", json={"keywords": ["another"]})
    assert len([p for p in client.get("/api/v1/profiles").json()["items"] if p["name"] == "快速获客"]) == 1


def test_empty_input_returns_clear_error(client, offline):
    run = client.post("/api/v1/pipeline/run", json={})
    assert run.status_code == 400 and "关键词" in run.json()["detail"]
    step = client.post("/api/v1/pipeline/step/collect", json={"urls": ["  "]})
    assert step.status_code == 400 and "关键词" in step.json()["detail"]
    assert client.post("/api/v1/pipeline/step/bogus", json={}).status_code == 404


def test_four_steps_independent(client, offline):
    _delete_profiles(client)
    collect = client.post(
        "/api/v1/pipeline/step/collect",
        json={"urls": ["https://buyer-example.test/"], "keywords": "pool"},
    )
    assert collect.status_code == 200, collect.text
    body = collect.json()
    assert body["imported"]["created"] == 3
    run_id = body["run_id"]
    channels = {i["website"]: i["acquisition_channel"] for i in _leads(client)}
    assert channels["https://buyer-example.test/"] == "manual_url"
    assert sorted(channels.values()) == ["manual_url", "web_search", "web_search"]

    clean = client.post("/api/v1/pipeline/step/clean", json={"run_id": run_id}).json()
    assert clean["processed"] == 3 and clean["failed"] == 0
    assert {i["last_completed_stage"] for i in _leads(client)} == {"plan"}
    assert all(i["contacts"] for i in _leads(client))

    research = client.post("/api/v1/pipeline/step/research", json={"run_id": run_id}).json()
    assert research["processed"] == 3
    leads = _leads(client)
    assert {i["last_completed_stage"] for i in leads} <= {"research", "execute"}
    assert all(i["tier"] for i in leads)
    assert all(not i["drafts"] for i in leads)

    draft = client.post("/api/v1/pipeline/step/draft", json={"run_id": run_id}).json()
    assert draft["processed"] >= 1
    drafted = [i for i in _leads(client) if i["drafts"]]
    assert drafted
    assert all(d["requires_human_gate"] for i in drafted for d in i["drafts"])
    assert all(i["pipeline_status"] == "needs_review" for i in drafted)
    final_run = client.get(f"/api/v1/pipeline/runs/{run_id}").json()
    assert final_run["status"] == "needs_review"
    assert final_run["stats"]["needs_review"] >= 1


def test_draft_step_auto_prepares_unresearched_leads(client, offline):
    collect = client.post("/api/v1/pipeline/step/collect", json={"urls": ["https://buyer-example.test/"]}).json()
    out = client.post("/api/v1/pipeline/step/draft", json={"lead_ids": collect["lead_ids"]}).json()
    assert out["processed"] == 1 and out["auto_prepared"] == 1
    assert _leads(client)[0]["drafts"]


def test_step_without_leads_is_explicit_error(client, offline):
    _delete_profiles(client)
    res = client.post("/api/v1/pipeline/step/clean", json={})
    assert res.status_code == 400 and "线索" in res.json()["detail"]


def test_google_maps_pending_never_creates_leads(client, offline, monkeypatch):
    from app.services.pipeline import search

    osm_calls: list[str] = []

    def fake_osm(query: str, country: str = "", limit: int = 10, timeout: float = 15.0, **kwargs):
        osm_calls.append(query)
        return [
            {
                "company_name": "OSM Fallback Pool Co",
                "website": "https://osm-fallback.example.test/",
                "domain": "osm-fallback.example.test",
                "acquisition_channel": "osm_overpass",
                "source_type": "osm_overpass",
                "source_name": "OpenStreetMap Overpass",
            }
        ]

    monkeypatch.setattr(search, "search_osm_overpass", fake_osm)
    monkeypatch.setattr(runner, "search_google_maps_routed", search.search_google_maps_routed)
    channels = {c["key"]: c for c in client.get("/api/v1/pipeline/channels").json()["items"]}
    assert channels["google_maps"]["status"] == "live"
    assert "OpenStreetMap" in channels["google_maps"]["note"]
    res = client.post("/api/v1/pipeline/step/collect", json={"channel": "google_maps", "keywords": "pool"})
    assert res.status_code == 200, res.text
    assert osm_calls
    leads = _leads(client)
    assert leads
    assert leads[0]["acquisition_channel"] == "google_maps"
    assert "OpenStreetMap" in str(leads[0].get("source_note") or leads[0].get("source_name") or "")
    assert channels["web_search"]["status"] == "live" and "DuckDuckGo" in channels["web_search"]["note"]


def test_csv_and_mixed_channels_persist_and_filter(client, offline):
    csv_text = "company_name,website\nCsv Co,https://csv-co.example.test/\n"
    res = client.post(
        "/api/v1/pipeline/import",
        json={"csv_text": csv_text, "urls": ["https://manual.example.test/"]},
    )
    assert res.status_code == 200, res.text
    by_site = {i["website"]: i for i in _leads(client)}
    assert by_site["https://csv-co.example.test/"]["acquisition_channel"] == "csv_import"
    assert by_site["https://manual.example.test/"]["acquisition_channel"] == "manual_url"
    only_csv = _leads(client, channel="csv_import")
    assert [i["company_name"] for i in only_csv] == ["Csv Co"]
    assert only_csv[0]["acquisition_channel_label"] == "CSV 导入"
    assert _leads(client, channel="web_search") == []


def test_acquisition_channel_backfill_from_source_records(client):
    from app.db import get_conn, _backfill_acquisition_channel

    pid = client.get("/api/v1/profiles").json()["items"][0]["id"]
    from app.services.pipeline.store import insert_lead

    a = insert_lead(pid, {"company_name": "A", "website": "https://a.example.test", "source_type": "public_search"})
    b = insert_lead(pid, {"company_name": "B", "website": "https://b.example.test", "source_type": "weird"})
    with get_conn() as conn:
        conn.execute("UPDATE leads SET acquisition_channel = NULL")
        _backfill_acquisition_channel(conn)
    from app.services.pipeline.store import get_lead

    assert get_lead(a["id"])["acquisition_channel"] == "web_search"
    assert get_lead(b["id"])["acquisition_channel"] == "unknown"
    assert get_lead(b["id"])["acquisition_channel_label"] == "未知来源"


def test_leads_export_csv_bom_formula_guard_and_filters(client, offline):
    client.post(
        "/api/v1/pipeline/import",
        json={
            "rows": [{"company_name": "=HYPERLINK(\"http://x\")", "website": "https://evil.example.test/"}],
            "urls": ["https://manual.example.test/"],
        },
    )
    res = client.get("/api/v1/leads/export", params={"format": "csv", "run_id": "all"})
    assert res.status_code == 200
    assert res.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
    assert rows[0] == ["公司名", "官网", "国家", "联系人", "邮箱", "MX 状态", "分级", "状态", "获客途径", "来源说明", "创建时间"]
    names = [r[0] for r in rows[1:]]
    assert "'=HYPERLINK(\"http://x\")" in names
    filtered = client.get("/api/v1/leads/export", params={"format": "csv", "channel": "manual_url", "run_id": "all"})
    frows = list(csv.reader(io.StringIO(filtered.content.decode("utf-8-sig"))))
    assert len(frows) == 2 and frows[1][8] == "手动网址"
    assert client.get("/api/v1/leads/export", params={"format": "pdf"}).status_code == 400


def test_leads_and_crm_export_xlsx(client, offline):
    client.post("/api/v1/pipeline/import", json={"urls": ["https://manual.example.test/"]})
    res = client.get("/api/v1/leads/export", params={"format": "xlsx", "run_id": "all"})
    assert res.status_code == 200 and "spreadsheetml" in res.headers["content-type"]
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert zf.testzip() is None
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "获客途径" in sheet and "手动网址" in sheet
        assert "xl/workbook.xml" in zf.namelist()

    lead_id = _leads(client)[0]["id"]
    created = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "CRM Co", "website": "https://manual.example.test/", "tier": "A", "email": "a@manual.example.test"},
    )
    assert created.status_code == 200, created.text
    from app.db import get_conn

    with get_conn() as conn:
        conn.execute("UPDATE crm_customers SET lead_id = ?", (lead_id,))
    listed = client.get("/api/v1/crm/customers").json()["items"]
    assert listed[0]["acquisition_channel"] == "manual_url" and listed[0]["acquisition_channel_label"] == "手动网址"
    csv_res = client.get("/api/v1/crm/customers/export", params={"format": "csv"})
    assert csv_res.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8-sig"))))
    assert rows[1][0] == "CRM Co" and rows[1][8] == "手动网址" and rows[1][7] == "潜在买家"
    assert len(list(csv.reader(io.StringIO(client.get("/api/v1/crm/customers/export", params={"tier": "B"}).content.decode("utf-8-sig"))))) == 1
    x = client.get("/api/v1/crm/customers/export", params={"format": "xlsx"})
    with zipfile.ZipFile(io.BytesIO(x.content)) as zf:
        assert "CRM Co" in zf.read("xl/worksheets/sheet1.xml").decode()


# ---------- Orca 风格 CLI 发现 ----------


def make_exec(path, body="echo ok\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("HAIYU_TEST_CLI_TRUSTED_DIRS", raising=False)
    monkeypatch.delenv("CURSOR_APP_ID", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    lc.reset_shell_cache()
    orig = lc._fallback_dirs
    monkeypatch.setattr(lc, "_fallback_dirs", lambda: [d for d in orig() if d.startswith(str(h))])
    monkeypatch.setattr(lc, "_app_roots", lambda: [str(h / "Applications")])
    return h


def test_fallback_dirs_discovery(home):
    make_exec(home / ".volta/bin/gemini")
    make_exec(home / ".bun/bin/claude")
    make_exec(home / ".grok/bin/grok")
    make_exec(home / ".fnm/node-versions/v20.1.0/installation/bin/codex")
    items = {i["id"]: i for i in lc.discover_local_clis()}
    assert all(items[k]["found"] and items[k]["runnable"] and items[k]["source"] == "common_dir" for k in items)
    assert items["codex"]["status"] == "ready"


def test_codex_desktop_app_fallback(home):
    binp = make_exec(home / "Applications/Codex.app/Contents/Resources/codex-cli/bin/codex", 'echo "codex 9"\n')
    codex = {i["id"]: i for i in lc.discover_local_clis()}["codex"]
    assert codex["found"] and codex["source"] == "codex_app" and codex["path"] == str(binp)
    assert codex["desktop_app_found"] is True


def test_antigravity_desktop_only_is_not_runnable(home, monkeypatch):
    (home / "Applications/Antigravity.app").mkdir(parents=True)
    scan = lc.scan_local_clis(hydrate=False)
    agy = scan["non_runnable"][0]
    assert agy["id"] == "agy" and agy["runnable"] is False and agy["desktop_app_found"] is True
    assert agy["found"] is False and "已装桌面版但未装 agy 命令行" in agy["notes"] and "暂不作为执行后端" in agy["notes"]
    assert "agy" not in lc.CLI_SPECS and [i["id"] for i in scan["items"]] == ["gemini", "codex", "claude", "grok"]


def test_agy_cli_found_still_not_runnable(home, client):
    make_exec(home / ".local/bin/agy")
    agy = lc.scan_local_clis(hydrate=False)["non_runnable"][0]
    assert agy["found"] is True and agy["runnable"] is False
    assert lc.validate_custom_path.__name__
    with pytest.raises(ValueError):
        lc.validate_custom_path("agy", str(home / ".local/bin/agy"))
    assert client.post("/api/v1/settings/local-clis/test", json={"cli": "agy"}).status_code == 400
    assert client.put("/api/v1/settings", json={"local_cli_provider": "agy"}).status_code == 400
    assert client.put("/api/v1/settings", json={"local_cli_custom_paths": {"agy": str(home / ".local/bin/agy")}}).status_code == 400
    with pytest.raises(lc.LocalCliError):
        lc.run_cli("agy", "hi")


def test_shell_path_hydration_uses_login_interactive_and_sentinels(home, tmp_path, monkeypatch):
    shim_dir = home / ".asdf/shims"
    make_exec(shim_dir / "gemini")
    shells = tmp_path / "shells"
    argv_log = tmp_path / "argv.txt"
    make_exec(
        shells / "zsh",
        f'echo "$@" > {argv_log}\necho banner-noise\necho __HAIYU_PATH_START__\necho "{shim_dir}:relative/dir:/x/../y"\necho __HAIYU_PATH_END__\n',
    )
    monkeypatch.setattr(lc, "_SHELL_ALLOWED_DIRS", (str(shells),))
    monkeypatch.setenv("SHELL", str(shells / "zsh"))
    monkeypatch.delenv("HAIYU_SKIP_SHELL_HYDRATION", raising=False)
    result = lc.hydrate_shell_path(refresh=True)
    assert result["ok"] and result["segments"][0] == str(shim_dir)
    assert "relative/dir" not in result["segments"]
    assert argv_log.read_text().startswith("-ilc ")
    assert lc.hydrate_shell_path()["cached"] is True
    gemini = {i["id"]: i for i in lc.discover_local_clis(hydrate=True)}["gemini"]
    assert gemini["found"] and gemini["path"] == str(shim_dir / "gemini") and gemini["source"] == "shell_path"


def test_shell_hydration_rejects_untrusted_shell_and_degrades(home, tmp_path, monkeypatch):
    monkeypatch.delenv("HAIYU_SKIP_SHELL_HYDRATION", raising=False)
    evil = make_exec(tmp_path / "evil/zsh", "echo pwned > %s\n" % (tmp_path / "pwned"))
    monkeypatch.setenv("SHELL", str(evil))
    res = lc.hydrate_shell_path(refresh=True)
    assert res["ok"] is False and res["reason"] == "shell_not_allowed" and not (tmp_path / "pwned").exists()

    shells = tmp_path / "shells"
    import shutil

    make_exec(shells / "bash", "exec %s 5\n" % shutil.which("sleep", path="/usr/bin:/bin"))
    monkeypatch.setattr(lc, "_SHELL_ALLOWED_DIRS", (str(shells),))
    monkeypatch.setenv("SHELL", str(shells / "bash"))
    slow = lc.hydrate_shell_path(timeout_sec=0.3, refresh=True)
    assert slow["ok"] is False and slow["reason"] == "timeout" and slow["segments"] == []
    make_exec(shells / "bash", "echo no sentinel here\n")
    assert lc.hydrate_shell_path(refresh=True)["reason"] == "no_path_in_output"


def test_untrusted_hydrated_dir_is_not_executable(home, tmp_path, monkeypatch):
    evil_dir = tmp_path / "evil-bin"
    make_exec(evil_dir / "gemini")
    shells = tmp_path / "shells"
    make_exec(shells / "zsh", f'echo __HAIYU_PATH_START__\necho "{evil_dir}"\necho __HAIYU_PATH_END__\n')
    monkeypatch.setattr(lc, "_SHELL_ALLOWED_DIRS", (str(shells),))
    monkeypatch.setenv("SHELL", str(shells / "zsh"))
    monkeypatch.delenv("HAIYU_SKIP_SHELL_HYDRATION", raising=False)
    lc.hydrate_shell_path(refresh=True)
    gemini = {i["id"]: i for i in lc.discover_local_clis(hydrate=True)}["gemini"]
    assert gemini["found"] is False and gemini["runnable"] is False and gemini["status"] == "untrusted"
    with pytest.raises(lc.LocalCliError):
        lc.run_cli("gemini", "hi")
    with pytest.raises(ValueError):
        lc.validate_custom_path("gemini", str(evil_dir / "gemini"))


def test_symlink_escaping_trusted_dir_is_untrusted(home, tmp_path):
    target = make_exec(tmp_path / "elsewhere/gemini")
    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/gemini").symlink_to(target)
    gemini = {i["id"]: i for i in lc.discover_local_clis()}["gemini"]
    assert gemini["found"] is False and gemini["status"] == "untrusted"


def test_scan_api_shape_and_published_env(client, home, monkeypatch):
    data = client.get("/api/v1/settings/local-clis").json()
    assert set(data) >= {"items", "non_runnable", "shell_hydration", "scanned_dirs"}
    assert data["shell_hydration"]["reason"] == "skipped"
    assert all("runnable" in i and "install_hint" in i for i in data["items"] + data["non_runnable"])
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(lc.LocalCliError):
        lc.scan_local_clis()


def test_mf1_formula_injection_variants_and_xlsx_sheet_escape():
    import xml.etree.ElementTree as ET
    from app.services.export import safe_cell, to_csv_bytes, to_xlsx_bytes

    payloads = [
        ' =HYPERLINK("http://evil")',
        "   +1+1",
        "\u3000-1+1",
        "\n=1+1",
        "\r@SUM(A1)",
        "\t=1+1",
        "＝1+1",
        "＋1+1",
        "－1+1",
        "＠SUM(A1)",
        "  ＠SUM(A1)",
        "\x00=1+1",
        "\x00 =1+1",
        "\x1f＋1+1",
        "\x7f-2+2",
        "\ufffe@A1",
        "\uffff=CMD()",
    ]
    for item in payloads:
        guarded = safe_cell(item)
        assert guarded.startswith("'"), f"未防护载荷: {item!r} -> {guarded!r}"
        assert "\x00" not in guarded and "\x1f" not in guarded and "\ufffe" not in guarded and "\uffff" not in guarded

    csv_bytes = to_csv_bytes(["列A"], [[p] for p in payloads])
    parsed_csv = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    for row in parsed_csv[1:]:
        assert row[0].startswith("'"), f"CSV 未加单引号前缀: {row!r}"

    xlsx_bytes = to_xlsx_bytes(
        ["列A"],
        [[p] for p in payloads],
        sheet_name='客户"名单"&\x00<测试>\'表',
    )
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        assert zf.testzip() is None
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
        wb_root = ET.fromstring(wb_xml)
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        sheet_el = wb_root.find(".//s:sheet", ns)
        assert sheet_el is not None
        assert sheet_el.attrib["name"] == '客户"名单"&<测试>\'表'

        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        sheet_root = ET.fromstring(sheet_xml)
        texts = [el.text or "" for el in sheet_root.findall(".//s:t", ns)]
        assert texts[0] == "列A"
        for cell_text in texts[1:]:
            assert cell_text.startswith("'"), f"XLSX 单元格出现裸公式: {cell_text!r}"


def test_mf2_discovery_blocks_generic_interpreters_and_tmp_symlinks(home, tmp_path, monkeypatch):
    # 1. 可信目录内的符号链接若指向通用解释器（bash / python3 / node），自动发现必须拒绝
    fake_interp_dir = home / ".npm-global/bin"
    bash_target = make_exec(fake_interp_dir / "bash", "echo bash\n")
    py_target = make_exec(fake_interp_dir / "python3.11", "echo py\n")
    node_target = make_exec(fake_interp_dir / "node", "echo node\n")

    local_bin = home / ".local/bin"
    local_bin.mkdir(parents=True, exist_ok=True)
    (local_bin / "gemini").symlink_to(bash_target)
    (local_bin / "codex").symlink_to(py_target)
    (local_bin / "claude").symlink_to(node_target)
    if os.path.exists("/bin/bash"):
        (local_bin / "grok").symlink_to("/bin/bash")

    discovered = {i["id"]: i for i in lc.discover_local_clis(hydrate=False)}
    for cid in ("gemini", "codex", "claude"):
        assert discovered[cid]["found"] is False
        assert discovered[cid]["runnable"] is False
        assert discovered[cid]["status"] == "untrusted"
    if os.path.exists("/bin/bash"):
        assert discovered["grok"]["found"] is False and discovered["grok"]["status"] == "untrusted"

    # 2. /tmp 下符号链接指向可信目录真实 CLI：绝不返回 /tmp 原路径，也不把 /tmp 目录拼进 PATH
    # pytest tmp_path 在 macOS 上位于 /var/folders，不一定落在 /tmp；这里显式放到 /tmp 以覆盖禁止根。
    trusted_only = tmp_path / "trusted_isolated"
    real_grok = make_exec(trusted_only / "grok", 'if [ "$1" = "--version" ]; then echo "grok 2.0"; exit 0; fi\necho OK\n')
    monkeypatch.setenv("HAIYU_TEST_CLI_TRUSTED_DIRS", str(trusted_only))

    evil_root = Path(tempfile.mkdtemp(prefix="haiyu-mf2-", dir="/tmp"))
    evil_tmp_dir = evil_root / "evil_tmp_links"
    evil_tmp_dir.mkdir()
    (evil_tmp_dir / "grok").symlink_to(real_grok)
    evil_dir_link = evil_root / "evil_dir_symlink"
    evil_dir_link.symlink_to(trusted_only)

    monkeypatch.setenv("PATH", f"{evil_tmp_dir}:{evil_dir_link}:/usr/bin:/bin")
    items = {i["id"]: i for i in lc.discover_local_clis(hydrate=False)}
    # 仅通过 /tmp 符号链接暴露时必须拒绝，绝不返回 /tmp 符号链接路径
    assert items["grok"]["path"] != str(evil_tmp_dir / "grok")
    assert items["grok"]["path"] != str(evil_dir_link / "grok")
    assert items["grok"]["found"] is False and items["grok"]["status"] == "untrusted"

    # 若真实可信目录也在常见目录中，则只返回解析后的可信 realpath，且 _run_env 不含 evil /tmp 路径
    (local_bin / "grok").unlink(missing_ok=True)
    real_local_grok = make_exec(home / ".grok/bin/grok", 'echo "grok 3.0"\n')
    (evil_tmp_dir / "grok").unlink()
    (evil_tmp_dir / "grok").symlink_to(real_local_grok)
    items2 = {i["id"]: i for i in lc.discover_local_clis(hydrate=False)}
    assert items2["grok"]["found"] is True
    assert items2["grok"]["path"] == os.path.realpath(str(real_local_grok))
    assert str(evil_tmp_dir) not in items2["grok"]["path"]

    run_path_entries = lc._run_env(hydrate=False)["PATH"].split(os.pathsep)
    assert str(evil_tmp_dir) not in run_path_entries
    assert str(evil_dir_link) not in run_path_entries


def test_mf3_shell_probe_background_daemon_cwd_and_no_hydrate_leak(home, tmp_path, monkeypatch):
    import time

    shells = tmp_path / "shells"
    shim_dir = home / ".volta/bin"
    make_exec(shim_dir / "gemini", 'if [ "$1" = "--version" ]; then echo "gemini 1.0"; exit 0; fi\necho OK\n')
    cwd_record = tmp_path / "probe_cwd.txt"
    shell_calls = tmp_path / "shell_calls.txt"
    py_exe = "/workspace/haiyu-audit-e60-venv/bin/python"
    if not os.path.exists(py_exe):
        import sys

        py_exe = sys.executable

    # 模拟登录 Shell 派生脱离进程组（setsid）且继承 stdout 的后台守护进程，同时记录 cwd
    make_exec(
        shells / "zsh",
        f'echo call >> "{shell_calls}"\n'
        f'pwd > "{cwd_record}"\n'
        f'"{py_exe}" -c "import os, time; os.setsid(); time.sleep(2.5)" &\n'
        f'echo __HAIYU_PATH_START__\n'
        f'echo "{shim_dir}"\n'
        f'echo __HAIYU_PATH_END__\n',
    )
    monkeypatch.setattr(lc, "_SHELL_ALLOWED_DIRS", (str(shells),))
    monkeypatch.setenv("SHELL", str(shells / "zsh"))
    monkeypatch.delenv("HAIYU_SKIP_SHELL_HYDRATION", raising=False)

    # 1. discover_local_clis(hydrate=False) 即使触发 _probe_version 也不得拉起登录 Shell
    lc.reset_shell_cache()
    items = {i["id"]: i for i in lc.discover_local_clis(hydrate=False)}
    assert items["gemini"]["found"] is True and items["gemini"]["version"] == "gemini 1.0"
    assert not shell_calls.exists(), "hydrate=False 不应触发登录 Shell"

    # 2. hydrate_shell_path 读到哨兵即返回，不被后台守护进程拖满 timeout，且 cwd 为独立临时子目录而非 /tmp
    started = time.monotonic()
    res = lc.hydrate_shell_path(timeout_sec=4.0, refresh=True)
    elapsed = time.monotonic() - started
    assert res["ok"] is True and res["segments"] == [str(shim_dir)]
    assert elapsed < 1.5, f"被后台进程阻塞过久: {elapsed:.2f}s"
    recorded_cwd = cwd_record.read_text().strip()
    assert recorded_cwd != "/tmp" and "haiyu-shell-probe-" in recorded_cwd
    assert not os.path.exists(recorded_cwd)

    # 3. Shell 本身挂起 + setsid 后台进程占着 stdout 时，超时后迅速返回，不永久卡死
    make_exec(
        shells / "zsh",
        f'"{py_exe}" -c "import os, time; os.setsid(); time.sleep(3.0)" &\n'
        f'"{py_exe}" -c "import time; time.sleep(10.0)"\n',
    )
    started = time.monotonic()
    timed_out = lc.hydrate_shell_path(timeout_sec=0.25, refresh=True)
    elapsed = time.monotonic() - started
    assert timed_out["ok"] is False and timed_out["reason"] == "timeout"
    assert elapsed < 2.0

    # 4. _allowed_shell 校验 realpath：符号链接跳出允许目录时拒绝
    outside_shell = make_exec(tmp_path / "outside/zsh", "echo __HAIYU_PATH_START__; echo /bin; echo __HAIYU_PATH_END__\n")
    (shells / "zsh").unlink()
    (shells / "zsh").symlink_to(outside_shell)
    rejected = lc.hydrate_shell_path(refresh=True)
    assert rejected["ok"] is False and rejected["reason"] == "shell_not_allowed"


def test_mf4_linked_profile_overview_and_profile_keywords_execution(client, offline):
    _delete_profiles(client)
    prof_a = client.post("/api/v1/profiles", json={"name": "档案A", "keywords": {"A": ["alpha widget"]}}).json()
    prof_b = client.post("/api/v1/profiles", json={"name": "档案B", "keywords": {"B": ["beta gadget"]}}).json()
    prof_empty = client.post("/api/v1/profiles", json={"name": "空白档案C"}).json()
    client.post(f"/api/v1/profiles/{prof_a['id']}/activate")

    # 先在全局档案 A 跑一轮搜集
    run_a = client.post("/api/v1/pipeline/step/collect", json={"urls": ["https://only-a.example.test/"]}).json()
    assert run_a["imported"]["created"] == 1

    # 关联档案 B 查看 overview：不应混入档案 A 的线索和 selected_run_id
    ov_b = client.get("/api/v1/pipeline/overview", params={"profile_id": prof_b["id"]}).json()
    assert ov_b["profile"]["id"] == prof_b["id"]
    assert ov_b["selected_run_id"] is None and ov_b["leads"] == []

    # 关联无关键词的空白档案 C 且未手填输入：传 use_keyword_search=True 仍应拦截 400
    assert client.post(
        "/api/v1/pipeline/step/collect",
        json={"profile_id": prof_empty["id"], "use_keyword_search": True},
    ).status_code == 400
    assert client.post(
        "/api/v1/pipeline/run",
        json={"profile_id": prof_empty["id"], "use_keyword_search": True},
    ).status_code == 400

    # 关联有关键词的档案 B：无需重复手填关键词，直接用档案关键词启动步骤 ① 与后续单步
    offline.clear()
    collect_b = client.post(
        "/api/v1/pipeline/step/collect",
        json={"profile_id": prof_b["id"], "use_keyword_search": True},
    )
    assert collect_b.status_code == 200, collect_b.text
    assert any("beta gadget" in q for q in offline)
    run_b_id = collect_b.json()["run_id"]
    assert client.get(f"/api/v1/pipeline/runs/{run_b_id}").json()["status"] == "collected"

    clean_b = client.post("/api/v1/pipeline/step/clean", json={"profile_id": prof_b["id"], "run_id": run_b_id})
    assert clean_b.status_code == 200
    assert client.get(f"/api/v1/pipeline/runs/{run_b_id}").json()["status"] == "cleaned"

    research_b = client.post("/api/v1/pipeline/step/research", json={"profile_id": prof_b["id"], "run_id": run_b_id})
    assert research_b.status_code == 200
    assert client.get(f"/api/v1/pipeline/runs/{run_b_id}").json()["status"] == "researched"


def test_mf5_local_clis_refresh_query_bypasses_cache(client, home, tmp_path, monkeypatch):
    shells = tmp_path / "shells"
    dir1 = home / ".volta/bin"
    dir2 = home / ".bun/bin"
    dir1.mkdir(parents=True, exist_ok=True)
    make_exec(shells / "zsh", f'echo __HAIYU_PATH_START__\necho "{dir1}"\necho __HAIYU_PATH_END__\n')
    monkeypatch.setattr(lc, "_SHELL_ALLOWED_DIRS", (str(shells),))
    monkeypatch.setenv("SHELL", str(shells / "zsh"))
    monkeypatch.delenv("HAIYU_SKIP_SHELL_HYDRATION", raising=False)
    lc.reset_shell_cache()

    first = client.get("/api/v1/settings/local-clis").json()
    assert first["shell_hydration"]["ok"] is True and first["shell_hydration"]["cached"] is False

    # 更新登录 Shell 输出并在新目录放入 grok；不带 refresh 命中缓存，带 refresh=true 立即发现
    make_exec(dir2 / "grok", 'echo "grok 1.0"\n')
    make_exec(shells / "zsh", f'echo __HAIYU_PATH_START__\necho "{dir1}:{dir2}"\necho __HAIYU_PATH_END__\n')

    cached = client.get("/api/v1/settings/local-clis").json()
    assert cached["shell_hydration"]["cached"] is True
    assert cached["shell_hydration"]["segments"] == 1

    refreshed = client.get("/api/v1/settings/local-clis", params={"refresh": "true"}).json()
    assert refreshed["shell_hydration"]["cached"] is False
    assert refreshed["shell_hydration"]["segments"] == 2


def test_should_fix_empty_db_endpoints_and_crm_channel_filter(client, offline):
    _delete_profiles(client)
    assert client.get("/api/v1/profiles").json()["items"] == []

    peer = client.get("/api/v1/peer-review-queue")
    assert peer.status_code == 200 and peer.json()["items"] == []

    crm_ov = client.get("/api/v1/crm/overview")
    assert crm_ov.status_code == 200
    assert crm_ov.json()["customers"] == [] and crm_ov.json()["funnel"]["total"] == 0

    crm_list = client.get("/api/v1/crm/customers")
    assert crm_list.status_code == 200 and crm_list.json()["items"] == []

    samples = client.get("/api/v1/crm/samples")
    assert samples.status_code == 200 and samples.json()["items"] == []

    csv_exp = client.get("/api/v1/crm/customers/export", params={"format": "csv"})
    assert csv_exp.status_code == 200 and csv_exp.content.startswith(b"\xef\xbb\xbf")
    assert len(list(csv.reader(io.StringIO(csv_exp.content.decode("utf-8-sig"))))) == 1

    xlsx_exp = client.get("/api/v1/crm/customers/export", params={"format": "xlsx"})
    assert xlsx_exp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(xlsx_exp.content)) as zf:
        assert zf.testzip() is None

    # 新建档案并验证 CRM 按获客途径筛选（overview / customers / export）
    prof = client.post("/api/v1/profiles", json={"name": "测试品类"}).json()
    client.post(f"/api/v1/profiles/{prof['id']}/activate")
    client.post("/api/v1/pipeline/import", json={"urls": ["https://url-buyer.example.test/"]})
    lead_id = _leads(client)[0]["id"]
    c1 = client.post("/api/v1/crm/customers", json={"company_name": "URL Buyer", "website": "https://url-buyer.example.test/"}).json()
    client.post("/api/v1/crm/customers", json={"company_name": "Manual Only", "website": "https://manual-crm.example.test/"})
    from app.db import get_conn

    with get_conn() as conn:
        conn.execute("UPDATE crm_customers SET lead_id = ? WHERE id = ?", (lead_id, c1["id"]))

    only_url = client.get("/api/v1/crm/overview", params={"channel": "manual_url"}).json()["customers"]
    assert [c["company_name"] for c in only_url] == ["URL Buyer"]
    only_unknown = client.get("/api/v1/crm/overview", params={"channel": "unknown"}).json()["customers"]
    assert [c["company_name"] for c in only_unknown] == ["Manual Only"]
    exp_filtered = client.get("/api/v1/crm/customers/export", params={"format": "csv", "channel": "manual_url"})
    exp_rows = list(csv.reader(io.StringIO(exp_filtered.content.decode("utf-8-sig"))))
    assert len(exp_rows) == 2 and exp_rows[1][0] == "URL Buyer"
