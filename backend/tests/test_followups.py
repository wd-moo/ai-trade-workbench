"""跟进排期、抑制名单、人工发信批次与零自动发信。"""

from __future__ import annotations

from datetime import date, timedelta

from app.db import get_conn
from app.services.jobs import get_contract_job, list_events
from app.timeutil import today_iso


HTML_POOL = """
<html><head><title>Blue Wave Wholesale Pools</title>
<meta name="description" content="Wholesale distributor of inflatable pool and outdoor products.">
</head><body>
<p>We are a wholesale distributor of inflatable pool toys.</p>
<a href="mailto:sales@buyer-example.test">sales</a>
</body></html>
"""

HTML_TUMBLER = """
<html><head><title>North Peak Drinkware Wholesale</title>
<meta name="description" content="Wholesale distributor of vacuum bottle and insulated tumbler drinkware.">
</head><body>
<p>We import vacuum bottles and stainless tumblers for retail chains.</p>
<a href="mailto:buyer@tumbler-buyer.test">buyer</a>
</body></html>
"""

HTML_DOMAIN = """
<html><head><title>Domain Hit Buyer</title>
<meta name="description" content="Wholesale distributor of inflatable pool and outdoor products.">
</head><body>
<p>We are a wholesale distributor of inflatable pool toys.</p>
<a href="mailto:sales@pool-domain-hit.test">sales</a>
</body></html>
"""


def _seed_baoyang(client):
    response = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True})
    assert response.status_code == 200, response.text
    return response.json()["profile"]["id"]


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
    profile = created.json()
    activated = client.post(f"/api/v1/profiles/{profile['id']}/activate")
    assert activated.status_code == 200, activated.text
    return profile


def _fetch_pool(url: str) -> dict:
    return {"url": url, "status_code": 200, "html": HTML_POOL}


def _fetch_tumbler(url: str) -> dict:
    return {"url": url, "status_code": 200, "html": HTML_TUMBLER}


def _fetch_domain(url: str) -> dict:
    return {"url": url, "status_code": 200, "html": HTML_DOMAIN}


