"""宝洋泳池等预置配置导入。工具本身品类无关，seed 仅作为示例。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import BAOYANG_SEED_PATH
from ..db import get_conn
from .profiles import create_profile, get_profile, list_profiles, update_profile
from .settings_store import update_public_settings


def load_seed_file(path: Path | None = None) -> dict[str, Any]:
    seed_path = path or BAOYANG_SEED_PATH
    if not seed_path.exists():
        raise FileNotFoundError(f"找不到预置配置：{seed_path}")
    data = json.loads(seed_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "profile" not in data:
        raise ValueError("预置配置格式无效，缺少 profile")
    return data


def seed_profile_to_payload(seed: dict[str, Any]) -> dict[str, Any]:
    profile = seed["profile"]
    extra = {
        "seed_version": seed.get("seed_version"),
        "company_name_alternatives": profile.get("company_name_alternatives") or [],
        "follow_up_schedule_days": profile.get("follow_up_schedule_days") or [3, 7, 14],
        "first_email_max_words": profile.get("first_email_max_words") or 80,
        "conflict_needles": list(profile.get("conflict_needles") or []),
        "source": "seed/baoyang.json",
    }
    pending = list(profile.get("pending_fields") or [])
    # 冲突项写入待补充清单，便于页面高亮
    for point in profile.get("selling_points") or []:
        if isinstance(point, dict) and point.get("status") == "conflict":
            label = f"待确认：{point.get('text')}"
            if label not in pending:
                pending.append(label)
    if extra["company_name_alternatives"]:
        label = "待确认：开发信署名主体（宝洋塑业 / 阳辰进出口）"
        if label not in pending:
            pending.append(label)
    return {
        "name": profile.get("name") or "未命名预置档案",
        "company_name": profile.get("company_name") or "",
        "website": profile.get("website") or "",
        "marketplace_url": profile.get("marketplace_url") or "",
        "location": profile.get("location") or "",
        "positioning": profile.get("positioning") or "",
        "product_lines": profile.get("product_lines") or [],
        "selling_points": profile.get("selling_points") or [],
        "certifications": profile.get("certifications") or [],
        "moq": profile.get("moq") or "",
        "lead_time": profile.get("lead_time") or "",
        "price_range": profile.get("price_range") or "",
        "trade_terms": profile.get("trade_terms") or "",
        "target_markets": profile.get("target_markets") or [],
        "buyer_types": profile.get("buyer_types") or [],
        "keywords": profile.get("keywords") or {},
        "hs_codes": profile.get("hs_codes") or [],
        "exclusion_rules": profile.get("exclusion_rules") or {},
        "pending_fields": pending,
        "sender_signature": "",
        "extra": extra,
        "is_seed": 1,
    }


def find_existing_seed_profile(name: str) -> dict[str, Any] | None:
    for item in list_profiles():
        if item.get("is_seed") and item.get("name") == name:
            return item
        if item.get("name") == name:
            return item
    return None


def import_baoyang_seed(overwrite: bool = True) -> dict[str, Any]:
    seed = load_seed_file()
    payload = seed_profile_to_payload(seed)
    existing = find_existing_seed_profile(payload["name"])
    if existing and overwrite:
        profile = update_profile(existing["id"], payload)
        action = "updated"
    elif existing and not overwrite:
        profile = existing
        action = "exists"
    else:
        profile = create_profile(payload)
        action = "created"
    update_public_settings({"current_profile_id": profile["id"]})
    refreshed = get_profile(profile["id"])
    assert refreshed is not None
    return {
        "action": action,
        "profile": refreshed,
        "conflict_items": refreshed.get("conflict_items") or [],
        "product_line_count": len(refreshed.get("product_lines") or []),
    }


def backfill_missing_seed_conflict_needles() -> int:
    """旧库升级时，仅给缺少 conflict_needles 键的已知种子档案补默认冲突词。"""
    from ..db import dumps, loads
    from ..timeutil import now_iso

    seed = load_seed_file()
    defaults = list((seed.get("profile") or {}).get("conflict_needles") or [])
    seed_name = str((seed.get("profile") or {}).get("name") or "宝洋泳池")
    updated = 0
    stamp = now_iso()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, name, is_seed, extra_json FROM product_profiles"
        ).fetchall()
        for row in rows:
            extra = loads(row["extra_json"], {})
            if not isinstance(extra, dict):
                continue
            if "conflict_needles" in extra:
                continue
            is_known_seed = (
                int(row["is_seed"] or 0) == 1 and str(row["name"] or "") == seed_name
            ) or extra.get("source") == "seed/baoyang.json"
            if not is_known_seed:
                continue
            extra["conflict_needles"] = list(defaults)
            conn.execute(
                "UPDATE product_profiles SET extra_json = ?, updated_at = ? WHERE id = ?",
                (dumps(extra), stamp, row["id"]),
            )
            updated += 1
    return updated


def seed_imported() -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM product_profiles WHERE is_seed = 1 LIMIT 1"
        ).fetchone()
    return row is not None
