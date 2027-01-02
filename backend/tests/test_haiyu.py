"""海鱼 MVP A 线：契约状态机、异常隔离、初审红线、CSV 导出、零自动发信。"""

from __future__ import annotations

import csv
import io

from app.services.jobs import JobStateError, create_contract_job, list_events, transition_job
from app.services.pipeline.outreach import build_drafts, conflict_hits
from app.services.pipeline.review import review_draft
from app.services.pipeline.store import update_lead


HTML_OK = """
<html><head><title>Blue Wave Wholesale Pools</title>
<meta name="description" content="Wholesale distributor of inflatable pool and outdoor products.">
</head><body>
<p>We are a wholesale distributor of inflatable pool toys.</p>
<a href="mailto:sales@buyer-example.test">sales</a>
</body></html>
"""

HTML_TIMEOUT_HOST = "timeout.example"


def _seed(client):
    response = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True})
    assert response.status_code == 200, response.text
    return response.json()["profile"]["id"]


def fake_fetch(url: str) -> dict:
    if "timeout" in url:
        raise TimeoutError("官网超时")
    if "alibaba.com" in url:
        return {"url": url, "status_code": 200, "html": "<html><title>Alibaba</title><body>marketplace</body></html>"}
    if "no-mail" in url:
        return {
            "url": url,
            "status_code": 200,
            "html": "<html><title>Outdoor Retailer</title><body>Garden retail store for families.</body></html>",
        }
    return {"url": url, "status_code": 200, "html": HTML_OK}


def test_job_state_machine_and_events(client):
    job = create_contract_job(node="review", step_stage="review", role_id="reviewer", requires_human_gate=True)
    assert job["status"] == "queued"
    assert job["workspace_id"] == "default"
    running = transition_job(job["id"], "running")
    assert running["status"] == "running"
    reviewed = transition_job(job["id"], "needs_review", review_result={"decision": "flag"}, requires_human_gate=True)
    assert reviewed["status"] == "needs_review"
    assert reviewed["requires_human_gate"] is True
    try:
        transition_job(job["id"], "queued")
        raise AssertionError("不应允许从 needs_review 回到 queued")
    except JobStateError:
        pass
    approved = transition_job(job["id"], "approved")
    done = transition_job(approved["id"], "completed")
    assert done["status"] == "completed"
    events = list_events(job_id=job["id"])
    assert events
    assert events[0]["webhook_status"] == "reserved"
    api_events = client.get(f"/api/v1/job-events?job_id={job['id']}")
    assert api_events.status_code == 200
    assert api_events.json()["webhook"]["status"] == "reserved"


def test_pipeline_isolation_review_and_resume(client):
    pid = _seed(client)
    from app.services.pipeline.runner import resume_pipeline, run_pipeline

    result = run_pipeline(
        pid,
        rows=[
            {"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/", "country": "United States"},
            {"company_name": "Timeout Buyer", "website": "https://timeout.example/", "country": "United States"},
            {"company_name": "No Mail Shop", "website": "https://no-mail.example/", "country": "United Kingdom"},
            {"company_name": "Alibaba", "website": "https://www.alibaba.com/", "country": ""},
            {"company_name": "Blue Wave Duplicate", "website": "https://www.bluewaveproducts.com/about", "country": "United States"},
        ],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    stats = result["stats"]
    assert stats["duplicates"] == 1
    assert stats["lead_count"] == 4
    assert stats["failed"] >= 1
    assert stats["needs_review"] >= 1
    assert stats["auto_send"] is False

    leads = client.get("/api/v1/leads").json()["items"]
    timeout_lead = next(item for item in leads if "timeout" in (item.get("website") or ""))
    assert timeout_lead["pipeline_status"] == "failed"
    assert timeout_lead["fail_reason"]
    kept = next(item for item in leads if "bluewaveproducts.com" in (item.get("website") or "") and "Duplicate" not in item["company_name"])
    assert kept["pipeline_status"] == "needs_review"
    draft = next(d for d in kept["drafts"] if d["round"] == 0)
    assert draft["requires_human_gate"] is True
    body = (draft.get("body_en") or "") + (draft.get("subject") or "")
    assert "Linyi Baoyang" not in body
    assert "Yangchen" not in body
    assert "20,000" not in body
    assert "48-hour" not in body.lower()
    assert "24-hour" not in body.lower()
    assert draft["review_result"]["requires_human_gate"] is True

    excluded = next(item for item in leads if "alibaba.com" in (item.get("website") or ""))
    assert excluded["exclusion_flag"] != "none"
    assert kept["lifecycle_status"] == "ready"
    assert kept["pipeline_status"] == "needs_review"
    assert excluded["lifecycle_status"] == "rejected"

    resumed = resume_pipeline(result["run"]["run_id"], fetch_fn=fake_fetch, check_mx=False)
    assert resumed["stats"]["failed"] >= 1
    leads_after = client.get("/api/v1/leads").json()["items"]
    timeout_after = next(item for item in leads_after if "timeout" in (item.get("website") or ""))
    assert timeout_after["fail_reason"]
    kept_after = next(item for item in leads_after if item["id"] == kept["id"])
    assert kept_after["pipeline_status"] == "needs_review"

    queue = client.get("/api/v1/review-queue")
    assert queue.status_code == 200
    assert queue.json()["auto_send"] is False
    assert queue.json()["items"]

    export = client.get("/api/v1/review-queue/export.csv")
    assert export.status_code == 200
    text = export.content.decode("utf-8-sig")
    assert "company_name" in text
    assert "auto_send" in text
    assert "false" in text
    update_lead(kept["id"], company_name="=1+1")
    from app.services.pipeline.store import list_contacts, replace_contacts

    contacts = list_contacts(kept["id"])
    if contacts:
        contacts[0]["email"] = "+cmd"
        replace_contacts(kept["id"], contacts)
    from app.services.pipeline.store import list_drafts, update_draft

    draft_id = next(d["id"] for d in list_drafts(kept["id"]) if int(d.get("round") or 0) == 0)
    update_draft(draft_id, subject="\tSUM", body_en="@SUM(A1)")
    formula_export = client.get("/api/v1/review-queue/export.csv")
    formula_text = formula_export.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(formula_text)))
    assert rows[0][0] == "company_name"
    data_row = next(row for row in rows[1:] if row and row[0] in {"=1+1", "'=1+1"})
    assert data_row[0] == "'=1+1"
    assert data_row[3] == "'+cmd"
    assert data_row[11].startswith("'")
    assert data_row[12] == "'@SUM(A1)"
    assert "=1+1" not in {cell for row in rows for cell in row}
    assert "+cmd" not in {cell for row in rows for cell in row}
    assert "@SUM(A1)" not in {cell for row in rows for cell in row}

    spec = client.get("/openapi.json").json()
    joined = " ".join(p for p in spec.get("paths", {}) if p != "/api/v1/settings/sender-email")
    for forbidden in ("/send", "smtp", "sendmail", "send-email"):
        assert forbidden not in joined.lower()


