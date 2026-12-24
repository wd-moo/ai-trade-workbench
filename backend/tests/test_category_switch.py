"""多品类快捷切换：稀疏档案可跑通、示例种子幂等、宝洋红线不回退。"""

from __future__ import annotations

from app.bootstrap import bootstrap
from app.services.pipeline.outreach import build_drafts
from app.services.pipeline.profile_terms import SIGNATURE_PLACEHOLDER
from app.services.pipeline.review import review_draft
from app.services.pipeline.runner import intake_from_keywords, run_pipeline
from app.services.profiles import get_profile, list_profiles


SPARSE_HTML = """
<html><head><title>River Gear Wholesale</title>
<meta name="description" content="Wholesale distributor of outdoor boats and inflatable kayaks.">
</head><body>
<p>We import inflatable kayaks for retail chains.</p>
<a href="mailto:sales@river-gear.test">sales</a>
</body></html>
"""


def fake_fetch(url: str) -> dict:
    return {"url": url, "status_code": 200, "html": SPARSE_HTML}


def _names(client) -> set[str]:
    return {item["name"] for item in client.get("/api/v1/profiles").json()["items"]}


def test_bootstrap_seeds_baoyang_and_tumbler_examples(client):
    items = client.get("/api/v1/profiles").json()["items"]
    names = {item["name"] for item in items}
    assert "宝洋泳池" in names
    assert "不锈钢保温杯（示例）" in names
    tumbler = next(item for item in items if item["name"] == "不锈钢保温杯（示例）")
    assert tumbler["is_seed"] == 1
    assert tumbler["company_name"] == ""
    assert tumbler["website"] == ""
    assert tumbler["sender_signature"] == ""
    keyword_blob = str(tumbler.get("keywords") or {})
    assert "insulated tumbler" in keyword_blob
    assert "stainless steel water bottle" in keyword_blob
    assert "vacuum flask" in keyword_blob
    markets = [row.get("market") for row in tumbler.get("target_markets") or []]
    assert "United States" in markets
    assert "Germany" in markets
    buyers = [str(item).lower() for item in tumbler.get("buyer_types") or []]
    assert "importer" in buyers
    assert "distributor" in buyers
    assert "retailer" in buyers
    extra = tumbler.get("extra") or {}
    assert extra.get("conflict_needles") == []
    assert extra.get("source") == "seed/tumbler.json"
    baoyang = next(item for item in items if item["name"] == "宝洋泳池")
    needles = (baoyang.get("extra") or {}).get("conflict_needles") or []
    assert "Linyi Baoyang Plastic Co., Ltd." in needles
    assert "48-hour" in needles


def test_deleted_example_seeds_are_not_revived(client):
    items = client.get("/api/v1/profiles").json()["items"]
    for item in items:
        if item["name"] in {"宝洋泳池", "不锈钢保温杯（示例）"}:
            deleted = client.delete(f"/api/v1/profiles/{item['id']}")
            assert deleted.status_code == 200
    bootstrap()
    names = _names(client)
    assert "宝洋泳池" not in names
    assert "不锈钢保温杯（示例）" not in names


def test_legacy_upgrade_does_not_resurrect_deleted_baoyang(client):
    """模拟 989cc09 旧库：导入宝洋后删掉，升级到带 seed 标记的版本时不应复活。"""
    from app.db import get_conn
    from app.services.seed import ensure_example_seeds
    from app.services.settings_store import get_public_settings, seed_default_settings

    # 先清掉当前示例，模拟用户删过宝洋后的空档案态
    for item in client.get("/api/v1/profiles").json()["items"]:
        client.delete(f"/api/v1/profiles/{item['id']}")
    assert list_profiles() == []

    # 去掉 seed 标记，并把老设置键时间戳调旧，模拟升级前的 settings
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM settings WHERE key IN ('seed_baoyang_initialized', 'seed_tumbler_initialized')"
        )
        conn.execute(
            "UPDATE settings SET updated_at = ? WHERE key = 'ai_mode'",
            ("2020-01-01T00:00:00Z",),
        )

    seed_default_settings()  # INSERT OR IGNORE 补上新 flag，时间戳新于 ai_mode
    settings = get_public_settings()
    assert settings.get("seed_baoyang_initialized") is False
    assert settings.get("seed_tumbler_initialized") is False

    ensure_example_seeds()
    names = _names(client)
    assert "宝洋泳池" not in names
    assert "不锈钢保温杯（示例）" in names

    # 保温杯作为新示例首次插入后，用户再删也不应复活
    tumbler = next(item for item in client.get("/api/v1/profiles").json()["items"] if item["name"] == "不锈钢保温杯（示例）")
    client.delete(f"/api/v1/profiles/{tumbler['id']}")
    bootstrap()
    names = _names(client)
    assert "宝洋泳池" not in names
    assert "不锈钢保温杯（示例）" not in names


