"""B 线：询盘解读、EXW/FOB/CFR/CIF 核算、低毛利拦截、多档案与零自动发信。"""

from __future__ import annotations

from app.services.inquiries.costing import calculate_cost, day2_coach_inputs, spec_example_inputs
from app.services.inquiries.parser import parse_inquiry_rules, sample_inquiry_text
from app.services.jobs import list_events


SAMPLE_INQUIRY = """
Subject: RFQ for Vacuum bottle

Dear Sales Team,

We are North Peak Drinkware LLC, a wholesale importer based in the United States.
Please quote Vacuum bottle with the following requirements:
- Quantity: 800 pcs (please confirm your MOQ)
- Target price: USD 2.40 / pc FOB
- Preferred Incoterm: FOB
- Delivery: within 25 days after deposit
- Certification: please advise available test reports
- Packaging: export carton with buyer logo
- Payment: 100% OA 60 days
- Late delivery penalty: 1% per day

Please send your best offer.

Best regards,
Alex Chen
Purchasing Manager
North Peak Drinkware LLC
alex.chen@northpeak-buyer.test
United States
"""


def _seed(client):
    response = client.post("/api/v1/profiles/import-seed/baoyang", json={"overwrite": True})
    assert response.status_code == 200, response.text
    return response.json()["profile"]["id"]


def _tumbler(client):
    created = client.post(
        "/api/v1/profiles",
        json={
            "name": "示例保温杯",
            "company_name": "Example Drinkware Co.",
            "website": "https://example-drinkware.test/",
            "sender_signature": "Drinkware Export Desk",
            "moq": "1000 pcs",
            "lead_time": "20-25 days",
            "trade_terms": "FOB",
            "product_lines": [{"name": "Vacuum bottle", "zh": "保温杯"}],
            "extra": {"conflict_needles": ["UNCONFIRMED-LID"]},
        },
    )
    assert created.status_code == 200, created.text
    profile = created.json()
    client.post(f"/api/v1/profiles/{profile['id']}/activate")
    return profile


def _cost_settings(**overrides):
    data = spec_example_inputs()
    data.update(overrides)
    return data


def test_cost_calc_matches_spec_and_day2_fob():
    day2 = calculate_cost(day2_coach_inputs())
    assert day2["quoted_usd"]["FOB"] == 3.11
    assert round(day2["prices_exact_usd"]["FOB"], 2) == 3.11

    spec = calculate_cost(spec_example_inputs())
    assert spec["cost_base_cny"]["exw"] == 52
    assert spec["cost_base_cny"]["fob"] == 57
    assert spec["quoted_usd"] == {"EXW": 8.54, "FOB": 9.36, "CFR": 10.16, "CIF": 10.20}
    assert spec["breakeven_usd"] == {"EXW": 7.43, "FOB": 8.14, "CFR": 8.94, "CIF": 8.97}
    assert spec["order"]["profit_cny"] == 8520
    assert round(spec["order"]["profit_usd"], 2) == 1217.14
    assert round(spec["order"]["sales_margin"] * 100, 2) == 13.00
    assert round(spec["order"]["markup_rate"] * 100, 2) == 14.95
    assert spec["below_margin_floor"] is True


def test_cost_calc_tax_rebate_and_reverse_margin():
    inputs = spec_example_inputs()
    inputs.update(
        {
            "include_tax_rebate": True,
            "purchase_includes_vat": True,
            "vat_rate": 0.13,
            "tax_rebate_rate": 0.13,
            "buyer_target_price_usd": 8.00,
            "quote_term": "FOB",
            "min_margin_rate": 0.15,
        }
    )
    result = calculate_cost(inputs)
    assert result["purchase"]["rebate_unit_cny"] > 0
    assert result["cost_base_cny"]["fob"] < 57
    assert result["reverse"]["target_price_usd"] == 8.00
    assert result["reverse"]["sales_margin"] < 0.15
    assert result["below_margin_floor"] is True


def test_moq_parser_uses_range_upper_bound_not_first_digit():
    from app.services.inquiries.settings import parse_moq_number

    assert parse_moq_number("1000 pcs") == 1000
    assert parse_moq_number("按商品不同：阿里展示 1–100 pieces 不等") == 100
    assert parse_moq_number("1-100") == 100


