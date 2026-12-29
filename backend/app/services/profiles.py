"""产品档案读写、冲突项标记与 JSON 字段规范化。"""

from __future__ import annotations

import re
from typing import Any

from ..db import dumps, get_conn, loads, row_to_dict
from ..timeutil import now_iso, today_iso
from .profile_links import compute_all_profile_counts, detach_deleted_profile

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
    "target_product",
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


def _singularize_ascii_token(tok: str) -> str:
    if len(tok) < 4 or not tok.isascii() or not tok.isalpha():
        return tok
    if tok.endswith("ies") and len(tok) >= 5:
        return tok[:-3] + "y"
    if any(tok.endswith(suf) for suf in ("shes", "ches", "xes", "zes", "sses")):
        return tok[:-2]
    if tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


def normalize_product_key(value: Any) -> str:
    """将目标产品名称归一化（大小写、连字符/标点空白、英文单复数），用于跨国家/跨画像同产品自动合并。"""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    cleaned = re.sub(r"[\-_/.,;:|()\[\]{}]+", " ", text)
    tokens = [_singularize_ascii_token(t) for t in cleaned.split() if t]
    return " ".join(tokens)


def extract_target_product(profile: dict[str, Any] | None) -> str:
    if not profile:
        return ""
    explicit = str(profile.get("target_product") or "").strip()
    if explicit:
        return explicit
    extra = profile.get("extra") if isinstance(profile.get("extra"), dict) else {}
    if extra and str(extra.get("target_product") or "").strip():
        return str(extra["target_product"]).strip()
    for line in profile.get("product_lines") or []:
        if isinstance(line, dict):
            cand = str(line.get("name") or line.get("zh") or "").strip()
        else:
            cand = str(line or "").strip()
        if cand:
            return cand
    kw = profile.get("keywords")
    if isinstance(kw, dict):
        for k, vals in kw.items():
            if k and str(k).strip() and str(k).strip().lower() not in {"core", "quick"}:
                return str(k).strip()
            if isinstance(vals, list):
                for v in vals:
                    if str(v or "").strip():
                        return str(v).strip()
            elif vals and str(vals).strip():
                return str(vals).strip()
    raw_name = str(profile.get("name") or "").strip()
    if raw_name:
        return re.sub(r"-[^-]+-\d{4}(?:-\d+)?$", "", raw_name).strip() or raw_name
    return ""


def empty_profile_payload() -> dict[str, Any]:
    return {
        "name": "",
        "target_product": "",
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
        "extra": {
            "supplier_country_tlds": [],
            "b2c_only_action": "downgrade_c",
        },
        "supplier_country_tlds": [],
        "b2c_only_action": "downgrade_c",
        "demand_terms": [],
        "supply_terms": [],
        "role_lexicon_langs": [],
        "is_seed": 0,
    }


def serialize_profile(row: dict[str, Any], *, link_counts: dict[str, int] | None = None) -> dict[str, Any]:
    data = dict(row)
    for db_key, api_key in JSON_FIELDS.items():
        default: Any = {} if api_key in {"keywords", "exclusion_rules", "extra"} else []
        data[api_key] = loads(data.pop(db_key, None), default)
    data["is_seed"] = int(data.get("is_seed") or 0)
    extra = data.get("extra") if isinstance(data.get("extra"), dict) else {}
    data["extra"] = extra
    if "supplier_country_tlds" in extra:
        data["supplier_country_tlds"] = list(extra.get("supplier_country_tlds") or [])
    else:
        data["supplier_country_tlds"] = []
    data["b2c_only_action"] = extra.get("b2c_only_action") or "downgrade_c"
    data["demand_terms"] = list(extra.get("demand_terms") or [])
    data["supply_terms"] = list(extra.get("supply_terms") or [])
    data["role_lexicon_langs"] = list(extra.get("role_lexicon_langs") or [])
    data["conflict_items"] = collect_conflict_items(data)
    data["pending_tags"] = collect_pending_tags(data)
    data["completeness"] = profile_completeness(data)
    data["display_label"] = profile_display_label(data)
    resolved_tp = extract_target_product(data)
    data["target_product"] = resolved_tp
    data["normalized_target_product"] = normalize_product_key(resolved_tp)
    counts = link_counts
    if counts is None and data.get("id"):
        counts = compute_all_profile_counts().get(int(data["id"]))
    c_cnt = int((counts or {}).get("customer_count") or 0)
    l_cnt = int((counts or {}).get("lead_count") or 0)
    total_cnt = int((counts or {}).get("linked_lead_count") or 0)
    data["customer_count"] = c_cnt
    data["lead_count"] = l_cnt
    data["linked_lead_count"] = total_cnt
    data["linked_customer_count"] = total_cnt
    data["associated_leads_count"] = total_cnt
    return data


