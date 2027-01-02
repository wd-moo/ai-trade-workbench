"""海关/名录导入默认进入线索池，以及找相似买家接口。全部离线，不调用大模型。"""

from __future__ import annotations

from app.services.pipeline import llm as llm_mod
from app.services.pipeline import similar_buyers as similar_mod


def _activate_profile(client, name: str = "相似买家测试画像", product: str = "Inflatable Pool") -> dict:
    for item in client.get("/api/v1/profiles").json()["items"]:
        client.delete(f"/api/v1/profiles/{item['id']}")
    prof = client.post(
        "/api/v1/profiles",
        json={"name": name, "target_product": product, "product_lines": [{"name": product}]},
    ).json()
    client.post(f"/api/v1/profiles/{prof['id']}/activate")
    return prof


def test_customs_import_defaults_to_lead_pool_not_crm(client):
    prof = _activate_profile(client, name="海关默认线索池画像")
    res = client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": prof["id"],            "source_label": "2026-11",
            "rows": [
                {
                    "buyer_name": "Pacific Pool Supply LLC",
                    "hs_code": "9506.99",
                    "country": "United States",
                    "product_desc": "Inflatable Pool",
                    "website": "https://pacific-pool.example.test",
                    "amount_usd": "18000",
                }
            ],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["target"] == "lead_pool"
    assert body["auto_send"] is False
    assert body["created"] == 1
    assert len(body["lead_ids"]) == 1
    assert body["customer_ids"] == []

    customers = client.get("/api/v1/crm/customers").json()["items"]
    assert customers == []
    leads = client.get("/api/v1/leads", params={"profile_id": prof["id"]}).json()["items"]
    assert len(leads) == 1
    assert leads[0]["company_name"] == "Pacific Pool Supply LLC"
    assert leads[0]["acquisition_channel"] == "customs_import"
    assert "海关提单导入" in (leads[0].get("notes") or "")