def test_inquiry_parse_extracts_fields_and_risks():
    parsed = parse_inquiry_rules(SAMPLE_INQUIRY, {"moq": "1000 pcs", "product_lines": [{"name": "Vacuum bottle"}]})
    assert parsed["buyer_email"] == "alex.chen@northpeak-buyer.test"
    assert "North Peak" in (parsed["buyer_company"] or "")
    assert parsed["buyer_country"] == "United States"
    assert parsed["quantity"] == 800
    assert parsed["target_price_usd"] == 2.40
    assert parsed["incoterm"] == "FOB"
    from app.services.inquiries.parser import compare_moq, detect_risks, missing_fields

    parsed["risks"] = detect_risks(SAMPLE_INQUIRY, parsed, {"moq": "1000 pcs"})
    parsed["missing_fields"] = missing_fields(parsed)
    codes = {item["code"] for item in parsed["risks"]}
    assert "oa_credit" in codes
    assert "penalty_clause" in codes
    assert compare_moq(parsed["quantity"], {"moq": "1000 pcs"})["below_moq"] is True


def test_parse_generate_review_gate_and_no_send(client):
    profile = _tumbler(client)
    saved = client.put("/api/v1/inquiries/settings", json={"settings": _cost_settings(min_margin_rate=0.10)})
    assert saved.status_code == 200, saved.text

    parsed = client.post("/api/v1/inquiries/parse", json={"text": SAMPLE_INQUIRY})
    assert parsed.status_code == 200, parsed.text
    body = parsed.json()
    assert body["auto_send"] is False
    assert body["parsed"]["parse_label"] == "规则解读"
    inquiry_id = body["inquiry"]["id"]
    run_id = body["workflow_run_id"]

    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"inquiry_id": inquiry_id, "inputs": _cost_settings(min_margin_rate=0.10, buyer_target_price_usd=None)},
    )
    assert generated.status_code == 200, generated.text
    payload = generated.json()
    draft = payload["draft"]
    assert draft["requires_human_gate"] is True
    assert draft["status"] == "needs_review"
    assert draft["auto_send"] is False
    assert payload["auto_send"] is False
    assert draft["review_result"]["review_label"] in {"规则初审", "AI 模型初审"}
    assert float(draft["quote"]["quantity"]) == float(draft["calc"]["inputs"]["quantity"])
    assert round(float(draft["quote"]["unit_price_usd"]) * float(draft["quote"]["quantity"]), 2) == float(draft["quote"]["total_usd"])
    quote_blob = str(draft["quote"]) + (draft.get("reply_body_en") or "")
    assert "baoyangpools.com" not in quote_blob.lower()
    assert "pool" not in quote_blob.lower()
    assert "Vacuum bottle" in quote_blob or "vacuum bottle" in quote_blob.lower()
    assert "Drinkware Export Desk" in (draft.get("reply_body_en") or "")

    jobs = client.get(f"/api/v1/job-events?workflow_run_id={run_id}").json()["items"]
    assert jobs
    stages = []
    listed = payload["jobs"]
    assert [job["step_stage"] for job in listed] == ["intake", "plan", "execute", "review", "deliver"]
    assert all(job["requires_human_gate"] is True for job in listed)
    assert listed[0]["upstream_job_id"] is None
    for prev, current in zip(listed, listed[1:]):
        assert current["upstream_job_id"] == prev["id"]
        stages.append(current["step_stage"])
    assert listed[3]["status"] == "needs_review"
    assert listed[4]["status"] == "needs_review"
    events = list_events(workflow_run_id=run_id)
    assert events

    blocked_html = client.get(f"/api/v1/inquiries/quotes/{draft['id']}/export.html")
    assert blocked_html.status_code == 400
    internal_html = client.get(f"/api/v1/inquiries/quotes/{draft['id']}/export.html?internal=true")
    assert internal_html.status_code == 200
    assert "QUOTATION" in internal_html.text
    html = blocked_html

    spec = client.get("/openapi.json").json()
    joined = " ".join(p for p in spec.get("paths", {}) if p != "/api/v1/settings/sender-email")
    for forbidden in ("/send", "smtp", "sendmail", "send-email"):
        assert forbidden not in joined.lower()
    assert "/api/v1/inquiries/quotes/generate" in spec.get("paths", {})


