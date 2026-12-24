"""宝洋泳池、保温杯等预置配置导入。工具本身品类无关，seed 仅作为示例。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import BAOYANG_SEED_PATH, TUMBLER_SEED_PATH
from ..db import get_conn
from .profiles import create_profile, get_profile, list_profiles, update_profile
from .settings_store import get_public_settings, update_public_settings

BAOYANG_SEED_NAME = "宝洋泳池"
TUMBLER_SEED_NAME = "不锈钢保温杯（示例）"
BAOYANG_SOURCE = "seed/baoyang.json"
TUMBLER_SOURCE = "seed/tumbler.json"


def load_seed_file(path: Path | None = None) -> dict[str, Any]:
    seed_path = path or BAOYANG_SEED_PATH
    if not seed_path.exists():
        raise FileNotFoundError(f"找不到预置配置：{seed_path}")
    data = json.loads(seed_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "profile" not in data:
        raise ValueError("预置配置格式无效，缺少 profile")
    return data


def seed_profile_to_payload(seed: dict[str, Any], *, source: str = BAOYANG_SOURCE) -> dict[str, Any]:
    profile = seed["profile"]
    extra = {
        "seed_version": seed.get("seed_version"),
        "company_name_alternatives": profile.get("company_name_alternatives") or [],
        "follow_up_schedule_days": profile.get("follow_up_schedule_days") or [3, 7, 14],
        "first_email_max_words": profile.get("first_email_max_words") or 80,
        "conflict_needles": list(profile.get("conflict_needles") or []),
        "supplier_country_tlds": list(
            profile.get("supplier_country_tlds")
            if "supplier_country_tlds" in profile
            else ([".cn", ".com.cn"] if source == BAOYANG_SOURCE else [])
        ),
        "b2c_only_action": profile.get("b2c_only_action") or "downgrade_c",
        "source": source,
        "example": True,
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
        "sender_signature": profile.get("sender_signature") or "",
        "extra": extra,
        "supplier_country_tlds": list(extra.get("supplier_country_tlds") or [".cn", ".com.cn"]),
        "b2c_only_action": extra.get("b2c_only_action") or "downgrade_c",
        "is_seed": 1,
    }


def find_existing_seed_profile(name: str, source: str | None = None) -> dict[str, Any] | None:
    for item in list_profiles():
        extra = item.get("extra") or {}
        if source and isinstance(extra, dict) and extra.get("source") == source:
            return item
        if item.get("is_seed") and item.get("name") == name:
            return item
        if item.get("name") == name:
            return item
    return None


def _import_seed(
    *,
    path: Path,
    source: str,
    overwrite: bool,
    activate: bool,
) -> dict[str, Any]:
    seed = load_seed_file(path)
    payload = seed_profile_to_payload(seed, source=source)
    existing = find_existing_seed_profile(payload["name"], source=source)
    if existing and overwrite:
        profile = update_profile(existing["id"], payload)
        action = "updated"
    elif existing and not overwrite:
        profile = existing
        action = "exists"
    else:
        profile = create_profile(payload)
        action = "created"
    if activate:
        update_public_settings({"current_profile_id": profile["id"]})
    refreshed = get_profile(profile["id"])
    assert refreshed is not None
    return {
        "action": action,
        "profile": refreshed,
        "conflict_items": refreshed.get("conflict_items") or [],
        "product_line_count": len(refreshed.get("product_lines") or []),
    }


def import_baoyang_seed(overwrite: bool = True) -> dict[str, Any]:
    result = _import_seed(
        path=BAOYANG_SEED_PATH,
        source=BAOYANG_SOURCE,
        overwrite=overwrite,
        activate=True,
    )
    update_public_settings({"seed_baoyang_initialized": True})
    return result


def import_tumbler_seed(overwrite: bool = True) -> dict[str, Any]:
    result = _import_seed(
        path=TUMBLER_SEED_PATH,
        source=TUMBLER_SOURCE,
        overwrite=overwrite,
        activate=True,
    )
    update_public_settings({"seed_tumbler_initialized": True})
    return result


def _seed_flag(key: str) -> bool:
    return bool(get_public_settings().get(key))


def mark_seed_initialized_for_profile(profile: dict[str, Any] | None) -> None:
    """删除示例档案时记下已初始化，避免重启复活。"""
    if not profile:
        return
    extra = profile.get("extra") or {}
    source = extra.get("source") if isinstance(extra, dict) else None
    name = str(profile.get("name") or "")
    updates: dict[str, Any] = {}
    if source == BAOYANG_SOURCE or name == BAOYANG_SEED_NAME or (
        int(profile.get("is_seed") or 0) == 1 and name == BAOYANG_SEED_NAME
    ):
        updates["seed_baoyang_initialized"] = True
    if source == TUMBLER_SOURCE or name == TUMBLER_SEED_NAME:
        updates["seed_tumbler_initialized"] = True
    if updates:
        update_public_settings(updates)


def _legacy_workspace_before_seed_flags() -> bool:
    """识别 989cc09 等旧库升级：老设置键的时间戳早于新建的 seed_*_initialized。"""
    with get_conn() as conn:
        rows = conn.execute("SELECT key, updated_at FROM settings").fetchall()
    stamps = {str(row["key"]): str(row["updated_at"] or "") for row in rows}
    flag_stamp = stamps.get("seed_baoyang_initialized")
    baseline = stamps.get("ai_mode")
    if not flag_stamp or not baseline:
        return False
    return baseline != flag_stamp


def _ensure_one_example_seed(
    *,
    flag_key: str,
    path: Path,
    source: str,
    name: str,
    allow_create: bool = True,
) -> dict[str, Any] | None:
    existing = find_existing_seed_profile(name, source=source)
    if _seed_flag(flag_key):
        return existing
    if existing:
        update_public_settings({flag_key: True})
        return existing
    if not allow_create:
        # 旧库升级且用户已删掉示例：只打标，不复活
        update_public_settings({flag_key: True})
        return None
    created = _import_seed(path=path, source=source, overwrite=False, activate=False)
    update_public_settings({flag_key: True})
    return created.get("profile")


def ensure_example_seeds() -> dict[str, Any]:
    """启动与旧库迁移时补齐示例档案。已初始化后即使用户删除也不复活。

    - 全新空库：插入宝洋 + 保温杯两个示例。
    - 旧库升级：若宝洋已不在库中，视为用户删过/用过，不复活；保温杯作为新示例可首次插入一次。
    """
    settings = get_public_settings()
    previous_current = settings.get("current_profile_id")
    legacy = _legacy_workspace_before_seed_flags()
    baoyang = _ensure_one_example_seed(
        flag_key="seed_baoyang_initialized",
        path=BAOYANG_SEED_PATH,
        source=BAOYANG_SOURCE,
        name=BAOYANG_SEED_NAME,
        allow_create=not legacy,
    )
    tumbler = _ensure_one_example_seed(
        flag_key="seed_tumbler_initialized",
        path=TUMBLER_SEED_PATH,
        source=TUMBLER_SOURCE,
        name=TUMBLER_SEED_NAME,
        allow_create=True,
    )
    current = get_public_settings().get("current_profile_id")
    if previous_current and get_profile(int(previous_current)):
        update_public_settings({"current_profile_id": int(previous_current)})
    elif not current or get_profile(int(current) if current else 0) is None:
        fallback = baoyang or tumbler
        if fallback:
            update_public_settings({"current_profile_id": fallback["id"]})
        else:
            remaining = list_profiles()
            update_public_settings(
                {"current_profile_id": remaining[0]["id"] if remaining else None}
            )
    return {
        "baoyang": baoyang,
        "tumbler": tumbler,
        "current_profile_id": get_public_settings().get("current_profile_id"),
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


def backfill_missing_seed_supplier_country_tlds() -> int:
    """旧库升级时，仅给缺少 supplier_country_tlds 键的宝洋种子档案补默认值。不覆盖用户自定义值，包括空列表。"""
    from ..db import dumps, loads
    from ..timeutil import now_iso

    seed = load_seed_file()
    defaults = list((seed.get("profile") or {}).get("supplier_country_tlds") or [".cn", ".com.cn"])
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
            if "supplier_country_tlds" in extra:
                continue
            is_known_seed = (
                int(row["is_seed"] or 0) == 1 and str(row["name"] or "") == seed_name
            ) or extra.get("source") == "seed/baoyang.json"
            if is_known_seed:
                extra["supplier_country_tlds"] = list(defaults)
            else:
                extra["supplier_country_tlds"] = []
            if "b2c_only_action" not in extra:
                extra["b2c_only_action"] = "downgrade_c"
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
