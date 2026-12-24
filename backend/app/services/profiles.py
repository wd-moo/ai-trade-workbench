"""产品档案读写、冲突项标记与 JSON 字段规范化。"""

from __future__ import annotations

from typing import Any

from ..db import dumps, get_conn, loads, row_to_dict
from ..timeutil import now_iso

JSON_FIELDS = {
    "product_lines_json": "product_lines",
    "selling_points_json": "selling_points",
    "certifications_json": "certifications",
    "target_markets_json": "target_markets",
    "buyer_types_json": "buyer_types",
    "keywords_json": "keywords",
    "hs_codes_json": "hs_codes",
    "exclusion_rules_json": "exclusion_rules",
    "pending_fields_json": "pending_fields",
    "extra_json": "extra",
}

SCALAR_FIELDS = [
    "name",
    "company_name",
    "website",
    "marketplace_url",
    "location",
    "positioning",
    "moq",
    "lead_time",
    "price_range",
    "trade_terms",
    "sender_signature",
    "is_seed",
]


def empty_profile_payload() -> dict[str, Any]:
    return {
        "name": "",
        "company_name": "",
        "website": "",
        "marketplace_url": "",
        "location": "",
        "positioning": "",
        "product_lines": [],
        "selling_points": [],
        "certifications": [],
        "moq": "",
        "lead_time": "",
        "price_range": "",
        "trade_terms": "",
        "target_markets": [],
        "buyer_types": [],
        "keywords": {},
        "hs_codes": [],
        "exclusion_rules": {"types": [], "keywords": [], "self_names": []},
        "pending_fields": [],
        "sender_signature": "",
        "extra": {},
        "is_seed": 0,
    }


