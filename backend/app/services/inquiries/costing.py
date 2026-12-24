"""EXW → FOB → CFR → CIF 成本与利润核算。公式与 cost-calc-spec 保持一致。"""

from __future__ import annotations

import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

TERMS = ("EXW", "FOB", "CFR", "CIF")
PROFIT_MODES = ("markup", "margin")
PROFIT_SCOPES = ("domestic", "international")
FREIGHT_MODES = ("shipment", "cbm", "container")
CONTAINER_ALLOCS = ("per_unit", "whole_order")
INSURANCE_MODES = ("rate", "fixed")
CURRENCIES = ("USD", "CNY")


class CostCalcError(ValueError):
    def __init__(self, errors: list[str], hints: list[str] | None = None) -> None:
        super().__init__("；".join(errors) if errors else "成本核算输入无效")
        self.errors = errors
        self.hints = hints or []


def default_cost_inputs() -> dict[str, Any]:
    """通用默认口径。采购价等业务数字不预填真实行业价格。"""
    return {
        "product_name": "",
        "quantity": 1000,
        "moq": None,
        "purchase_unit_price_cny": 0,
        "purchase_includes_vat": True,
        "packaging_cny": 0,
        "domestic_transport_cny": 0,
        "port_charges_cny": 0,
        "other_domestic_cny": 0,
        "include_tax_rebate": False,
        "vat_rate": 0.13,
        "tax_rebate_rate": 0.13,
        "fx_cny_per_usd": 7.10,
        "profit_mode": "markup",
        "target_profit_rate": 0.15,
        "profit_scope": "domestic",
        "ocean_freight_mode": "shipment",
        "ocean_freight_amount": 0,
        "ocean_freight_currency": "USD",
        "container_alloc": "per_unit",
        "units_per_container": None,
        "units_per_carton": None,
        "carton_l_cm": None,
        "carton_w_cm": None,
        "carton_h_cm": None,
        "container_cbm": None,
        "insurance_mode": "rate",
        "insurance_rate": 0.003,
        "insurance_markup": 1.10,
        "insurance_fixed_usd": 0,
        "quote_term": "FOB",
        "price_decimals": 2,
        "buyer_target_price_usd": None,
        "min_margin_rate": 0.15,
    }


def spec_example_inputs() -> dict[str, Any]:
    """cost-calc-spec 第 6 节默认示例（全部为示例值）。"""
    data = default_cost_inputs()
    data.update(
        {
            "product_name": "示例品类",
            "quantity": 1000,
            "moq": 500,
            "purchase_unit_price_cny": 50,
            "purchase_includes_vat": True,
            "packaging_cny": 2,
            "domestic_transport_cny": 3000,
            "port_charges_cny": 2000,
            "other_domestic_cny": 0,
            "include_tax_rebate": False,
            "fx_cny_per_usd": 7.00,
            "profit_mode": "markup",
            "target_profit_rate": 0.15,
            "profit_scope": "domestic",
            "ocean_freight_mode": "shipment",
            "ocean_freight_amount": 800,
            "ocean_freight_currency": "USD",
            "insurance_mode": "rate",
            "insurance_rate": 0.003,
            "insurance_markup": 1.10,
            "quote_term": "FOB",
            "price_decimals": 2,
        }
    )
    return data


def day2_coach_inputs() -> dict[str, Any]:
    """教练第 2 天例题：采购价 18.00、国内费用 1.20、成本加成 15%、汇率 7.10 → FOB 3.11。"""
    data = default_cost_inputs()
    data.update(
        {
            "product_name": "教练例题",
            "quantity": 1,
            "purchase_unit_price_cny": 18.00,
            "purchase_includes_vat": True,
            "packaging_cny": 0,
            "domestic_transport_cny": 1.20,
            "port_charges_cny": 0,
            "other_domestic_cny": 0,
            "include_tax_rebate": False,
            "fx_cny_per_usd": 7.10,
            "profit_mode": "markup",
            "target_profit_rate": 0.15,
            "profit_scope": "domestic",
            "ocean_freight_amount": 0,
            "quote_term": "FOB",
            "price_decimals": 2,
        }
    )
    return data


