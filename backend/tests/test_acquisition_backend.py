"""获客后端：仅搜集、默认上限、检索计划、城市坐标、网格覆盖、采购信号与 gosom 状态。"""

from __future__ import annotations

from app.services.pipeline import runner, search
from app.services.pipeline.scoring import extract_purchase_signals, research_and_score


HTML_HOME = """
<html><head><title>Blue Wave Wholesale Pools</title>
<meta name="description" content="Wholesale distributor of inflatable pool and outdoor products."></head>
<body><p>We are a wholesale distributor of inflatable pool toys for retailers. Request a quote from our catalog.</p>
<a href="mailto:sales@buyer-example.test">sales</a></body></html>
"""


def fake_fetch(url: str) -> dict:
    if url.rstrip("/").endswith("robots.txt"):
        return {"url": url, "status_code": 404, "html": "not found"}
    return {"url": url, "status_code": 200, "html": HTML_HOME}


def _profile(client):
    created = client.post(
        "/api/v1/profiles",
        json={
            "name": "泳池配件",
            "keywords": {"en": ["inflatable pool"]},
            "target_markets": [{"market": "United States"}],
        },
    )
    assert created.status_code == 200, created.text
    return created.json()


def test_collect_only_skips_clean_score_and_drafts(client, monkeypatch):
    queries: list[str] = []

    def fake_search(query: str, limit: int = 20):
        queries.append(query)
        return [
            {
                "company_name": "Found Buyer",
                "website": "https://found-buyer.example.test/",
                "domain": "found-buyer.example.test",
                "source_type": "public_search",
                "source_name": "DuckDuckGo HTML",
            }
        ]

    monkeypatch.setattr(runner, "search_public_web", fake_search)
    monkeypatch.setattr(runner, "fetch_url", fake_fetch)
    prof = _profile(client)
    res = client.post(
        "/api/v1/pipeline/run",
        json={
            "profile_id": prof["id"],
            "keywords": ["inflatable pool"],
            "countries": ["United States"],
            "channel": "duckduckgo",
            "collect_only": True,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["auto_send"] is False
    assert body["run"]["status"] == "collected"
    leads = client.get("/api/v1/leads", params={"profile_id": prof["id"], "run_id": "all"}).json()["items"]
    assert leads
    assert all(not lead.get("drafts") for lead in leads)
    assert all(lead.get("score") in (None, "") for lead in leads)
    assert all((lead.get("last_completed_stage") or "intake") in {"", "intake"} for lead in leads)
    assert all(lead.get("matched_keyword") == "inflatable pool" for lead in leads)


def test_default_limit_is_20_and_override_clamps(client, monkeypatch):
    seen: list[int] = []

    def fake_search(query: str, limit: int = 8):
        seen.append(int(limit))
        return []

    monkeypatch.setattr(runner, "search_public_web", fake_search)
    prof = _profile(client)
    default_run = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["pool"],
            "channel": "duckduckgo",
        },
    )
    assert default_run.status_code == 200, default_run.text
    assert seen == [20]

    seen.clear()
    high = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["pool float"],
            "channel": "duckduckgo",
            "limit_per_keyword": 999,
        },
    )
    assert high.status_code == 200, high.text
    assert seen == [50]

    seen.clear()
    low = client.post(
        "/api/v1/pipeline/run",
        json={
            "profile_id": prof["id"],
            "keywords": ["lounge"],
            "channel": "duckduckgo",
            "collect_only": True,
            "limit_per_keyword": 0,
        },
    )
    assert low.status_code == 200, low.text
    assert seen == [1]
    assert runner.clamp_limit_per_keyword(None) == 20
    assert runner.intake_from_keywords.__defaults__[0] == 20


def test_search_plan_requests_match_helper_and_unknown_channel_400(client):
    prof = _profile(client)
    payload = {
        "profile_id": prof["id"],
        "keywords": ["pool", "float"],
        "keyword_mode": "separate",
        "countries": ["United States"],
        "cities": ["Los Angeles"],
        "channels": ["duckduckgo"],
        "limit_per_keyword": 20,
        "grid_coverage": False,
    }
    plan = client.post("/api/v1/pipeline/search-plan", json=payload)
    assert plan.status_code == 200, plan.text
    body = plan.json()
    helper = runner.plan_intake_calls(
        prof,
        keywords_override=["pool", "float"],
        countries=["United States"],
        cities=["Los Angeles"],
        channels=["duckduckgo"],
        keyword_mode="separate",
        limit_per_keyword=20,
        grid_coverage=False,
    )
    assert body["requests"] == helper["requests"] == 2
    assert body["max_results"] == helper["max_results"]
    assert body["auto_send"] is False
    assert body["limit_per_keyword"] == 20
    assert body["channels"][0]["id"] == "duckduckgo"
    assert "gosom" in body and {"ready", "path_label", "install_hint"} <= set(body["gosom"])

    grid_plan = client.post("/api/v1/pipeline/search-plan", json={**payload, "grid_coverage": True})
    assert grid_plan.status_code == 200, grid_plan.text
    grid_body = grid_plan.json()
    grid_helper = runner.plan_intake_calls(
        prof,
        keywords_override=["pool", "float"],
        countries=["United States"],
        cities=["Los Angeles"],
        channels=["duckduckgo"],
        limit_per_keyword=20,
        grid_coverage=True,
    )
    assert grid_body["requests"] == grid_helper["requests"] == 8
    assert grid_body["grid"]["cap"] == 4
    assert grid_body["grid"]["cities"][0]["subqueries"] == 4

    unknown = client.post(
        "/api/v1/pipeline/search-plan",
        json={"keywords": ["pool"], "channels": ["not-a-real-channel"]},
    )
    assert unknown.status_code == 400
    assert "未知" in str(unknown.json().get("detail") or "")