def test_low_margin_block_requires_second_confirm(client):
    _tumbler(client)
    client.put("/api/v1/inquiries/settings", json={"settings": _cost_settings(min_margin_rate=0.15)})
    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"text": SAMPLE_INQUIRY, "inputs": _cost_settings(min_margin_rate=0.15)},
    )
    assert generated.status_code == 200, generated.text
    draft = generated.json()["draft"]
    assert draft["calc"]["below_margin_floor"] is True
    assert draft["review_result"]["decision"] == "block"
    assert any(flag["code"] == "low_margin" for flag in draft["review_result"]["flags"])

    denied = client.post(f"/api/v1/inquiries/quotes/{draft['id']}/approve", json={})
    assert denied.status_code == 400
    missing_reason = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/approve",
        json={"confirm_blocked": True, "confirm_reason": ""},
    )
    assert missing_reason.status_code == 400
    approved = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/approve",
        json={"confirm_blocked": True, "confirm_reason": "客户长期合作，本单作为试样特批"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["auto_send"] is False
    dash = client.get("/api/v1/dashboard").json()
    assert dash["compliance"]["auto_send"] is False


def test_conflict_needles_and_promise_block(client):
    _tumbler(client)
    client.put("/api/v1/inquiries/settings", json={"settings": _cost_settings(min_margin_rate=0.05)})
    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"text": SAMPLE_INQUIRY, "inputs": _cost_settings(min_margin_rate=0.05)},
    )
    draft_id = generated.json()["draft"]["id"]
    saved = client.post(
        f"/api/v1/inquiries/quotes/{draft_id}/save",
        json={
            "reply_body_en": "Lead time guaranteed. We offer unconditional refund. Lid type UNCONFIRMED-LID.",
        },
    )
    assert saved.status_code == 200, saved.text
    review = saved.json()["review_result"]
    codes = {flag["code"] for flag in review["flags"]}
    assert "profile_unconfirmed" in codes
    assert "lead_time_guarantee" in codes
    assert "unconditional_refund" in codes
    assert review["decision"] == "block"


def test_multi_profile_cost_settings_are_isolated(client):
    baoyang_id = _seed(client)
    tumbler = _tumbler(client)
    client.post(f"/api/v1/profiles/{baoyang_id}/activate")
    first = client.put(
        "/api/v1/inquiries/settings",
        json={"profile_id": baoyang_id, "settings": {"purchase_unit_price_cny": 41, "tax_rebate_rate": 0.13, "min_margin_rate": 0.18}},
    )
    assert first.status_code == 200, first.text
    second = client.put(
        "/api/v1/inquiries/settings",
        json={"profile_id": tumbler["id"], "settings": {"purchase_unit_price_cny": 22, "tax_rebate_rate": 0.09, "min_margin_rate": 0.12}},
    )
    assert second.status_code == 200, second.text
    a = client.get(f"/api/v1/inquiries/settings?profile_id={baoyang_id}").json()
    b = client.get(f"/api/v1/inquiries/settings?profile_id={tumbler['id']}").json()
    assert a["purchase_unit_price_cny"] == 41
    assert b["purchase_unit_price_cny"] == 22
    assert a["min_margin_rate"] == 0.18
    assert b["tax_rebate_rate"] == 0.09
    sample = client.get(f"/api/v1/inquiries/sample?profile_id={tumbler['id']}").json()["text"]
    assert "Vacuum bottle" in sample
    assert "baoyang" not in sample.lower()
    overview = client.get(f"/api/v1/inquiries/overview?profile_id={tumbler['id']}").json()
    assert overview["auto_send"] is False
    assert overview["profile"]["name"] == "示例保温杯"


