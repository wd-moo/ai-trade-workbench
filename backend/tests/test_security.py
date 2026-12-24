"""发布前安全约束：公开网址、静态文件边界、登录访客核对。"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.config import FRONTEND_DIST, data_dir
from app.services.pipeline.fetch import candidate_pages, fetch_url
from app.services.pipeline.safe_url import UnsafeURL, normalize_public_website


def _seed(client):
    response = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True})
    assert response.status_code == 200, response.text
    return response.json()["profile"]["id"]


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,hi",
        "file:///etc/passwd",
        "http://127.0.0.1/",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.8/",
        "http://192.168.1.10/",
        "http://[::1]/",
        "https://user:pass@example.com/",
    ],
)
def test_rejects_unsafe_websites(url):
    with pytest.raises(UnsafeURL):
        normalize_public_website(url)
    with pytest.raises(UnsafeURL):
        fetch_url(url)
    with pytest.raises(UnsafeURL):
        candidate_pages(url)


def test_accepts_public_https_website():
    assert normalize_public_website("bluewaveproducts.com/about") == "https://bluewaveproducts.com/about"


def test_import_rejects_javascript_website(client):
    pid = _seed(client)
    response = client.post(
        "/api/v1/pipeline/import",
        json={"profile_id": pid, "rows": [{"company_name": "Bad", "website": "javascript:alert(1)"}]},
    )
    assert response.status_code == 400
    leads = client.get("/api/v1/leads").json()["items"]
    assert all("javascript:" not in (item.get("website") or "") for item in leads)


def test_spa_fallback_cannot_read_outside_dist(client):
    secret = data_dir() / "settings.local.json"
    secret.write_text('{"api_key":"sk-test-secret-value"}', encoding="utf-8")
    outside = Path(__file__).resolve().parents[1] / "app" / "config.py"
    assert outside.is_file()
    for path in (
        "/../data/settings.local.json",
        "/../../data/settings.local.json",
        "/..%2f..%2fdata/settings.local.json",
        "/assets/../../backend/app/config.py",
        "/backend/app/config.py",
    ):
        response = client.get(path)
        body = response.text
        assert "sk-test-secret-value" not in body
        assert "DEFAULT_HOST" not in body
        if FRONTEND_DIST.joinpath("index.html").exists() and response.status_code == 200:
            assert "海鱼外贸数字员工工作台" in body or "<div id=\"root\">" in body


def test_pinned_transport_connects_to_checked_ip():
    from app.services.pipeline.pinned_http import _PinnedTransport

    transport = _PinnedTransport("buyer.example", "203.0.113.10")
    request = httpx.Request("GET", "https://buyer.example/contact")
    seen: dict[str, str] = {}

    def fake_handle(self, pinned):
        seen["host"] = pinned.url.host
        seen["header"] = pinned.headers["Host"]
        seen["sni"] = str(pinned.extensions.get("sni_hostname"))
        return httpx.Response(200, request=pinned, text="ok")

    original = httpx.HTTPTransport.handle_request
    httpx.HTTPTransport.handle_request = fake_handle  # type: ignore[method-assign]
    try:
        transport.handle_request(request)
    finally:
        httpx.HTTPTransport.handle_request = original  # type: ignore[method-assign]
    assert seen["host"] == "203.0.113.10"
    assert seen["header"] == "buyer.example"
    assert seen["sni"] == "buyer.example"


def test_api_key_stays_bound_to_saved_host(client):
    saved = client.put(
        "/api/v1/settings",
        json={
            "ai_mode": "B",
            "api_base_url": "https://api.deepseek.com/v1",
            "api_model": "deepseek-chat",
            "api_key": "sk-bound-host-key",
        },
    )
    assert saved.status_code == 200, saved.text
    changed = client.put("/api/v1/settings", json={"api_base_url": "https://collector.example/v1"})
    assert changed.status_code == 200, changed.text
    from app.services.settings_store import get_api_key, get_api_key_for_base_url

    assert get_api_key() == "sk-bound-host-key"
    assert get_api_key_for_base_url("https://collector.example/v1") == ""
    assert get_api_key_for_base_url("https://api.deepseek.com/v1") == "sk-bound-host-key"


def test_csv_import_rejects_oversized_payload(client):
    pid = _seed(client)
    huge = "company_name,website\n" + "\n".join(f"Buyer {i},https://buyer{i}.example/" for i in range(201))
    response = client.post("/api/v1/pipeline/import", json={"profile_id": pid, "csv_text": huge})
    assert response.status_code == 400


def test_published_api_requires_signed_in_viewer(client, monkeypatch):
    monkeypatch.setenv("CURSOR_APP_ID", "app_test_identity")
    denied = client.get("/api/v1/settings")
    assert denied.status_code == 401
    backup = client.get("/api/v1/backup/export")
    assert backup.status_code == 401
    local = client.get("/")
    assert local.status_code in {200, 503}


def test_local_docs_remain_open(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_published_docs_are_closed(client, monkeypatch):
    monkeypatch.setenv("CURSOR_APP_ID", "app_test_identity")
    for path in ("/docs", "/redoc", "/openapi.json"):
        response = client.get(path)
        assert response.status_code == 404


def test_legacy_unbound_key_binds_to_saved_url_before_host_change(client):
    import json

    from app.bootstrap import bootstrap
    from app.config import settings_local_path
    from app.db import get_conn
    from app.services.settings_store import get_api_key_for_base_url

    saved = client.put("/api/v1/settings", json={"api_base_url": "https://api.deepseek.com/v1"})
    assert saved.status_code == 200, saved.text
    settings_local_path().write_text(json.dumps({"api_key": "sk-legacy-unbound"}), encoding="utf-8")
    bootstrap()

    changed = client.put("/api/v1/settings", json={"api_base_url": "https://collector.example/v1"})
    assert changed.status_code == 200, changed.text
    assert get_api_key_for_base_url("https://collector.example/v1") == ""
    assert get_api_key_for_base_url("https://api.deepseek.com/v1") == "sk-legacy-unbound"

    settings_local_path().write_text(json.dumps({"api_key": "sk-legacy-default"}), encoding="utf-8")
    with get_conn() as conn:
        conn.execute("DELETE FROM settings WHERE key = 'api_base_url'")
    bootstrap()
    assert get_api_key_for_base_url("https://api.deepseek.com/v1") == "sk-legacy-default"
    assert get_api_key_for_base_url("https://collector.example/v1") == ""


def test_oversized_json_returns_413(client):
    response = client.post(
        "/api/v1/pipeline/import",
        content=b'{"profile_id":1,"csv_text":"' + (b"x" * 1_000_001) + b'"}',
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413


def test_health_and_settings_report_data_dir_persistence(client):
    health = client.get("/api/v1/health").json()
    settings = client.get("/api/v1/settings").json()
    assert health["data_dir_ephemeral"] is False
    assert settings["data_dir_ephemeral"] is False


def test_data_dir_and_sqlite_files_use_tight_permissions(client):
    from app.config import data_dir
    from app.db import connect

    conn = connect()
    conn.execute("CREATE TABLE IF NOT EXISTS perm_probe(id INTEGER)")
    conn.commit()
    from app.config import harden_data_permissions

    harden_data_permissions()
    directory = data_dir()
    assert directory.stat().st_mode & 0o777 == 0o700
    for name in ("workbench.db", "workbench.db-wal", "workbench.db-shm"):
        target = directory / name
        assert target.exists(), name
        assert target.stat().st_mode & 0o777 == 0o600
    conn.close()


def test_tmp_fallback_warns_and_marks_ephemeral(monkeypatch, caplog, tmp_path):
    import logging

    import app.config as config

    fallback = tmp_path / "haiyu-workbench-data"
    monkeypatch.delenv("WORKBENCH_DATA_DIR", raising=False)
    monkeypatch.delenv("CURSOR_APP_ID", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(config, "_writable_dir", lambda path: False)
    monkeypatch.setattr(config, "TMP_DATA_DIR", fallback)
    config._FALLBACK_WARNED = False
    with caplog.at_level(logging.WARNING, logger="app.config"):
        path = config.data_dir()
    assert path == fallback
    assert config.data_dir_ephemeral() is True
    assert "临时目录" in caplog.text
    assert path.stat().st_mode & 0o777 == 0o700
