"""获客途径（来源渠道）：与 leads.source_type（站点类型）互不相干。"""

from __future__ import annotations

from typing import Any

CHANNEL_LABELS = {
    "web_search": "网页搜索",
    "manual_url": "手动网址",
    "csv_import": "CSV 导入",
    "trial": "试跑样本",
    "google_maps": "Google Maps",
    "unknown": "未知来源",
}

GOOGLE_MAPS_PENDING = "Google Maps 渠道待接入"

_ALIASES = {
    "public_search": "web_search",
    "web_search": "web_search",
    "manual_url": "manual_url",
    "csv": "csv_import",
    "csv_import": "csv_import",
    "import": "csv_import",
    "trial": "trial",
    "google_maps": "google_maps",
}


def normalize_channel(value: Any) -> str:
    key = str(value or "").strip().lower()
    return _ALIASES.get(key, "unknown")


def channel_label(value: Any) -> str:
    return CHANNEL_LABELS[normalize_channel(value)]


def list_channels() -> list[dict[str, Any]]:
    return [
        {
            "key": "web_search",
            "label": "网页搜索",
            "status": "live",
            "note": "实际为 DuckDuckGo 公开网页搜索，仅读取公开结果页",
        },
        {"key": "manual_url", "label": "手动输入网址", "status": "live", "note": "粘贴公司官网网址"},
        {"key": "csv_import", "label": "CSV 批量导入", "status": "live", "note": "上传或粘贴 CSV"},
        {
            "key": "google_maps",
            "label": "Google Maps",
            "status": "pending",
            "note": GOOGLE_MAPS_PENDING,
        },
    ]