def profile_display_label(profile: dict[str, Any]) -> str:
    name = str(profile.get("name") or "").strip() or "未命名客户画像"
    company = str(profile.get("company_name") or "").strip()
    if company:
        return f"{name} · {company}"
    return name


def _has_english_keywords(profile: dict[str, Any]) -> bool:
    keywords = profile.get("keywords") or {}
    if isinstance(keywords, dict):
        for key, values in keywords.items():
            if str(key).strip():
                return True
            if isinstance(values, list) and any(str(item).strip() for item in values):
                return True
            if values and not isinstance(values, list) and str(values).strip():
                return True
    for line in profile.get("product_lines") or []:
        name = str(line.get("name") if isinstance(line, dict) else line).strip()
        if name and any(ch.isascii() and ch.isalpha() for ch in name):
            return True
    return False


def profile_completeness(profile: dict[str, Any] | None) -> dict[str, Any]:
    if not profile:
        return {
            "ready": False,
            "missing": ["profile"],
            "warnings": [
                {
                    "field": "profile",
                    "message": "还没有当前品类。新建一个品类名称后即可开始找客。",
                    "affects": "全部步骤",
                }
            ],
            "needs_signature_before_send": True,
        }
    missing: list[str] = []
    warnings: list[dict[str, str]] = []
    if not _has_english_keywords(profile):
        missing.append("keywords")
        warnings.append(
            {
                "field": "keywords",
                "message": "未填产品英文关键词，找客搜索和匹配会先用品类名称兜底，精准度可能下降。",
                "affects": "找客 / 评分",
            }
        )
    if not (profile.get("target_markets") or []):
        missing.append("target_markets")
        warnings.append(
            {
                "field": "target_markets",
                "message": "未填目标市场，公开搜索不会自动带上国家词，但仍可导入线索并继续清洗。",
                "affects": "找客",
            }
        )
    if not (profile.get("buyer_types") or []):
        missing.append("buyer_types")
        warnings.append(
            {
                "field": "buyer_types",
                "message": "未填买家类型，规则评分会使用通用批发/进口商信号。",
                "affects": "评分分级",
            }
        )
    company = str(profile.get("company_name") or "").strip()
    signature = str(profile.get("sender_signature") or "").strip()
    if not company:
        missing.append("company_name")
        warnings.append(
            {
                "field": "company_name",
                "message": "未填公司名，找客和草稿生成仍可继续；发信前建议补全对外主体。",
                "affects": "开发信署名",
            }
        )
    if not signature and not company:
        missing.append("sender_signature")
        warnings.append(
            {
                "field": "sender_signature",
                "message": "发信前请补全公司名或发件署名。当前草稿会使用中性占位署名。",
                "affects": "开发信审核",
            }
        )
    elif not signature:
        missing.append("sender_signature")
        warnings.append(
            {
                "field": "sender_signature",
                "message": "未填发件署名，草稿会暂用公司名；发信前建议补全署名。",
                "affects": "开发信审核",
            }
        )
    return {
        "ready": not missing,
        "missing": missing,
        "warnings": warnings,
        "needs_signature_before_send": not company and not signature,
    }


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
    counts_map = compute_all_profile_counts()
    return [
        serialize_profile(
            row_to_dict(r) or {},
            link_counts=counts_map.get(int(r["id"]), {"customer_count": 0, "lead_count": 0, "linked_lead_count": 0}),
        )
        for r in rows
    ]


