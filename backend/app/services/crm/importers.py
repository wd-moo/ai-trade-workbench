"""客户管理独立导入层：海关提单数据导入（按采购商 + HS 编码归并）与客户名录/展会/黄页批量导入。

与搜索获客流水线完全解耦；仅使用标准库安全解析 CSV / .xlsx（大小上限、防 Zip 炸弹、防 XML 实体扩展、多编码容错、公式注入防护）。
"""

from __future__ import annotations

import csv
import io
import re
import struct
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
import zipfile
import zlib
from typing import Any

from ..export import safe_cell
from ..pipeline.safe_url import UnsafeURL, normalize_public_website
from ..pipeline.textutil import normalize_domain, normalize_name
from ..profile_links import merge_profile_ids, safe_optional_profile_id
from .dedup import (
    build_nondestructive_merge_patch,
    check_suppression_hit,
    find_matching_record,
    normalize_company_key,
    normalize_location_token,
    prepare_candidate,
)
from .store import (
    WORKSPACE_ID,
    add_activity,
    find_customer_by_domain,
    find_customer_by_name,
    insert_customer,
    list_customers,
    update_customer,
)

MAX_IMPORT_FILE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_UNCOMPRESSED_XLSX_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_ZIP_MEMBERS = 64
MAX_CRM_IMPORT_ROWS = 500
MAX_SHARED_STRINGS = 50_000
MAX_CELL_CHARS = 1000
MAX_COLUMNS = 64
_STREAM_CHUNK_BYTES = 65536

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


_DTD_FORBIDDEN_MSG = "Excel XML 含有禁止的 DTD / ENTITY 声明，已拒绝解析"
_ZIP_BUDGET_EXCEEDED_MSG = "Excel 解压后体积超过安全上限（8MB），已拒绝解析"


def _deny_dtd_or_entity(*_args: Any) -> None:
    raise ValueError(_DTD_FORBIDDEN_MSG)


def _assert_safe_xml_bytes(xml_bytes: bytes) -> None:
    # 1. 去 \x00 全量字节预检：同时覆盖 UTF-8、UTF-16LE/BE、UTF-32LE/BE 及超长前导空白
    collapsed = xml_bytes.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in collapsed or b"<!ENTITY" in collapsed:
        raise ValueError(_DTD_FORBIDDEN_MSG)

    # 2. 按 BOM / 4字节特征尝试文本解码二次预检（覆盖 UTF-32 等 Expat 不原生支持的编码）
    detected_enc = ""
    if xml_bytes.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        detected_enc = "utf-32"
    elif xml_bytes[:4] in (b"<\x00\x00\x00", b" \x00\x00\x00", b"\t\x00\x00\x00", b"\n\x00\x00\x00", b"\r\x00\x00\x00"):
        detected_enc = "utf-32-le"
    elif xml_bytes[:4] in (b"\x00\x00\x00<", b"\x00\x00\x00 ", b"\x00\x00\x00\t", b"\x00\x00\x00\n", b"\x00\x00\x00\r"):
        detected_enc = "utf-32-be"
    elif xml_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        detected_enc = "utf-16"
    elif xml_bytes[:2] in (b"<\x00", b" \x00", b"\t\x00", b"\n\x00", b"\r\x00"):
        detected_enc = "utf-16-le"
    elif xml_bytes[:2] in (b"\x00<", b"\x00 ", b"\x00\t", b"\x00\n", b"\x00\r"):
        detected_enc = "utf-16-be"

    if detected_enc:
        try:
            decoded_upper = xml_bytes.decode(detected_enc, errors="ignore").upper()
            if "<!DOCTYPE" in decoded_upper or "<!ENTITY" in decoded_upper:
                raise ValueError(_DTD_FORBIDDEN_MSG)
        except LookupError:
            pass


def _safe_parse_xml(xml_bytes: bytes) -> ET.Element:
    """编码无关地拦截一切 DTD / ENTITY 声明，并统一将 XML 语法错误收敛为 ValueError。"""
    _assert_safe_xml_bytes(xml_bytes)
    ep = expat.ParserCreate()
    ep.StartDoctypeDeclHandler = _deny_dtd_or_entity
    ep.EntityDeclHandler = _deny_dtd_or_entity
    ep.UnparsedEntityDeclHandler = _deny_dtd_or_entity
    ep.NotationDeclHandler = _deny_dtd_or_entity
    ep.ExternalEntityRefHandler = _deny_dtd_or_entity
    try:
        ep.Parse(xml_bytes, True)
    except ValueError:
        raise
    except expat.ExpatError as exc:
        raise ValueError("Excel 内部 XML 结构损坏或编码不受支持，无法解析") from exc

    try:
        return ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError("Excel 内部 XML 结构损坏，无法解析") from exc