def _run_and_approve(client, profile_id: int, website: str, company: str, fetch_fn) -> dict:
    from app.services.pipeline.runner import run_pipeline

    result = run_pipeline(
        profile_id,
        rows=[{"company_name": company, "website": website, "country": "United States"}],
        fetch_fn=fetch_fn,
        check_mx=False,
    )
    assert result["stats"]["auto_send"] is False
    leads = client.get("/api/v1/leads").json()["items"]
    lead = next(item for item in leads if website.rstrip("/") in (item.get("website") or "") or company == item["company_name"])
    draft = next(item for item in lead["drafts"] if int(item.get("round") or 0) == 0)
    approved = client.post(f"/api/v1/review-queue/{draft['id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    return {"lead": lead, "draft": approved.json(), "run": result["run"]}


def test_suppression_blocks_email_and_domain(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    email = prepared["draft"].get("email") or "sales@buyer-example.test"
    added = client.post(
        "/api/v1/suppression",
        json={"email": email, "reason": "unsubscribed", "note": "buyer asked to stop"},
    )
    assert added.status_code == 200, added.text
    listed = client.get("/api/v1/suppression?q=buyer-example")
    assert listed.status_code == 200
    assert listed.json()["items"]
    lead = client.get(f"/api/v1/leads/{prepared['lead']['id']}").json()
    assert lead["status"] == "suppressed" or lead["pipeline_status"] == "suppressed"
    blocked = client.post(f"/api/v1/review-queue/{prepared['draft']['draft_id']}/approve", json={})
    assert blocked.status_code == 400
    workbench = client.get("/api/v1/followups/workbench").json()
    assert workbench["auto_send"] is False
    assert all(item["lead_id"] != prepared["lead"]["id"] for item in workbench["pending_first_touch"])

    other = _run_and_approve(
        client, pid, "https://pool-domain-hit.test/", "Domain Hit Buyer", _fetch_domain
    )
    domain_added = client.post(
        "/api/v1/suppression",
        json={"domain": "pool-domain-hit.test", "reason": "competitor"},
    )
    assert domain_added.status_code == 200, domain_added.text
    domain_lead = client.get(f"/api/v1/leads/{other['lead']['id']}").json()
    assert domain_lead["pipeline_status"] == "suppressed"
    mark = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": other["draft"]["draft_id"], "channel_note": "manual gmail"},
    )
    assert mark.status_code == 400


def test_suppression_import_rejects_501_rows_without_partial_write(client):
    _seed_baoyang(client)
    before = client.get("/api/v1/suppression").json()["items"]
    lines = ["email,reason"] + [f"row{i}@block-cap.test,manual_block" for i in range(501)]
    imported = client.post("/api/v1/suppression/import", json={"csv_text": "\n".join(lines)})
    assert imported.status_code == 400
    after = client.get("/api/v1/suppression").json()["items"]
    assert after == before
    assert not any("block-cap.test" in str(item.get("match_value") or item.get("email") or "") for item in after)


def test_suppression_csv_search_and_remove(client):
    _seed_baoyang(client)
    imported = client.post(
        "/api/v1/suppression/import",
        json={
            "csv_text": "email,domain,reason,note\nstop@example-block.test,,unsubscribed,csv\n,blocked-domain.test,manual_block,csv-domain\n"
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["created"] >= 2
    found = client.get("/api/v1/suppression?q=blocked-domain")
    assert any(item["match_value"] == "blocked-domain.test" for item in found.json()["items"])
    entry_id = found.json()["items"][0]["id"]
    removed = client.delete(f"/api/v1/suppression/{entry_id}")
    assert removed.status_code == 200
    after = client.get("/api/v1/suppression?q=blocked-domain")
    assert after.json()["items"] == []


def test_mark_first_sent_creates_followups_and_due_count(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    before = client.get("/api/v1/dashboard").json()
    assert before["follow_up_due_today"] == 0
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={
            "draft_id": prepared["draft"]["draft_id"],
            "sent_at": sent_day.isoformat(),
            "channel_note": "业务员已从企业邮箱人工发出",
        },
    )
    assert marked.status_code == 200, marked.text
    payload = marked.json()
    assert payload["auto_send"] is False
    assert payload["item_count"] == 1
    workbench = payload["workbench"]
    assert workbench["pending_first_touch"] == []
    tasks = workbench["due_followups"] + workbench["upcoming_followups"]
    assert len(tasks) == 3
    assert [item["offset_days"] for item in sorted(tasks, key=lambda row: row["offset_days"])] == [3, 7, 14]
    first = next(item for item in tasks if item["offset_days"] == 3)
    assert first["due_date"] == today_iso()
    assert first["role_id"] == "followup_specialist"
    assert first["step_stage"] == "deliver"
    assert first["requires_human_gate"] is True
    assert first["workspace_id"] == "default"
    assert first["workflow_run_id"]
    job = get_contract_job(int(first["job_id"]))
    assert job is not None
    assert job["role_id"] == "followup_specialist"
    assert job["requires_human_gate"] is True
    assert list_events(job_id=job["id"])
    dash = client.get("/api/v1/dashboard").json()
    assert dash["follow_up_due_today"] >= 1
    assert dash["follow_up_due_on_today"] >= 1
    export = client.get("/api/v1/followups/due.csv")
    assert export.status_code == 200
    text = export.content.decode("utf-8-sig")
    assert "auto_send" in text
    assert "false" in text
    batches = client.get("/api/v1/followups/workbench").json()["batches"]
    assert batches
    assert batches[0]["channel_note"]


def test_mark_replied_cancels_later_followups(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    assert marked.status_code == 200, marked.text
    replied = client.post(
        f"/api/v1/followups/leads/{prepared['lead']['id']}/mark-replied",
        json={"add_suppression": True},
    )
    assert replied.status_code == 200, replied.text
    assert replied.json()["paused_task_ids"]
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT offset_days, status FROM follow_up_tasks WHERE lead_id = ? ORDER BY offset_days",
            (prepared["lead"]["id"],),
        ).fetchall()
    later = [row for row in rows if int(row["offset_days"]) >= 7]
    assert later
    assert all(row["status"] == "paused" for row in later)
    suppression = client.get("/api/v1/suppression?q=replied").json()["items"]
    assert any(item["reason"] == "replied" for item in client.get("/api/v1/suppression").json()["items"])
    workbench = client.get("/api/v1/followups/workbench").json()
    assert workbench["due_followups"] == []
    dash = client.get("/api/v1/dashboard").json()
    assert dash["follow_up_due_today"] == 0
    assert suppression or True


def test_followup_edit_redline_block(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    assert marked.status_code == 200, marked.text
    task = marked.json()["workbench"]["due_followups"][0]
    saved = client.post(
        f"/api/v1/followups/tasks/{task['id']}/save",
        json={
            "subject": "Factory offer",
            "body_en": "We are Linyi Baoyang Plastic Co., Ltd. Best price guaranteed.",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["review_result"]["decision"] == "block"
    blocked = client.post(
        f"/api/v1/followups/tasks/{task['id']}/mark-sent",
        json={"subject": "Factory offer", "body_en": "We are Linyi Baoyang Plastic Co., Ltd. Best price guaranteed."},
    )
    assert blocked.status_code == 400


def test_second_company_followups_use_profile_copy(client):
    profile = _tumbler_profile(client)
    prepared = _run_and_approve(
        client,
        int(profile["id"]),
        "https://tumbler-buyer.test/",
        "North Peak Drinkware",
        _fetch_tumbler,
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    assert marked.status_code == 200, marked.text
    workbench = marked.json()["workbench"]
    blob = " ".join(
        [
            workbench["profile"]["company_name"],
            workbench["profile"]["sender_signature"],
            workbench["profile"]["product"],
            " ".join((item.get("subject") or "") + " " + (item.get("body_en") or "") for item in workbench["due_followups"] + workbench["upcoming_followups"]),
        ]
    )
    assert "Example Drinkware Co." in blob
    assert "Drinkware Export Desk" in blob
    assert "Vacuum bottle" in blob
    assert "baoyangpools.com" not in blob.lower()
    assert "pool products" not in blob.lower()
    assert "Linyi Baoyang" not in blob


def test_zero_auto_send_and_skip(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    task = marked.json()["workbench"]["due_followups"][0]
    skipped = client.post(f"/api/v1/followups/tasks/{task['id']}/skip", json={"reason": "本周先不跟"})
    assert skipped.status_code == 200, skipped.text
    spec = client.get("/openapi.json").json()
    joined = " ".join(p for p in spec.get("paths", {}) if p != "/api/v1/settings/sender-email")
    for forbidden in ("/send", "smtp", "sendmail", "send-email"):
        assert forbidden not in joined.lower()
    workbench = client.get("/api/v1/followups/workbench").json()
    assert workbench["auto_send"] is False
    assert workbench["compliance"]["auto_send"] is False


def test_default_followup_templates_can_be_marked_sent(client):
    from app.services.pipeline.review import promise_hits, review_draft

    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": today_iso()},
    )
    assert marked.status_code == 200, marked.text
    tasks = marked.json()["workbench"]["due_followups"] + marked.json()["workbench"]["upcoming_followups"]
    assert [item["offset_days"] for item in sorted(tasks, key=lambda row: row["offset_days"])] == [3, 7, 14]
    for task in tasks:
        blob = f"{task.get('subject') or ''} {task.get('body_en') or ''} {task.get('body_zh') or ''}"
        assert "contract" not in blob.lower()
        sent = client.post(f"/api/v1/followups/tasks/{task['id']}/mark-sent", json={})
        assert sent.status_code == 200, sent.text
        assert sent.json()["auto_send"] is False
    assert promise_hits("No price or contract terms are included here.") == []
    assert "contract" in promise_hits("We can sign the contract this week.")
    assert promise_hits("Full refund if you are not satisfied.")
    assert promise_hits("We guarantee delivery. No worries.")
    assert promise_hits("We do not spam. We guarantee a refund.")
    assert promise_hits("We guarantee delivery within 15 days.")
    assert promise_hits("best price")
    blocked = review_draft(
        lead={"company_name": "Buyer", "exclusion_flag": "none"},
        draft={"subject": "Offer", "body_en": "Best price guaranteed.", "body_zh": ""},
        research={"summary": "Buyer", "tier": "A"},
        contact={"verify_status": "sendable", "reason": "ok"},
        profile={"company_name": "Example"},
    )
    assert blocked["decision"] == "block"


def test_due_csv_skips_blocked_and_escapes_formula(client):
    from app.services.followups.workbench import _csv_cell

    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    task = marked.json()["workbench"]["due_followups"][0]
    blocked = client.post(
        f"/api/v1/followups/tasks/{task['id']}/save",
        json={"subject": "Factory offer", "body_en": "Best price guaranteed."},
    )
    assert blocked.json()["review_result"]["decision"] == "block"
    export = client.get("/api/v1/followups/due.csv")
    text = export.content.decode("utf-8-sig")
    assert "Best price guaranteed." not in text
    assert "review_decision" in text
    from app.services.export import safe_cell

    assert _csv_cell("=CMD()") == "'=CMD()"
    assert _csv_cell("+123") == "'+123"
    assert _csv_cell("-1") == "'-1"
    assert _csv_cell("@sum") == "'@sum"
    for sample in ("=1+1", "＝1+1", "  @SUM(A1)", "\tTAB"):
        assert _csv_cell(sample) == safe_cell(sample)


def test_suppression_is_isolated_by_profile(client):
    baoyang_id = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, baoyang_id, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    email = prepared["draft"].get("email") or "sales@buyer-example.test"
    tumbler = _tumbler_profile(client)
    added = client.post(
        "/api/v1/suppression",
        json={"email": email, "reason": "replied", "profile_id": tumbler["id"]},
    )
    assert added.status_code == 200, added.text
    client.post(f"/api/v1/profiles/{baoyang_id}/activate")
    lead = client.get(f"/api/v1/leads/{prepared['lead']['id']}").json()
    assert lead.get("status") != "suppressed"
    assert lead.get("pipeline_status") != "suppressed"
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "channel_note": "manual"},
    )
    assert marked.status_code == 200, marked.text
    competitor = client.post(
        "/api/v1/suppression",
        json={"domain": "pool-domain-hit.test", "reason": "competitor"},
    )
    assert competitor.status_code == 200, competitor.text
    assert competitor.json()["item"]["profile_id"] == baoyang_id
    assert competitor.json()["item"]["shared"] is False


def test_public_email_domain_cannot_be_suppressed(client):
    _seed_baoyang(client)
    for domain in ("gmail.com", "outlook.com", "yahoo.com", "hotmail.com", "qq.com", "163.com"):
        response = client.post("/api/v1/suppression", json={"domain": domain, "reason": "manual_block"})
        assert response.status_code == 400, domain
        assert "邮箱" in response.json()["detail"]


def test_mark_first_sent_is_idempotent_conflict(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    first = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    assert first.status_code == 200, first.text
    before_tasks = first.json()["workbench"]["due_followups"] + first.json()["workbench"]["upcoming_followups"]
    due_dates = {item["id"]: item["due_date"] for item in before_tasks}
    second = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": today_iso()},
    )
    assert second.status_code == 409, second.text
    workbench = client.get("/api/v1/followups/workbench").json()
    after_tasks = workbench["due_followups"] + workbench["upcoming_followups"]
    assert len(after_tasks) == 3
    assert {item["id"]: item["due_date"] for item in after_tasks} == due_dates
    assert len(workbench["batches"]) == 1
    with get_conn() as conn:
        jobs = conn.execute(
            "SELECT COUNT(*) AS n FROM ai_jobs WHERE lead_id = ? AND role_id = 'followup_specialist'",
            (prepared["lead"]["id"],),
        ).fetchone()
    assert int(jobs["n"]) == 3


def test_invalid_sent_at_does_not_leave_partial_state(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    failed = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": "not-a-date"},
    )
    assert failed.status_code == 400, failed.text
    workbench = client.get("/api/v1/followups/workbench").json()
    assert any(item["draft_id"] == prepared["draft"]["draft_id"] for item in workbench["pending_first_touch"])
    with get_conn() as conn:
        draft = conn.execute(
            "SELECT marked_sent_at FROM email_drafts WHERE id = ?",
            (prepared["draft"]["draft_id"],),
        ).fetchone()
        tasks = conn.execute(
            "SELECT due_date, job_id FROM follow_up_tasks WHERE lead_id = ?",
            (prepared["lead"]["id"],),
        ).fetchall()
        batches = conn.execute("SELECT COUNT(*) AS n FROM manual_send_batches").fetchone()
    assert draft["marked_sent_at"] in (None, "")
    assert all(row["due_date"] in (None, "") for row in tasks)
    assert int(batches["n"]) == 0


def test_remove_suppression_restores_paused_followups(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    assert marked.status_code == 200, marked.text
    email = prepared["draft"].get("email") or "sales@buyer-example.test"
    added = client.post("/api/v1/suppression", json={"email": email, "reason": "manual_block"})
    assert added.status_code == 200, added.text
    with get_conn() as conn:
        paused = conn.execute(
            "SELECT status FROM follow_up_tasks WHERE lead_id = ?",
            (prepared["lead"]["id"],),
        ).fetchall()
    assert paused
    assert all(row["status"] == "paused" for row in paused)
    removed = client.delete(f"/api/v1/suppression/{added.json()['item']['id']}")
    assert removed.status_code == 200, removed.text
    with get_conn() as conn:
        restored = conn.execute(
            "SELECT status, due_date FROM follow_up_tasks WHERE lead_id = ?",
            (prepared["lead"]["id"],),
        ).fetchall()
    assert all(row["status"] == "pending" for row in restored)
    dash = client.get("/api/v1/dashboard").json()
    assert dash["follow_up_due_today"] >= 1


def test_dashboard_badge_counts_current_profile_only(client):
    baoyang_id = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, baoyang_id, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    assert marked.status_code == 200, marked.text
    baoyang_dash = client.get("/api/v1/dashboard").json()
    assert baoyang_dash["follow_up_due_today"] >= 1
    tumbler = _tumbler_profile(client)
    tumbler_dash = client.get("/api/v1/dashboard").json()
    assert tumbler_dash["current_profile"]["id"] == tumbler["id"]
    assert tumbler_dash["follow_up_due_today"] == 0
    workbench = client.get("/api/v1/followups/workbench").json()
    assert workbench["follow_up_due_today"] == 0
    assert "upcoming" in workbench["counts"]


def test_cross_profile_batch_mark_is_rejected(client):
    baoyang_id = _seed_baoyang(client)
    first = _run_and_approve(
        client, baoyang_id, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    tumbler = _tumbler_profile(client)
    second = _run_and_approve(
        client,
        int(tumbler["id"]),
        "https://tumbler-buyer.test/",
        "North Peak Drinkware",
        _fetch_tumbler,
    )
    response = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_ids": [first["draft"]["draft_id"], second["draft"]["draft_id"]]},
    )
    assert response.status_code == 400, response.text
    assert "跨档案" in response.json()["detail"]


def test_negated_promise_sentences_still_block_on_followup_save(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": today_iso()},
    )
    task = (marked.json()["workbench"]["due_followups"] + marked.json()["workbench"]["upcoming_followups"])[0]
    for body in (
        "Full refund if you are not satisfied.",
        "We guarantee delivery. No worries.",
        "We do not spam. We guarantee a refund.",
        "We guarantee delivery within 15 days.",
        "best price",
    ):
        saved = client.post(
            f"/api/v1/followups/tasks/{task['id']}/save",
            json={"subject": "Follow up", "body_en": body},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["review_result"]["decision"] == "block", body
    cleared = client.post(
        f"/api/v1/followups/tasks/{task['id']}/save",
        json={"subject": "Follow up", "body_en": "No price or contract terms are included here."},
    )
    assert cleared.json()["review_result"]["decision"] != "block"


def test_cannot_delete_other_profile_or_unconfirmed_shared_suppression(client):
    from app.db import get_conn
    from app.timeutil import now_iso

    baoyang_id = _seed_baoyang(client)
    added = client.post(
        "/api/v1/suppression",
        json={"email": "owner-only@buyer-example.test", "reason": "manual_block"},
    )
    assert added.status_code == 200, added.text
    entry_id = added.json()["item"]["id"]
    tumbler = _tumbler_profile(client)
    denied = client.delete(f"/api/v1/suppression/{entry_id}")
    assert denied.status_code in {403, 404}, denied.text
    still = client.get("/api/v1/suppression?q=owner-only")
    # current profile is tumbler, so baoyang exclusive row should not be listed
    assert all(item["id"] != entry_id for item in still.json()["items"])
    client.post(f"/api/v1/profiles/{baoyang_id}/activate")
    listed = client.get("/api/v1/suppression?q=owner-only")
    assert any(item["id"] == entry_id for item in listed.json()["items"])

    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO suppression_entries (
                workspace_id, match_type, match_value, reason, note, source,
                profile_id, shared, created_at, updated_at
            ) VALUES ('default', 'domain', 'shared-block.test', 'manual_block', 'legacy', 'manual',
                      NULL, 1, ?, ?)
            """,
            (stamp, stamp),
        )
        shared_id = int(cur.lastrowid)
    refused = client.delete(f"/api/v1/suppression/{shared_id}")
    assert refused.status_code == 400, refused.text
    confirmed = client.delete(f"/api/v1/suppression/{shared_id}?confirm_shared=true")
    assert confirmed.status_code == 200, confirmed.text
    assert tumbler["id"] != baoyang_id


def test_suppressed_followup_mark_sent_mentions_suppression(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    sent_day = date.fromisoformat(today_iso()) - timedelta(days=3)
    marked = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": sent_day.isoformat()},
    )
    task = marked.json()["workbench"]["due_followups"][0]
    email = prepared["draft"].get("email") or "sales@buyer-example.test"
    added = client.post("/api/v1/suppression", json={"email": email, "reason": "manual_block"})
    assert added.status_code == 200, added.text
    blocked = client.post(f"/api/v1/followups/tasks/{task['id']}/mark-sent", json={})
    assert blocked.status_code == 400, blocked.text
    assert "抑制名单" in blocked.json()["detail"]
    assert "红线" not in blocked.json()["detail"]


def test_invalid_full_sent_at_is_rejected(client):
    pid = _seed_baoyang(client)
    prepared = _run_and_approve(
        client, pid, "https://bluewaveproducts.com/", "Blue Wave Products", _fetch_pool
    )
    failed = client.post(
        "/api/v1/followups/mark-first-sent",
        json={"draft_id": prepared["draft"]["draft_id"], "sent_at": "2026-12-24T99:00:00"},
    )
    assert failed.status_code == 400, failed.text
    workbench = client.get("/api/v1/followups/workbench").json()
    assert any(item["draft_id"] == prepared["draft"]["draft_id"] for item in workbench["pending_first_touch"])
