"""常用搜索模板存储与同画像默认模板互斥服务。"""

from __future__ import annotations

import re
from typing import Any

from ...db import dumps, get_conn, loads, row_to_dict
from ...timeutil import now_iso
from ..profile_links import safe_optional_profile_id
from ..profiles import get_profile
from .channels import PLUGGABLE_BY_ID, normalize_channel

VALID_KEYWORD_MODES = ("separate", "combined")


def normalize_template_keyword_mode(value: Any) -> str:
    if value is None or value == "":
        return "separate"
    if not isinstance(value, str):
        raise ValueError("keyword_mode 只能是 separate 或 combined")
    cleaned = value.strip().lower()
    if cleaned not in VALID_KEYWORD_MODES:
        raise ValueError("keyword_mode 只能是 separate 或 combined")
    return cleaned


def _normalize_str_list(value: Any, *, field_label: str, max_items: int = 30) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[,，;；\n]+", value)
    elif isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError(f"{field_label} 列表元素必须是字符串")
            parts.append(item)
    else:
        raise ValueError(f"{field_label} 参数必须是字符串或字符串列表")
    out: list[str] = []
    for part in parts:
        text = part.strip()
        if text and text not in out:
            out.append(text)
    return out[:max_items]


def _normalize_template_channels(value: Any) -> list[str]:
    raw_items = _normalize_str_list(value, field_label="channels", max_items=20)
    out: list[str] = []
    for item in raw_items:
        if item.lower() in {"all", "*"}:
            if "all" not in out:
                out.append("all")
            continue
        canonical = normalize_channel(item)
        if canonical == "unknown" and item not in PLUGGABLE_BY_ID:
            raise ValueError(f"未知获客途径：{item}")
        chosen = item if item in PLUGGABLE_BY_ID else canonical
        if chosen not in out:
            out.append(chosen)
    return out