def _read_zip_member_bounded(zf: zipfile.ZipFile, name: str, remaining_budget: int) -> tuple[bytes, int]:
    """有界流式解压单个 ZIP 条目：绝不信任 ZIP 头部的 file_size，按真实解压字节数累计扣减预算。"""
    if remaining_budget <= 0:
        raise ValueError(_ZIP_BUDGET_EXCEEDED_MSG)
    info = zf.getinfo(name)
    if info.flag_bits & 0x1:
        raise ValueError("不支持带密码保护的加密 Excel 文件，请解除密码后再导入")
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError("不支持的 Excel 压缩算法，请使用标准 .xlsx 格式保存后重试")
    if info.file_size > remaining_budget:
        raise ValueError(_ZIP_BUDGET_EXCEEDED_MSG)

    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as fp:
        while True:
            step = min(_STREAM_CHUNK_BYTES, remaining_budget - total + 1)
            piece = fp.read(max(1, step))
            if not piece:
                break
            total += len(piece)
            if total > remaining_budget:
                raise ValueError(_ZIP_BUDGET_EXCEEDED_MSG)
            chunks.append(piece)
        # 防伪造极小 file_size 头夹带未消费压缩流（如篡改目录头 file_size=100 但实际压缩流仍有剩余数据）
        compress_left = getattr(fp, "_compress_left", 0)
        decompressor = getattr(fp, "_decompressor", None)
        unconsumed = getattr(decompressor, "unconsumed_tail", b"") if decompressor is not None else b""
        eof_flag = getattr(decompressor, "eof", True) if decompressor is not None else True
        if compress_left > 0 or unconsumed or not eof_flag:
            raise ValueError("无效或已损坏的 .xlsx 文件（压缩流长度与目录头不一致）")

    return b"".join(chunks), remaining_budget - total


