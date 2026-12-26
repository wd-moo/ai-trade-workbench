"""客户管理独立导入层：海关提单数据导入（按采购商 + HS 编码归并）与客户名录/展会/黄页批量导入。

与搜索获客流水线完全解耦；仅使用标准库安全解析 CSV / .xlsx（大小上限、防 Zip 炸弹、防 XML 实体扩展、多编码容错、公式注入防护）。
"""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from ..export import safe_cell
from ..pipeline.safe_url import UnsafeURL, normalize_public_website
from ..pipeline.textutil import normalize_domain, normalize_name
from .store import (
    WORKSPACE_ID,
    add_activity,
    find_customer_by_domain,
    find_customer_by_name,
    insert_customer,
    update_customer,
)

MAX_IMPORT_FILE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_UNCOMPRESSED_XLSX_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_ZIP_MEMBERS = 64
MAX_CRM_IMPORT_ROWS = 500

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")
_XLSX_MAIN_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_CELL_REF_RE = re.compile(r"^([A-Za-z]+)\d+$")


def _clean_raw(value: Any) -> str:
    if value is None:
        return ""
    return _CONTROL_CHARS.sub("", str(value)).strip()


def _safe_text(value: Any, max_len: int = 300) -> str:
    cleaned = _clean_raw(value)[:max_len]
    return safe_cell(cleaned) if cleaned else ""


