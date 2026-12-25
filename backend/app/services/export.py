"""CSV / 最小 xlsx 导出（仅标准库）。单元格公式注入防护统一在这里处理。"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from typing import Any, Sequence
from xml.sax.saxutils import escape

_FORMULA_CHARS = ("=", "+", "-", "@", "＝", "＋", "－", "＠")
_RAW_DANGEROUS_PREFIXES = (*_FORMULA_CHARS, "\t", "\r")
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")


def safe_cell(value: Any) -> str:
    if value is None:
        return ""
    text = _ILLEGAL_XML.sub("", str(value))
    stripped = text.lstrip().lstrip("\ufeff")
    if text.startswith(_RAW_DANGEROUS_PREFIXES) or stripped.startswith(_FORMULA_CHARS):
        return "'" + text
    return text


def to_csv_bytes(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([safe_cell(h) for h in headers])
    for row in rows:
        writer.writerow([safe_cell(cell) for cell in row])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def _col_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


def to_xlsx_bytes(headers: Sequence[str], rows: Sequence[Sequence[Any]], sheet_name: str = "导出") -> bytes:
    def cell(ref: str, value: Any) -> str:
        text = safe_cell(value)
        return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'

    lines = []
    for r_idx, row in enumerate([list(headers), *[list(r) for r in rows]], start=1):
        cells = "".join(cell(f"{_col_name(c)}{r_idx}", v) for c, v in enumerate(row))
        lines.append(f'<row r="{r_idx}">{cells}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(lines)}</sheetData></worksheet>'
    )
    cleaned_sheet = re.sub(r"[\[\]:*?/\\]", "", _ILLEGAL_XML.sub("", str(sheet_name or "")))[:31] or "Sheet1"
    safe_name = escape(cleaned_sheet, {'"': "&quot;", "'": "&apos;"})
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{safe_name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        ),
        "xl/worksheets/sheet1.xml": sheet,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in parts.items():
            zf.writestr(name, content)
    return out.getvalue()


CUSTOMER_HEADERS = ["公司名", "官网", "国家", "联系人", "邮箱", "MX 状态", "分级", "状态", "获客途径", "来源说明", "创建时间"]


def export_response(fmt: str, basename: str, headers: Sequence[str], rows: Sequence[Sequence[Any]]):
    from fastapi import HTTPException
    from fastapi.responses import Response

    fmt = (fmt or "csv").lower()
    if fmt == "csv":
        return Response(
            to_csv_bytes(headers, rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{basename}.csv"'},
        )
    if fmt == "xlsx":
        return Response(
            to_xlsx_bytes(headers, rows),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{basename}.xlsx"'},
        )
    raise HTTPException(status_code=400, detail="导出格式只支持 csv 或 xlsx")


def lead_export_row(lead: dict[str, Any], status_text: str | None = None) -> list[Any]:
    contacts = lead.get("contacts") or []
    primary = next((c for c in contacts if c.get("email") and c.get("mx_status") == "ok"), None) or next(
        (c for c in contacts if c.get("email")), None
    ) or (contacts[0] if contacts else {})
    return [
        lead.get("company_name"),
        lead.get("website"),
        lead.get("country"),
        primary.get("full_name") or "",
        primary.get("email") or "",
        primary.get("mx_status") or "",
        lead.get("tier") or "",
        status_text if status_text is not None else (lead.get("status") or ""),
        lead.get("acquisition_channel_label") or "",
        lead.get("source_note") or "",
        lead.get("created_at") or "",
    ]