def test_mode_b_parse_and_review_fallback(client, monkeypatch):
    _tumbler(client)
    client.put("/api/v1/settings", json={"ai_mode": "B", "api_key": "test-inquiry-key"})
    client.put("/api/v1/inquiries/settings", json={"settings": _cost_settings(min_margin_rate=0.05)})

    def fake_complete(prompt: str):
        if "独立初审" in prompt:
            return {"decision": "flag", "flags": [], "summary": "模型认为仍须人工确认"}
        return {
            "buyer_company": "North Peak Drinkware LLC",
            "buyer_country": "United States",
            "buyer_email": "alex.chen@northpeak-buyer.test",
            "product": "Vacuum bottle",
            "quantity": 800,
            "target_price_usd": 2.4,
            "incoterm": "FOB",
            "lead_time": "25 days",
        }

    monkeypatch.setattr("app.services.inquiries.parser.complete_json", fake_complete)
    monkeypatch.setattr("app.services.inquiries.parser.llm_available", lambda: True)
    monkeypatch.setattr("app.services.inquiries.review.complete_json", fake_complete)
    monkeypatch.setattr("app.services.inquiries.review.llm_available", lambda: True)
    parsed = client.post("/api/v1/inquiries/parse", json={"text": SAMPLE_INQUIRY})
    assert parsed.status_code == 200, parsed.text
    assert parsed.json()["parsed"]["parse_label"] == "AI 模型解读"
    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"inquiry_id": parsed.json()["inquiry"]["id"], "inputs": _cost_settings(min_margin_rate=0.05)},
    )
    assert generated.status_code == 200, generated.text
    assert generated.json()["draft"]["review_result"]["review_label"] == "AI 模型初审"


def _ready_draft(client, **settings):
    _tumbler(client)
    payload = _cost_settings(min_margin_rate=0.05, **settings)
    client.put("/api/v1/inquiries/settings", json={"settings": payload})
    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"text": SAMPLE_INQUIRY, "inputs": payload},
    )
    assert generated.status_code == 200, generated.text
    return generated.json()["draft"]


def test_approved_edit_returns_to_review_and_rejected_cannot_approve(client):
    draft = _ready_draft(client)
    approved = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/approve",
        json={"confirm_blocked": True, "confirm_reason": "试样特批"} if draft["review_result"]["decision"] == "block" else {},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    public_csv = client.get(f"/api/v1/inquiries/quotes/{draft['id']}/export.csv")
    assert public_csv.status_code == 200

    edited = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/save",
        json={
            "reply_body_en": "Lead time guaranteed. Unconditional refund.",
            "unit_price_usd": 0.5,
        },
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["status"] == "needs_review"
    assert body["confirm_reason"] in {None, ""}
    assert body["review_result"]["decision"] == "block"
    assert float(body["quote"]["unit_price_usd"]) == 0.5
    jobs = client.get(f"/api/v1/inquiries/quotes/{draft['id']}").json()
    assert jobs["status"] == "needs_review"
    run_id = body["workflow_run_id"]
    events = list_events(workflow_run_id=run_id)
    assert any(item.get("event_type") == "reopened_for_review" for item in events)
    from app.services.jobs import get_contract_job
    from app.db import get_conn

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, status, step_stage FROM ai_jobs WHERE workflow_run_id = ? AND step_stage IN ('review', 'deliver')",
            (run_id,),
        ).fetchall()
    assert rows
    assert all(row["status"] == "needs_review" for row in rows)
    assert all(get_contract_job(int(row["id"]))["requires_human_gate"] is True for row in rows)
    denied_export = client.get(f"/api/v1/inquiries/quotes/{draft['id']}/export.html")
    assert denied_export.status_code == 400

    blocked_approve = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/approve",
        json={"reply_body_en": "Lead time guaranteed. Unconditional refund.", "unit_price_usd": 0.5},
    )
    assert blocked_approve.status_code == 400
    still = client.get(f"/api/v1/inquiries/quotes/{draft['id']}").json()
    assert still["status"] == "needs_review"

    rejected_src = _ready_draft(client)
    rejected = client.post(f"/api/v1/inquiries/quotes/{rejected_src['id']}/reject")
    assert rejected.status_code == 200
    cannot = client.post(f"/api/v1/inquiries/quotes/{rejected_src['id']}/approve", json={})
    assert cannot.status_code == 400
    reopened = client.post(
        f"/api/v1/inquiries/quotes/{rejected_src['id']}/save",
        json={"reply_body_en": rejected_src.get("reply_body_en") or "Please review the draft quotation."},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "needs_review"
    direct = client.post(f"/api/v1/inquiries/quotes/{rejected_src['id']}/approve", json={})
    if reopened.json()["review_result"]["decision"] == "block":
        assert direct.status_code == 400
    else:
        assert direct.status_code == 200


def test_approve_with_blocked_edit_does_not_persist(client):
    draft = _ready_draft(client)
    original_body = draft.get("reply_body_en")
    approved = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/approve",
        json={"confirm_blocked": True, "confirm_reason": "试样特批"} if draft["review_result"]["decision"] == "block" else {},
    )
    assert approved.status_code == 200, approved.text
    failed = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/approve",
        json={"reply_body_en": "Lead time guaranteed. Unconditional refund.", "unit_price_usd": 0.5},
    )
    assert failed.status_code == 400
    current = client.get(f"/api/v1/inquiries/quotes/{draft['id']}").json()
    assert current["status"] == "approved"
    assert current.get("reply_body_en") == original_body
    assert float(current["quote"]["unit_price_usd"]) != 0.5


