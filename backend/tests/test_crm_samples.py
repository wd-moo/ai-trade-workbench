"""C 线：客户漏斗 CRM、样品签收回访、档案隔离与零自动发信。"""

from __future__ import annotations

from app.db import get_conn
from app.services.jobs import get_contract_job, list_events
from app.services.pipeline.runner import run_pipeline

HTML_OK = """
<html><head><title>Blue Wave Wholesale</title>
<meta name="description" content="Wholesale distributor of outdoor products.">
</head><body>
<p>We are a wholesale distributor for retail chains.</p>
<a href="mailto:sales@buyer-example.test">sales</a>
</body></html>
"""


def fake_fetch(url: str) -> dict:
    return {"url": url, "status_code": 200, "html": HTML_OK}


def _seed_baoyang(client):
    response = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True})
    assert response.status_code == 200, response.text
    return response.json()["profile"]["id"]


def _create_profile(client, name: str, product: str, website: str, signature: str):
    created = client.post(
        "/api/v1/profiles",
        json={
            "name": name,
            "company_name": f"{name} Co.",
            "website": website,
            "sender_signature": signature,
            "product_lines": [{"name": product}],
            "keywords": {product: [f"{product} importer"]},
            "buyer_types": ["wholesale distributor"],
            "selling_points": [{"text": f"OEM available for listed {product}", "status": "claimed"}],
        },
    )
    assert created.status_code == 200, created.text
    return created.json()


def _run_kept_lead(client, profile_id: int, company: str, website: str, country: str = "United States"):
    result = run_pipeline(
        profile_id,
        rows=[{"company_name": company, "website": website, "country": country}],
        fetch_fn=fake_fetch,
        check_mx=False,
    )
    assert result["stats"]["auto_send"] is False
    leads = client.get(f"/api/v1/leads?profile_id={profile_id}").json()["items"]
    lead = next(item for item in leads if company in item["company_name"])
    with get_conn() as conn:
        conn.execute(
            "UPDATE contacts SET mx_status = 'ok', verify_status = 'sendable' WHERE lead_id = ?",
            (lead["id"],),
        )
        conn.execute("UPDATE leads SET tier = 'A' WHERE id = ?", (lead["id"],))
    return lead


def test_import_leads_is_idempotent_and_keeps_mx_email(client):
    pid = _seed_baoyang(client)
    lead = _run_kept_lead(client, pid, "Blue Wave Products", "https://bluewaveproducts.com/")
    first = client.post("/api/v1/crm/import-leads")
    assert first.status_code == 200, first.text
    assert first.json()["created"] == 1
    assert first.json()["auto_send"] is False
    second = client.post("/api/v1/crm/import-leads")
    assert second.status_code == 200, second.text
    assert second.json()["created"] == 0
    assert second.json()["skipped"] == 1
    customers = client.get("/api/v1/crm/customers").json()["items"]
    assert len(customers) == 1
    customer = customers[0]
    assert customer["lead_id"] == lead["id"]
    assert "bluewaveproducts.com" in (customer.get("website") or customer.get("domain") or "")
    assert customer["country"] == "United States"
    assert customer["tier"] == "A"
    assert customer["email"]
    assert customer["mx_status"] == "ok"
    assert customer["stage"] == "lead"


def test_stage_advance_and_funnel_stats(client):
    pid = _seed_baoyang(client)
    created = client.post(
        "/api/v1/crm/customers",
        json={
            "company_name": "Northwind Outdoor",
            "website": "https://northwind-outdoor.test",
            "country": "Canada",
            "expected_amount_usd": 12000,
            "next_action": "Send catalog after first touch",
            "next_action_due": "2020-01-01",
        },
    )
    assert created.status_code == 200, created.text
    customer_id = created.json()["id"]
    advanced = client.post(f"/api/v1/crm/customers/{customer_id}/stage", json={"advance": True})
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["stage"] == "contacted"
    moved = client.post(
        f"/api/v1/crm/customers/{customer_id}/stage",
        json={"stage": "quoting", "expected_amount_usd": 15000},
    )
    assert moved.status_code == 200, moved.text
    note = client.post(f"/api/v1/crm/customers/{customer_id}/notes", json={"content": "Buyer asked for sample timing."})
    assert note.status_code == 200, note.text
    overview = client.get("/api/v1/crm/overview").json()
    funnel = overview["funnel"]
    assert funnel["counts"]["quoting"] == 1
    assert funnel["expected_amount_usd"] == 15000
    assert funnel["overdue_count"] == 1
    assert funnel["auto_send"] is False
    detail = client.get(f"/api/v1/crm/customers/{customer_id}").json()
    types = {item["activity_type"] for item in detail["timeline"]}
    assert "note" in types
    assert "stage_change" in types
    won = client.post(f"/api/v1/crm/customers/{customer_id}/stage", json={"stage": "won"})
    assert won.json()["stage"] == "won"
    after = client.get("/api/v1/crm/overview").json()["funnel"]
    assert after["counts"]["won"] == 1
    assert after["won_rate"] == 100.0
    assert after["overdue_count"] == 0