def merge_cost_inputs(base: dict[str, Any] | None, overlay: dict[str, Any] | None) -> dict[str, Any]:
    merged = default_cost_inputs()
    if base:
        merged.update({k: v for k, v in base.items() if v is not None or k in merged})
        for key, value in base.items():
            merged[key] = value
    if overlay:
        for key, value in overlay.items():
            if key in merged or key in default_cost_inputs():
                merged[key] = value
    return merged


def calculate_cost(raw: dict[str, Any] | None = None) -> dict[str, Any]:
    inputs = merge_cost_inputs(None, raw or {})
    errors, hints = _validate(inputs)
    if errors:
        raise CostCalcError(errors, hints)

    qty = _d(inputs["quantity"])
    decimals = int(inputs.get("price_decimals") or 2)
    fx = _d(inputs["fx_cny_per_usd"])
    vat_rate = _d(inputs.get("vat_rate") or 0)
    rebate_rate = _d(inputs.get("tax_rebate_rate") or 0)
    purchase = _d(inputs["purchase_unit_price_cny"])
    includes_vat = bool(inputs.get("purchase_includes_vat", True))
    include_rebate = bool(inputs.get("include_tax_rebate"))

    if includes_vat:
        purchase_ex_vat = purchase / (1 + vat_rate) if include_rebate else purchase
        purchase_inc_vat = purchase
    else:
        purchase_ex_vat = purchase
        purchase_inc_vat = purchase * (1 + vat_rate) if include_rebate else purchase

    rebate_unit = (purchase_ex_vat * rebate_rate) if include_rebate else Decimal("0")
    if include_rebate:
        purchase_net = purchase_inc_vat - rebate_unit
    else:
        purchase_net = purchase
        purchase_ex_vat = purchase / (1 + vat_rate) if includes_vat else purchase
        purchase_inc_vat = purchase if includes_vat else purchase * (1 + vat_rate)

    tax_gap = purchase_inc_vat - purchase_ex_vat - rebate_unit
    packaging = _d(inputs.get("packaging_cny") or 0)
    domestic_total = (
        _d(inputs.get("domestic_transport_cny") or 0)
        + _d(inputs.get("port_charges_cny") or 0)
        + _d(inputs.get("other_domestic_cny") or 0)
    )
    domestic_unit = domestic_total / qty
    ocean_unit = _ocean_freight_usd(inputs, qty, fx)
    insurance_mode = str(inputs.get("insurance_mode") or "rate")
    insurance_rate = _d(inputs.get("insurance_rate") or 0)
    insurance_markup = _d(inputs.get("insurance_markup") or 0)
    insurance_fixed = _d(inputs.get("insurance_fixed_usd") or 0)

    exw_base = purchase_net + packaging
    fob_base = exw_base + domestic_unit
    cfr_base = fob_base + ocean_unit * fx

    profit_mode = str(inputs.get("profit_mode") or "markup")
    target_rate = _d(inputs.get("target_profit_rate") or 0)
    k = _profit_k(profit_mode, target_rate)
    profit_scope = str(inputs.get("profit_scope") or "domestic")

    prices_exact = _term_prices(
        exw_base=exw_base,
        fob_base=fob_base,
        cfr_base=cfr_base,
        ocean_unit=ocean_unit,
        fx=fx,
        k=k,
        profit_scope=profit_scope,
        insurance_mode=insurance_mode,
        insurance_rate=insurance_rate,
        insurance_markup=insurance_markup,
        insurance_fixed=insurance_fixed,
    )
    breakeven_exact = _term_prices(
        exw_base=exw_base,
        fob_base=fob_base,
        cfr_base=cfr_base,
        ocean_unit=ocean_unit,
        fx=fx,
        k=Decimal("1"),
        profit_scope=profit_scope,
        insurance_mode=insurance_mode,
        insurance_rate=insurance_rate,
        insurance_markup=insurance_markup,
        insurance_fixed=insurance_fixed,
    )
    quoted = {term: _round(prices_exact[term], decimals) for term in TERMS}
    breakeven = {term: _round(breakeven_exact[term], decimals) for term in TERMS}
    insurance_unit = prices_exact["CIF"] - prices_exact["CFR"]

    quote_term = str(inputs.get("quote_term") or "FOB").upper()
    if quote_term not in TERMS:
        quote_term = "FOB"
    quoted_unit = quoted[quote_term]
    order = _order_metrics(
        term=quote_term,
        quoted_unit=quoted_unit,
        qty=qty,
        fx=fx,
        fob_base=fob_base,
        cfr_base=cfr_base,
        exw_base=exw_base,
        insurance_unit=insurance_unit,
        profit_scope=profit_scope,
        ocean_unit=ocean_unit,
    )

    reverse = None
    buyer_target = inputs.get("buyer_target_price_usd")
    if buyer_target not in (None, ""):
        reverse = _reverse_margin(
            target_usd=_d(buyer_target),
            term=quote_term,
            qty=qty,
            fx=fx,
            fob_base=fob_base,
            cfr_base=cfr_base,
            exw_base=exw_base,
            insurance_unit=insurance_unit,
            profit_scope=profit_scope,
            ocean_unit=ocean_unit,
        )

    min_margin = _d(inputs.get("min_margin_rate") if inputs.get("min_margin_rate") is not None else 0.15)
    check_margin = reverse["sales_margin"] if reverse else order["sales_margin"]
    below_floor = check_margin + 1e-12 < float(min_margin)
    below_breakeven = quoted_unit + 1e-12 < breakeven[quote_term]

    warnings = list(hints)
    moq = inputs.get("moq")
    if moq not in (None, "") and float(qty) < float(moq):
        warnings.append(f"报价数量 {qty} 低于起订量 {moq}")
    if below_breakeven:
        warnings.append(f"{quote_term} 对外报价低于保本价")
    if below_floor:
        warnings.append(
            f"测算售价毛利率 {check_margin:.2%} 低于最低毛利红线 {float(min_margin):.2%}"
        )

    return {
        "inputs": _public_inputs(inputs),
        "purchase": {
            "ex_vat_cny": _f(purchase_ex_vat),
            "inc_vat_cny": _f(purchase_inc_vat),
            "rebate_unit_cny": _f(rebate_unit),
            "net_cny": _f(purchase_net),
            "tax_gap_cny": _f(tax_gap),
        },
        "cost_base_cny": {
            "exw": _f(exw_base),
            "fob": _f(fob_base),
            "cfr": _f(cfr_base),
            "domestic_unit": _f(domestic_unit),
            "ocean_unit_usd": _f(ocean_unit),
            "insurance_unit_usd": _f(insurance_unit),
        },
        "profit_k": _f(k),
        "prices_exact_usd": {term: _f(prices_exact[term]) for term in TERMS},
        "quoted_usd": quoted,
        "breakeven_usd": breakeven,
        "order_amount_usd": {term: _round(_d(quoted[term]) * qty, decimals) for term in TERMS},
        "quote_term": quote_term,
        "quoted_unit_usd": quoted_unit,
        "order": order,
        "rebate_total_cny": _f(rebate_unit * qty) if include_rebate else 0.0,
        "reverse": reverse,
        "min_margin_rate": float(min_margin),
        "below_margin_floor": below_floor,
        "below_breakeven": below_breakeven,
        "warnings": warnings,
        "formula_note": "FOB = (采购净成本 + 包装 + 国内费用单件) × 利润系数 ÷ 汇率；CIF 按投保加成反推。",
    }