def test_export_gates_csv_injection_and_baoyang_seller(client):
    from app.services.inquiries.quotes import csv_safe_cell, quote_csv

    from app.services.export import safe_cell

    assert csv_safe_cell("=1+1") == "'=1+1"
    assert csv_safe_cell("+cmd") == "'+cmd"
    assert csv_safe_cell("-2") == "'-2"
    assert csv_safe_cell("@SUM(A1)") == "'@SUM(A1)"
    assert csv_safe_cell("\tTAB") == "'\tTAB"
    assert csv_safe_cell("\rCR") == "'\rCR"
    for sample in ("=1+1", "＝1+1", "  @SUM(A1)", "\tTAB"):
        assert csv_safe_cell(sample) == safe_cell(sample)
    escaped = quote_csv({"seller": "=HYPERLINK(\"http://evil\")", "buyer": "Buyer"})
    assert "'=HYPERLINK" in escaped

    pid = _seed(client)
    client.put(
        "/api/v1/inquiries/settings",
        json={"profile_id": pid, "settings": _cost_settings(min_margin_rate=0.15)},
    )
    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"profile_id": pid, "text": SAMPLE_INQUIRY, "inputs": _cost_settings(min_margin_rate=0.15)},
    )
    assert generated.status_code == 200, generated.text
    draft = generated.json()["draft"]
    assert "Linyi Baoyang Plastic Co., Ltd." not in str(draft["quote"].get("seller") or "")
    assert "官网" not in (draft.get("reply_body_en") or "")
    public_html = client.get(f"/api/v1/inquiries/quotes/{draft['id']}/export.html")
    assert public_html.status_code == 400
    internal = client.get(f"/api/v1/inquiries/quotes/{draft['id']}/export.html?internal=true")
    assert internal.status_code == 200
    assert "已拦截" in internal.text or "未审核" in internal.text
    assert "Linyi Baoyang Plastic Co., Ltd." not in internal.text


def test_schema_version_does_not_downgrade(client):
    from app.db import connect, init_db
    from app.services.profiles import get_profile

    created = client.post("/api/v1/profiles", json={"name": "版本保留档案", "company_name": "Keep Co."})
    assert created.status_code == 200
    profile_id = created.json()["id"]
    conn = connect()
    conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', '4')")
    conn.commit()
    conn.close()
    init_db()
    conn = connect()
    version = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()["value"]
    conn.close()
    assert int(version) >= 4
    kept = get_profile(profile_id)
    assert kept is not None
    assert kept["name"] == "版本保留档案"


def test_cross_profile_ids_are_rejected(client):
    tumbler = _tumbler(client)
    client.put("/api/v1/inquiries/settings", json={"settings": _cost_settings(min_margin_rate=0.05)})
    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"text": SAMPLE_INQUIRY, "inputs": _cost_settings(min_margin_rate=0.05)},
    )
    draft_id = generated.json()["draft"]["id"]
    inquiry_id = generated.json()["inquiry"]["id"]
    other = client.post(
        "/api/v1/profiles",
        json={"name": "另一家企业", "company_name": "Other Co.", "product_lines": [{"name": "Other item"}]},
    ).json()
    client.post(f"/api/v1/profiles/{other['id']}/activate")
    assert client.get(f"/api/v1/inquiries/quotes/{draft_id}").status_code == 404
    assert client.post(f"/api/v1/inquiries/quotes/{draft_id}/save", json={"reply_subject": "x"}).status_code == 404
    assert client.post(f"/api/v1/inquiries/quotes/{draft_id}/approve", json={}).status_code == 404
    assert client.post(f"/api/v1/inquiries/quotes/{draft_id}/reject").status_code == 404
    assert client.get(f"/api/v1/inquiries/quotes/{draft_id}/export.csv").status_code == 404
    stolen = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"inquiry_id": inquiry_id, "inputs": _cost_settings(min_margin_rate=0.05)},
    )
    assert stolen.status_code in {400, 404}
    client.post(f"/api/v1/profiles/{tumbler['id']}/activate")