def get_profile(profile_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM product_profiles WHERE id = ?", (profile_id,)
        ).fetchone()
    data = row_to_dict(row)
    if not data:
        return None
    counts = compute_all_profile_counts().get(
        int(profile_id),
        {"customer_count": 0, "lead_count": 0, "linked_lead_count": 0},
    )
    return serialize_profile(data, link_counts=counts)


def _normalize_profile_urls(data: dict[str, Any]) -> None:
    from .pipeline.safe_url import assert_optional_http_url

    if data.get("website"):
        data["website"] = assert_optional_http_url(str(data.get("website")))
    if data.get("marketplace_url"):
        data["marketplace_url"] = assert_optional_http_url(str(data.get("marketplace_url")))


def _sync_cleaning_fields(data: dict[str, Any], incoming: dict[str, Any] | None = None) -> None:
    extra = dict(data.get("extra") or {})
    source = incoming if incoming is not None else data
    if "supplier_country_tlds" in source:
        extra["supplier_country_tlds"] = list(source.get("supplier_country_tlds") or [])
    elif "supplier_country_tlds" not in extra:
        extra["supplier_country_tlds"] = []
    if source.get("b2c_only_action"):
        extra["b2c_only_action"] = source.get("b2c_only_action")
    elif "b2c_only_action" not in extra:
        extra["b2c_only_action"] = "downgrade_c"
    for key in ("demand_terms", "supply_terms", "role_lexicon_langs", "supplier_country_signals"):
        if key in source and source.get(key) is not None:
            extra[key] = source.get(key)
    data["extra"] = extra


_MARKET_CN_DISPLAY = {
    "united states": "美国",
    "usa": "美国",
    "us": "美国",
    "canada": "加拿大",
    "germany": "德国",
    "united kingdom": "英国",
    "uk": "英国",
    "france": "法国",
    "italy": "意大利",
    "spain": "西班牙",
    "netherlands": "荷兰",
    "europe": "欧洲",
    "australia": "澳洲",
    "new zealand": "新西兰",
    "japan": "日本",
    "south korea": "韩国",
    "united arab emirates": "阿联酋",
    "uae": "阿联酋",
    "saudi arabia": "沙特",
    "mexico": "墨西哥",
    "brazil": "巴西",
    "southeast asia": "东南亚",
    "south africa": "南非",
}


def format_auto_profile_name(data: dict[str, Any], *, date_mmdd: str | None = None) -> str:
    """按「核心产品 + 目标市场 + 月日（如 泳池设备-美国-1227）」生成友好默认名称。"""
    product_label = ""
    for line in data.get("product_lines") or []:
        if isinstance(line, dict):
            cand = str(line.get("zh") or line.get("name") or "").strip()
        else:
            cand = str(line or "").strip()
        if cand:
            product_label = cand[:20]
            break
    if not product_label:
        kw_dict = data.get("keywords") or {}
        if isinstance(kw_dict, dict):
            for k, vals in kw_dict.items():
                if isinstance(vals, list) and any(str(v).strip() for v in vals):
                    product_label = str(k if k and k != "quick" else vals[0]).strip()[:20]
                    break
                if str(k).strip() and k != "quick":
                    product_label = str(k).strip()[:20]
                    break
    if not product_label:
        pos = str(data.get("positioning") or "").strip()
        product_label = pos[:14] if pos else "客户画像"

    market_label = "全球"
    for m in data.get("target_markets") or []:
        raw_m = str(m.get("market") if isinstance(m, dict) else m).strip()
        if raw_m:
            market_label = _MARKET_CN_DISPLAY.get(raw_m.lower(), raw_m[:14])
            break

    mmdd = (date_mmdd or today_iso()[5:10].replace("-", "")).strip() or "0101"
    return f"{product_label}-{market_label}-{mmdd}"


def _ensure_unique_profile_name(
    base_name: str,
    *,
    exclude_id: int | None = None,
    is_seed: bool = False,
) -> str:
    cleaned = base_name.strip()[:80]
    if is_seed:
        return cleaned
    with get_conn() as conn:
        if exclude_id is None:
            rows = conn.execute("SELECT name FROM product_profiles").fetchall()
        else:
            rows = conn.execute("SELECT name FROM product_profiles WHERE id != ?", (int(exclude_id),)).fetchall()
    existing = {str(r["name"] or "").strip() for r in rows}
    if cleaned not in existing:
        return cleaned
    seq = 2
    while f"{cleaned}-{seq}" in existing:
        seq += 1
    return f"{cleaned}-{seq}"


