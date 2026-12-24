"""按企业档案保存报价成本参数，不写死某一家公司或品类。"""

from __future__ import annotations

import re
from typing import Any

from ...db import dumps, get_conn, loads
from ...timeutil import now_iso
from ..profiles import get_profile
from .costing import default_cost_inputs, merge_cost_inputs

QUOTE_SETTING_KEYS = (
    "purchase_unit_price_cny",
    "purchase_includes_vat",
    "packaging_cny",
    "domestic_transport_cny",
    "port_charges_cny",
    "other_domestic_cny",
    "include_tax_rebate",
    "vat_rate",
    "tax_rebate_rate",
    "fx_cny_per_usd",
    "profit_mode",
    "target_profit_rate",
    "profit_scope",
    "ocean_freight_mode",
    "ocean_freight_amount",
    "ocean_freight_currency",
    "container_alloc",
    "units_per_container",
    "units_per_carton",
    "carton_l_cm",
    "carton_w_cm",
    "carton_h_cm",
    "container_cbm",
    "insurance_mode",
    "insurance_rate",
    "insurance_markup",
    "insurance_fixed_usd",
    "quote_term",
    "price_decimals",
    "min_margin_rate",
    "quantity",
    "quote_validity_days",
    "payment_terms",
    "product_name",
)


def parse_moq_number(moq_text: Any) -> float | None:
    text = str(moq_text or "").strip()
    if not text:
        return None
    unit = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:pcs|pieces|units|sets|个|件|套)",
        text,
        re.I,
    )
    if unit:
        return float(unit.group(1))
    ranged = re.search(r"(\d+(?:\.\d+)?)\s*[-–~到至]\s*(\d+(?:\.\d+)?)", text)
    if ranged:
        return float(ranged.group(2))
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if not match:
        return None
    return float(match.group(1))


def product_name_from_profile(profile: dict[str, Any] | None) -> str:
    if not profile:
        return ""
    for line in profile.get("product_lines") or []:
        if isinstance(line, dict) and line.get("name"):
            return str(line["name"]).strip()
        if isinstance(line, str) and line.strip():
            return line.strip()
    return str(profile.get("name") or "").strip()


def default_settings_for_profile(profile: dict[str, Any] | None) -> dict[str, Any]:
    data = default_cost_inputs()
    extra = (profile or {}).get("extra") or {}
    stored = extra.get("quote_settings") if isinstance(extra, dict) else None
    if isinstance(stored, dict):
        data = merge_cost_inputs(data, stored)
    data["product_name"] = data.get("product_name") or product_name_from_profile(profile)
    moq = parse_moq_number((profile or {}).get("moq"))
    if moq is not None:
        data["moq"] = moq
    if (profile or {}).get("trade_terms"):
        term = str(profile.get("trade_terms") or "").upper()
        for candidate in ("EXW", "FOB", "CFR", "CIF"):
            if candidate in term:
                data["quote_term"] = candidate
                break
    data.setdefault("quote_validity_days", 15)
    data.setdefault("payment_terms", "T/T 30% deposit, 70% before shipment")
    if data.get("min_margin_rate") in (None, ""):
        data["min_margin_rate"] = 0.15
    return data


def get_quote_settings(profile_id: int, workspace_id: str = "default") -> dict[str, Any]:
    profile = get_profile(profile_id)
    defaults = default_settings_for_profile(profile)
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT settings_json FROM profile_quote_settings
            WHERE workspace_id = ? AND profile_id = ?
            """,
            (workspace_id, profile_id),
        ).fetchone()
    stored = loads(row["settings_json"], {}) if row else {}
    merged = merge_cost_inputs(defaults, stored if isinstance(stored, dict) else {})
    if isinstance(stored, dict):
        for key in ("quote_validity_days", "payment_terms", "product_name"):
            if stored.get(key) not in (None, ""):
                merged[key] = stored[key]
    merged["profile_id"] = profile_id
    merged["workspace_id"] = workspace_id
    merged["moq"] = merged.get("moq") if merged.get("moq") not in (None, "") else parse_moq_number((profile or {}).get("moq"))
    merged["product_name"] = merged.get("product_name") or product_name_from_profile(profile)
    merged["profile_moq_text"] = (profile or {}).get("moq") or ""
    merged["profile_lead_time"] = (profile or {}).get("lead_time") or ""
    merged["profile_trade_terms"] = (profile or {}).get("trade_terms") or ""
    return merged


def save_quote_settings(profile_id: int, payload: dict[str, Any], workspace_id: str = "default") -> dict[str, Any]:
    if get_profile(profile_id) is None:
        raise KeyError(profile_id)
    current = get_quote_settings(profile_id, workspace_id)
    next_data = dict(current)
    for key in QUOTE_SETTING_KEYS:
        if key in payload:
            next_data[key] = payload[key]
    stamp = now_iso()
    blob = {key: next_data.get(key) for key in QUOTE_SETTING_KEYS}
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO profile_quote_settings (workspace_id, profile_id, settings_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(workspace_id, profile_id) DO UPDATE SET
                settings_json = excluded.settings_json,
                updated_at = excluded.updated_at
            """,
            (workspace_id, profile_id, dumps(blob), stamp, stamp),
        )
    return get_quote_settings(profile_id, workspace_id)