def _extract_bounded_text(parent: ET.Element, tag: str, limit: int = MAX_CELL_CHARS) -> str:
    parts: list[str] = []
    acc = 0
    for node in parent.iter(tag):
        piece = node.text or ""
        if not piece:
            continue
        need = limit - acc
        if need <= 0:
            break
        clipped = piece[:need]
        parts.append(clipped)
        acc += len(clipped)
    return _clean_raw("".join(parts))[:limit]


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _parse_xlsx_bytes(raw: bytes) -> list[dict[str, str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_MEMBERS:
                raise ValueError("Excel 内部文件条目过多，已按安全策略拒绝")
            for info in infos:
                if info.flag_bits & 0x1:
                    raise ValueError("不支持带密码保护的加密 Excel 文件，请解除密码后再导入")
                if info.file_size > MAX_UNCOMPRESSED_XLSX_BYTES:
                    raise ValueError(_ZIP_BUDGET_EXCEEDED_MSG)

            remaining_budget = MAX_UNCOMPRESSED_XLSX_BYTES
            names = set(zf.namelist())
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_raw, remaining_budget = _read_zip_member_bounded(zf, "xl/sharedStrings.xml", remaining_budget)
                ss_root = _safe_parse_xml(ss_raw)
                for si in ss_root.findall(f"{_XLSX_MAIN_NS}si"):
                    if len(shared_strings) >= MAX_SHARED_STRINGS:
                        raise ValueError("Excel 共享字符串条目过多，已按安全策略拒绝")
                    # 入表时立即截断并清洗，杜绝多单元格引用同一超长共享字符串造成二次内存放大
                    shared_strings.append(_extract_bounded_text(si, f"{_XLSX_MAIN_NS}t", MAX_CELL_CHARS))

            sheet_name = "xl/worksheets/sheet1.xml"
            if sheet_name not in names:
                candidates = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
                if not candidates:
                    raise ValueError("Excel 文件中未找到工作表")
                sheet_name = candidates[0]

            sheet_raw, remaining_budget = _read_zip_member_bounded(zf, sheet_name, remaining_budget)
            sheet_root = _safe_parse_xml(sheet_raw)

            matrix: list[list[str]] = []
            for row_el in sheet_root.iter(f"{_XLSX_MAIN_NS}row"):
                row_cells: dict[int, str] = {}
                next_col = 0
                for cell_el in row_el.findall(f"{_XLSX_MAIN_NS}c"):
                    ref = cell_el.attrib.get("r") or ""
                    m = _CELL_REF_RE.match(ref)
                    col_idx = _col_letters_to_index(m.group(1)) if m else next_col
                    next_col = col_idx + 1
                    if col_idx >= MAX_COLUMNS:
                        continue
                    cell_type = cell_el.attrib.get("t") or ""
                    val_text = ""
                    if cell_type == "inlineStr":
                        is_el = cell_el.find(f"{_XLSX_MAIN_NS}is")
                        if is_el is not None:
                            val_text = _extract_bounded_text(is_el, f"{_XLSX_MAIN_NS}t", MAX_CELL_CHARS)
                    else:
                        v_el = cell_el.find(f"{_XLSX_MAIN_NS}v")
                        raw_v = (v_el.text or "")[:MAX_CELL_CHARS] if v_el is not None else ""
                        if cell_type == "s":
                            try:
                                s_idx = int(raw_v)
                                val_text = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                            except ValueError:
                                val_text = ""
                        else:
                            val_text = _clean_raw(raw_v)[:MAX_CELL_CHARS]
                    row_cells[col_idx] = val_text
                if not row_cells:
                    continue
                max_idx = min(max(row_cells), MAX_COLUMNS - 1)
                matrix.append([row_cells.get(i, "") for i in range(max_idx + 1)])
                if len(matrix) > MAX_CRM_IMPORT_ROWS + 1:
                    raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")
    except ValueError:
        raise
    except RuntimeError as exc:
        msg = str(exc).lower()
        if "encrypt" in msg or "password" in msg:
            raise ValueError("不支持带密码保护的加密 Excel 文件，请解除密码后再导入") from exc
        raise ValueError("Excel 文件读取异常，请检查文件是否完整或受保护") from exc
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, struct.error) as exc:
        raise ValueError("无效或已损坏的 .xlsx 文件（压缩包损坏或校验失败）") from exc
    except (ET.ParseError, expat.ExpatError) as exc:
        raise ValueError("Excel 内部 XML 结构损坏，无法解析") from exc
    except (UnicodeError, KeyError, IndexError, OverflowError) as exc:
        raise ValueError("Excel 文件内容格式异常，无法解析") from exc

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
    try:
        cleaned = _CONTROL_CHARS.sub("", (text or "").lstrip("\ufeff"))
    except UnicodeError as exc:
        raise ValueError("CSV 文本编码异常，请另存为 UTF-8 后导入") from exc
    if len(cleaned.encode("utf-8", errors="replace")) > MAX_IMPORT_FILE_BYTES:
        raise ValueError("导入文本过大（上限 2MB）")
    lines = [line for line in cleaned.splitlines() if line.strip()]
    if len(lines) < 2:
        return []
    sample = "\n".join(lines[:5])
    delimiter = ","
    for cand in (",", "\t", ";"):
        if sample.splitlines()[0].count(cand) > sample.splitlines()[0].count(delimiter):
            delimiter = cand
    matrix: list[list[str]] = []
    try:
        reader = csv.reader(io.StringIO(cleaned), delimiter=delimiter)
        for row in reader:
            if not any((c or "").strip() for c in row):
                continue
            matrix.append([_clean_raw(c)[:MAX_CELL_CHARS] for c in row[:MAX_COLUMNS]])
            if len(matrix) > MAX_CRM_IMPORT_ROWS + 1:
                raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")
    except ValueError:
        raise
    except (csv.Error, UnicodeError) as exc:
        raise ValueError("CSV 格式损坏（例如引号未闭合或存在非法字节），请检查后重新导入") from exc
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
    try:
        decoded = _decode_text_bytes(raw)
    except UnicodeError as exc:
        raise ValueError("文件编码无法识别，请另存为 UTF-8 CSV 或 .xlsx 后重试") from exc
    return parse_tabular_text(decoded)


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
_TITLE_ALIASES = ("contacttitle", "title", "jobtitle", "position", "role", "职位", "职务", "头衔")
_PHONE_ALIASES = ("phone", "tel", "telephone", "mobile", "电话", "手机号", "联系电话")
_WHATSAPP_ALIASES = ("whatsapp", "wa", "whatsappno", "whatsappnumber", "whatsapp账号")
_FOLLOWUP_ALIASES = ("nextfollowupat", "nextactiondue", "followupat", "followupdate", "下次跟进时间", "跟进日期")
_CITY_ALIASES = ("city", "城市", "所在城市")
_SOURCE_ALIASES = ("source", "sourcelabel", "channel", "origin", "exhibition", "来源", "来源渠道", "获客途径", "展会")
_NOTE_ALIASES = ("notes", "note", "remark", "remarks", "booth", "address", "备注", "展位号", "地址")

ALLOWED_IMPORT_TARGETS = frozenset({"lead_pool", "crm"})
_LEAD_POOL_IMPORT_BATCH = 200


def resolve_import_target(
    *,
    target: str | None = None,
    into_lead_pool: bool | None = None,
    direct_import: bool = False,
) -> str:
    """解析海关/名录导入去向。direct_import=True 表示显式写入 CRM，并覆盖 target。"""
    if direct_import:
        return "crm"
    if into_lead_pool is True:
        return "lead_pool"
    if into_lead_pool is False:
        return "crm"
    raw = str(target or "lead_pool").strip().lower() or "lead_pool"
    if raw not in ALLOWED_IMPORT_TARGETS:
        raise ValueError("导入目标仅支持 lead_pool 或 crm")
    return raw


def _import_rows_to_lead_pool(
    profile_id: int | None,
    rows: list[dict[str, Any]],
    *,
    source_type: str,
) -> dict[str, Any]:
    from ..pipeline.runner import import_rows

    created = 0
    duplicates = 0
    merged_enriched = 0
    duplicate_unchanged = 0
    suppressed_skipped = 0
    noise_filtered = 0
    lead_ids: list[int] = []
    skipped_records: list[dict[str, Any]] = []
    if not rows:
        return {
            "created": 0,
            "duplicates": 0,
            "merged_enriched": 0,
            "duplicate_unchanged": 0,
            "suppressed_skipped": 0,
            "noise_filtered": 0,
            "lead_ids": [],
            "skipped_records": [],
        }
    for start in range(0, len(rows), _LEAD_POOL_IMPORT_BATCH):
        chunk = rows[start : start + _LEAD_POOL_IMPORT_BATCH]
        imported = import_rows(profile_id, chunk, source_type=source_type)
        created += int(imported.get("created") or 0)
        duplicates += int(imported.get("duplicates") or 0)
        merged_enriched += int(imported.get("merged_enriched") or 0)
        duplicate_unchanged += int(imported.get("duplicate_unchanged") or 0)
        suppressed_skipped += int(imported.get("suppressed_skipped") or 0)
        noise_filtered += int(imported.get("noise_filtered") or 0)
        for lid in imported.get("lead_ids") or []:
            lid_i = int(lid)
            if lid_i not in lead_ids:
                lead_ids.append(lid_i)
        skipped_records.extend(imported.get("skipped_records") or [])
    return {
        "created": created,
        "duplicates": duplicates,
        "merged_enriched": merged_enriched,
        "duplicate_unchanged": duplicate_unchanged,
        "suppressed_skipped": suppressed_skipped,
        "noise_filtered": noise_filtered,
        "lead_ids": lead_ids,
        "skipped_records": skipped_records,
    }


def _lead_pool_import_response(
    *,
    channel: str,
    source_label: str,
    direct_import: bool,
    input_rows: int,
    imported: dict[str, Any],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    merged = int(imported.get("duplicates") or 0)
    payload: dict[str, Any] = {
        "ok": True,
        "channel": channel,
        "source_label": source_label,
        "direct_import": bool(direct_import),
        "target": "lead_pool",
        "needs_cleaning": True,
        "input_rows": input_rows,
        "created": int(imported.get("created") or 0),
        "updated": merged,
        "merged": merged,
        "merged_enriched": int(imported.get("merged_enriched") or 0),
        "duplicate_unchanged": int(imported.get("duplicate_unchanged") or 0),
        "suppressed_skipped": int(imported.get("suppressed_skipped") or 0),
        "noise_filtered": int(imported.get("noise_filtered") or 0),
        "customer_ids": [],
        "lead_ids": list(imported.get("lead_ids") or []),
        "cleaning_recommended": True,
        "auto_send": False,
    }
    if extra:
        payload.update(extra)
    return payload


def import_customs_records(
    profile_id: int | None,
    rows: list[dict[str, Any]],
    *,
    source_label: str = "海关提单数据",
    direct_import: bool = False,
    target: str = "lead_pool",
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any]:
    eff_pid = safe_optional_profile_id(profile_id)
    eff_target = resolve_import_target(target=target, direct_import=direct_import)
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
        city = _pick_field(mapped, _CITY_ALIASES)
        phone = _pick_field(mapped, _PHONE_ALIASES)
        contact = _pick_field(mapped, _CONTACT_ALIASES)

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
                "city": _safe_text(city, 64),
                "website": website,
                "domain": domain,
                "email": email,
                "phone": _safe_text(phone, 40),
                "contact_name": _safe_text(contact, 80),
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
        if city and not bucket["city"]:
            bucket["city"] = _safe_text(city, 64)
        if website and not bucket["website"]:
            bucket["website"] = website
            bucket["domain"] = domain
        if email and not bucket["email"]:
            bucket["email"] = email
        if phone and not bucket["phone"]:
            bucket["phone"] = _safe_text(phone, 40)
        if contact and not bucket["contact_name"]:
            bucket["contact_name"] = _safe_text(contact, 80)

    if not grouped:
        raise ValueError("未识别到有效的采购商名称列（支持 buyer_name / company_name / importer / 采购商 / 进口商 等列名）")

    # 第二步：按采购商聚合各 HS 编码归并组并落入 CRM 客户库
    buyers: dict[str, list[dict[str, Any]]] = {}
    for bucket in grouped.values():
        buyers.setdefault(bucket["buyer_key"], []).append(bucket)

    if eff_target == "lead_pool":
        lead_rows: list[dict[str, Any]] = []
        merged_groups_out: list[dict[str, Any]] = []
        for _buyer_key, buckets in buyers.items():
            first = buckets[0]
            domain = next((b["domain"] for b in buckets if b["domain"]), "")
            website = next((b["website"] for b in buckets if b["website"]), "")
            country = next((b["country"] for b in buckets if b["country"]), "")
            city = next((b.get("city") for b in buckets if b.get("city")), "")
            email = next((b["email"] for b in buckets if b["email"]), "")
            phone = next((b.get("phone") for b in buckets if b.get("phone")), "")
            contact_name = next((b.get("contact_name") for b in buckets if b.get("contact_name")), "")
            products: list[str] = []
            hs_codes: list[str] = []
            for b in buckets:
                merged_groups_out.append(
                    {
                        "company_name": b["company_name"],
                        "hs_key": b["hs_key"],
                        "hs_code": b["hs_code"],
                        "shipment_count": b["shipment_count"],
                        "total_amount_usd": b["total_amount_usd"],
                        "latest_date": b["latest_date"],
                        "products": list(b["products"]),
                    }
                )
                if b.get("hs_code") and b["hs_code"] not in hs_codes:
                    hs_codes.append(b["hs_code"])
                for prod in b.get("products") or []:
                    if prod and prod not in products and len(products) < 5:
                        products.append(prod)
            notes = _safe_text(
                f"海关提单导入 · {safe_source} 归并 {len(buckets)} 组",
                300,
            )
            product_bits = [p for p in products if p]
            if hs_codes:
                product_bits.append("HS " + ", ".join(hs_codes))
            lead_rows.append(
                {
                    "company_name": first["company_name"],
                    "website": website,
                    "domain": domain,
                    "country": country,
                    "city": city,
                    "email": email,
                    "phone": phone,
                    "contact_name": contact_name,
                    "notes": notes,
                    "product_keywords": _safe_text(" / ".join(product_bits), 200),
                    "acquisition_channel": "customs_import",
                    "source_type": "customs_import",
                    "source_name": safe_source,
                    "source_label": safe_source,
                    "_from_discovery": True,
                }
            )
        imported = _import_rows_to_lead_pool(eff_pid, lead_rows, source_type="customs_import")
        return _lead_pool_import_response(
            channel="customs_import",
            source_label=safe_source,
            direct_import=direct_import,
            input_rows=len(rows),
            imported=imported,
            extra={
                "merged_groups": len(merged_groups_out),
                "skipped_rows": skipped_rows,
                "groups": merged_groups_out,
            },
        )

    created = 0
    updated = 0
    suppressed_skipped = 0
    customer_ids: list[int] = []
    lead_ids: list[int] = []
    merged_groups_out: list[dict[str, Any]] = []
    existing_pool = sorted(
        list_customers(None, workspace_id=workspace_id),
        key=lambda c: 0 if (eff_pid and eff_pid in (c.get("profile_ids") or [])) else 1,
    )

    for buyer_key, buckets in buyers.items():
        first = buckets[0]
        domain = next((b["domain"] for b in buckets if b["domain"]), "")
        website = next((b["website"] for b in buckets if b["website"]), "")
        country = next((b["country"] for b in buckets if b["country"]), "")
        email = next((b["email"] for b in buckets if b["email"]), "")

        if check_suppression_hit(
            profile_id=eff_pid,
            domain=domain,
            emails=[email] if email else [],
            workspace_id=workspace_id,
        ):
            suppressed_skipped += 1
            continue

        cand = prepare_candidate(
            {
                "company_name": first["company_name"],
                "website": website,
                "domain": domain,
                "country": country,
                "email": email,
                "acquisition_channel": "customs_import",
            },
            default_channel="customs_import",
        )
        existing, _ = find_matching_record(cand, existing_pool)
        if existing is None and domain:
            existing = find_customer_by_domain(eff_pid, domain, workspace_id=workspace_id)
        if existing is None:
            existing = find_customer_by_name(eff_pid, first["company_name"], workspace_id=workspace_id)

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
            merge_patch, _, _ = build_nondestructive_merge_patch(existing, cand, is_customer=True)
            # 非破坏性合并：绝不覆盖人工改过的 stage / tier / 人工 notes，并保留追加客户画像关联
            customer = update_customer(
                int(existing["id"]),
                **merge_patch,
                add_profile_ids=merge_profile_ids(eff_pid),
                expected_amount_usd=(
                    total_usd
                    if total_usd > 0 and (existing.get("acquisition_channel") == "customs_import" or existing.get("expected_amount_usd") is None)
                    else existing.get("expected_amount_usd")
                ),
                acquisition_channel=existing.get("acquisition_channel") or "customs_import",
                source_label=existing.get("source_label") or safe_source,
                hs_codes=hs_codes,
                customs_summary=merged_summary,
                notes=existing.get("notes") if existing.get("notes") else summary_note,
            )
            existing_pool = [customer if int(x["id"]) == int(customer["id"]) else x for x in existing_pool]
            updated += 1
        else:
            customer = insert_customer(
                {
                    "workspace_id": workspace_id,
                    "profile_id": eff_pid,
                    "profile_ids": merge_profile_ids(eff_pid),
                    "company_name": first["company_name"],
                    "domain": cand["domain"],
                    "website": cand["website"],
                    "country": country,
                    "email": email,
                    "tier": "",
                    "needs_cleaning_override": 1 if direct_import else 0,
                    "stage": "lead",
                    "expected_amount_usd": total_usd if total_usd > 0 else None,
                    "notes": summary_note,
                    "acquisition_channel": "customs_import",
                    "source_label": safe_source,
                    "hs_codes": hs_codes,
                    "customs_summary": merged_summary,
                    "sources": ["customs_import"],
                    "dedup_status": "new",
                    "low_completeness": True if direct_import else cand["low_completeness"],
                }
            )
            existing_pool.append(customer)
            created += 1

        cid = int(customer["id"])
        customer_ids.append(cid)
        if customer.get("lead_id") and int(customer["lead_id"]) not in lead_ids:
            lead_ids.append(int(customer["lead_id"]))
        add_activity(
            profile_id=eff_pid,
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
        "direct_import": bool(direct_import),
        "target": "crm",
        "needs_cleaning": True,
        "input_rows": len(rows),
        "merged_groups": len(merged_groups_out),
        "created": created,
        "updated": updated,
        "skipped_rows": skipped_rows,
        "suppressed_skipped": suppressed_skipped,
        "customer_ids": customer_ids,
        "lead_ids": lead_ids,
        "cleaning_recommended": True,
        "groups": merged_groups_out,
        "auto_send": False,
    }


def import_customer_directory(
    profile_id: int | None,
    rows: list[dict[str, Any]],
    *,
    source_label: str = "客户名单导入",
    source_channel: str = "customer_import",
    direct_import: bool = False,
    target: str = "lead_pool",
    workspace_id: str = WORKSPACE_ID,
) -> dict[str, Any]:
    eff_pid = safe_optional_profile_id(profile_id)
    eff_target = resolve_import_target(target=target, direct_import=direct_import)
    if not rows:
        raise ValueError("没有可导入的客户名单行")
    if len(rows) > MAX_CRM_IMPORT_ROWS:
        raise ValueError(f"单次最多导入 {MAX_CRM_IMPORT_ROWS} 行数据")

    from ..pipeline.channels import normalize_channel

    normalized_ch = normalize_channel(source_channel)
    if normalized_ch == "unknown":
        normalized_ch = "customer_import"
    default_label = _safe_text(source_label or "客户名单导入", 80) or "客户名单导入"

    if eff_target == "lead_pool":
        lead_rows: list[dict[str, Any]] = []
        skipped = 0
        noise_filtered = 0
        for raw_row in rows:
            if not isinstance(raw_row, dict):
                skipped += 1
                continue
            mapped = {_norm_col_key(str(k)): v for k, v in raw_row.items() if k is not None}
            raw_name = _pick_field(mapped, _BUYER_ALIASES)
            raw_site = _pick_field(mapped, _WEBSITE_ALIASES)
            email = _optional_clean_email(_pick_field(mapped, _EMAIL_ALIASES))
            phone = _pick_field(mapped, _PHONE_ALIASES)
            city = _pick_field(mapped, _CITY_ALIASES)
            country_raw = _pick_field(mapped, _COUNTRY_ALIASES)
            contact_raw = _pick_field(mapped, _CONTACT_ALIASES)
            product_interest = _pick_field(mapped, _PRODUCT_ALIASES)
            raw_note = _pick_field(mapped, _NOTE_ALIASES)
            cand = prepare_candidate(
                {
                    "company_name": raw_name,
                    "website": raw_site,
                    "email": email,
                    "phone": phone,
                    "city": city,
                    "country": country_raw,
                    "contact_name": contact_raw,
                    "address": raw_note,
                    "acquisition_channel": normalized_ch,
                },
                default_channel=normalized_ch,
            )
            if cand["noise_filtered"] and not normalize_company_key(raw_name):
                noise_filtered += 1
                continue
            if not cand["company_key"] and not cand["domain"]:
                skipped += 1
                continue
            company_name = _safe_text(cand["company_name"], 160)
            country = _safe_text(country_raw, 64)
            contact = _safe_text(contact_raw, 80)
            row_source = _safe_text(_pick_field(mapped, _SOURCE_ALIASES), 80) or default_label
            notes = _safe_text(f"展会名录导入 · {row_source}", 300)
            lead_rows.append(
                {
                    "company_name": company_name,
                    "website": cand["website"] or raw_site,
                    "domain": cand["domain"],
                    "country": country,
                    "city": _safe_text(city, 64),
                    "email": cand["email"],
                    "phone": _safe_text(cand["phone"] or phone, 40),
                    "contact_name": contact,
                    "address": _safe_text(raw_note, 200),
                    "notes": notes,
                    "product_keywords": _safe_text(product_interest, 160),
                    "acquisition_channel": "customer_import",
                    "source_type": "customer_import",
                    "source_name": row_source,
                    "source_label": row_source,
                    "_from_discovery": True,
                }
            )
        if not lead_rows and skipped == 0 and noise_filtered == 0:
            raise ValueError("未识别到有效的客户公司名称列（支持 company_name / name / 公司名 / 客户名称 等列名）")
        if not lead_rows and skipped + noise_filtered == len(rows):
            raise ValueError("未识别到有效的客户公司名称列（支持 company_name / name / 公司名 / 客户名称 等列名）")
        imported = _import_rows_to_lead_pool(eff_pid, lead_rows, source_type="customer_import")
        imported["noise_filtered"] = int(imported.get("noise_filtered") or 0) + noise_filtered
        return _lead_pool_import_response(
            channel=normalized_ch,
            source_label=default_label,
            direct_import=direct_import,
            input_rows=len(rows),
            imported=imported,
            extra={"skipped": skipped, "items": []},
        )

    created = 0
    updated = 0
    skipped = 0
    suppressed_skipped = 0
    noise_filtered = 0
    customer_ids: list[int] = []
    lead_ids: list[int] = []
    existing_pool = sorted(
        list_customers(None, workspace_id=workspace_id),
        key=lambda c: 0 if (eff_pid and eff_pid in (c.get("profile_ids") or [])) else 1,
    )

    for raw_row in rows:
        if not isinstance(raw_row, dict):
            skipped += 1
            continue
        mapped = {_norm_col_key(str(k)): v for k, v in raw_row.items() if k is not None}
        raw_name = _pick_field(mapped, _BUYER_ALIASES)
        raw_site = _pick_field(mapped, _WEBSITE_ALIASES)
        email = _optional_clean_email(_pick_field(mapped, _EMAIL_ALIASES))
        phone = _pick_field(mapped, _PHONE_ALIASES)
        whatsapp = _pick_field(mapped, _WHATSAPP_ALIASES)
        city = _pick_field(mapped, _CITY_ALIASES)
        country_raw = _pick_field(mapped, _COUNTRY_ALIASES)
        contact_raw = _pick_field(mapped, _CONTACT_ALIASES)
        contact_title = _pick_field(mapped, _TITLE_ALIASES)
        product_interest = _pick_field(mapped, _PRODUCT_ALIASES)
        next_followup_at = _pick_field(mapped, _FOLLOWUP_ALIASES)
        raw_note = _pick_field(mapped, _NOTE_ALIASES)

        cand = prepare_candidate(
            {
                "company_name": raw_name,
                "website": raw_site,
                "email": email,
                "phone": phone,
                "city": city,
                "country": country_raw,
                "contact_name": contact_raw,
                "address": raw_note,
                "acquisition_channel": normalized_ch,
            },
            default_channel=normalized_ch,
        )
        if cand["noise_filtered"] and not normalize_company_key(raw_name):
            noise_filtered += 1
            continue
        if not cand["company_key"] and not cand["domain"]:
            skipped += 1
            continue

        if check_suppression_hit(
            profile_id=eff_pid,
            domain=cand["domain"],
            emails=[cand["email"]] if cand["email"] else [],
            workspace_id=workspace_id,
        ):
            suppressed_skipped += 1
            continue

        company_name = _safe_text(cand["company_name"], 160)
        country = _safe_text(country_raw, 64)
        contact = _safe_text(contact_raw, 80)
        row_source = _safe_text(_pick_field(mapped, _SOURCE_ALIASES), 80) or default_label
        amount = _parse_amount(_pick_field(mapped, _AMOUNT_ALIASES))

        note_parts = [p for p in (f"来源：{row_source}", f"联系人：{contact}" if contact else "", _clean_raw(raw_note)) if p]
        combined_note = _safe_text(" · ".join(note_parts), 400)

        existing, _ = find_matching_record(cand, existing_pool)
        if existing is None and cand["domain"]:
            existing = find_customer_by_domain(eff_pid, cand["domain"], workspace_id=workspace_id)
        if existing is None:
            existing = find_customer_by_name(eff_pid, company_name, workspace_id=workspace_id)

        if existing:
            merge_patch, _, _ = build_nondestructive_merge_patch(existing, cand, is_customer=True)
            extra_patch: dict[str, Any] = {}
            if direct_import:
                extra_patch["needs_cleaning_override"] = 1
                if not existing.get("tier"):
                    extra_patch["tier"] = ""
            if contact_title and not existing.get("contact_title"):
                extra_patch["contact_title"] = _safe_text(contact_title, 80)
            if whatsapp and not existing.get("whatsapp"):
                extra_patch["whatsapp"] = _safe_text(whatsapp, 40)
            if product_interest and not existing.get("product_interest"):
                extra_patch["product_interest"] = _safe_text(product_interest, 160)
            if next_followup_at and not existing.get("next_followup_at"):
                extra_patch["next_followup_at"] = _safe_text(next_followup_at, 40)
            customer = update_customer(
                int(existing["id"]),
                **merge_patch,
                **extra_patch,
                add_profile_ids=merge_profile_ids(eff_pid),
                expected_amount_usd=amount if amount is not None and existing.get("expected_amount_usd") is None else existing.get("expected_amount_usd"),
                acquisition_channel=existing.get("acquisition_channel") or normalized_ch,
                source_label=existing.get("source_label") or row_source,
                notes=existing.get("notes") if existing.get("notes") else combined_note,
            )
            existing_pool = [customer if int(x["id"]) == int(customer["id"]) else x for x in existing_pool]
            updated += 1
        else:
            customer = insert_customer(
                {
                    "workspace_id": workspace_id,
                    "profile_id": eff_pid,
                    "profile_ids": merge_profile_ids(eff_pid),
                    "company_name": company_name,
                    "domain": cand["domain"],
                    "website": cand["website"],
                    "country": country,
                    "city": _safe_text(city, 64),
                    "phone": _safe_text(cand["phone"], 40),
                    "whatsapp": _safe_text(whatsapp, 40),
                    "contact_name": contact,
                    "contact_title": _safe_text(contact_title, 80),
                    "product_interest": _safe_text(product_interest, 160),
                    "social_links": cand["social_links"],
                    "email": cand["email"],
                    "tier": "",
                    "needs_cleaning_override": 1 if direct_import else 0,
                    "stage": "lead",
                    "expected_amount_usd": amount,
                    "estimated_value": amount,
                    "next_followup_at": _safe_text(next_followup_at, 40),
                    "notes": combined_note,
                    "acquisition_channel": normalized_ch,
                    "source_label": row_source,
                    "sources": [normalized_ch],
                    "dedup_status": "new",
                    "low_completeness": True if direct_import else cand["low_completeness"],
                }
            )
            existing_pool.append(customer)
            created += 1

        cid = int(customer["id"])
        if cid not in customer_ids:
            customer_ids.append(cid)
        if customer.get("lead_id") and int(customer["lead_id"]) not in lead_ids:
            lead_ids.append(int(customer["lead_id"]))
        add_activity(
            profile_id=eff_pid,
            customer_id=cid,
            activity_type="customer_import",
            title=f"客户名录导入（{row_source}）",
            content=combined_note,
            workspace_id=workspace_id,
        )

    if created == 0 and updated == 0 and suppressed_skipped == 0:
        raise ValueError("未识别到有效的客户公司名称列（支持 company_name / name / 公司名 / 客户名称 等列名）")

    from .customers import enrich_customers, strip_private_customer_fields
    from .store import get_customer

    imported_items = strip_private_customer_fields(
        enrich_customers([c for cid in customer_ids if (c := get_customer(cid, workspace_id=workspace_id)) is not None])
    )

    return {
        "ok": True,
        "channel": normalized_ch,
        "source_label": default_label,
        "direct_import": bool(direct_import),
        "target": "crm",
        "needs_cleaning": True if direct_import else any(bool(x.get("needs_cleaning")) for x in imported_items),
        "input_rows": len(rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "suppressed_skipped": suppressed_skipped,
        "noise_filtered": noise_filtered,
        "customer_ids": customer_ids,
        "lead_ids": lead_ids,
        "items": imported_items,
        "cleaning_recommended": True,
        "auto_send": False,
    }


def _load_customs_source_rows(
    profile_id: int | None,
    workspace_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """读取已入库海关提单：CRM 客户库与线索池两处都要查。

    默认导入去向已改为线索池，只查 crm_customers 会漏掉新导入的提单。
    """
    from ...db import get_conn, row_to_dict

    crm_sql = (
        "SELECT * FROM crm_customers WHERE workspace_id = ? "
        "AND (acquisition_channel = 'customs_import' OR customs_summary_json IS NOT NULL)"
    )
    lead_sql = (
        "SELECT * FROM leads WHERE workspace_id = ? "
        "AND (acquisition_channel = 'customs_import' OR source_type = 'customs_import')"
    )
    crm_params: list[Any] = [workspace_id]
    lead_params: list[Any] = [workspace_id]
    if profile_id:
        # 优先当前档案，同时允许同工作空间已导入的海关提单库被跨轮次检索
        crm_sql += " ORDER BY CASE WHEN profile_id = ? THEN 0 ELSE 1 END, updated_at DESC, id DESC LIMIT 500"
        lead_sql += " ORDER BY CASE WHEN profile_id = ? THEN 0 ELSE 1 END, updated_at DESC, id DESC LIMIT 500"
        crm_params.append(int(profile_id))
        lead_params.append(int(profile_id))
    else:
        crm_sql += " ORDER BY updated_at DESC, id DESC LIMIT 500"
        lead_sql += " ORDER BY updated_at DESC, id DESC LIMIT 500"
    with get_conn() as conn:
        crm_rows = [row_to_dict(r) or {} for r in conn.execute(crm_sql, crm_params).fetchall()]
        lead_rows = [row_to_dict(r) or {} for r in conn.execute(lead_sql, lead_params).fetchall()]
        if lead_rows:
            ids = [int(r["id"]) for r in lead_rows if r.get("id") is not None]
            emails: dict[int, str] = {}
            for start in range(0, len(ids), 200):
                chunk = ids[start : start + 200]
                marks = ",".join("?" for _ in chunk)
                for row in conn.execute(
                    f"SELECT lead_id, email FROM contacts WHERE lead_id IN ({marks}) AND email IS NOT NULL AND email != ''",
                    tuple(chunk),
                ).fetchall():
                    lid = int(row["lead_id"])
                    if lid not in emails:
                        emails[lid] = str(row["email"])
            for lead in lead_rows:
                lid = lead.get("id")
                if lid is not None and int(lid) in emails:
                    lead["email"] = emails[int(lid)]
    return crm_rows, lead_rows


def search_imported_customs_db(
    profile_id: int | None,
    *,
    keywords: list[str] | None = None,
    countries: list[str] | None = None,
    limit: int = 30,
    workspace_id: str = WORKSPACE_ID,
) -> list[dict[str, Any]]:
    """从已导入本地海关数据（客户库与线索池）按关键词/HS 编码与国家联合检索候选买家。"""
    from ...db import loads

    crm_rows, lead_rows = _load_customs_source_rows(profile_id, workspace_id)
    rows = crm_rows + lead_rows

    norm_countries = {
        normalize_location_token(c, "")[0]
        for c in (countries or [])
        if str(c or "").strip()
    }
    kw_tokens = [k.strip().lower() for k in (keywords or []) if str(k or "").strip()]

    matched: list[dict[str, Any]] = []
    for row in rows:
        if norm_countries:
            row_country = normalize_location_token(row.get("country") or "", "")[0]
            if row_country and row_country not in norm_countries:
                continue
            if not row_country:
                continue
        summary = loads(row.get("customs_summary_json"), [])
        hs_list = loads(row.get("hs_codes_json"), [])
        searchable_blob = " ".join(
            [
                str(row.get("company_name") or ""),
                " ".join(str(x) for x in hs_list),
                str(row.get("product_keywords") or ""),
                str(row.get("notes") or ""),
                " ".join(
                    " ".join(str(p) for p in (g.get("products") or [])) + " " + str(g.get("hs_code") or "")
                    for g in summary
                    if isinstance(g, dict)
                ),
            ]
        ).lower()
        if kw_tokens:
            # 任一关键词或词根命中公司名/货描/HS 编码
            words = [w for kw in kw_tokens for w in re.split(r"[\s,/]+", kw) if len(w) >= 2]
            if words and not any(w in searchable_blob for w in words):
                continue
        matched.append(
            {
                "company_name": str(row.get("company_name") or "").lstrip("'"),
                "website": row.get("website") or "",
                "domain": row.get("domain") or "",
                "country": str(row.get("country") or "").lstrip("'"),
                "city": str(row.get("city") or "").lstrip("'"),
                "phone": str(row.get("phone") or "").lstrip("'"),
                "email": row.get("email") or "",
                "address": str(row.get("address") or "").lstrip("'"),
                "acquisition_channel": "customs_import",
                "source_type": "customs_import",
                "source_name": row.get("source_label") or "本地海关提单库",
                "notes": str(row.get("notes") or "").lstrip("'"),
            }
        )
        if len(matched) >= limit:
            break
    return matched