def test_sample_delivered_creates_followup_drafts_with_human_gate(client):
    pid = _seed_baoyang(client)
    customer = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Harbor Retail", "website": "https://harbor-retail.test", "email": "buyer@harbor-retail.test"},
    ).json()
    sample = client.post(
        "/api/v1/crm/samples",
        json={
            "customer_id": customer["id"],
            "sample_name": "Trail Bottle 750ml",
            "spec": "matte black",
            "quantity": 2,
            "sample_fee_payer": "卖方承担",
            "freight_payer": "买方承担",
            "carrier": "DHL",
            "tracking_no": "DHL123456",
        },
    )
    assert sample.status_code == 200, sample.text
    sample_id = sample.json()["id"]
    delivered = client.post(f"/api/v1/crm/samples/{sample_id}/status", json={"status": "delivered"})
    assert delivered.status_code == 200, delivered.text
    drafts = delivered.json()["followup_drafts"]
    assert len(drafts) == 2
    assert sorted(item["offset_days"] for item in drafts) == [3, 7]
    for draft in drafts:
        assert draft["requires_human_gate"] is True
        assert draft["status"] == "needs_review"
        assert draft["review_result"]["requires_human_gate"] is True
        assert draft["review_result"]["auto_send"] is False
        assert "Trail Bottle 750ml" in (draft.get("subject") or "") + (draft.get("body_en") or "")
        assert draft["review_result"]["decision"] != "block"
        job = get_contract_job(int(draft["job_id"]))
        assert job is not None
        assert job["status"] == "needs_review"
        assert job["requires_human_gate"] is True
        events = list_events(job_id=job["id"])
        assert events
        assert any(item["to_status"] == "needs_review" for item in events)
    again = client.post(f"/api/v1/crm/samples/{sample_id}/status", json={"status": "delivered"})
    assert len(again.json()["followup_drafts"]) == 2
    draft_id = drafts[0]["id"]
    saved = client.post(
        f"/api/v1/crm/sample-drafts/{draft_id}/save",
        json={"subject": drafts[0]["subject"], "body_en": drafts[0]["body_en"]},
    )
    assert saved.status_code == 200, saved.text
    approved = client.post(f"/api/v1/crm/sample-drafts/{draft_id}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["auto_send"] is False
    export = client.get("/api/v1/crm/sample-drafts/export.csv")
    assert export.status_code == 200
    text = export.content.decode("utf-8-sig")
    assert "auto_send" in text
    assert "false" in text
    blocked = client.post(
        f"/api/v1/crm/sample-drafts/{drafts[1]['id']}/save",
        json={"subject": "Offer", "body_en": "Best price guaranteed with a contract."},
    )
    assert blocked.status_code == 200
    assert blocked.json()["review_result"]["decision"] == "block"
    denied = client.post(f"/api/v1/crm/sample-drafts/{drafts[1]['id']}/approve", json={})
    assert denied.status_code == 400


def test_profile_isolation_and_no_hardcoded_industry_terms(client):
    first = _create_profile(
        client,
        "示例保温杯",
        "Vacuum bottle",
        "https://example-drinkware.test/",
        "Drinkware Export Desk",
    )
    client.post(f"/api/v1/profiles/{first['id']}/activate")
    customer_a = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Peak Drinkware Buyer", "website": "https://peak-drinkware.test"},
    ).json()
    sample = client.post(
        "/api/v1/crm/samples",
        json={"customer_id": customer_a["id"], "sample_name": "Vacuum bottle 500ml", "carrier": "FedEx"},
    ).json()
    delivered = client.post(f"/api/v1/crm/samples/{sample['id']}/status", json={"status": "delivered"}).json()
    blob = " ".join(
        (item.get("subject") or "") + " " + (item.get("body_en") or "") + " " + (item.get("body_zh") or "")
        for item in delivered["followup_drafts"]
    )
    assert "Vacuum bottle 500ml" in blob
    assert "Drinkware Export Desk" in blob
    assert "example-drinkware.test" in blob
    lowered = blob.lower()
    assert "baoyang" not in lowered
    assert "baoyangpools" not in lowered
    assert "pool" not in lowered
    assert "泳池" not in blob

    second = _create_profile(
        client,
        "示例箱包",
        "Travel backpack",
        "https://example-bags.test/",
        "Bags Export Desk",
    )
    client.post(f"/api/v1/profiles/{second['id']}/activate")
    empty = client.get(f"/api/v1/crm/customers?profile_id={second['id']}").json()["items"]
    assert empty == []
    all_before = client.get("/api/v1/crm/customers").json()["items"]
    assert len(all_before) == 1
    assert all_before[0]["company_name"] == "Peak Drinkware Buyer"
    samples = client.get("/api/v1/crm/samples").json()["items"]
    assert samples == []
    client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Metro Bags Buyer", "website": "https://metro-bags.test"},
    )
    client.post(f"/api/v1/profiles/{first['id']}/activate")
    back = client.get(f"/api/v1/crm/customers?profile_id={first['id']}").json()["items"]
    assert len(back) == 1
    assert back[0]["company_name"] == "Peak Drinkware Buyer"
    all_after = client.get("/api/v1/crm/customers").json()["items"]
    assert {c["company_name"] for c in all_after} == {"Peak Drinkware Buyer", "Metro Bags Buyer"}
    isolated = client.get(f"/api/v1/crm/customers/{customer_a['id']}?profile_id={second['id']}")
    assert isolated.status_code == 404