def _resolve_optional_template_profile(profile_id: Any) -> int | None:
    if profile_id is None or profile_id == "" or profile_id == 0:
        return None
    if isinstance(profile_id, bool):
        raise ValueError("无效的 profile_id")
    try:
        pid = int(profile_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("无效的 profile_id") from exc
    if pid < 0:
        raise ValueError("无效的 profile_id")
    if pid == 0:
        return None
    if get_profile(pid) is None:
        raise LookupError("档案不存在")
    return pid


def serialize_search_template(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    keywords = loads(row.get("keywords_json"), [])
    countries = loads(row.get("countries_json"), [])
    cities = loads(row.get("cities_json"), [])
    channels = loads(row.get("channels_json"), [])
    clean_cities = cities if isinstance(cities, list) else []
    return {
        "id": int(row["id"]),
        "name": str(row.get("name") or ""),
        "keywords": keywords if isinstance(keywords, list) else [],
        "keywords_json": row.get("keywords_json") or "[]",
        "keyword_mode": str(row.get("keyword_mode") or "separate"),
        "countries": countries if isinstance(countries, list) else [],
        "countries_json": row.get("countries_json") or "[]",
        "cities": clean_cities,
        "cities_json": row.get("cities_json") or "[]",
        "city": clean_cities[0] if len(clean_cities) == 1 else (clean_cities[0] if clean_cities else ""),
        "channels": channels if isinstance(channels, list) else [],
        "channels_json": row.get("channels_json") or "[]",
        "profile_id": safe_optional_profile_id(row.get("profile_id")),
        "is_default": bool(int(row.get("is_default") or 0)),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def get_search_template(template_id: int, *, workspace_id: str = "default") -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM search_templates WHERE id = ? AND workspace_id = ?",
            (int(template_id), workspace_id),
        ).fetchone()
    return serialize_search_template(row_to_dict(row))


def list_search_templates(
    *,
    profile_id: int | str | None = None,
    include_global: bool = False,
    workspace_id: str = "default",
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM search_templates WHERE workspace_id = ?"
    params: list[Any] = [workspace_id]
    if profile_id is not None and str(profile_id).strip().lower() not in {"", "all", "*"}:
        try:
            pid = int(profile_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("无效的 profile_id") from exc
        if pid == 0:
            sql += " AND profile_id IS NULL"
        elif include_global:
            sql += " AND (profile_id = ? OR profile_id IS NULL)"
            params.append(pid)
        else:
            sql += " AND profile_id = ?"
            params.append(pid)
    sql += " ORDER BY is_default DESC, updated_at DESC, id DESC"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [serialize_search_template(row_to_dict(r) or {}) or {} for r in rows]


def create_search_template(payload: dict[str, Any], *, workspace_id: str = "default") -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("请填写搜索模板名称")
    if len(name) > 120:
        raise ValueError("搜索模板名称不能超过 120 个字符")
    keywords = _normalize_str_list(payload.get("keywords"), field_label="keywords", max_items=30)
    keyword_mode = normalize_template_keyword_mode(payload.get("keyword_mode"))
    countries = _normalize_str_list(payload.get("countries"), field_label="countries", max_items=30)
    raw_cities = payload.get("cities") if payload.get("cities") is not None else payload.get("city")
    cities = _normalize_str_list(raw_cities, field_label="cities", max_items=30)
    channels = _normalize_template_channels(payload.get("channels"))
    pid = _resolve_optional_template_profile(payload.get("profile_id"))
    is_default = bool(payload.get("is_default"))
    stamp = now_iso()

    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO search_templates (
                workspace_id, name, keywords_json, keyword_mode, countries_json, cities_json, channels_json,
                profile_id, is_default, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                name,
                dumps(keywords),
                keyword_mode,
                dumps(countries),
                dumps(cities),
                dumps(channels),
                pid,
                1 if is_default else 0,
                stamp,
                stamp,
            ),
        )
        template_id = int(cur.lastrowid)
        if is_default:
            conn.execute(
                """
                UPDATE search_templates
                SET is_default = 0, updated_at = ?
                WHERE workspace_id = ? AND IFNULL(profile_id, 0) = IFNULL(?, 0) AND id != ?
                """,
                (stamp, workspace_id, pid, template_id),
            )
    created = get_search_template(template_id, workspace_id=workspace_id)
    assert created is not None
    return created


def update_search_template(
    template_id: int,
    payload: dict[str, Any],
    *,
    workspace_id: str = "default",
) -> dict[str, Any]:
    existing = get_search_template(template_id, workspace_id=workspace_id)
    if existing is None:
        raise LookupError("搜索模板不存在")

    name = existing["name"]
    if "name" in payload and payload["name"] is not None:
        name = str(payload["name"]).strip()
        if not name:
            raise ValueError("搜索模板名称不能为空")
        if len(name) > 120:
            raise ValueError("搜索模板名称不能超过 120 个字符")

    keywords = (
        _normalize_str_list(payload.get("keywords"), field_label="keywords", max_items=30)
        if "keywords" in payload
        else existing["keywords"]
    )
    keyword_mode = (
        normalize_template_keyword_mode(payload.get("keyword_mode"))
        if "keyword_mode" in payload and payload["keyword_mode"] is not None
        else existing["keyword_mode"]
    )
    countries = (
        _normalize_str_list(payload.get("countries"), field_label="countries", max_items=30)
        if "countries" in payload
        else existing["countries"]
    )
    if "cities" in payload:
        cities = _normalize_str_list(payload.get("cities"), field_label="cities", max_items=30)
    elif "city" in payload:
        cities = _normalize_str_list(payload.get("city"), field_label="cities", max_items=30)
    else:
        cities = existing["cities"]
    channels = (
        _normalize_template_channels(payload.get("channels"))
        if "channels" in payload
        else existing["channels"]
    )
    pid = (
        _resolve_optional_template_profile(payload.get("profile_id"))
        if "profile_id" in payload
        else existing["profile_id"]
    )
    is_default = (
        bool(payload["is_default"])
        if "is_default" in payload and payload["is_default"] is not None
        else existing["is_default"]
    )
    stamp = now_iso()

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE search_templates
            SET name = ?, keywords_json = ?, keyword_mode = ?, countries_json = ?, cities_json = ?, channels_json = ?,
                profile_id = ?, is_default = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                name,
                dumps(keywords),
                keyword_mode,
                dumps(countries),
                dumps(cities),
                dumps(channels),
                pid,
                1 if is_default else 0,
                stamp,
                int(template_id),
                workspace_id,
            ),
        )
        if is_default:
            conn.execute(
                """
                UPDATE search_templates
                SET is_default = 0, updated_at = ?
                WHERE workspace_id = ? AND IFNULL(profile_id, 0) = IFNULL(?, 0) AND id != ?
                """,
                (stamp, workspace_id, pid, int(template_id)),
            )
    updated = get_search_template(template_id, workspace_id=workspace_id)
    assert updated is not None
    return updated


def delete_search_template(template_id: int, *, workspace_id: str = "default") -> dict[str, Any]:
    existing = get_search_template(template_id, workspace_id=workspace_id)
    if existing is None:
        raise LookupError("搜索模板不存在")
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM search_templates WHERE id = ? AND workspace_id = ?",
            (int(template_id), workspace_id),
        )
    return {"ok": True, "deleted_id": int(template_id)}