def test_review_blocks_baoyang_redlines_and_promises():
    lead = {"company_name": "Pool Buyer", "exclusion_flag": "none", "website_title": "Pool Buyer", "website_excerpt": "wholesale pool"}
    research = {"summary": "wholesale pool distributor", "tier": "A", "hook": {"text": "Pool Buyer"}, "match_reason": "pool"}
    bad = {
        "subject": "Factory offer",
        "body_en": "We are Linyi Baoyang Plastic Co., Ltd. with 20,000 sqm and a 48-hour test. Best price guaranteed.",
        "body_zh": "厂房面积很大",
        "hook_text": "Pool Buyer",
    }
    result = review_draft(
        lead=lead,
        draft=bad,
        research=research,
        contact={"verify_status": "sendable", "reason": "ok"},
        profile={
            "company_name": "Linyi Baoyang Plastic Co., Ltd.",
            "extra": {
                "company_name_alternatives": [{"name": "Linyi Yangchen Import And Export Co., Ltd."}],
                "conflict_needles": [
                    "Linyi Baoyang Plastic Co., Ltd.",
                    "Linyi Yangchen Import And Export Co., Ltd.",
                    "20,000",
                    "48-hour",
                    "24-hour",
                ],
            },
            "selling_points": [
                {"text": "Factory 20,000+ sqm, 50,000+ units/month", "status": "conflict", "note": "阿里写 150m²"},
                {"text": "Every product undergoes air leakage / inflation test before packaging", "status": "conflict", "note": "官网写 48 小时，阿里写 24 小时"},
            ],
        },
    )
    codes = {flag["code"] for flag in result["flags"]}
    assert "profile_unconfirmed" in codes
    assert "baoyang_unconfirmed" not in codes
    assert "promise_redline" in codes
    assert result["decision"] == "block"
    mismatch = review_draft(
        lead={"company_name": "Random Factory", "exclusion_flag": "peer_factory", "exclusion_reason": "同行工厂"},
        draft={"subject": "Hello", "body_en": "Hello, may I share a catalog?", "body_zh": "您好", "hook_text": "Random Factory"},
        research={"summary": "factory", "tier": "excluded", "hook": {"text": "Random Factory"}, "match_reason": "factory"},
        contact={"verify_status": "caution", "reason": "通用邮箱"},
    )
    assert mismatch["decision"] == "block"
    assert any(flag["code"] == "buyer_mismatch" for flag in mismatch["flags"])
    assert result["requires_human_gate"] is True

    profile = {
        "product_lines": [{"name": "Inflatable swimming pool"}],
        "selling_points": [
            {"text": "Factory 20,000+ sqm, 50,000+ units/month", "status": "conflict"},
            {"text": "Full-service OEM & ODM; custom designs for clients' own brands", "status": "claimed"},
        ],
    }
    profile["website"] = "https://baoyangpools.com/"
    profile["sender_signature"] = "Linyi Baoyang Plastic Co., Ltd."
    profile["company_name"] = "Linyi Baoyang Plastic Co., Ltd."
    profile["extra"] = {
        "company_name_alternatives": [{"name": "Linyi Yangchen Import And Export Co., Ltd."}],
        "conflict_needles": [
            "Linyi Baoyang Plastic Co., Ltd.",
            "Linyi Yangchen Import And Export Co., Ltd.",
            "20,000",
            "48-hour",
            "24-hour",
        ],
    }
    draft = build_drafts(lead, profile, research)
    blob = draft["subject"] + draft["body_en"] + draft["body_zh"]
    assert conflict_hits(blob, profile) == []
    assert "baoyangpools.com" in draft["body_en"]
    assert "Export Team" in draft["body_en"]
    assert "[Your Name / Company]" not in draft["body_en"]
    assert "Linyi Baoyang" not in draft["body_en"]
    assert len(draft["follow_ups"]) == 3
    assert [item["offset_days"] for item in draft["follow_ups"]] == [3, 7, 14]