def _term_prices(
    *,
    exw_base: Decimal,
    fob_base: Decimal,
    cfr_base: Decimal,
    ocean_unit: Decimal,
    fx: Decimal,
    k: Decimal,
    profit_scope: str,
    insurance_mode: str,
    insurance_rate: Decimal,
    insurance_markup: Decimal,
    insurance_fixed: Decimal,
) -> dict[str, Decimal]:
    exw = exw_base * k / fx
    fob = fob_base * k / fx
    if profit_scope == "international":
        cfr = cfr_base * k / fx
        if insurance_mode == "fixed":
            cif = cfr + insurance_fixed * k
        else:
            cif = cfr / (1 - insurance_markup * insurance_rate)
    else:
        cfr = fob + ocean_unit
        if insurance_mode == "fixed":
            cif = cfr + insurance_fixed
        else:
            cif = cfr / (1 - insurance_markup * insurance_rate)
    return {"EXW": exw, "FOB": fob, "CFR": cfr, "CIF": cif}


def _term_cost_cny(
    *,
    term: str,
    exw_base: Decimal,
    fob_base: Decimal,
    cfr_base: Decimal,
    insurance_unit: Decimal,
    fx: Decimal,
    profit_scope: str,
    ocean_unit: Decimal,
) -> Decimal:
    if term == "EXW":
        return exw_base
    if term == "FOB":
        return fob_base
    if profit_scope == "international":
        if term == "CFR":
            return cfr_base
        return cfr_base + insurance_unit * fx
    if term == "CFR":
        return fob_base + ocean_unit * fx
    return fob_base + ocean_unit * fx + insurance_unit * fx


