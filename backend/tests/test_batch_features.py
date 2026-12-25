"""快速获客、单步流水线、导出、获客途径与 Orca 风格 CLI 发现。全部离线，网络搜索与抓取均被 mock。"""

from __future__ import annotations

import csv
import io
import os
import stat
import zipfile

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


def test_draft_step_auto_prepares_unresearched_leads(client, offline):
    collect = client.post("/api/v1/pipeline/step/collect", json={"urls": ["https://buyer-example.test/"]}).json()
    out = client.post("/api/v1/pipeline/step/draft", json={"lead_ids": collect["lead_ids"]}).json()
    assert out["processed"] == 1 and out["auto_prepared"] == 1
    assert _leads(client)[0]["drafts"]


def test_step_without_leads_is_explicit_error(client, offline):
    _delete_profiles(client)
    res = client.post("/api/v1/pipeline/step/clean", json={})
    assert res.status_code == 400 and "线索" in res.json()["detail"]


def test_google_maps_pending_never_creates_leads(client, offline):
    for path in ("/api/v1/pipeline/run", "/api/v1/pipeline/step/collect"):
        res = client.post(path, json={"channel": "google_maps", "keywords": "pool"})
        assert res.status_code == 400 and res.json()["detail"] == "Google Maps 渠道待接入"
    assert _leads(client) == [] and offline == []
    channels = {c["key"]: c for c in client.get("/api/v1/pipeline/channels").json()["items"]}
    assert channels["google_maps"]["status"] == "pending"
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