def test_baoyang_keeps_export_team_signature_sparse_uses_placeholder():
    from app.services.pipeline.outreach import build_drafts
    from app.services.pipeline.profile_terms import SIGNATURE_PLACEHOLDER, signature_lines

    baoyang = {
        "name": "宝洋泳池",
        "company_name": "Linyi Baoyang Plastic Co., Ltd.",
        "website": "https://baoyangpools.com/",
        "sender_signature": "",
        "product_lines": [{"name": "Inflatable swimming pool"}],
        "extra": {
            "conflict_needles": ["Linyi Baoyang Plastic Co., Ltd."],
            "source": "seed/baoyang.json",
        },
    }
    lines = signature_lines(baoyang)
    assert lines[0] == "Export Team"
    assert "baoyangpools.com" in lines
    draft = build_drafts(
        {"company_name": "Pool Buyer", "website": "https://buyer.example/"},
        baoyang,
        {"hook": {"text": "Pool Buyer", "source_url": "https://buyer.example/"}},
    )
    assert "Export Team" in draft["body_en"]
    assert SIGNATURE_PLACEHOLDER not in draft["body_en"]
    assert "Linyi Baoyang" not in draft["body_en"]

    sparse = {"name": "充气划艇", "company_name": "", "website": "", "sender_signature": ""}
    assert signature_lines(sparse) == [SIGNATURE_PLACEHOLDER]

    tumbler = {
        "name": "不锈钢保温杯（示例）",
        "company_name": "",
        "website": "",
        "sender_signature": "",
        "extra": {"source": "seed/tumbler.json"},
    }
    assert signature_lines(tumbler) == [SIGNATURE_PLACEHOLDER]