def _order_metrics(
    *,
    term: str,
    quoted_unit: float,
    qty: Decimal,
    fx: Decimal,
    fob_base: Decimal,
    cfr_base: Decimal,
    exw_base: Decimal,
    insurance_unit: Decimal,
    profit_scope: str,
    ocean_unit: Decimal,
) -> dict[str, Any]:
    unit_cost = _term_cost_cny(
        term=term,
        exw_base=exw_base,
        fob_base=fob_base,
        cfr_base=cfr_base,
        insurance_unit=insurance_unit,
        fx=fx,
        profit_scope=profit_scope,
        ocean_unit=ocean_unit,
    )
    revenue_cny = _d(quoted_unit) * fx * qty
    cost_cny = unit_cost * qty
    profit_cny = revenue_cny - cost_cny
    revenue_usd = revenue_cny / fx
    profit_usd = profit_cny / fx
    sales_margin = float(profit_cny / revenue_cny) if revenue_cny else 0.0
    markup = float(profit_cny / cost_cny) if cost_cny else 0.0
    return {
        "term": term,
        "revenue_cny": _f(revenue_cny),
        "revenue_usd": _f(revenue_usd),
        "cost_cny": _f(cost_cny),
        "profit_cny": _f(profit_cny),
        "profit_usd": _f(profit_usd),
        "sales_margin": sales_margin,
        "markup_rate": markup,
        "unit_cost_cny": _f(unit_cost),
    }


def _reverse_margin(
    *,
    target_usd: Decimal,
    term: str,
    qty: Decimal,
    fx: Decimal,
    fob_base: Decimal,
    cfr_base: Decimal,
    exw_base: Decimal,
    insurance_unit: Decimal,
    profit_scope: str,
    ocean_unit: Decimal,
) -> dict[str, Any]:
    metrics = _order_metrics(
        term=term,
        quoted_unit=float(target_usd),
        qty=qty,
        fx=fx,
        fob_base=fob_base,
        cfr_base=cfr_base,
        exw_base=exw_base,
        insurance_unit=insurance_unit,
        profit_scope=profit_scope,
        ocean_unit=ocean_unit,
    )
    metrics["target_price_usd"] = _f(target_usd)
    return metrics


def _ocean_freight_usd(inputs: dict[str, Any], qty: Decimal, fx: Decimal) -> Decimal:
    mode = str(inputs.get("ocean_freight_mode") or "shipment")
    amount = _d(inputs.get("ocean_freight_amount") or 0)
    currency = str(inputs.get("ocean_freight_currency") or "USD").upper()
    amount_usd = amount / fx if currency == "CNY" else amount
    if mode == "shipment":
        return amount_usd / qty
    carton_cbm = _carton_cbm(inputs)
    units_per_carton = _optional_d(inputs.get("units_per_carton"))
    if mode == "cbm":
        if carton_cbm is None or not units_per_carton:
            raise CostCalcError(["按 CBM 计海运费需要完整装箱参数"])
        unit_cbm = carton_cbm / units_per_carton
        return amount_usd * unit_cbm
    alloc = str(inputs.get("container_alloc") or "per_unit")
    if alloc == "whole_order":
        return amount_usd / qty
    units_per_container = _optional_d(inputs.get("units_per_container"))
    if units_per_container is None:
        container_cbm = _optional_d(inputs.get("container_cbm"))
        if carton_cbm is None or not units_per_carton or container_cbm is None:
            raise CostCalcError(["按柜分摊需要每柜可装数，或柜内容积与装箱参数"])
        units_per_container = Decimal(int(container_cbm / carton_cbm)) * units_per_carton
    if units_per_container <= 0:
        raise CostCalcError(["每柜可装计价单位数必须大于 0"])
    return amount_usd / units_per_container


def _carton_cbm(inputs: dict[str, Any]) -> Decimal | None:
    length = _optional_d(inputs.get("carton_l_cm"))
    width = _optional_d(inputs.get("carton_w_cm"))
    height = _optional_d(inputs.get("carton_h_cm"))
    if length is None or width is None or height is None:
        return None
    return (length * width * height) / Decimal("1000000")