def _decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _assert_safe_xml_bytes(xml_bytes: bytes) -> None:
    head = xml_bytes[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in xml_bytes.upper():
        raise ValueError("Excel XML 含有禁止的 DTD / ENTITY 声明，已拒绝解析")


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _parse_xlsx_bytes(raw: bytes) -> list[dict[str, str]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError("无效的 .xlsx 文件（压缩包损坏或格式不正确）") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_MEMBERS:
            raise ValueError("Excel 内部文件条目过多，已按安全策略拒绝")
        total_uncompressed = sum(max(0, info.file_size) for info in infos)
        if total_uncompressed > MAX_UNCOMPRESSED_XLSX_BYTES:
            raise ValueError("Excel 解压后体积超过安全上限（8MB），已拒绝解析")

        names = set(zf.namelist())
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_raw = zf.read("xl/sharedStrings.xml")
            _assert_safe_xml_bytes(ss_raw)
            ss_root = ET.fromstring(ss_raw)
            for si in ss_root.findall(f"{_XLSX_MAIN_NS}si"):
                parts = [t.text or "" for t in si.iter(f"{_XLSX_MAIN_NS}t")]
                shared_strings.append("".join(parts))

        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in names:
            candidates = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not candidates:
                raise ValueError("Excel 文件中未找到工作表")
            sheet_name = candidates[0]

        sheet_raw = zf.read(sheet_name)
        _assert_safe_xml_bytes(sheet_raw)
        sheet_root = ET.fromstring(sheet_raw)

        matrix: list[list[str]] = []
        for row_el in sheet_root.iter(f"{_XLSX_MAIN_NS}row"):
            row_cells: dict[int, str] = {}
            next_col = 0
            for cell_el in row_el.findall(f"{_XLSX_MAIN_NS}c"):
                ref = cell_el.attrib.get("r") or ""
                m = _CELL_REF_RE.match(ref)
                col_idx = _col_letters_to_index(m.group(1)) if m else next_col
                next_col = col_idx + 1
                cell_type = cell_el.attrib.get("t") or ""
                val_text = ""
                if cell_type == "inlineStr":
                    is_el = cell_el.find(f"{_XLSX_MAIN_NS}is")
                    if is_el is not None:
                        val_text = "".join(t.text or "" for t in is_el.iter(f"{_XLSX_MAIN_NS}t"))
                else:
                    v_el = cell_el.find(f"{_XLSX_MAIN_NS}v")
                    raw_v = (v_el.text or "") if v_el is not None else ""
                    if cell_type == "s":
                        try:
                            s_idx = int(raw_v)
                            val_text = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                        except ValueError:
                            val_text = ""
                    else:
                        val_text = raw_v
                row_cells[col_idx] = _clean_raw(val_text)
            if not row_cells:
                continue
            max_idx = min(max(row_cells), 63)
            matrix.append([row_cells.get(i, "") for i in range(max_idx + 1)])
            if len(matrix) > MAX_CRM_IMPORT_ROWS + 1:
                raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")

    return _matrix_to_dicts(matrix)


def _matrix_to_dicts(matrix: list[list[str]]) -> list[dict[str, str]]:
    non_empty = [row for row in matrix if any(cell.strip() for cell in row)]
    if len(non_empty) < 2:
        return []
    headers = [_clean_raw(h) for h in non_empty[0]]
    rows: list[dict[str, str]] = []
    for raw_row in non_empty[1:]:
        if len(rows) >= MAX_CRM_IMPORT_ROWS:
            raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")
        item: dict[str, str] = {}
        for idx, header in enumerate(headers):
            if not header:
                continue
            item[header] = _clean_raw(raw_row[idx]) if idx < len(raw_row) else ""
        if any(v for v in item.values()):
            rows.append(item)
    return rows


def parse_tabular_text(text: str) -> list[dict[str, str]]:
    cleaned = _CONTROL_CHARS.sub("", (text or "").lstrip("\ufeff"))
    if len(cleaned.encode("utf-8")) > MAX_IMPORT_FILE_BYTES:
        raise ValueError("导入文本过大（上限 2MB）")
    lines = [line for line in cleaned.splitlines() if line.strip()]
    if len(lines) < 2:
        return []
    sample = "\n".join(lines[:5])
    delimiter = ","
    for cand in (",", "\t", ";"):
        if sample.splitlines()[0].count(cand) > sample.splitlines()[0].count(delimiter):
            delimiter = cand
    reader = csv.reader(io.StringIO(cleaned), delimiter=delimiter)
    matrix: list[list[str]] = []
    for row in reader:
        if not any((c or "").strip() for c in row):
            continue
        matrix.append([_clean_raw(c) for c in row[:64]])
        if len(matrix) > MAX_CRM_IMPORT_ROWS + 1:
            raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")
    return _matrix_to_dicts(matrix)


def parse_tabular_bytes(raw: bytes, filename: str = "") -> list[dict[str, str]]:
    if not raw:
        raise ValueError("上传文件为空")
    if len(raw) > MAX_IMPORT_FILE_BYTES:
        raise ValueError("导入文件过大（上限 2MB）")
    lower_name = (filename or "").lower().strip()
    if raw.startswith(b"\xd0\xcf\x11\xe0") or lower_name.endswith(".xls"):
        raise ValueError("暂不支持旧版二进制 .xls 格式，请另存为 .xlsx 或 .csv 后导入")
    if raw.startswith(b"PK\x03\x04") or lower_name.endswith(".xlsx"):
        return _parse_xlsx_bytes(raw)
    return parse_tabular_text(_decode_text_bytes(raw))


def _norm_col_key(key: str) -> str:
    return re.sub(r"[\s_\-()/（）]+", "", _clean_raw(key).lower())


def _pick_field(mapped: dict[str, Any], aliases: tuple[str, ...]) -> str:
    for alias in aliases:
        val = mapped.get(alias)
        if val is not None and str(val).strip():
            return _clean_raw(val)
    return ""


def _parse_amount(raw: str) -> float | None:
    if not raw:
        return None
    cleaned = re.sub(r"[,$\s¥€£USDusd]+", "", raw)
    try:
        num = float(cleaned)
    except ValueError:
        return None
    if num < 0 or num != num:  # reject negative / NaN
        return None
    return round(num, 2)


def _normalize_hs(raw: str) -> tuple[str, str]:
    """返回 (用于归并的纯数字/字母键, 用于展示的清洗后 HS 编码)。"""
    text = _clean_raw(raw)
    digits = re.sub(r"[^0-9A-Za-z]", "", text).upper()[:16]
    display = re.sub(r"[^0-9A-Za-z.\-]", "", text).upper()[:20]
    if not digits:
        return "UNSPECIFIED", ""
    return digits, display or digits


def _optional_clean_website(raw: str) -> tuple[str, str]:
    text = _clean_raw(raw)
    if not text:
        return "", ""
    try:
        site = normalize_public_website(text)
        return site, normalize_domain(site)
    except (UnsafeURL, ValueError):
        return "", ""


def _optional_clean_email(raw: str) -> str:
    text = _clean_raw(raw)
    if not text or "@" not in text or " " in text or len(text) > 160:
        return ""
    if text[0] in {"=", "+", "-", "@", "＝", "＋", "－", "＠"}:
        return ""
    return text


_BUYER_ALIASES = (
    "buyername",
    "buyer",
    "importer",
    "importername",
    "consignee",
    "consigneename",
    "companyname",
    "company",
    "name",
    "采购商",
    "采购商名称",
    "采购商公司名",
    "进口商",
    "收货人",
    "公司名",
    "公司名称",
    "客户名称",
    "客户",
)
_HS_ALIASES = ("hscode", "hs", "tariffcode", "harmonizedcode", "hs编码", "海关编码", "商品编码", "税号")
_COUNTRY_ALIASES = ("country", "buyercountry", "destinationcountry", "origincountry", "国家", "采购国", "目的国", "国家地区")
_PRODUCT_ALIASES = ("productdesc", "product", "productdescription", "goodsdesc", "goods", "description", "产品描述", "商品描述", "货描", "商品名称", "品名")
_AMOUNT_ALIASES = ("amountusd", "valueusd", "cifusd", "fobusd", "totalusd", "amount", "value", "expectedamountusd", "金额", "采购金额", "金额usd", "总金额", "货值")
_DATE_ALIASES = ("date", "shipmentdate", "arrivaldate", "tradedate", "billdate", "日期", "提单日期", "交易日期", "到港日期")
_WEBSITE_ALIASES = ("website", "url", "homepage", "domain", "官网", "网址", "网站")
_EMAIL_ALIASES = ("email", "contactemail", "mail", "邮箱", "电子邮箱", "联系邮箱")
_CONTACT_ALIASES = ("contact", "contactname", "fullname", "person", "联系人", "姓名")
_SOURCE_ALIASES = ("source", "sourcelabel", "channel", "origin", "exhibition", "来源", "来源渠道", "获客途径", "展会")
_NOTE_ALIASES = ("notes", "note", "remark", "remarks", "booth", "address", "备注", "展位号", "地址")


def import_customs_records(
    profile_id: int,
    rows: list[dict[str, Any]],
    *,
    source_label: str = "海关提单数据",
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any]:
    if not rows:
        raise ValueError("没有可导入的海关数据行")
    if len(rows) > MAX_CRM_IMPORT_ROWS:
        raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")

    safe_source = _safe_text(source_label or "海关提单数据", 80) or "海关提单数据"
    # 第一步：按 (规范化采购商公司名, 规范化 HS 编码) 归并多笔提单
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    skipped_rows = 0

    for raw_row in rows:
        if not isinstance(raw_row, dict):
            skipped_rows += 1
            continue
        mapped = {_norm_col_key(str(k)): v for k, v in raw_row.items() if k is not None}
        raw_buyer = _pick_field(mapped, _BUYER_ALIASES)
        buyer_key = normalize_name(raw_buyer)
        if not buyer_key:
            skipped_rows += 1
            continue
        hs_key, hs_display = _normalize_hs(_pick_field(mapped, _HS_ALIASES))
        country = _pick_field(mapped, _COUNTRY_ALIASES)
        product = _pick_field(mapped, _PRODUCT_ALIASES)
        amount = _parse_amount(_pick_field(mapped, _AMOUNT_ALIASES))
        ship_date = _pick_field(mapped, _DATE_ALIASES)[:32]
        website, domain = _optional_clean_website(_pick_field(mapped, _WEBSITE_ALIASES))
        email = _optional_clean_email(_pick_field(mapped, _EMAIL_ALIASES))

        g_key = (buyer_key, hs_key)
        bucket = grouped.get(g_key)
        if bucket is None:
            bucket = {
                "buyer_key": buyer_key,
                "company_name": _safe_text(raw_buyer, 160),
                "hs_key": hs_key,
                "hs_code": _safe_text(hs_display, 24),
                "shipment_count": 0,
                "total_amount_usd": 0.0,
                "latest_date": "",
                "products": [],
                "country": _safe_text(country, 64),
                "website": website,
                "domain": domain,
                "email": email,
            }
            grouped[g_key] = bucket
        bucket["shipment_count"] += 1
        if amount is not None:
            bucket["total_amount_usd"] = round(bucket["total_amount_usd"] + amount, 2)
        if ship_date and ship_date > bucket["latest_date"]:
            bucket["latest_date"] = _safe_text(ship_date, 32)
        if product:
            safe_prod = _safe_text(product, 120)
            if safe_prod and safe_prod not in bucket["products"] and len(bucket["products"]) < 5:
                bucket["products"].append(safe_prod)
        if country and not bucket["country"]:
            bucket["country"] = _safe_text(country, 64)
        if website and not bucket["website"]:
            bucket["website"] = website
            bucket["domain"] = domain
        if email and not bucket["email"]:
            bucket["email"] = email

    if not grouped:
        raise ValueError("未识别到有效的采购商名称列（支持 buyer_name / company_name / importer / 采购商 / 进口商 等列名）")

    # 第二步：按采购商聚合各 HS 编码归并组并落入 CRM 客户库
    buyers: dict[str, list[dict[str, Any]]] = {}
    for bucket in grouped.values():
        buyers.setdefault(bucket["buyer_key"], []).append(bucket)

    created = 0
    updated = 0
    customer_ids: list[int] = []
    merged_groups_out: list[dict[str, Any]] = []

    for buyer_key, buckets in buyers.items():
        first = buckets[0]
        domain = next((b["domain"] for b in buckets if b["domain"]), "")
        website = next((b["website"] for b in buckets if b["website"]), "")
        country = next((b["country"] for b in buckets if b["country"]), "")
        email = next((b["email"] for b in buckets if b["email"]), "")

        existing = find_customer_by_domain(profile_id, domain, workspace_id=workspace_id) if domain else None
        if existing is None:
            existing = find_customer_by_name(profile_id, first["company_name"], workspace_id=workspace_id)

        prev_summary: list[dict[str, Any]] = list((existing or {}).get("customs_summary") or [])
        summary_by_hs: dict[str, dict[str, Any]] = {
            str(entry.get("hs_key") or entry.get("hs_code") or "UNSPECIFIED"): dict(entry)
            for entry in prev_summary
            if isinstance(entry, dict)
        }

        for b in buckets:
            group_record = {
                "company_name": b["company_name"],
                "hs_key": b["hs_key"],
                "hs_code": b["hs_code"],
                "shipment_count": b["shipment_count"],
                "total_amount_usd": b["total_amount_usd"],
                "latest_date": b["latest_date"],
                "products": list(b["products"]),
            }
            merged_groups_out.append(group_record)
            prior = summary_by_hs.get(b["hs_key"])
            if prior:
                prior["shipment_count"] = int(prior.get("shipment_count") or 0) + b["shipment_count"]
                prior["total_amount_usd"] = round(float(prior.get("total_amount_usd") or 0.0) + b["total_amount_usd"], 2)
                if b["latest_date"] and b["latest_date"] > str(prior.get("latest_date") or ""):
                    prior["latest_date"] = b["latest_date"]
                prods = list(prior.get("products") or [])
                for p in b["products"]:
                    if p not in prods and len(prods) < 5:
                        prods.append(p)
                prior["products"] = prods
            else:
                summary_by_hs[b["hs_key"]] = dict(group_record)

        merged_summary = list(summary_by_hs.values())
        hs_codes = [s["hs_code"] for s in merged_summary if s.get("hs_code")]
        total_shipments = sum(int(s.get("shipment_count") or 0) for s in merged_summary)
        total_usd = round(sum(float(s.get("total_amount_usd") or 0.0) for s in merged_summary), 2)
        hs_note = f"HS {', '.join(hs_codes)}" if hs_codes else "未注明 HS"
        summary_note = _safe_text(f"[{safe_source}] 归并 {total_shipments} 票提单（{hs_note}），累计采购额 {total_usd} USD", 300)

        if existing:
            customer = update_customer(
                int(existing["id"]),
                website=existing.get("website") or website,
                domain=existing.get("domain") or domain,
                country=existing.get("country") or country,
                email=existing.get("email") or email,
                expected_amount_usd=total_usd if total_usd > 0 else existing.get("expected_amount_usd"),
                acquisition_channel=existing.get("acquisition_channel") or "customs_import",
                source_label=safe_source,
                hs_codes=hs_codes,
                customs_summary=merged_summary,
                notes=summary_note if not existing.get("notes") else _safe_text(f"{existing['notes']}；{summary_note}", 500),
            )
            updated += 1
        else:
            customer = insert_customer(
                {
                    "workspace_id": workspace_id,
                    "profile_id": profile_id,
                    "company_name": first["company_name"],
                    "domain": domain,
                    "website": website,
                    "country": country,
                    "email": email,
                    "stage": "lead",
                    "expected_amount_usd": total_usd if total_usd > 0 else None,
                    "notes": summary_note,
                    "acquisition_channel": "customs_import",
                    "source_label": safe_source,
                    "hs_codes": hs_codes,
                    "customs_summary": merged_summary,
                }
            )
            created += 1

        cid = int(customer["id"])
        customer_ids.append(cid)
        add_activity(
            profile_id=profile_id,
            customer_id=cid,
            activity_type="customs_import",
            title="海关数据导入归并",
            content=summary_note,
            workspace_id=workspace_id,
        )

    return {
        "ok": True,
        "channel": "customs_import",
        "source_label": safe_source,
        "input_rows": len(rows),
        "merged_groups": len(merged_groups_out),
        "created": created,
        "updated": updated,
        "skipped_rows": skipped_rows,
        "customer_ids": customer_ids,
        "groups": merged_groups_out,
        "auto_send": False,
    }


def import_customer_directory(
    profile_id: int,
    rows: list[dict[str, Any]],
    *,
    source_label: str = "客户名单导入",
    source_channel: str = "customer_import",
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any]:
    if not rows:
        raise ValueError("没有可导入的客户名单行")
    if len(rows) > MAX_CRM_IMPORT_ROWS:
        raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")

    from ..pipeline.channels import normalize_channel

    normalized_ch = normalize_channel(source_channel)
    if normalized_ch == "unknown":
        normalized_ch = "customer_import"
    default_label = _safe_text(source_label or "客户名单导入", 80) or "客户名单导入"

    created = 0
    updated = 0
    skipped = 0
    customer_ids: list[int] = []

    for raw_row in rows:
        if not isinstance(raw_row, dict):
            skipped += 1
            continue
        mapped = {_norm_col_key(str(k)): v for k, v in raw_row.items() if k is not None}
        raw_name = _pick_field(mapped, _BUYER_ALIASES)
        website, domain = _optional_clean_website(_pick_field(mapped, _WEBSITE_ALIASES))
        email = _optional_clean_email(_pick_field(mapped, _EMAIL_ALIASES))
        if not raw_name and domain:
            raw_name = domain
        if not normalize_name(raw_name):
            skipped += 1
            continue

        company_name = _safe_text(raw_name, 160)
        country = _safe_text(_pick_field(mapped, _COUNTRY_ALIASES), 64)
        contact = _safe_text(_pick_field(mapped, _CONTACT_ALIASES), 80)
        row_source = _safe_text(_pick_field(mapped, _SOURCE_ALIASES), 80) or default_label
        raw_note = _pick_field(mapped, _NOTE_ALIASES)
        amount = _parse_amount(_pick_field(mapped, _AMOUNT_ALIASES))

        note_parts = [p for p in (f"来源：{row_source}", f"联系人：{contact}" if contact else "", _clean_raw(raw_note)) if p]
        combined_note = _safe_text(" · ".join(note_parts), 400)

        existing = find_customer_by_domain(profile_id, domain, workspace_id=workspace_id) if domain else None
        if existing is None:
            existing = find_customer_by_name(profile_id, company_name, workspace_id=workspace_id)

        if existing:
            customer = update_customer(
                int(existing["id"]),
                website=existing.get("website") or website,
                domain=existing.get("domain") or domain,
                country=existing.get("country") or country,
                email=existing.get("email") or email,
                expected_amount_usd=amount if amount is not None and existing.get("expected_amount_usd") is None else existing.get("expected_amount_usd"),
                acquisition_channel=existing.get("acquisition_channel") or normalized_ch,
                source_label=row_source,
                notes=combined_note if not existing.get("notes") else existing.get("notes"),
            )
            updated += 1
        else:
            customer = insert_customer(
                {
                    "workspace_id": workspace_id,
                    "profile_id": profile_id,
                    "company_name": company_name,
                    "domain": domain,
                    "website": website,
                    "country": country,
                    "email": email,
                    "stage": "lead",
                    "expected_amount_usd": amount,
                    "notes": combined_note,
                    "acquisition_channel": normalized_ch,
                    "source_label": row_source,
                }
            )
            created += 1

        cid = int(customer["id"])
        if cid not in customer_ids:
            customer_ids.append(cid)
        add_activity(
            profile_id=profile_id,
            customer_id=cid,
            activity_type="customer_import",
            title=f"客户名录导入（{row_source}）",
            content=combined_note,
            workspace_id=workspace_id,
        )

    if created == 0 and updated == 0:
        raise ValueError("未识别到有效的客户公司名称列（支持 company_name / name / 公司名 / 客户名称 等列名）")

    return {
        "ok": True,
        "channel": normalized_ch,
        "source_label": default_label,
        "input_rows": len(rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "customer_ids": customer_ids,
        "auto_send": False,
    }
