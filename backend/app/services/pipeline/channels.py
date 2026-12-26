"""多数据源获客可插拔渠道注册表与元数据层。

说明：
- leads.acquisition_channel / crm_customers.acquisition_channel 统一使用本模块规范化渠道键，与 leads.source_type（站点类型）解耦。
- 需配置密钥的渠道（google_search / google_maps）未配 Key 时明确返回需配置状态，绝不伪造数据。
- 待接入渠道（linkedin_search / b2b_directory）仅注册完整元数据与接口占位，绝不伪造数据。
- 海关数据（customs_import）与客户名录/展会/黄页（customer_import）挂在客户管理独立导入路由下，与搜索获客解耦。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class ChannelConfigError(ValueError):
    """渠道未配置密钥、尚未接入或调用方式不匹配时抛出，API 层映射为 400。"""


@dataclass(frozen=True)
class PluggableChannelSpec:
    id: str
    name: str
    category: str  # search | maps | import | social | directory
    requires_api_key: bool
    implemented: bool
    recommended: bool
    quality_note: str
    config_hint_ready: str
    config_hint_unconfigured: str
    key_provider: str = ""  # "serper" | ""


PLUGGABLE_CHANNELS: tuple[PluggableChannelSpec, ...] = (
    PluggableChannelSpec(
        id="google_search",
        name="Google 网页搜索",
        category="search",
        requires_api_key=True,
        implemented=True,
        recommended=True,
        quality_note="全球海外买家官网覆盖最全、关键词精准度最高，推荐作为主力搜索获客渠道。",
        config_hint_ready="已配置 Serper API Key，固定通过 https://google.serper.dev/search 检索公开网页。",
        config_hint_unconfigured="请在系统设置中填写 serper_api_key 后启用（未配置时不会生成模拟数据）。",
        key_provider="serper",
    ),
    PluggableChannelSpec(
        id="google_maps",
        name="Google Maps 商家检索",
        category="maps",
        requires_api_key=True,
        implemented=True,
        recommended=True,
        quality_note="适合寻找海外本地批发商、经销商、工程商与线下门店，包含官网、地址与经营类别。",
        config_hint_ready="已配置 Serper API Key，固定通过 https://google.serper.dev/maps 检索公开商家。",
        config_hint_unconfigured="请在系统设置中填写 serper_api_key 后启用（未配置时不会生成模拟数据）。",
        key_provider="serper",
    ),
    PluggableChannelSpec(
        id="duckduckgo",
        name="DuckDuckGo 网页搜索",
        category="search",
        requires_api_key=False,
        implemented=True,
        recommended=False,
        quality_note="免费免 Key 公开网页搜索兜底渠道，开箱即用，适合快速试跑。",
        config_hint_ready="免配置，默认可用（仅读取公开结果页企业官网链接）。",
        config_hint_unconfigured="免配置，默认可用。",
    ),
    PluggableChannelSpec(
        id="bing",
        name="Bing 国际网页搜索",
        category="search",
        requires_api_key=False,
        implemented=True,
        recommended=False,
        quality_note="免费免 Key 公开网页搜索备用兜底渠道；如遇站点风控挑战将直接安全返回空结果，绝不绕过验证码或造假。",
        config_hint_ready="免配置，公开网页搜索兜底渠道。",
        config_hint_unconfigured="免配置，公开网页搜索兜底渠道。",
    ),
    PluggableChannelSpec(
        id="customs_import",
        name="海关提单数据导入",
        category="import",
        requires_api_key=False,
        implemented=True,
        recommended=True,
        quality_note="支持导入 CSV / Excel 海关提单数据，按「采购商公司名 + HS 编码」自动归并多批次采购记录。",
        config_hint_ready="免配置，通过客户管理独立导入接口 POST /api/v1/crm/import/customs 上传 CSV 或 .xlsx。",
        config_hint_unconfigured="免配置，通过客户管理导入。",
    ),
    PluggableChannelSpec(
        id="customer_import",
        name="客户名单 / 展会名录 / 黄页导入",
        category="import",
        requires_api_key=False,
        implemented=True,
        recommended=True,
        quality_note="批量导入展会名片、历史客户表、行业黄页名录（CSV / Excel），支持自定义标注来源渠道。",
        config_hint_ready="免配置，通过客户管理独立导入接口 POST /api/v1/crm/import/customers 上传或批量提交。",
        config_hint_unconfigured="免配置，通过客户管理导入。",
    ),
    PluggableChannelSpec(
        id="linkedin_search",
        name="LinkedIn 企业与采购人检索",
        category="social",
        requires_api_key=True,
        implemented=False,
        recommended=False,
        quality_note="定位海外采购负责人与品牌买手，当前仅保留元数据与接口占位，不执行自动化爬取。",
        config_hint_ready="待接入合规授权数据源。",
        config_hint_unconfigured="待接入合规授权数据源 API，当前不可执行，绝不生成假数据。",
    ),
    PluggableChannelSpec(
        id="b2b_directory",
        name="海外行业黄页（Europages / Kompass / YellowPages）",
        category="directory",
        requires_api_key=False,
        implemented=False,
        recommended=False,
        quality_note="欧美传统 B2B 行业名录黄页；在线检索待接入，已有黄页导出文件可直接用 customer_import 导入。",
        config_hint_ready="待接入在线黄页检索。",
        config_hint_unconfigured="在线检索待接入；若已有 Europages / Kompass / YellowPages 导出表格，请使用 customer_import 导入。",
    ),
)

PLUGGABLE_BY_ID: dict[str, PluggableChannelSpec] = {spec.id: spec for spec in PLUGGABLE_CHANNELS}

CHANNEL_LABELS: dict[str, str] = {
    "web_search": "网页搜索",
    "google_search": "Google 搜索",
    "google_maps": "Google Maps",
    "duckduckgo": "DuckDuckGo 搜索",
    "bing": "Bing 搜索",
    "manual_url": "手动网址",
    "csv_import": "CSV 导入",
    "customs_import": "海关数据导入",
    "customer_import": "名单/展会/黄页导入",
    "linkedin_search": "LinkedIn 检索",
    "b2b_directory": "海外行业黄页",
    "trial": "试跑样本",
    "unknown": "未知来源",
}

GOOGLE_MAPS_PENDING = "Google Maps 渠道需先在设置中配置 serper_api_key"
GOOGLE_SEARCH_NEEDS_KEY = "Google 搜索渠道需先在设置中配置 serper_api_key"

_ALIASES: dict[str, str] = {
    "public_search": "web_search",
    "web_search": "web_search",
    "google": "google_search",
    "google_search": "google_search",
    "serper": "google_search",
    "google_maps": "google_maps",
    "ddg": "duckduckgo",
    "duckduckgo": "duckduckgo",
    "bing": "bing",
    "bing_search": "bing",
    "manual_url": "manual_url",
    "csv": "csv_import",
    "csv_import": "csv_import",
    "import": "csv_import",
    "customs": "customs_import",
    "customs_import": "customs_import",
    "customer_import": "customer_import",
    "exhibition": "customer_import",
    "trade_show": "customer_import",
    "yellowpages": "customer_import",
    "directory_import": "customer_import",
    "linkedin": "linkedin_search",
    "linkedin_search": "linkedin_search",
    "b2b_directory": "b2b_directory",
    "europages": "b2b_directory",
    "kompass": "b2b_directory",
    "trial": "trial",
}


def _serper_configured() -> bool:
    from ..settings_store import get_serper_api_key

    return bool(get_serper_api_key().strip())


def normalize_channel(value: Any) -> str:
    key = str(value or "").strip().lower()
    return _ALIASES.get(key, "unknown")


def channel_label(value: Any) -> str:
    return CHANNEL_LABELS[normalize_channel(value)]


def serialize_pluggable_channel(spec: PluggableChannelSpec, *, serper_ready: bool | None = None) -> dict[str, Any]:
    if serper_ready is None:
        serper_ready = _serper_configured()
    if not spec.implemented:
        configured = False
        status = "pending"
        hint = spec.config_hint_unconfigured
    elif spec.requires_api_key:
        configured = bool(serper_ready) if spec.key_provider == "serper" else False
        status = "ready" if configured else "needs_config"
        hint = spec.config_hint_ready if configured else spec.config_hint_unconfigured
    else:
        configured = True
        status = "ready"
        hint = spec.config_hint_ready
    return {
        "id": spec.id,
        "name": spec.name,
        "category": spec.category,
        "requires_api_key": spec.requires_api_key,
        "configured": configured,
        "status": status,
        "quality_note": spec.quality_note,
        "recommended": spec.recommended,
        "config_hint": hint,
    }


def list_pluggable_channels() -> list[dict[str, Any]]:
    serper_ready = _serper_configured()
    return [serialize_pluggable_channel(spec, serper_ready=serper_ready) for spec in PLUGGABLE_CHANNELS]


def list_channels() -> list[dict[str, Any]]:
    """兼容既有前端 /api/v1/pipeline/channels 卡片结构（key / label / status: live|pending / note）。"""
    serper_ready = _serper_configured()
    return [
        {
            "key": "web_search",
            "label": "网页搜索",
            "status": "live",
            "note": "默认免费免 Key 使用 DuckDuckGo 公开网页搜索，仅读取公开结果页",
        },
        {
            "key": "google_search",
            "label": "Google 搜索",
            "status": "live" if serper_ready else "pending",
            "note": "已配置 Serper API Key，可直连 Google 搜索" if serper_ready else GOOGLE_SEARCH_NEEDS_KEY,
        },
        {"key": "manual_url", "label": "手动输入网址", "status": "live", "note": "粘贴公司官网网址"},
        {"key": "csv_import", "label": "CSV 批量导入", "status": "live", "note": "上传或粘贴 CSV"},
        {
            "key": "google_maps",
            "label": "Google Maps",
            "status": "live" if serper_ready else "pending",
            "note": "已配置 Serper API Key，可直连 Google Maps" if serper_ready else GOOGLE_MAPS_PENDING,
        },
    ]


def validate_pipeline_channel(channel: str | None) -> str | None:
    """校验流水线搜索/导入请求的 channel 参数；不可用或未知渠道统一抛 ChannelConfigError。"""
    raw = (channel or "").strip().lower()
    if not raw:
        return None
    canonical = _ALIASES.get(raw)
    if canonical is None:
        raise ChannelConfigError(f"未知获客途径：{channel}")
    if canonical in {"web_search", "duckduckgo", "bing", "manual_url", "csv_import"}:
        return canonical
    if canonical == "google_search":
        if not _serper_configured():
            raise ChannelConfigError(GOOGLE_SEARCH_NEEDS_KEY)
        return "google_search"
    if canonical == "google_maps":
        if not _serper_configured():
            raise ChannelConfigError(GOOGLE_MAPS_PENDING)
        return "google_maps"
    if canonical in {"linkedin_search", "b2b_directory"}:
        spec = PLUGGABLE_BY_ID[canonical]
        raise ChannelConfigError(f"{spec.name}渠道待接入：{spec.config_hint_unconfigured}")
    if canonical in {"customs_import", "customer_import"}:
        endpoint = "/api/v1/crm/import/customs" if canonical == "customs_import" else "/api/v1/crm/import/customers"
        raise ChannelConfigError(f"{CHANNEL_LABELS[canonical]}与搜索获客解耦，请调用独立导入接口 {endpoint}")
    raise ChannelConfigError(f"未知获客途径：{channel}")