def test_customer_directory_defaults_to_lead_pool(client):
    prof = _activate_profile(client, name="展会名录默认线索池画像")
    res = client.post(
        "/api/v1/crm/import/customers",
        json={
            "profile_id": prof["id"],
            "source_label": "2026 秋交会",
            "rows": [
                {
                    "company_name": "EuroGarden Handels GmbH",
                    "website": "https://eurogarden.example.test",
                    "country": "Germany",
                    "email": "hans@eurogarden.example.test",
                }
            ],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["target"] == "lead_pool"
    assert body["auto_send"] is False
    assert len(body["lead_ids"]) == 1
    assert client.get("/api/v1/crm/customers").json()["items"] == []
    lead = client.get(f"/api/v1/leads/{body['lead_ids'][0]}").json()
    assert lead["acquisition_channel"] == "customer_import"
    assert "展会名录导入" in (lead.get("notes") or "")


def test_target_crm_still_creates_customers(client):
    prof = _activate_profile(client, name="显式写入客户库画像")
    res = client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": prof["id"],
            "target": "crm",
            "rows": [
                {
                    "buyer_name": "Nordic Leisure Supply GmbH",
                    "hs_code": "9506.99",
                    "website": "https://nordic-leisure.example.test",
                    "country": "Germany",
                }
            ],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["target"] == "crm"
    assert len(body["customer_ids"]) == 1
    customers = client.get("/api/v1/crm/customers").json()["items"]
    assert len(customers) == 1
    assert customers[0]["company_name"] == "Nordic Leisure Supply GmbH"


def test_direct_import_true_wins_over_lead_pool_target(client):
    prof = _activate_profile(client, name="direct_import 覆盖画像")
    res = client.post(
        "/api/v1/crm/import/customers",
        json={
            "profile_id": prof["id"],
            "target": "lead_pool",
            "into_lead_pool": True,
            "direct_import": True,
            "rows": [{"company_name": "Alpine Klima AG", "website": "https://alpine-klima.example.test", "country": "Switzerland"}],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["direct_import"] is True
    assert body["target"] == "crm"
    assert len(body["customer_ids"]) == 1
    assert client.get("/api/v1/crm/customers").json()["items"][0]["company_name"] == "Alpine Klima AG"


def test_into_lead_pool_query_and_body_parsing(client):
    prof = _activate_profile(client, name="into_lead_pool 解析画像")
    body_res = client.post(
        "/api/v1/crm/import/customers",
        json={
            "profile_id": prof["id"],
            "into_lead_pool": True,
            "rows": [{"company_name": "Body Pool Buyer", "website": "https://body-pool.example.test", "country": "France"}],
        },
    )
    assert body_res.status_code == 200, body_res.text
    assert body_res.json()["target"] == "lead_pool"
    assert client.get("/api/v1/crm/customers").json()["items"] == []

    query_res = client.post(
        "/api/v1/crm/import/customs",
        params={"into_lead_pool": "true", "profile_id": prof["id"]},
        json={
            "rows": [
                {
                    "buyer_name": "Query Pool Buyer",
                    "hs_code": "950699",
                    "website": "https://query-pool.example.test",
                    "country": "United States",
                }
            ]
        },
    )
    assert query_res.status_code == 200, query_res.text
    assert query_res.json()["target"] == "lead_pool"

    crm_query = client.post(
        "/api/v1/crm/import/customers",
        params={"into_lead_pool": "false", "profile_id": prof["id"]},
        json={"rows": [{"company_name": "Query CRM Buyer", "website": "https://query-crm.example.test", "country": "Italy"}]},
    )
    assert crm_query.status_code == 200, crm_query.text
    assert crm_query.json()["target"] == "crm"
    names = {c["company_name"] for c in client.get("/api/v1/crm/customers").json()["items"]}
    assert "Query CRM Buyer" in names


def test_unknown_import_target_returns_400(client):
    prof = _activate_profile(client, name="未知导入目标画像")
    res = client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": prof["id"],
            "target": "warehouse",
            "rows": [{"buyer_name": "Should Fail LLC", "hs_code": "950699"}],
        },
    )
    assert res.status_code == 400
    assert "lead_pool" in res.json()["detail"] or "crm" in res.json()["detail"]


def _seed_source_lead(client, prof: dict) -> dict:
    imported = client.post(
        "/api/v1/leads/import",
        json={
            "profile_id": prof["id"],
            "rows": [
                {
                    "company_name": "Pacific Pool Supply LLC",
                    "website": "https://pacific-pool.example.test",
                    "country": "United States",
                    "product_keywords": "Inflatable Pool",
                },
                {
                    "company_name": "Already In Pool Buyer",
                    "website": "https://already-in-pool.example.test",
                    "country": "United States",
                },
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    lead_id = imported.json()["lead_ids"][0]
    return client.get(f"/api/v1/leads/{lead_id}").json()


def test_similar_buyers_returns_candidates_and_filters(client, monkeypatch):
    prof = _activate_profile(client)
    source = _seed_source_lead(client, prof)
    llm_calls: list[str] = []

    def _boom(*_args, **_kwargs):
        llm_calls.append("called")
        raise AssertionError("找相似买家不得调用大模型")

    monkeypatch.setattr(llm_mod, "complete_json", _boom)
    monkeypatch.setattr(llm_mod, "llm_available", lambda: True)

    def _fake_web(query, limit=8, timeout=12.0):
        return [
            {
                "company_name": "Pacific Pool Supply LLC",
                "website": "https://pacific-pool.example.test/",
                "domain": "pacific-pool.example.test",
                "notes": "Inflatable Pool distributor United States",
            },
            {
                "company_name": "Already In Pool Buyer",
                "website": "https://already-in-pool.example.test/",
                "domain": "already-in-pool.example.test",
                "notes": "Inflatable Pool wholesale",
            },
            {
                "company_name": "Atlantic Pool Wholesale Inc",
                "website": "https://atlantic-pool.example.test/",
                "domain": "atlantic-pool.example.test",
                "country": "United States",
                "notes": "Inflatable Pool distributor wholesale United States",
            },
            {
                "company_name": "国内工厂",
                "website": "https://factory.example.cn/",
                "domain": "factory.example.cn",
                "country": "China",
                "notes": "Inflatable Pool",
            },
        ]

    monkeypatch.setattr(similar_mod, "search_public_web", _fake_web)
    monkeypatch.setattr(similar_mod, "search_google_maps_routed", lambda *a, **k: [])
    monkeypatch.setattr(similar_mod, "search_osm_overpass", lambda *a, **k: [])
    monkeypatch.setattr("app.services.pipeline.search.search_public_web", _fake_web)
    monkeypatch.setattr("app.services.pipeline.search.search_google_maps_routed", lambda *a, **k: [])
    monkeypatch.setattr("app.services.pipeline.search.search_osm_overpass", lambda *a, **k: [])

    res = client.post(
        f"/api/v1/leads/{source['id']}/similar-buyers",
        json={"profile_id": prof["id"], "channels": ["web_search"], "limit": 10, "import": False},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["auto_send"] is False
    assert body["requires_human_gate"] is True
    assert body["source_lead"]["id"] == source["id"]
    assert 2 <= len(body["queries"]) <= 4
    domains = {item["domain"] for item in body["items"]}
    assert "pacific-pool.example.test" not in domains
    assert "already-in-pool.example.test" not in domains
    assert "factory.example.cn" not in domains
    assert "atlantic-pool.example.test" in domains
    item = next(x for x in body["items"] if x["domain"] == "atlantic-pool.example.test")
    assert item["similarity_reason"]
    assert item["source_channel"] == "web_search"
    assert body["imported"] == []
    assert llm_calls == []
    assert client.get("/api/v1/crm/customers").json()["items"] == []


def test_similar_buyers_import_true_creates_leads_only(client, monkeypatch):
    prof = _activate_profile(client)
    source = _seed_source_lead(client, prof)
    fake_hits = lambda query, limit=8, timeout=12.0: [
        {
            "company_name": "Atlantic Pool Wholesale Inc",
            "website": "https://atlantic-pool.example.test/",
            "domain": "atlantic-pool.example.test",
            "country": "United States",
            "notes": "Inflatable Pool distributor",
        }
    ]
    monkeypatch.setattr(similar_mod, "search_public_web", fake_hits)
    monkeypatch.setattr(similar_mod, "search_google_maps_routed", lambda *a, **k: [])
    monkeypatch.setattr(similar_mod, "search_osm_overpass", lambda *a, **k: [])
    monkeypatch.setattr("app.services.pipeline.search.search_public_web", fake_hits)
    monkeypatch.setattr("app.services.pipeline.search.search_google_maps_routed", lambda *a, **k: [])
    monkeypatch.setattr("app.services.pipeline.search.search_osm_overpass", lambda *a, **k: [])
    monkeypatch.setattr(llm_mod, "complete_json", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no llm")))

    before_leads = {item["id"] for item in client.get("/api/v1/leads", params={"profile_id": prof["id"]}).json()["items"]}
    res = client.post(
        f"/api/v1/leads/{source['id']}/similar-buyers",
        json={
            "profile_id": prof["id"],
            "channels": ["web_search"],
            "import": True,
            "selected_domains": ["atlantic-pool.example.test"],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["auto_send"] is False
    assert body["requires_human_gate"] is True
    assert body["imported"]
    after = client.get("/api/v1/leads", params={"profile_id": prof["id"]}).json()["items"]
    new_ids = {item["id"] for item in after} - before_leads
    assert new_ids
    created = next(item for item in after if item["domain"] == "atlantic-pool.example.test")
    assert "相似买家" in (created.get("notes") or "")
    assert client.get("/api/v1/crm/customers").json()["items"] == []


def test_customs_joint_search_reads_lead_pool_not_only_crm(client):
    """默认导入已改为线索池，海关联合检索必须也能读到线索池里的提单。"""
    prof = _activate_profile(client, name="海关联合检索画像")
    imported = client.post(
        "/api/v1/crm/import/customs",
        json={
            "profile_id": prof["id"],
            "source_label": "2026-12",
            "rows": [
                {
                    "buyer_name": "Lead Pool Customs Buyer LLC",
                    "hs_code": "9506.99",
                    "country": "United States",
                    "product_desc": "Inflatable Pool",
                }
            ],
        },
    ).json()
    assert imported["target"] == "lead_pool"
    assert imported["customer_ids"] == []

    from app.services.crm.importers import search_imported_customs_db

    hits = search_imported_customs_db(
        prof["id"],
        keywords=["inflatable"],
        countries=["United States"],
        limit=10,
    )
    names = {row["company_name"] for row in hits}
    assert "Lead Pool Customs Buyer LLC" in names
    assert all(row["acquisition_channel"] == "customs_import" for row in hits)