def serialize_profile(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    for db_key, api_key in JSON_FIELDS.items():
        default: Any = {} if api_key in {"keywords", "exclusion_rules", "extra"} else []
        data[api_key] = loads(data.pop(db_key, None), default)
    data["is_seed"] = int(data.get("is_seed") or 0)
    data["conflict_items"] = collect_conflict_items(data)
    data["pending_tags"] = collect_pending_tags(data)
    return data


def collect_conflict_items(profile: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    extra = profile.get("extra") or {}
    alternatives = extra.get("company_name_alternatives") or []
    if alternatives:
        names = " / ".join(
            [profile.get("company_name") or ""]
            + [a.get("name", "") for a in alternatives if isinstance(a, dict)]
        )
        items.append(
            {
                "field": "company_name",
                "label": "待确认",
                "title": "开发信署名主体",
                "detail": names.strip(" /"),
                "note": "官网主体与平台店铺主体不一致，确认前请勿写入对外署名。",
            }
        )
    for idx, point in enumerate(profile.get("selling_points") or []):
        if not isinstance(point, dict):
            continue
        status = str(point.get("status") or "")
        if status == "conflict":
            items.append(
                {
                    "field": "selling_points",
                    "index": idx,
                    "label": "待确认",
                    "title": point.get("text") or "卖点冲突",
                    "detail": point.get("note") or "来源说法不一致",
                    "note": point.get("note") or "",
                }
            )
    return items


def collect_pending_tags(profile: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    for item in profile.get("pending_fields") or []:
        if item:
            tags.append(str(item))
    for cert in profile.get("certifications") or []:
        if isinstance(cert, dict) and cert.get("status") != "verified":
            name = cert.get("name") or "认证"
            tags.append(f"{name} 未核实")
    if not profile.get("trade_terms"):
        tags.append("贸易术语待补充")
    # 去重但保序
    seen: set[str] = set()
    unique: list[str] = []
    for tag in tags:
        if tag not in seen:
            seen.add(tag)
            unique.append(tag)
    return unique


def list_profiles() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM product_profiles ORDER BY updated_at DESC, id DESC"
        ).fetchall()
    return [serialize_profile(row_to_dict(r) or {}) for r in rows]


def get_profile(profile_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM product_profiles WHERE id = ?", (profile_id,)
        ).fetchone()
    data = row_to_dict(row)
    return serialize_profile(data) if data else None


def _normalize_profile_urls(data: dict[str, Any]) -> None:
    from .pipeline.safe_url import assert_optional_http_url

    if data.get("website"):
        data["website"] = assert_optional_http_url(str(data.get("website")))
    if data.get("marketplace_url"):
        data["marketplace_url"] = assert_optional_http_url(str(data.get("marketplace_url")))


def create_profile(payload: dict[str, Any]) -> dict[str, Any]:
    data = empty_profile_payload()
    data.update({k: v for k, v in payload.items() if v is not None})
    if not str(data.get("name") or "").strip():
        raise ValueError("档案名不能为空")
    _normalize_profile_urls(data)
    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO product_profiles (
                name, company_name, website, marketplace_url, location, positioning,
                product_lines_json, selling_points_json, certifications_json,
                moq, lead_time, price_range, trade_terms,
                target_markets_json, buyer_types_json, keywords_json, hs_codes_json,
                exclusion_rules_json, pending_fields_json, sender_signature, extra_json,
                is_seed, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            _profile_values(data, stamp, stamp),
        )
        profile_id = int(cur.lastrowid)
    created = get_profile(profile_id)
    assert created is not None
    return created


def update_profile(profile_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    current = get_profile(profile_id)
    if current is None:
        raise KeyError(profile_id)
    merged = empty_profile_payload()
    merged.update(current)
    for key, value in payload.items():
        if key in {"id", "created_at", "updated_at", "conflict_items", "pending_tags"}:
            continue
        if value is not None:
            merged[key] = value
    if not str(merged.get("name") or "").strip():
        raise ValueError("档案名不能为空")
    _normalize_profile_urls(merged)
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE product_profiles SET
                name=?, company_name=?, website=?, marketplace_url=?, location=?, positioning=?,
                product_lines_json=?, selling_points_json=?, certifications_json=?,
                moq=?, lead_time=?, price_range=?, trade_terms=?,
                target_markets_json=?, buyer_types_json=?, keywords_json=?, hs_codes_json=?,
                exclusion_rules_json=?, pending_fields_json=?, sender_signature=?, extra_json=?,
                is_seed=?, updated_at=?
            WHERE id=?
            """,
            _profile_values(merged, current["created_at"], stamp)[0:-2] + (stamp, profile_id),
        )
    updated = get_profile(profile_id)
    assert updated is not None
    return updated


def delete_profile(profile_id: int) -> None:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM product_profiles WHERE id = ?", (profile_id,))
        if cur.rowcount == 0:
            raise KeyError(profile_id)


def apply_sourcing_result(profile_id: int, result: dict[str, Any]) -> dict[str, Any]:
    profile = get_profile(profile_id)
    if profile is None:
        raise KeyError(profile_id)
    hs_codes = []
    for item in result.get("hs_codes") or []:
        if isinstance(item, dict):
            row = dict(item)
            row["status"] = "candidate_needs_verification"
            note = row.get("note") or ""
            if "候选" not in note and "需核实" not in note:
                row["note"] = (note + " 候选，需核实").strip()
            hs_codes.append(row)
        else:
            hs_codes.append(
                {
                    "code": str(item),
                    "applies_to": "",
                    "status": "candidate_needs_verification",
                    "note": "候选，需核实",
                }
            )
    buyer_types = []
    for item in result.get("buyer_types") or []:
        if isinstance(item, dict):
            buyer_types.append(item.get("type") or item.get("name") or "")
        else:
            buyer_types.append(str(item))
    buyer_types = [b for b in buyer_types if b]
    extra = dict(profile.get("extra") or {})
    if result.get("sourcing_strategy"):
        extra["sourcing_strategy"] = result["sourcing_strategy"]
    if result.get("notes"):
        extra["sourcing_notes"] = result["notes"]
    extra["last_sourcing_at"] = now_iso()
    return update_profile(
        profile_id,
        {
            "target_markets": result.get("target_markets") or [],
            "buyer_types": buyer_types,
            "keywords": result.get("keywords") or {},
            "hs_codes": hs_codes,
            "exclusion_rules": result.get("exclusion_rules") or profile.get("exclusion_rules"),
            "extra": extra,
        },
    )


def _profile_values(data: dict[str, Any], created_at: str, updated_at: str) -> tuple[Any, ...]:
    return (
        str(data.get("name") or "").strip(),
        data.get("company_name") or "",
        data.get("website") or "",
        data.get("marketplace_url") or "",
        data.get("location") or "",
        data.get("positioning") or "",
        dumps(data.get("product_lines") or []),
        dumps(data.get("selling_points") or []),
        dumps(data.get("certifications") or []),
        data.get("moq") or "",
        data.get("lead_time") or "",
        data.get("price_range") or "",
        data.get("trade_terms") or "",
        dumps(data.get("target_markets") or []),
        dumps(data.get("buyer_types") or []),
        dumps(data.get("keywords") or {}),
        dumps(data.get("hs_codes") or []),
        dumps(data.get("exclusion_rules") or {}),
        dumps(data.get("pending_fields") or []),
        data.get("sender_signature") or "",
        dumps(data.get("extra") or {}),
        int(data.get("is_seed") or 0),
        created_at,
        updated_at,
    )
