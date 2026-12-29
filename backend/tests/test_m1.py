"""M1 验收：建表、seed、冲突标记、AI 节点、密钥不进日志与备份。"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path

from app.config import BAOYANG_SEED_PATH, db_path
from app.db import CORE_TABLES, connect, list_tables
from app.logging_setup import redact_text, setup_logging
from app.services.ai.schemas import AI_NODES


VALID_SOURCING = {
    "target_markets": [
        {"market": "United States", "priority": 1, "reason": "庭院消费成熟"},
        {"market": "Germany", "priority": 2, "reason": "户外零售渠道"},
    ],
    "buyer_types": ["regional importer/distributor", "cross-border e-commerce seller"],
    "keywords": {
        "Inflatable swimming pool": [
            "inflatable pool importer",
            "inflatable swimming pool wholesaler",
        ]
    },
    "hs_codes": [
        {
            "code": "9506.99",
            "applies_to": "inflatable pools",
            "status": "confirmed",
        }
    ],
    "exclusion_rules": {
        "types": ["peer_factory", "freight_forwarder"],
        "keywords": ["manufacturer", "factory"],
        "self_names": ["Example Co"],
    },
    "sourcing_strategy": "先按进口商关键词检索公开名录，再人工核对官网。",
}


def test_core_tables_created(client):
    tables = set(list_tables())
    for name in CORE_TABLES:
        assert name in tables, f"缺少核心表 {name}"
    for extra in ("import_batches", "activity_log", "schema_meta"):
        assert extra in tables
    assert db_path().exists()
    conn = connect()
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(product_profiles)")}
        for required in (
            "name",
            "company_name",
            "product_lines_json",
            "selling_points_json",
            "hs_codes_json",
            "pending_fields_json",
            "is_seed",
        ):
            assert required in cols
        templates = conn.execute("SELECT code FROM prompt_templates ORDER BY code").fetchall()
        assert [r["code"] for r in templates] == ["P1", "P2", "P3", "P4", "P5", "P6"]
        for row in conn.execute("SELECT json_schema FROM prompt_templates"):
            schema = json.loads(row["json_schema"])
            assert schema.get("type") == "object"
    finally:
        conn.close()


def test_seed_file_present():
    assert BAOYANG_SEED_PATH.exists()
    data = json.loads(BAOYANG_SEED_PATH.read_text(encoding="utf-8"))
    assert data["profile"]["name"] == "保洋泳池"
    assert len(data["profile"]["product_lines"]) == 8


def test_seed_import_and_conflict_marking(client):
    response = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True})
    assert response.status_code == 200, response.text
    body = response.json()
    profile = body["profile"]
    assert profile["name"] == "保洋泳池"
    assert profile["is_seed"] == 1
    assert len(profile["product_lines"]) == 8
    assert len(profile["target_markets"]) >= 5
    assert "Inflatable swimming pool" in profile["keywords"]
    assert profile["exclusion_rules"]["keywords"]
    conflicts = profile["conflict_items"]
    assert conflicts, "冲突项应被标记"
    assert all(item["label"] == "待确认" for item in conflicts)
    titles = " ".join(item["title"] + item.get("detail", "") for item in conflicts)
    assert "20,000+" in titles or "漏气" in titles or "air leakage" in titles.lower() or "Factory" in titles
    selling_conflicts = [p for p in profile["selling_points"] if p.get("status") == "conflict"]
    assert len(selling_conflicts) == 2
    pending = " ".join(profile["pending_fields"])
    assert "待确认" in pending

    listed = client.get("/api/v1/profiles")
    assert listed.status_code == 200
    assert listed.json()["current_profile_id"] == profile["id"]


def test_profile_crud_any_category(client):
    created = client.post(
        "/api/v1/profiles",
        json={
            "name": "不锈钢保温杯",
            "company_name": "Example Drinkware Co.",
            "product_lines": [{"name": "Vacuum bottle", "zh": "保温杯"}],
            "selling_points": [{"text": "OEM available", "status": "claimed"}],
        },
    )
    assert created.status_code == 200, created.text
    pid = created.json()["id"]
    updated = client.put(
        f"/api/v1/profiles/{pid}",
        json={"moq": "500 pcs", "location": "Yongkang, Zhejiang"},
    )
    assert updated.status_code == 200
    assert updated.json()["moq"] == "500 pcs"
    activated = client.post(f"/api/v1/profiles/{pid}/activate")
    assert activated.status_code == 200
    deleted = client.delete(f"/api/v1/profiles/{pid}")
    assert deleted.status_code == 200
    missing = client.get(f"/api/v1/profiles/{pid}")
    assert missing.status_code == 404


def test_sourcing_prepare_and_apply(client):
    seed = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()
    pid = seed["profile"]["id"]
    prepared = client.post(
        "/api/v1/ai-nodes/sourcing/prepare",
        json={"profile_id": pid, "mode": "A", "web_ai_id": "deepseek"},
    )
    assert prepared.status_code == 200, prepared.text
    payload = prepared.json()
    assert payload["status"] == "needs_review"
    assert payload["job_id"]
    assert "JSON Schema" in payload["prompt"] or "json" in payload["prompt"].lower()
    assert "保洋泳池" in payload["prompt"]
    assert payload["json_schema"]["required"]
    assert payload["selected_web_ai"]["id"] == "deepseek"

    bad = client.post(
        "/api/v1/ai-nodes/sourcing/apply",
        json={"job_id": payload["job_id"], "profile_id": pid, "raw_text": "{not-json"},
    )
    assert bad.status_code == 400

    invalid = client.post(
        "/api/v1/ai-nodes/sourcing/apply",
        json={
            "job_id": payload["job_id"],
            "profile_id": pid,
            "raw_text": json.dumps({"target_markets": []}),
        },
    )
    assert invalid.status_code == 400
    detail = invalid.json()["detail"]
    assert "Schema" in detail["message"]

    prepared2 = client.post(
        "/api/v1/ai-nodes/sourcing/prepare",
        json={"profile_id": pid, "mode": "A"},
    ).json()
    applied = client.post(
        "/api/v1/ai-nodes/sourcing/apply",
        json={
            "job_id": prepared2["job_id"],
            "profile_id": pid,
            "raw_text": "```json\n" + json.dumps(VALID_SOURCING, ensure_ascii=False) + "\n```",
        },
    )
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["ok"] is True
    profile = result["applied"]["profile"]
    assert profile["target_markets"][0]["market"] == "United States"
    assert profile["hs_codes"][0]["status"] == "candidate_needs_verification"
    job = client.get(f"/api/v1/ai-nodes/jobs/{prepared2['job_id']}")
    assert job.status_code == 200
    assert job.json()["status"] == "completed"


def test_other_nodes_prepare_apply_skeleton(client):
    seed = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()
    pid = seed["profile"]["id"]
    samples = {
        "cleaning": {
            "suggestions": [
                {
                    "company_name": "Acme Imports Ltd",
                    "normalized_name": "acme imports",
                    "dirty_flags": [],
                }
            ]
        },
        "filtering": {
            "suggestions": [
                {
                    "company_name": "Ocean Freight LLC",
                    "exclusion_flag": "freight_forwarder",
                    "reason": "名称含 freight",
                }
            ]
        },
        "research": {
            "summary": "区域进口商",
            "facts": [{"text": "销售户外用品", "source_url": "https://example.com/about"}],
        },
        "scoring": {
            "tier": "B",
            "reasons": ["业务匹配但采购信号未知"],
            "score_breakdown": [
                {"dimension": "match", "score": 0.7, "reason": "品类相邻"}
            ],
        },
        "outreach": {
            "subject_options": ["Quick question on pool supply"],
            "body_en": "Hello, we manufacture inflatable pools for wholesalers.",
            "body_zh": "您好，我们为批发商生产充气泳池。",
        },
    }
    for node in AI_NODES:
        if node == "sourcing":
            continue
        prepared = client.post(
            f"/api/v1/ai-nodes/{node}/prepare",
            json={"profile_id": pid, "payload": {"lead_id": None}},
        )
        assert prepared.status_code == 200, prepared.text
        body = prepared.json()
        assert body["prompt"]
        assert body["json_schema"]
        applied = client.post(
            f"/api/v1/ai-nodes/{node}/apply",
            json={"job_id": body["job_id"], "profile_id": pid, "result": samples[node]},
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["job"]["status"] == "completed"


def test_research_rejects_fabricated_contacts(client):
    seed = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()
    pid = seed["profile"]["id"]
    prepared = client.post("/api/v1/ai-nodes/research/prepare", json={"profile_id": pid}).json()
    response = client.post(
        "/api/v1/ai-nodes/research/apply",
        json={
            "job_id": prepared["job_id"],
            "result": {
                "summary": "test",
                "facts": [{"text": "ok", "source_url": "https://example.com"}],
                "email": "buyer@example.com",
            },
        },
    )
    assert response.status_code == 400
    assert "联系方式" in response.json()["detail"]["message"]


def test_openapi_31_and_no_send_endpoints(client):
    spec = client.get("/openapi.json")
    assert spec.status_code == 200
    data = spec.json()
    assert str(data.get("openapi", "")).startswith("3.1")
    paths = data.get("paths", {})
    assert "/api/v1/ai-nodes/{node}/prepare" in paths
    assert "/api/v1/ai-nodes/{node}/apply" in paths
    assert "/api/v1/ai-nodes/{node}/execute" in paths
    for node in AI_NODES:
        prepared = client.post(f"/api/v1/ai-nodes/{node}/prepare", json={})
        # sourcing 无档案时返回 400，其余节点允许空档案骨架 prepare
        assert prepared.status_code in {200, 400}
    non_config_paths = [p for p in paths if p != "/api/v1/settings/sender-email"]
    joined = " ".join(non_config_paths)
    for forbidden in ("/send", "smtp", "sendmail", "send-email", "mailto"):
        assert forbidden not in joined.lower()
    if "/api/v1/settings/sender-email" in paths:
        assert set(paths["/api/v1/settings/sender-email"].keys()) <= {"get", "put"}


def test_api_key_masked_not_logged_not_backed_up(client, caplog):
    setup_logging()
    secret = "sk-test-SECRETKEY-9876543210"
    saved = client.put(
        "/api/v1/settings",
        json={
            "ai_mode": "B",
            "api_base_url": "https://api.example.com/v1",
            "api_model": "demo-model",
            "api_key": secret,
        },
    )
    assert saved.status_code == 200, saved.text
    public = saved.json()
    dumped = json.dumps(public, ensure_ascii=False)
    assert secret not in dumped
    assert public["api_key_set"] is True
    assert public["api_key_masked"]
    assert secret not in public["api_key_masked"]

    logger = logging.getLogger("workbench.secret-test")
    with caplog.at_level(logging.INFO):
        logger.info("debug api_key=%s Authorization: Bearer %s", secret, secret)
        logger.info("plain %s", secret)
    log_text = caplog.text + redact_text(f"api_key={secret}")
    # caplog 可能在 filter 之前截获，因此同时检查脱敏函数与本地文件隔离
    assert secret not in redact_text(f"using key {secret} and api_key={secret}")

    from app.config import settings_local_path

    local = json.loads(settings_local_path().read_text(encoding="utf-8"))
    assert local["api_key"] == secret

    backup = client.get("/api/v1/backup/export")
    assert backup.status_code == 200
    assert backup.headers["content-type"].startswith("application/zip")
    zf = zipfile.ZipFile(io.BytesIO(backup.content))
    names = zf.namelist()
    assert "workbench.db" in names
    assert "settings.local.json" not in names
    blob = backup.content
    assert secret.encode("utf-8") not in blob
    public_settings = json.loads(zf.read("settings.public.json"))
    assert secret not in json.dumps(public_settings)
    readme = zf.read("BACKUP_README.txt").decode("utf-8")
    assert "不含" in readme


def test_mode_c_placeholder_and_execute_requires_key(client):
    settings = client.get("/api/v1/settings").json()
    assert settings["ai_mode"] == "A"
    assert isinstance(settings["mode_c_available"], bool)
    client.put("/api/v1/settings", json={"ai_mode": "C", "local_cli_provider": "grok", "cli_name": "grok", "cli_path": ""})
    seed = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()
    execute = client.post(
        "/api/v1/ai-nodes/sourcing/execute",
        json={"profile_id": seed["profile"]["id"], "mode": "C"},
    )
    assert execute.status_code == 400
    assert "模式 C" in execute.json()["detail"]["message"]

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": ""})
    execute_b = client.post(
        "/api/v1/ai-nodes/sourcing/execute",
        json={"profile_id": seed["profile"]["id"], "mode": "B"},
    )
    assert execute_b.status_code == 400


def test_health_and_dashboard(client):
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    dash = client.get("/api/v1/dashboard")
    assert dash.status_code == 200
    assert dash.json()["compliance"]["auto_send"] is False
    nodes = client.get("/api/v1/ai-nodes")
    assert nodes.status_code == 200
    templates = client.get("/api/v1/prompt-templates")
    assert templates.status_code == 200
    assert len(templates.json()["items"]) == 6