def test_sparse_category_name_runs_sourcing_pipeline_and_review(client):
    created = client.post("/api/v1/profiles", json={"name": "充气划艇"})
    assert created.status_code == 200, created.text
    profile = created.json()
    pid = profile["id"]
    assert profile["company_name"] == ""
    assert profile["website"] == ""
    assert profile["sender_signature"] == ""
    assert profile["target_markets"] == []
    assert profile["hs_codes"] == []

    prepared = client.post(
        "/api/v1/ai-nodes/sourcing/prepare",
        json={"profile_id": pid, "mode": "A", "web_ai_id": "deepseek"},
    )
    assert prepared.status_code == 200, prepared.text
    prompt = prepared.json()["prompt"]
    assert "充气划艇" in prompt
    assert "None" not in prompt
    assert "from  ·" not in prompt
    assert " · \n" not in prompt

    imported = client.post(
        "/api/v1/pipeline/import",
        json={
            "profile_id": pid,
            "rows": [
                {
                    "company_name": "River Gear LLC",
                    "website": "https://river-gear.test/",
                    "country": "United States",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text

    result = run_pipeline(
        pid,
        rows=[
            {
                "company_name": "River Gear LLC",
                "website": "https://river-gear.test/",
                "country": "United States",
            }
        ],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    assert result["stats"]["auto_send"] is False
    assert result["stats"]["lead_count"] >= 1

    leads = client.get("/api/v1/leads").json()["items"]
    kept = next(item for item in leads if "river-gear.test" in (item.get("website") or ""))
    assert kept["pipeline_status"] in {"needs_review", "failed"}
    if kept["pipeline_status"] == "needs_review":
        draft = next(d for d in kept["drafts"] if d["round"] == 0)
        blob = " ".join(
            [
                str(draft.get("subject") or ""),
                str(draft.get("body_en") or ""),
                str(draft.get("body_zh") or ""),
            ]
        )
        assert "None" not in blob
        assert "from  ·" not in blob
        assert SIGNATURE_PLACEHOLDER in (draft.get("body_en") or "")
        assert draft["requires_human_gate"] is True

    overview = client.get("/api/v1/pipeline/overview")
    assert overview.status_code == 200, overview.text
    queue = client.get("/api/v1/review-queue")
    assert queue.status_code == 200, queue.text
    body = queue.json()
    assert body["auto_send"] is False
    assert body["needs_signature_before_send"] is True
    assert "发信前请补全公司名或发件署名" in (body.get("signature_hint") or "")

    stored = get_profile(pid)
    assert stored is not None
    draft_preview = build_drafts(
        {"company_name": "River Gear LLC", "website": "https://river-gear.test/"},
        stored,
        {"hook": {"text": "River Gear Wholesale", "source_url": "https://river-gear.test/"}},
    )
    preview_blob = draft_preview["subject"] + draft_preview["body_en"]
    assert "None" not in preview_blob
    assert "from  ·" not in preview_blob
    assert SIGNATURE_PLACEHOLDER in draft_preview["body_en"]


def test_sparse_profile_keyword_search_falls_back_to_category_name(monkeypatch):
    captured: list[str] = []

    def fake_search(query: str, limit: int = 4):
        captured.append(query)
        return []

    monkeypatch.setattr("app.services.pipeline.runner.search_public_web", fake_search)
    intake_from_keywords({"name": "充气划艇", "keywords": {}, "product_lines": [], "target_markets": []})
    assert captured == ["充气划艇"]


def test_empty_profiles_do_not_crash_read_apis(client):
    for item in client.get("/api/v1/profiles").json()["items"]:
        deleted = client.delete(f"/api/v1/profiles/{item['id']}")
        assert deleted.status_code == 200
    assert list_profiles() == []

    dash = client.get("/api/v1/dashboard")
    assert dash.status_code == 200
    assert dash.json()["current_profile"] is None
    assert dash.json()["needs_profile"] is True

    overview = client.get("/api/v1/pipeline/overview")
    assert overview.status_code == 200, overview.text
    assert overview.json()["profile"] is None
    assert overview.json()["needs_profile"] is True

    leads = client.get("/api/v1/leads")
    assert leads.status_code == 200
    assert leads.json()["items"] == []

    queue = client.get("/api/v1/review-queue")
    assert queue.status_code == 200
    assert queue.json()["items"] == []

    prepared = client.post("/api/v1/ai-nodes/sourcing/prepare", json={"mode": "A"})
    assert prepared.status_code == 400
    run = client.post("/api/v1/pipeline/run", json={"rows": []})
    assert run.status_code == 400


def test_baoyang_conflict_needles_still_block_after_example_seed(client):
    items = client.get("/api/v1/profiles").json()["items"]
    baoyang = next(item for item in items if item["name"] == "宝洋泳池")
    result = review_draft(
        lead={"company_name": "Pool Buyer", "exclusion_flag": "none", "website_title": "Pool Buyer"},
        draft={
            "subject": "Factory note",
            "body_en": "We are Linyi Baoyang Plastic Co., Ltd. with 20,000 sqm and a 48-hour test.",
            "body_zh": "跟进",
            "hook_text": "Pool Buyer",
        },
        research={"summary": "pool buyer", "tier": "A", "hook": {"text": "Pool Buyer"}, "match_reason": "pool"},
        contact={"verify_status": "sendable", "reason": "ok"},
        profile=baoyang,
    )
    assert result["decision"] == "block"
    assert any(flag["code"] == "profile_unconfirmed" for flag in result["flags"])
    assert result["requires_human_gate"] is True