def test_city_coordinates_change_overpass_query():
    around = search.build_overpass_ql("pool", country="United States", city="Los Angeles")
    assert "around:25000,34.052200,-118.243700" in around
    assert "area.searchArea" not in around
    fallback = search.build_overpass_ql("pool", country="United States", city="Unknownville")
    assert 'area["name:en"="United States"]' in fallback
    assert "around:" not in fallback


def test_grid_on_produces_four_subqueries_and_is_capped(client, monkeypatch):
    captured: list[str] = []

    def fake_search(query: str, limit: int = 20):
        captured.append(query)
        return []

    monkeypatch.setattr(runner, "search_public_web", fake_search)
    prof = _profile(client)
    res = client.post(
        "/api/v1/pipeline/step/collect",
        json={
            "profile_id": prof["id"],
            "keywords": ["pool"],
            "countries": ["United States"],
            "cities": ["Los Angeles"],
            "channel": "duckduckgo",
            "grid_coverage": True,
        },
    )
    assert res.status_code == 200, res.text
    assert len(captured) == 4
    assert all("Los Angeles" in q for q in captured)
    assert {"NW", "NE", "SW", "SE"} <= {token for q in captured for token in q.split()}
    body = res.json()
    assert body["stats"]["grid"]["cap"] == 4
    assert body["stats"]["grid"]["cities"][0]["subqueries"] == 4
    slots = search.city_grid_subqueries("Los Angeles", grid_coverage=True)
    assert len(slots) == 4
    assert search.GRID_SUBQUERY_CAP == 4
    small = search.city_grid_subqueries("Cologne", grid_coverage=True)
    assert len(small) == 1


def test_purchase_signals_are_deterministic_without_llm(client, monkeypatch):
    text = "Wholesale distributor of OEM goods. Request a quote from our catalog. Authorized dealer locations."
    first = extract_purchase_signals(text)
    second = extract_purchase_signals(text)
    assert first == second
    labels, score = first
    assert labels
    assert any("wholesale" in item for item in labels)
    assert 0 < score <= 100

    page = {
        "url": "https://buyer-example.test/",
        "title": "Blue Wave Wholesale Pools",
        "description": "Wholesale distributor of inflatable pool and outdoor products.",
        "excerpt": "We are a wholesale distributor. Request a quote.",
        "text": text,
    }
    scored = research_and_score({"company_name": "Blue Wave"}, {"keywords": {"en": ["pool"]}}, page)
    assert scored["purchase_signals"] == labels or scored["purchase_signals"]
    assert scored["purchase_signal_score"] > 0
    assert scored["tier"] in {"A", "B", "C"}

    monkeypatch.setattr(runner, "fetch_url", fake_fetch)
    prof = _profile(client)
    imported = client.post(
        "/api/v1/pipeline/import",
        json={"profile_id": prof["id"], "urls": ["https://buyer-example.test/"]},
    )
    assert imported.status_code == 200, imported.text
    lead_id = imported.json()["lead_ids"][0]
    research = client.post("/api/v1/pipeline/step/research", json={"profile_id": prof["id"], "lead_ids": [lead_id]})
    assert research.status_code == 200, research.text
    lead = client.get(f"/api/v1/leads/{lead_id}").json()
    assert isinstance(lead.get("purchase_signals"), list)
    assert lead.get("purchase_signals")
    assert int(lead.get("purchase_signal_score") or 0) > 0
    assert lead.get("tier") in {"A", "B", "C", "excluded"}


def test_gosom_status_block_shape(client):
    cfg = client.get("/api/v1/settings/google-maps").json()
    assert set(cfg["gosom"]) >= {"ready", "path_label", "install_hint"}
    assert isinstance(cfg["gosom"]["ready"], bool)
    assert "google-maps-scraper" in cfg["gosom"]["install_hint"]
    assert "~/.local/bin" in cfg["gosom"]["install_hint"] or "~/go/bin" in cfg["gosom"]["install_hint"]
    home = str(__import__("pathlib").Path.home())
    assert home not in str(cfg["gosom"].get("path_label") or "")
    channels = client.get("/api/v1/channels").json()
    assert set(channels["gosom"]) >= {"ready", "path_label", "install_hint"}
    maps = next(item for item in channels["items"] if item["id"] == "google_maps")
    assert set(maps["gosom"]) >= {"ready", "path_label", "install_hint"}
    assert channels["rpa_enabled"] is False