def test_crm_zero_auto_send_and_manual_create(client):
    _seed_baoyang(client)
    created = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Manual Buyer Ltd", "website": "https://manual-buyer.test", "country": "Germany"},
    )
    assert created.status_code == 200, created.text
    overview = client.get("/api/v1/crm/overview").json()
    assert overview["compliance"]["auto_send"] is False
    samples = client.get("/api/v1/crm/samples").json()
    assert samples["auto_send"] is False
    spec = client.get("/openapi.json").json()
    joined = " ".join(p for p in spec.get("paths", {}) if p != "/api/v1/settings/sender-email")
    for forbidden in ("/send", "smtp", "sendmail", "send-email"):
        assert forbidden not in joined.lower()
    crm_paths = [path for path in spec.get("paths", {}) if path.startswith("/api/v1/crm")]
    assert crm_paths
    assert all("send" not in path for path in crm_paths)


def _deliver_sample(client, company: str, sample_name: str, email: str = "buyer@example.test"):
    customer = client.post(
        "/api/v1/crm/customers",
        json={"company_name": company, "website": f"https://{company.lower().replace(' ', '-')}.test", "email": email},
    ).json()
    sample = client.post(
        "/api/v1/crm/samples",
        json={"customer_id": customer["id"], "sample_name": sample_name, "carrier": "DHL"},
    ).json()
    delivered = client.post(f"/api/v1/crm/samples/{sample['id']}/status", json={"status": "delivered"})
    assert delivered.status_code == 200, delivered.text
    return customer, sample, delivered.json()["followup_drafts"]