def test_human_approve_does_not_send(client, monkeypatch):
    pid = _seed(client)
    from app.services.pipeline.runner import run_pipeline

    run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    queue = client.get("/api/v1/review-queue").json()["items"]
    draft_id = queue[0]["draft_id"]
    saved = client.post(
        f"/api/v1/review-queue/{draft_id}/save",
        json={"subject": "Pool range question", "body_en": "Hello, may I share our public pool product lines?"},
    )
    assert saved.status_code == 200, saved.text
    approved = client.post(f"/api/v1/review-queue/{draft_id}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    dash = client.get("/api/v1/dashboard").json()
    assert dash["compliance"]["auto_send"] is False


TUMBLER_HTML = """
<html><head><title>North Peak Drinkware Wholesale</title>
<meta name="description" content="Wholesale distributor of vacuum bottle and insulated tumbler drinkware.">
</head><body>
<p>We import vacuum bottles and stainless tumblers for retail chains.</p>
<a href="mailto:sales@tumbler-buyer.test">sales</a>
</body></html>
"""


def _tumbler_profile(client):
    created = client.post(
        "/api/v1/profiles",
        json={
            "name": "示例保温杯",
            "company_name": "Example Drinkware Co.",
            "website": "https://example-drinkware.test/",
            "sender_signature": "Drinkware Export Desk",
            "product_lines": [{"name": "Vacuum bottle", "zh": "保温杯"}],
            "keywords": {"Vacuum bottle": ["vacuum bottle importer", "insulated tumbler wholesaler"]},
            "buyer_types": ["drinkware importer", "wholesale distributor"],
            "selling_points": [{"text": "OEM available for listed drinkware", "status": "claimed"}],
        },
    )
    assert created.status_code == 200, created.text
    return created.json()


def test_second_company_dynamic_signature_followups_and_scoring(client):
    from app.services.pipeline.outreach import build_drafts
    from app.services.pipeline.scoring import research_and_score

    profile = _tumbler_profile(client)
    lead = {"company_name": "North Peak Drinkware", "website": "https://tumbler-buyer.test", "website_title": "North Peak Drinkware Wholesale"}
    research = {"hook": {"text": "North Peak Drinkware Wholesale", "source_url": "https://tumbler-buyer.test"}}
    draft = build_drafts(lead, profile, research)
    blob = " ".join(
        [
            draft["subject"],
            draft["body_en"],
            draft["body_zh"],
            " ".join(item["subject"] + item["body_en"] + item.get("body_zh", "") for item in draft["follow_ups"]),
        ]
    )
    assert "Drinkware Export Desk" in draft["body_en"]
    assert "example-drinkware.test" in draft["body_en"]
    assert "baoyangpools.com" not in blob.lower()
    assert "pool products" not in blob.lower()
    assert "pool or inflatable" not in blob.lower()
    assert "Vacuum bottle" in draft["follow_ups"][1]["body_en"]
    assert "Vacuum bottle" in draft["follow_ups"][2]["body_en"]

    tumbler_page = {
        "url": "https://tumbler-buyer.test",
        "title": "North Peak Drinkware Wholesale",
        "description": "Wholesale distributor of vacuum bottle and insulated tumbler drinkware.",
        "excerpt": "We import vacuum bottles and stainless tumblers for retail chains.",
    }
    pool_page = {
        "url": "https://bluewaveproducts.com/",
        "title": "Blue Wave Wholesale Pools",
        "description": "Wholesale distributor of inflatable pool and outdoor products.",
        "excerpt": "We are a wholesale distributor of inflatable pool toys.",
    }
    tumbler_score = research_and_score(lead, profile, tumbler_page)
    pool_score = research_and_score({"company_name": "Blue Wave Products"}, profile, pool_page)
    assert tumbler_score["score"] > pool_score["score"]
    assert tumbler_score["tier"] in {"A", "B"}
    assert "vacuum" in tumbler_score["match_reason"] or "bottle" in tumbler_score["match_reason"] or "tumbler" in tumbler_score["match_reason"]


def test_mode_b_success_and_safe_fallback(client, monkeypatch):
    pid = _seed(client)
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "模型认为草稿可人工确认"}
        if "0-100" in prompt or "背调与" in prompt:
            return {
                "summary": "Wholesale distributor of inflatable pool products.",
                "main_business": "pool wholesale",
                "sells_similar_products": "yes",
                "score": 84,
                "tier": "A",
                "match_reason": "模型背调：公开页面显示泳池批发",
                "facts": [{"text": "wholesale pool", "source_url": "https://bluewaveproducts.com/"}],
                "hook": {"text": "Blue Wave Wholesale Pools", "source_url": "https://bluewaveproducts.com/"},
            }
        return {
            "subject": "Catalog question for Blue Wave",
            "body_en": "Hello, may I share our public product catalog for your wholesale range?",
            "body_zh": "您好，是否需要公开产品目录？",
            "hook_text": "Blue Wave Wholesale Pools",
            "hook_source_url": "https://bluewaveproducts.com/",
            "follow_ups": [
                {"round": 1, "offset_days": 3, "subject": "Follow up", "body_en": "Just checking in.", "body_zh": "跟进"},
                {"round": 2, "offset_days": 7, "subject": "Sample timing", "body_en": "Sample timing only.", "body_zh": "打样"},
                {"round": 3, "offset_days": 14, "subject": "Closing", "body_en": "Closing the loop.", "body_zh": "结束"},
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    result = runner.run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    assert result["stats"]["needs_review"] == 1
    lead = client.get("/api/v1/leads").json()["items"][0]
    draft = next(item for item in lead["drafts"] if item["round"] == 0)
    assert draft["generated_by"] == "api_ai"
    assert draft["review_result"]["review_label"] == "AI 模型初审"
    assert draft["review_result"]["review_engine"] == "api_ai"
    queue = client.get("/api/v1/review-queue").json()
    assert queue["review_label"] == "AI 模型初审"

    def boom(_prompt: str):
        raise RuntimeError("model upstream timeout")

    monkeypatch.setattr(runner, "complete_json", boom)
    fallback_profile = client.post(
        "/api/v1/profiles",
        json={
            "name": "回退测试档案",
            "company_name": "Fallback Co.",
            "website": "https://fallback.example/",
            "product_lines": [{"name": "Inflatable swimming pool"}],
            "keywords": {"Inflatable swimming pool": ["inflatable pool wholesaler"]},
        },
    ).json()
    fallback = runner.run_pipeline(
        fallback_profile["id"],
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    assert fallback["stats"]["needs_review"] == 1
    fallback_leads = client.get(f"/api/v1/leads?profile_id={fallback_profile['id']}").json()["items"]
    fallback_lead = fallback_leads[0]
    fallback_draft = next(item for item in fallback_lead["drafts"] if item["round"] == 0)
    assert fallback_draft["generated_by"] == "rules"
    assert fallback_draft["review_result"]["review_label"] == "规则初审"
    assert "回退" in ((fallback_lead.get("research") or {}).get("match_reason") or "")


def test_resume_pipeline_stays_inside_current_run(client):
    pid = _seed(client)
    from app.services.pipeline.runner import resume_pipeline, run_pipeline
    from app.services.pipeline.store import get_lead

    run1 = run_pipeline(
        pid,
        rows=[{"company_name": "Timeout Buyer A", "website": "https://timeout-a.example/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    run2 = run_pipeline(
        pid,
        rows=[{"company_name": "Timeout Buyer B", "website": "https://timeout-b.example/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    leads = client.get("/api/v1/leads").json()["items"]
    lead_a = next(item for item in leads if "timeout-a" in (item.get("website") or ""))
    lead_b = next(item for item in leads if "timeout-b" in (item.get("website") or ""))
    assert lead_a["pipeline_status"] == "failed"
    assert lead_b["pipeline_status"] == "failed"
    before_b = get_lead(lead_b["id"])
    assert before_b is not None
    resume_pipeline(run1["run"]["run_id"], fetch_fn=fake_fetch, check_mx=False)
    after_a = get_lead(lead_a["id"])
    after_b = get_lead(lead_b["id"])
    assert after_a is not None and after_b is not None
    assert after_a["workflow_run_id"] == run1["run"]["run_id"]
    assert after_b["workflow_run_id"] == run2["run"]["run_id"]
    assert after_b["pipeline_status"] == "failed"
    assert after_b["fail_reason"] == before_b["fail_reason"]
    assert after_b["updated_at"] == before_b["updated_at"]


def test_pipeline_job_chain_includes_deliver_and_upstream(client):
    pid = _seed(client)
    from app.db import get_conn, row_to_dict
    from app.services.pipeline.runner import run_pipeline

    result = run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads").json()["items"][0]
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_jobs WHERE workflow_run_id = ? ORDER BY id ASC",
            (result["run"]["run_id"],),
        ).fetchall()
    jobs = [row_to_dict(row) or {} for row in rows]
    stages = [job.get("step_stage") for job in jobs]
    assert stages[0] == "intake"
    assert "plan" in stages and "execute" in stages and "review" in stages and "deliver" in stages
    lead_jobs = [job for job in jobs if job.get("lead_id") == lead["id"]]
    by_stage = {job["step_stage"]: job for job in lead_jobs}
    intake = next(job for job in jobs if job.get("step_stage") == "intake")
    assert by_stage["plan"]["upstream_job_id"] == intake["id"]
    assert by_stage["execute"]["upstream_job_id"] == by_stage["plan"]["id"]
    assert by_stage["review"]["upstream_job_id"] == by_stage["execute"]["id"]
    assert by_stage["deliver"]["upstream_job_id"] == by_stage["review"]["id"]
    assert by_stage["deliver"]["status"] == "needs_review"
    assert by_stage["deliver"]["requires_human_gate"] in {1, True}


def test_human_edit_rereview_and_block_approve_guard(client):
    pid = _seed(client)
    from app.services.pipeline.runner import run_pipeline

    run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    queue = client.get("/api/v1/review-queue").json()
    assert queue["review_label"] == "规则初审"
    draft_id = queue["items"][0]["draft_id"]
    saved = client.post(
        f"/api/v1/review-queue/{draft_id}/save",
        json={
            "subject": "Factory offer",
            "body_en": "We guarantee the best price and a refund. Lead time guaranteed. Contract terms included.",
        },
    )
    assert saved.status_code == 200, saved.text
    review = saved.json()["review_result"]
    assert review["decision"] == "block"
    assert review["review_status"] == "block"
    assert any(flag["code"] == "promise_redline" for flag in review["flags"])

    denied = client.post(f"/api/v1/review-queue/{draft_id}/approve", json={})
    assert denied.status_code == 400
    assert "拦截" in denied.json()["detail"]

    missing_reason = client.post(
        f"/api/v1/review-queue/{draft_id}/approve",
        json={"confirm_blocked": True, "confirm_reason": ""},
    )
    assert missing_reason.status_code == 400

    confirmed = client.post(
        f"/api/v1/review-queue/{draft_id}/approve",
        json={"confirm_blocked": True, "confirm_reason": "业务员已知晓红线并人工确认仅导出、不自动发信"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "approved"
    assert confirmed.json()["review_result"]["human_override"]["confirmed"] is True

    conflict_saved = client.post(
        f"/api/v1/review-queue/{draft_id}/save",
        json={"body_en": "We are Linyi Baoyang Plastic Co., Ltd. with 20,000 sqm and a 48-hour test."},
    )
    # 已通过的草稿仍允许保存并重新初审，冲突词应再次拦截
    assert conflict_saved.status_code == 200, conflict_saved.text
    assert conflict_saved.json()["review_result"]["decision"] == "block"
    assert any(flag["code"] == "profile_unconfirmed" for flag in conflict_saved.json()["review_result"]["flags"])


def test_new_run_does_not_take_legacy_failed_none_leads(client):
    pid = _seed(client)
    from app.db import get_conn
    from app.services.pipeline.runner import run_pipeline
    from app.services.pipeline.store import get_lead, insert_lead

    legacy = insert_lead(
        pid,
        {"company_name": "Legacy Failed Buyer", "website": "https://legacy-failed.example/"},
        workflow_run_id=None,
    )
    with get_conn() as conn:
        conn.execute(
            "UPDATE leads SET workflow_run_id = NULL, pipeline_status = 'failed', last_completed_stage = 'intake', fail_reason = '旧版本失败' WHERE id = ?",
            (legacy["id"],),
        )
    queued = insert_lead(
        pid,
        {"company_name": "Queued Buyer", "website": "https://bluewaveproducts.com/"},
        workflow_run_id=None,
    )
    result = run_pipeline(pid, rows=[], fetch_fn=fake_fetch, check_mx=False)
    legacy_after = get_lead(int(legacy["id"]))
    queued_after = get_lead(int(queued["id"]))
    assert legacy_after is not None and queued_after is not None
    assert legacy_after["pipeline_status"] == "failed"
    assert legacy_after["fail_reason"] == "旧版本失败"
    assert legacy_after["workflow_run_id"] in {None, ""}
    assert queued_after["workflow_run_id"] == result["run"]["run_id"]
    assert queued_after["pipeline_status"] == "needs_review"


def test_explicit_conflict_needles_do_not_misfire_on_tumbler(client):
    from app.services.pipeline.outreach import build_drafts, conflict_hits
    from app.services.pipeline.profile_terms import conflict_needles
    from app.services.pipeline.review import review_draft

    seed = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()["profile"]
    assert "Linyi Baoyang Plastic Co., Ltd." in conflict_needles(seed)
    assert "48-hour" in conflict_needles(seed)
    assert "20,000 sqm" in conflict_needles(seed)
    assert "floorspace 150" in conflict_needles(seed)
    tumbler = _tumbler_profile(client)
    assert conflict_needles(tumbler) == []
    lead = {"company_name": "North Peak Drinkware", "website_title": "North Peak", "exclusion_flag": "none"}
    research = {"hook": {"text": "North Peak"}, "summary": "vacuum bottle wholesale", "tier": "A"}
    draft = build_drafts(lead, tumbler, research)
    dirty = dict(draft)
    dirty["body_en"] = draft["body_en"] + " Factory 20,000 sqm and 48-hour test."
    assert conflict_hits(dirty["body_en"], tumbler) == []
    result = review_draft(
        lead=lead,
        draft=dirty,
        research=research,
        contact={"verify_status": "sendable", "reason": "ok"},
        profile=tumbler,
    )
    assert "profile_unconfirmed" not in {flag["code"] for flag in result["flags"]}


def test_stats_default_to_latest_run_and_can_show_all(client):
    pid = _seed(client)
    from app.services.pipeline.runner import run_pipeline

    run1 = run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    run2 = run_pipeline(
        pid,
        rows=[{"company_name": "Timeout Buyer", "website": "https://timeout.example/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    latest = client.get("/api/v1/pipeline/overview").json()
    assert latest["run_scope"] == "latest"
    assert latest["selected_run_id"] == run2["run"]["run_id"]
    assert latest["stats"]["lead_count"] == 1
    assert latest["stats"]["failed"] == 1
    first = client.get(f"/api/v1/pipeline/overview?run_id={run1['run']['run_id']}").json()
    assert first["stats"]["lead_count"] == 1
    assert first["stats"]["needs_review"] == 1
    all_stats = client.get("/api/v1/pipeline/overview?run_id=all").json()
    assert all_stats["run_scope"] == "all"
    assert all_stats["stats"]["lead_count"] == 2
    assert all_stats["stats"]["scope"] == "all"


def test_mode_b_followups_fallback_on_conflict_or_off_profile(client, monkeypatch):
    pid = _seed(client)
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "模型认为草稿可人工确认"}
        if "0-100" in prompt or "背调与" in prompt:
            return {
                "summary": "Wholesale distributor of inflatable pool products.",
                "score": 80,
                "tier": "A",
                "match_reason": "模型背调",
                "hook": {"text": "Blue Wave Wholesale Pools", "source_url": "https://bluewaveproducts.com/"},
            }
        return {
            "subject": "Catalog question for Blue Wave",
            "body_en": "Hello, may I share our public product catalog for your wholesale range?",
            "body_zh": "您好",
            "hook_text": "Blue Wave Wholesale Pools",
            "hook_source_url": "https://bluewaveproducts.com/",
            "follow_ups": [
                {
                    "round": 1,
                    "offset_days": 3,
                    "subject": "Factory follow up",
                    "body_en": "We are Linyi Baoyang Plastic Co., Ltd. with a 48-hour test.",
                    "body_zh": "跟进",
                },
                {
                    "round": 2,
                    "offset_days": 7,
                    "subject": "Unrelated catalog",
                    "body_en": "Would you like our stainless vacuum bottle catalog?",
                    "body_zh": "保温杯",
                },
                {
                    "round": 3,
                    "offset_days": 14,
                    "subject": "Closing",
                    "body_en": "Closing the loop on drinkware.",
                    "body_zh": "结束",
                },
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    runner.run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads?run_id=all").json()["items"][0]
    follow_ups = [item for item in lead["drafts"] if int(item.get("round") or 0) > 0]
    blob = " ".join((item.get("subject") or "") + " " + (item.get("body_en") or "") for item in follow_ups)
    assert "Linyi Baoyang" not in blob
    assert "48-hour" not in blob
    assert "vacuum bottle" not in blob.lower()
    assert "Inflatable swimming pool" in blob
    assert "回退模板" in ((lead.get("research") or {}).get("match_reason") or "")
    assert "回退模板" in ((lead.get("research") or {}).get("followup_check") or "")


def test_approve_after_new_redline_returns_block_state(client):
    pid = _seed(client)
    from app.services.pipeline.runner import run_pipeline

    run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    item = client.get("/api/v1/review-queue").json()["items"][0]
    assert item["review_result"]["decision"] != "block"
    denied = client.post(
        f"/api/v1/review-queue/{item['draft_id']}/approve",
        json={
            "subject": "Factory offer",
            "body_en": "We guarantee the best price and a refund. Lead time guaranteed.",
        },
    )
    assert denied.status_code == 400
    refreshed = client.get("/api/v1/review-queue").json()["items"][0]
    assert refreshed["review_result"]["decision"] == "block"
    assert any(flag["code"] == "promise_redline" for flag in refreshed["review_result"]["flags"])
    assert refreshed["status"] == "needs_review"


def _strip_conflict_needles(profile_id: int) -> None:
    from app.db import dumps, get_conn, loads

    with get_conn() as conn:
        row = conn.execute("SELECT extra_json FROM product_profiles WHERE id = ?", (profile_id,)).fetchone()
        extra = loads(row["extra_json"], {})
        extra.pop("conflict_needles", None)
        conn.execute(
            "UPDATE product_profiles SET extra_json = ? WHERE id = ?",
            (dumps(extra), profile_id),
        )


def _set_conflict_needles(profile_id: int, needles: list[str]) -> None:
    from app.db import dumps, get_conn, loads

    with get_conn() as conn:
        row = conn.execute("SELECT extra_json FROM product_profiles WHERE id = ?", (profile_id,)).fetchone()
        extra = loads(row["extra_json"], {})
        extra["conflict_needles"] = needles
        conn.execute(
            "UPDATE product_profiles SET extra_json = ? WHERE id = ?",
            (dumps(extra), profile_id),
        )


def test_upgrade_backfills_missing_baoyang_conflict_needles(client):
    from app.bootstrap import bootstrap
    from app.db import init_db
    from app.services.pipeline.profile_terms import conflict_needles
    from app.services.pipeline.review import review_draft
    from app.services.profiles import get_profile

    profile = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()["profile"]
    _strip_conflict_needles(int(profile["id"]))
    missing = get_profile(int(profile["id"]))
    assert missing is not None
    assert "conflict_needles" not in (missing.get("extra") or {})

    init_db()
    bootstrap()

    restored = get_profile(int(profile["id"]))
    assert restored is not None
    needles = conflict_needles(restored)
    assert "Linyi Baoyang Plastic Co., Ltd." in needles
    assert "48-hour" in needles
    assert "20,000 sqm" in needles
    assert "floorspace 150" in needles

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
        profile=restored,
    )
    assert result["decision"] == "block"
    assert any(flag["code"] == "profile_unconfirmed" for flag in result["flags"])


def test_custom_conflict_needles_are_not_overwritten(client):
    from app.bootstrap import bootstrap
    from app.services.profiles import get_profile

    profile = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True}).json()["profile"]
    pid = int(profile["id"])

    _set_conflict_needles(pid, [])
    bootstrap()
    emptied = get_profile(pid)
    assert emptied is not None
    assert (emptied.get("extra") or {}).get("conflict_needles") == []

    _set_conflict_needles(pid, ["custom-only-needle"])
    bootstrap()
    custom = get_profile(pid)
    assert custom is not None
    assert (custom.get("extra") or {}).get("conflict_needles") == ["custom-only-needle"]


def test_latest_run_survives_more_than_fifty_other_profile_runs(client):
    pid = _seed(client)
    from app.services.pipeline.runner import create_run, run_pipeline

    current = run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    other = client.post(
        "/api/v1/profiles",
        json={"name": "其他档案", "company_name": "Other Co.", "product_lines": [{"name": "Other product"}]},
    ).json()
    for _ in range(51):
        create_run(int(other["id"]))

    latest = client.get(f"/api/v1/pipeline/overview?profile_id={pid}").json()
    assert latest["run_scope"] == "latest"
    assert latest["selected_run_id"] == current["run"]["run_id"]
    assert latest["stats"]["lead_count"] == 1


def test_mode_b_followups_keep_set_when_one_mentions_product(client, monkeypatch):
    pid = _seed(client)
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "模型认为草稿可人工确认"}
        if "0-100" in prompt or "背调与" in prompt:
            return {
                "summary": "Wholesale distributor of inflatable pool products.",
                "score": 80,
                "tier": "A",
                "match_reason": "模型背调",
                "hook": {"text": "Blue Wave Wholesale Pools", "source_url": "https://bluewaveproducts.com/"},
            }
        return {
            "subject": "Catalog question for Blue Wave",
            "body_en": "Hello, may I share our public product catalog for your wholesale range?",
            "body_zh": "您好",
            "hook_text": "Blue Wave Wholesale Pools",
            "hook_source_url": "https://bluewaveproducts.com/",
            "follow_ups": [
                {
                    "round": 1,
                    "offset_days": 3,
                    "subject": "Inflatable swimming pool follow up",
                    "body_en": "Just checking whether our Inflatable swimming pool catalog would help.",
                    "body_zh": "跟进泳池",
                },
                {
                    "round": 2,
                    "offset_days": 7,
                    "subject": "Checking in",
                    "body_en": "Happy to share publicly listed product lines only.",
                    "body_zh": "再次联系",
                },
                {
                    "round": 3,
                    "offset_days": 14,
                    "subject": "Closing",
                    "body_en": "I will close this loop for now.",
                    "body_zh": "结束",
                },
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    runner.run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads?run_id=all").json()["items"][0]
    follow_ups = [item for item in lead["drafts"] if int(item.get("round") or 0) > 0]
    blob = " ".join((item.get("subject") or "") + " " + (item.get("body_en") or "") for item in follow_ups)
    assert "Just checking whether our Inflatable swimming pool catalog would help." in blob
    assert "Happy to share publicly listed product lines only." in blob
    assert (lead.get("research") or {}).get("followup_check") == "跟进信与当前产品档案一致"


def test_followups_air_or_water_alone_do_not_count_as_product(client, monkeypatch):
    pid = _seed(client)
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "模型认为草稿可人工确认"}
        if "0-100" in prompt or "背调与" in prompt:
            return {
                "summary": "Wholesale distributor of inflatable pool products.",
                "score": 80,
                "tier": "A",
                "match_reason": "模型背调",
                "hook": {"text": "Blue Wave Wholesale Pools", "source_url": "https://bluewaveproducts.com/"},
            }
        return {
            "subject": "Catalog question for Blue Wave",
            "body_en": "Hello, may I share our public product catalog for your wholesale range?",
            "body_zh": "您好",
            "hook_text": "Blue Wave Wholesale Pools",
            "hook_source_url": "https://bluewaveproducts.com/",
            "follow_ups": [
                {
                    "round": 1,
                    "offset_days": 3,
                    "subject": "Shipping options",
                    "body_en": "We can ship by air or water if that helps your schedule.",
                    "body_zh": "可空运或水运",
                },
                {
                    "round": 2,
                    "offset_days": 7,
                    "subject": "Checking in",
                    "body_en": "Just checking whether air or water freight is easier.",
                    "body_zh": "再次联系",
                },
                {
                    "round": 3,
                    "offset_days": 14,
                    "subject": "Closing",
                    "body_en": "I will close this loop for now.",
                    "body_zh": "结束",
                },
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    runner.run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    lead = client.get("/api/v1/leads?run_id=all").json()["items"][0]
    follow_ups = [item for item in lead["drafts"] if int(item.get("round") or 0) > 0]
    blob = " ".join((item.get("subject") or "") + " " + (item.get("body_en") or "") for item in follow_ups)
    assert "by air or water" not in blob.lower()
    assert "Inflatable swimming pool" in blob
    assert "偏离当前产品档案" in ((lead.get("research") or {}).get("followup_check") or "")


def test_mode_b_followups_missing_round_do_not_fail_lead(client, monkeypatch):
    pid = _seed(client)
    from app.services.pipeline import runner

    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-mode-b-key"})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "pass", "flags": [], "summary": "模型认为草稿可人工确认"}
        if "0-100" in prompt or "背调与" in prompt:
            return {
                "summary": "Wholesale distributor of inflatable pool products.",
                "score": 80,
                "tier": "A",
                "match_reason": "模型背调",
                "hook": {"text": "Blue Wave Wholesale Pools", "source_url": "https://bluewaveproducts.com/"},
            }
        return {
            "subject": "Catalog question for Blue Wave",
            "body_en": "Hello, may I share our Inflatable swimming pool catalog?",
            "body_zh": "您好",
            "hook_text": "Blue Wave Wholesale Pools",
            "hook_source_url": "https://bluewaveproducts.com/",
            "follow_ups": [
                {
                    "offset_days": 3,
                    "subject": "Inflatable swimming pool follow up",
                    "body_en": "Just checking whether our Inflatable swimming pool catalog would help.",
                    "body_zh": "跟进泳池",
                },
                {
                    "subject": "Checking in",
                    "body_en": "Happy to share publicly listed Inflatable swimming pool lines only.",
                    "body_zh": "再次联系",
                },
                {
                    "round": None,
                    "subject": "Closing",
                    "body_en": "I will close this Inflatable swimming pool loop for now.",
                    "body_zh": "结束",
                },
            ],
        }

    monkeypatch.setattr(runner, "complete_json", fake_complete)
    monkeypatch.setattr(runner, "llm_available", lambda: True)
    result = runner.run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    assert result["stats"]["failed"] == 0
    assert result["stats"]["needs_review"] == 1
    lead = client.get("/api/v1/leads?run_id=all").json()["items"][0]
    assert lead.get("pipeline_status") != "failed"
    follow_ups = [item for item in lead["drafts"] if int(item.get("round") or 0) > 0]
    assert sorted(int(item["round"]) for item in follow_ups) == [1, 2, 3]


def test_pipeline_writes_lifecycle_and_default_promote(client):
    pid = _seed(client)
    from app.services.pipeline.runner import run_pipeline
    from app.services.pipeline.store import update_lead as store_update

    result = run_pipeline(
        pid,
        rows=[
            {"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/", "country": "United States"},
            {"company_name": "Alibaba", "website": "https://www.alibaba.com/", "country": ""},
        ],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    assert result["stats"]["auto_send"] is False
    leads = client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"]
    buyer = next(item for item in leads if "bluewaveproducts.com" in (item.get("website") or ""))
    excluded = next(item for item in leads if "alibaba.com" in (item.get("website") or ""))
    assert buyer["lifecycle_status"] == "ready"
    assert buyer["pipeline_status"] == "needs_review"
    assert excluded["lifecycle_status"] == "rejected"

    ready = client.get("/api/v1/leads", params={"run_id": "all", "lifecycle_status": "ready"}).json()["items"]
    assert any(item["id"] == buyer["id"] for item in ready)

    promoted = client.post("/api/v1/leads/promote", json={"lead_ids": [buyer["id"]], "profile_id": pid})
    assert promoted.status_code == 200, promoted.text
    body = promoted.json()
    assert body["promoted"] >= 1
    assert client.get(f"/api/v1/leads/{buyer['id']}").json()["lifecycle_status"] == "promoted"

    run_pipeline(
        pid,
        rows=[{"company_name": "Blue Wave Products", "website": "https://bluewaveproducts.com/", "country": "United States"}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    store_update(buyer["id"], lifecycle_status="promoted")
    from app.services.pipeline.runner import process_lead

    process_lead(buyer["id"], {"id": pid, **(client.get(f"/api/v1/profiles/{pid}").json())}, result["run"]["run_id"], fake_fetch, check_mx=False)
    assert client.get(f"/api/v1/leads/{buyer['id']}").json()["lifecycle_status"] == "promoted"

    imported = client.post(
        "/api/v1/pipeline/import",
        json={"profile_id": pid, "csv_text": "company_name,website\nIntake Only,https://intake-only.example.test/\n"},
    )
    assert imported.status_code == 200, imported.text
    intake = next(
        item
        for item in client.get("/api/v1/leads", params={"run_id": "all"}).json()["items"]
        if "intake-only.example.test" in (item.get("website") or "")
    )
    assert intake["lifecycle_status"] == "raw"