def test_parser_payment_and_manual_price_flags(client):
    parsed = parse_inquiry_rules(SAMPLE_INQUIRY, {"product_lines": [{"name": "Vacuum bottle"}]})
    assert "25 days" in (parsed.get("lead_time") or "")
    assert "OA" in (parsed.get("payment_terms") or "")
    assert "Delivery" not in (parsed.get("payment_terms") or "")
    assert not str(parsed.get("certifications") or "").lower().startswith("certification")
    assert not str(parsed.get("packaging") or "").lower().startswith("packaging")

    draft = _ready_draft(client)
    saved = client.post(
        f"/api/v1/inquiries/quotes/{draft['id']}/save",
        json={"unit_price_usd": 0.5, "incoterm": "CIF"},
    )
    assert saved.status_code == 200, saved.text
    calc = saved.json()["calc"]
    assert calc["quote_term"] == "CIF"
    assert calc["below_breakeven"] is True


def test_generate_without_parse_keeps_inquiry_quantity(client):
    _tumbler(client)
    settings = _cost_settings(min_margin_rate=0.05, quantity=1000)
    client.put("/api/v1/inquiries/settings", json={"settings": settings})
    generated = client.post(
        "/api/v1/inquiries/quotes/generate",
        json={"text": SAMPLE_INQUIRY, "inputs": {"min_margin_rate": 0.05}},
    )
    assert generated.status_code == 200, generated.text
    draft = generated.json()["draft"]
    assert float(draft["quote"]["quantity"]) == 800


def test_calculate_api_day2_and_sample_text(client):
    _tumbler(client)
    calc = client.post("/api/v1/inquiries/cost/calculate", json={"inputs": day2_coach_inputs()})
    assert calc.status_code == 200, calc.text
    assert calc.json()["quoted_usd"]["FOB"] == 3.11
    sample = sample_inquiry_text({"product_lines": [{"name": "Vacuum bottle"}], "moq": "1000"})
    assert "Vacuum bottle" in sample
    assert "100% OA" in sample


def _approved_draft(client):
    draft = _ready_draft(client)
    body = {"confirm_blocked": True, "confirm_reason": "试样特批"} if draft["review_result"]["decision"] == "block" else {}
    ok = client.post(f"/api/v1/inquiries/quotes/{draft['id']}/approve", json=body)
    assert ok.status_code == 200, ok.text
    return draft["id"]


def test_approved_draft_approve_with_plain_edits_rejected(client):
    did = _approved_draft(client)
    before = client.get(f"/api/v1/inquiries/quotes/{did}").json()
    for edit in ({"notes": "改后备注"}, {"reply_subject": "New subject"}, {"moq": "99999 pcs"}, {"reply_body_zh": "改后中文正文"}):
        r = client.post(f"/api/v1/inquiries/quotes/{did}/approve", json=edit)
        assert r.status_code == 400, r.text
    after = client.get(f"/api/v1/inquiries/quotes/{did}").json()
    assert after["status"] == "approved"
    for key in ("reply_subject", "reply_body_en", "reply_body_zh", "quote", "review_result"):
        assert after[key] == before[key]


def test_approved_draft_approve_with_low_price_confirm_rejected_exports_unchanged(client):
    did = _approved_draft(client)
    before = client.get(f"/api/v1/inquiries/quotes/{did}").json()
    r = client.post(
        f"/api/v1/inquiries/quotes/{did}/approve",
        json={"unit_price_usd": 0.1, "confirm_blocked": True, "confirm_reason": "特批", "notes": "SNEAKY-NOTE"},
    )
    assert r.status_code == 400, r.text
    after = client.get(f"/api/v1/inquiries/quotes/{did}").json()
    assert after["status"] == "approved"
    assert after["quote"] == before["quote"]
    html = client.get(f"/api/v1/inquiries/quotes/{did}/export.html")
    csv = client.get(f"/api/v1/inquiries/quotes/{did}/export.csv")
    assert html.status_code == 200 and csv.status_code == 200
    assert "SNEAKY-NOTE" not in html.text and "SNEAKY-NOTE" not in csv.text
    assert "0.1," not in csv.text and float(after["quote"]["unit_price_usd"]) != 0.1