def test_approved_draft_edit_returns_to_needs_review(client):
    _seed_baoyang(client)
    _customer, _sample, drafts = _deliver_sample(client, "Harbor Retail", "Trail Bottle 750ml")
    draft_id = drafts[0]["id"]
    approved = client.post(f"/api/v1/crm/sample-drafts/{draft_id}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    edited = client.post(
        f"/api/v1/crm/sample-drafts/{draft_id}/save",
        json={"subject": drafts[0]["subject"], "body_en": "We guarantee lowest price and will refund."},
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["status"] == "needs_review"
    assert body["review_result"]["decision"] == "block"
    job = get_contract_job(int(body["job_id"]))
    assert job is not None
    assert job["status"] == "needs_review"
    assert job["review_result"]["decision"] == "block"
    events = list_events(job_id=job["id"])
    assert any(item["to_status"] == "needs_review" for item in events)
    export = client.get("/api/v1/crm/sample-drafts/export.csv")
    text = export.content.decode("utf-8-sig")
    assert "guarantee lowest price" not in text
    assert "approved,block" not in text.replace(" ", "")


def test_rejected_draft_cannot_be_approved_directly(client):
    _seed_baoyang(client)
    _customer, _sample, drafts = _deliver_sample(client, "Harbor Retail", "Trail Bottle 750ml")
    draft_id = drafts[0]["id"]
    rejected = client.post(f"/api/v1/crm/sample-drafts/{draft_id}/reject")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    denied = client.post(f"/api/v1/crm/sample-drafts/{draft_id}/approve", json={})
    assert denied.status_code == 400
    resubmitted = client.post(
        f"/api/v1/crm/sample-drafts/{draft_id}/save",
        json={"subject": drafts[0]["subject"], "body_en": drafts[0]["body_en"]},
    )
    assert resubmitted.status_code == 200, resubmitted.text
    assert resubmitted.json()["status"] == "needs_review"
    approved = client.post(f"/api/v1/crm/sample-drafts/{draft_id}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


def test_default_export_only_includes_approved_drafts(client):
    _seed_baoyang(client)
    _customer, _sample, drafts = _deliver_sample(client, "Harbor Retail", "Trail Bottle 750ml")
    client.post(f"/api/v1/crm/sample-drafts/{drafts[0]['id']}/approve", json={})
    default_csv = client.get("/api/v1/crm/sample-drafts/export.csv").content.decode("utf-8-sig")
    assert "approved" in default_csv
    assert "needs_review" not in default_csv
    all_csv = client.get("/api/v1/crm/sample-drafts/export.csv?scope=all").content.decode("utf-8-sig")
    assert "needs_review" in all_csv
    assert "未确认" in all_csv
    blocked = client.post(
        f"/api/v1/crm/sample-drafts/{drafts[1]['id']}/save",
        json={"subject": "Offer", "body_en": "Best price guaranteed with a contract."},
    )
    assert blocked.json()["review_result"]["decision"] == "block"
    client.post(
        f"/api/v1/crm/sample-drafts/{drafts[1]['id']}/approve",
        json={"confirm_blocked": True, "confirm_reason": "人工核对后仍导出内部备份"},
    )
    stored = client.get("/api/v1/crm/sample-drafts").json()["items"]
    confirmed = next(item for item in stored if item["id"] == drafts[1]["id"])
    assert confirmed["status"] == "approved"
    assert "人工核对后仍导出内部备份" in (confirmed.get("confirm_reason") or "")


def test_cross_profile_write_is_rejected(client):
    first = _create_profile(client, "示例保温杯", "Vacuum bottle", "https://example-drinkware.test/", "Drinkware Export Desk")
    second = _create_profile(client, "示例箱包", "Travel backpack", "https://example-bags.test/", "Bags Export Desk")
    client.post(f"/api/v1/profiles/{first['id']}/activate")
    denied_customer = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Wrong Profile Buyer", "website": "https://wrong-profile.test", "profile_id": second["id"]},
    )
    assert denied_customer.status_code == 400
    customer = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Peak Drinkware Buyer", "website": "https://peak-drinkware.test"},
    ).json()
    denied_sample = client.post(
        "/api/v1/crm/samples",
        json={"customer_id": customer["id"], "sample_name": "Vacuum bottle 500ml", "profile_id": second["id"]},
    )
    assert denied_sample.status_code == 400
    listed = client.get("/api/v1/crm/customers").json()["items"]
    assert len(listed) == 1
    assert listed[0]["company_name"] == "Peak Drinkware Buyer"


def test_csv_formula_injection_is_escaped(client):
    _seed_baoyang(client)
    customer, _sample, drafts = _deliver_sample(client, "=CMD()", "Trail Bottle 750ml", email="+sales@example.test")
    assert customer["company_name"] == "=CMD()"
    client.post(f"/api/v1/crm/sample-drafts/{drafts[0]['id']}/approve", json={})
    text = client.get("/api/v1/crm/sample-drafts/export.csv").content.decode("utf-8-sig")
    assert "'=CMD()" in text
    assert "'+sales@example.test" in text
    assert "\n=CMD()" not in text


def test_sample_reassign_syncs_unapproved_drafts(client):
    _seed_baoyang(client)
    first, sample, drafts = _deliver_sample(client, "Harbor Retail", "Trail Bottle 750ml", email="buyer@harbor-retail.test")
    second = client.post(
        "/api/v1/crm/customers",
        json={"company_name": "Northwind Outdoor", "website": "https://northwind-outdoor.test", "email": "buying@northwind-outdoor.test"},
    ).json()
    client.post(f"/api/v1/crm/sample-drafts/{drafts[0]['id']}/approve", json={})
    patched = client.patch(
        f"/api/v1/crm/samples/{sample['id']}",
        json={"customer_id": second["id"], "sample_name": "Trail Bottle 1L"},
    )
    assert patched.status_code == 200, patched.text
    refreshed = client.get("/api/v1/crm/samples").json()["drafts"]
    approved = next(item for item in refreshed if item["id"] == drafts[0]["id"])
    pending = next(item for item in refreshed if item["id"] == drafts[1]["id"])
    assert approved["status"] == "approved"
    assert approved["customer_id"] == first["id"]
    assert pending["customer_id"] == second["id"]
    assert pending["status"] == "needs_review"
    assert pending["email"] == "buying@northwind-outdoor.test"
    assert "Northwind Outdoor" in (pending.get("body_en") or "")
    assert "Trail Bottle 1L" in (pending.get("subject") or "") + (pending.get("body_en") or "")
    job = get_contract_job(int(pending["job_id"]))
    assert job is not None
    assert job["upstream_job_id"]
    assert job["step_stage"] == "review"
    source = get_contract_job(int(job["upstream_job_id"]))
    assert source is not None
    assert source["step_stage"] == "execute"