def _validate(inputs: dict[str, Any]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    hints: list[str] = []
    qty = _optional_d(inputs.get("quantity"))
    if qty is None or qty <= 0:
        errors.append("数量必须大于 0")
    fx = _optional_d(inputs.get("fx_cny_per_usd"))
    if fx is None or fx <= 0:
        errors.append("汇率必须大于 0，且填写 1 USD 兑多少 CNY")
    purchase = _optional_d(inputs.get("purchase_unit_price_cny"))
    if purchase is None or purchase <= 0:
        errors.append("采购单价必须大于 0")
    profit_mode = str(inputs.get("profit_mode") or "markup")
    rate = _optional_d(inputs.get("target_profit_rate"))
    if profit_mode not in PROFIT_MODES:
        errors.append("利润率口径只能是成本加成或售价毛利")
    if rate is None:
        errors.append("目标利润率不能为空")
    elif profit_mode == "margin" and rate >= 1:
        errors.append("售价毛利口径下目标利润率必须小于 100%")
    elif rate < 0:
        hints.append("目标利润率为负，请确认是否有意为之")
    elif profit_mode == "markup" and rate >= 1:
        hints.append("成本加成目标利润率达到或超过 100%")
    if bool(inputs.get("include_tax_rebate")):
        vat = _optional_d(inputs.get("vat_rate"))
        rebate = _optional_d(inputs.get("tax_rebate_rate"))
        if vat is None or vat < 0 or vat > 1:
            errors.append("计入退税时增值税率应在 0–100%")
        if rebate is None or rebate < 0 or rebate > 1:
            errors.append("计入退税时出口退税率应在 0–100%")
        if vat is not None and rebate is not None and rebate > vat:
            hints.append("退税率高于增值税率，请核对官方口径")
    insurance_mode = str(inputs.get("insurance_mode") or "rate")
    if insurance_mode == "rate":
        ins_rate = _optional_d(inputs.get("insurance_rate") or 0) or Decimal("0")
        markup = _optional_d(inputs.get("insurance_markup") or 0) or Decimal("0")
        if ins_rate < 0 or markup < 0:
            errors.append("保险费率与投保加成不能为负")
        elif markup * ins_rate >= 1:
            errors.append("投保加成 × 保险费率必须小于 1")
    freight_mode = str(inputs.get("ocean_freight_mode") or "shipment")
    if freight_mode not in FREIGHT_MODES:
        errors.append("海运费计费方式无效")
    if freight_mode == "cbm" and (
        _carton_cbm(inputs) is None or not _optional_d(inputs.get("units_per_carton"))
    ):
        errors.append("按 CBM 需要装箱参数")
    if freight_mode == "container":
        alloc = str(inputs.get("container_alloc") or "per_unit")
        if alloc == "per_unit" and _optional_d(inputs.get("units_per_container")) is None:
            if _optional_d(inputs.get("container_cbm")) is None or _carton_cbm(inputs) is None:
                errors.append("按柜需要每柜可装数或柜内容积")
    if freight_mode == "shipment" and (
        _carton_cbm(inputs) is None or not inputs.get("units_per_carton")
    ):
        hints.append("装箱参数不完整；按整票均摊时仍可计算")
    term = str(inputs.get("quote_term") or "FOB").upper()
    if term not in TERMS:
        errors.append("报价术语只能是 EXW/FOB/CFR/CIF")
    return errors, hints


def _profit_k(mode: str, rate: Decimal) -> Decimal:
    if mode == "margin":
        return Decimal("1") / (Decimal("1") - rate)
    return Decimal("1") + rate


def _round(value: Decimal, digits: int) -> float:
    quant = Decimal("1") if digits <= 0 else Decimal("0.1") ** digits
    return float(value.quantize(quant, rounding=ROUND_HALF_UP))


def _d(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value in (None, ""):
        return Decimal("0")
    return Decimal(str(value))


def _optional_d(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    return _d(value)


def _f(value: Decimal) -> float:
    return float(value)


def _public_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    data = dict(inputs)
    if data.get("moq") not in (None, ""):
        data["moq"] = float(data["moq"])
    return data


def ceil_cartons(quantity: float, units_per_carton: float) -> int:
    return int(math.ceil(quantity / units_per_carton))