def create_profile(payload: dict[str, Any]) -> dict[str, Any]:
    data = empty_profile_payload()
    data.update({k: v for k, v in payload.items() if v is not None})
    is_seed = bool(int(data.get("is_seed") or 0) == 1)
    raw_name = str(data.get("name") or "").strip()
    base_name = raw_name if raw_name else format_auto_profile_name(data)
    data["name"] = _ensure_unique_profile_name(base_name, is_seed=is_seed)
    _normalize_profile_urls(data)
    _sync_cleaning_fields(data, payload)
    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO product_profiles (
                name, target_product, company_name, website, marketplace_url, location, positioning,
                product_lines_json, selling_points_json, certifications_json,
                moq, lead_time, price_range, trade_terms,
                target_markets_json, buyer_types_json, keywords_json, hs_codes_json,
                exclusion_rules_json, pending_fields_json, sender_signature, extra_json,
                is_seed, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    raw_name = str(merged.get("name") or "").strip()
    base_name = raw_name if raw_name else format_auto_profile_name(merged)
    merged["name"] = _ensure_unique_profile_name(
        base_name,
        exclude_id=profile_id,
        is_seed=bool(int(merged.get("is_seed") or 0) == 1),
    )
    _normalize_profile_urls(merged)
    _sync_cleaning_fields(merged, payload)
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE product_profiles SET
                name=?, target_product=?, company_name=?, website=?, marketplace_url=?, location=?, positioning=?,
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
    current = get_profile(profile_id)
    if current is None:
        raise KeyError(profile_id)
    from .seed import mark_seed_initialized_for_profile

    mark_seed_initialized_for_profile(current)
    with get_conn() as conn:
        detach_deleted_profile(conn, profile_id)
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
    raw_tp = str(data.get("target_product") or "").strip()
    return (
        str(data.get("name") or "").strip(),
        raw_tp,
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


def get_profiles_product_map() -> dict[int, dict[str, str]]:
    """返回 {profile_id: {'target_product': ..., 'normalized_target_product': ...}}。"""
    out: dict[int, dict[str, str]] = {}
    for prof in list_profiles():
        pid = int(prof["id"])
        tp = str(prof.get("target_product") or extract_target_product(prof))
        out[pid] = {
            "target_product": tp,
            "normalized_target_product": normalize_product_key(tp),
            "name": str(prof.get("name") or ""),
        }
    return out


def annotate_record_product(
    item: dict[str, Any],
    product_map: dict[int, dict[str, str]] | None = None,
) -> dict[str, Any]:
    pmap = product_map if product_map is not None else get_profiles_product_map()
    pids = [int(x) for x in (item.get("profile_ids") or []) if x]
    if not pids and item.get("profile_id"):
        pids = [int(item["profile_id"])]
    labels: list[str] = []
    norm_keys: list[str] = []
    for pid in pids:
        info = pmap.get(pid)
        if not info:
            continue
        tp = info.get("target_product") or ""
        nk = info.get("normalized_target_product") or ""
        if tp and tp not in labels:
            labels.append(tp)
        if nk and nk not in norm_keys:
            norm_keys.append(nk)
    fallback_prod = str(item.get("product_interest") or item.get("product_keywords") or "").strip()
    if not labels and fallback_prod:
        labels.append(fallback_prod)
        nk_fb = normalize_product_key(fallback_prod)
        if nk_fb:
            norm_keys.append(nk_fb)
    enriched = dict(item)
    enriched["target_product"] = labels[0] if labels else ""
    enriched["normalized_target_product"] = norm_keys[0] if norm_keys else ""
    enriched["target_products"] = labels
    enriched["normalized_target_products"] = norm_keys
    return enriched


def filter_records_by_product(
    items: list[dict[str, Any]],
    product: str | None,
    *,
    product_map: dict[int, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    wanted = normalize_product_key(product)
    if not wanted:
        return items
    pmap = product_map if product_map is not None else get_profiles_product_map()
    out: list[dict[str, Any]] = []
    for raw in items:
        rec = annotate_record_product(raw, pmap) if "normalized_target_products" not in raw else raw
        norm_list = list(rec.get("normalized_target_products") or [])
        extra_cand = normalize_product_key(rec.get("product_interest") or rec.get("product_keywords") or "")
        if extra_cand and extra_cand not in norm_list:
            norm_list.append(extra_cand)
        if any(wanted == nk or wanted in nk or nk in wanted for nk in norm_list if nk):
            out.append(rec)
    return out


def _record_dedup_identity(item: dict[str, Any]) -> str:
    from .pipeline.textutil import normalize_domain, normalize_name

    dom = normalize_domain(item.get("domain") or item.get("website") or "")
    if dom:
        return f"dom:{dom}"
    email = str(item.get("email") or "").strip().lower()
    if not email:
        for c in item.get("contacts") or []:
            if isinstance(c, dict) and str(c.get("email") or "").strip():
                email = str(c["email"]).strip().lower()
                break
    if email:
        return f"em:{email}"
    cname = normalize_name(str(item.get("company_name") or ""))
    if cname:
        return f"co:{cname}"
    return f"id:{item.get('id')}"


def group_records_by_product(
    items: list[dict[str, Any]],
    *,
    product_map: dict[int, dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按归一化后的 target_product 跨国家合并与去重线索或 CRM 客户，返回 (去重合并后的列表, product_groups)。"""
    pmap = product_map if product_map is not None else get_profiles_product_map()
    buckets: dict[str, dict[str, Any]] = {}
    deduped_flat: dict[str, dict[str, Any]] = {}

    for raw in items:
        rec = annotate_record_product(raw, pmap)
        norm_key = str(rec.get("normalized_target_product") or "") or "__unassigned__"
        display_label = str(rec.get("target_product") or "") or "未关联产品"
        ident = _record_dedup_identity(rec)

        bucket = buckets.get(norm_key)
        if bucket is None:
            bucket = {
                "normalized_product": "" if norm_key == "__unassigned__" else norm_key,
                "target_product": display_label,
                "profile_ids": [],
                "countries": [],
                "_items_by_ident": {},
            }
            buckets[norm_key] = bucket

        for pid in rec.get("profile_ids") or []:
            if int(pid) not in bucket["profile_ids"]:
                bucket["profile_ids"].append(int(pid))
        country_val = str(rec.get("country") or "").strip()
        if country_val and country_val not in bucket["countries"]:
            bucket["countries"].append(country_val)

        existing_in_group = bucket["_items_by_ident"].get(ident)
        if existing_in_group is None:
            merged_rec = dict(rec)
            merged_rec["merged_countries"] = [country_val] if country_val else []
            bucket["_items_by_ident"][ident] = merged_rec
        else:
            if country_val and country_val not in existing_in_group["merged_countries"]:
                existing_in_group["merged_countries"].append(country_val)
            for pid in rec.get("profile_ids") or []:
                if int(pid) not in (existing_in_group.get("profile_ids") or []):
                    existing_in_group.setdefault("profile_ids", []).append(int(pid))
            for pname in rec.get("profile_names") or []:
                if pname not in (existing_in_group.get("profile_names") or []):
                    existing_in_group.setdefault("profile_names", []).append(pname)
            for src in rec.get("sources") or []:
                if src not in (existing_in_group.get("sources") or []):
                    existing_in_group.setdefault("sources", []).append(src)
            for fill_k in ("website", "domain", "email", "phone", "city", "country", "contact_name"):
                if not existing_in_group.get(fill_k) and rec.get(fill_k):
                    existing_in_group[fill_k] = rec[fill_k]

        flat_key = f"{norm_key}::{ident}"
        deduped_flat[flat_key] = bucket["_items_by_ident"][ident]

    groups_out: list[dict[str, Any]] = []
    for bucket in buckets.values():
        group_items = list(bucket["_items_by_ident"].values())
        groups_out.append(
            {
                "normalized_product": bucket["normalized_product"],
                "target_product": bucket["target_product"],
                "profile_ids": bucket["profile_ids"],
                "countries": bucket["countries"],
                "count": len(group_items),
                "items": group_items,
            }
        )
    return list(deduped_flat.values()), groups_out
