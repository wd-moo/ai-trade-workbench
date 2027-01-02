"""多数据源获客可插拔渠道注册表与元数据层。

覆盖渠道：
- 免 Key RPA 浏览器/插件通道：google_maps_rpa、google_search_rpa
- 免 Key 公共商业 POI / 网页搜索通道：osm_overpass、duckduckgo、bing
- 本地已导入海关提单库联合检索 / 导入通道：customs_import
- Serper 高速付费 API 通道：google_search、google_maps
- 独立名录导入通道：customer_import
- 诚实占位通道（绝不造假）：linkedin_search、b2b_directory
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
    category: str  # search | maps | poi | import | social | directory
    requires_api_key: bool
    implemented: bool
    recommended: bool
    quality_note: str
    config_hint_ready: str
    config_hint_unconfigured: str
    key_provider: str = ""  # "serper" | "rpa_maps" | "rpa_search" | ""


PLUGGABLE_CHANNELS: tuple[PluggableChannelSpec, ...] = (
    PluggableChannelSpec(
        id="google_maps_rpa",
        name="Google Maps 免 Key 本机 RPA",
        category="maps",
        requires_api_key=False,
        implemented=True,
        recommended=False,
        quality_note="可选占位（默认禁用）：通过本机 Playwright/Chromium 或白名单 google-maps-scraper 提取海外商家名、官网、电话、地址与评分。",
        config_hint_ready="本机 RPA 抓取组件已就绪（默认禁用占位，可按需显式调用）。",
        config_hint_unconfigured="可选占位入口（默认禁用）；如需启用可安装 Playwright（pip install playwright && playwright install chromium）或配置白名单 google-maps-scraper。",
        key_provider="rpa_maps",
    ),
    PluggableChannelSpec(
        id="google_search_rpa",
        name="Google 搜索免 Key 本机 RPA",
        category="search",
        requires_api_key=False,
        implemented=True,
        recommended=False,
        quality_note="可选占位（默认禁用）：通过本机 Playwright 浏览器模拟限速检索公开企业官网，遇风控自动转人工介入。",
        config_hint_ready="本机 Playwright 浏览器已就绪（默认禁用占位，可按需显式调用）。",
        config_hint_unconfigured="可选占位入口（默认禁用）；如需启用可在本机虚拟环境执行 pip install playwright && playwright install chromium。",
        key_provider="rpa_search",
    ),
    PluggableChannelSpec(
        id="osm_overpass",
        name="OpenStreetMap Overpass 商业 POI",
        category="poi",
        requires_api_key=False,
        implemented=True,
        recommended=True,
        quality_note="免费免 Key 全球开源商业地图 POI 数据源（门店、办公室、批发商官网与电话地址），无验证码困扰。",
        config_hint_ready="免配置，固定通过官方 https://overpass-api.de/api/interpreter 检索。",
        config_hint_unconfigured="免配置，默认可用。",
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
        name="海关提单数据库（导入与联合检索）",
        category="import",
        requires_api_key=False,
        implemented=True,
        recommended=True,
        quality_note="支持导入 CSV / Excel 海关提单按「采购商 + HS 编码」归并，并可在批量找客中勾选作为本地海关数据源联合检索。",
        config_hint_ready="免配置：既可通过 POST /api/v1/crm/import/customs 导入提单，也可在多渠道找客中勾选联合检索已入库海关买家。",
        config_hint_unconfigured="免配置，默认可用。",
    ),
    PluggableChannelSpec(
        id="google_search",
        name="Google 网页搜索（Serper 高速 API）",
        category="search",
        requires_api_key=True,
        implemented=True,
        recommended=True,
        quality_note="可选高速付费通道，全球海外买家官网覆盖全、并发稳定。",
        config_hint_ready="已配置 Serper API Key，固定通过 https://google.serper.dev/search 检索公开网页。",
        config_hint_unconfigured="可选付费加速通道：在系统设置中填写 serper_api_key 后启用（未配 Key 绝不生成假数据）。",
        key_provider="serper",
    ),
    PluggableChannelSpec(
        id="google_maps",
        name="Google Maps 商家检索（Serper 高速 API）",
        category="maps",
        requires_api_key=True,
        implemented=True,
        recommended=True,
        quality_note="可选高速付费通道，批量检索海外本地批发商、经销商与门店。",
        config_hint_ready="已配置 Serper API Key，固定通过 https://google.serper.dev/maps 检索公开商家。",
        config_hint_unconfigured="可选付费加速通道：在系统设置中填写 serper_api_key 后启用（未配 Key 绝不生成假数据）。",
        key_provider="serper",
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
    "google_maps_rpa": "Google Maps (免Key RPA)",
    "google_search_rpa": "Google 搜索 (免Key RPA)",
    "osm_overpass": "OpenStreetMap POI",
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

GOOGLE_MAPS_PENDING = "Google Maps 渠道暂无可用数据源（gosom / 付费 Key / OSM 兜底均不可用）"
GOOGLE_SEARCH_NEEDS_KEY = "Google 搜索渠道需先在设置中配置 serper_api_key"

_ALIASES: dict[str, str] = {
    "public_search": "web_search",
    "web_search": "web_search",
    "google": "google_search",
    "google_search": "google_search",
    "serper": "google_search",
    "google_maps": "google_maps",
    "google_maps_rpa": "google_maps_rpa",
    "gmaps_rpa": "google_maps_rpa",
    "google_search_rpa": "google_search_rpa",
    "gsearch_rpa": "google_search_rpa",
    "osm": "osm_overpass",
    "overpass": "osm_overpass",
    "osm_overpass": "osm_overpass",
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

BATCH_SEARCHABLE_ORDER: tuple[str, ...] = (
    "duckduckgo",
    "bing",
    "osm_overpass",
    "customs_import",
    "google_maps_rpa",
    "google_search_rpa",
    "google_search",
    "google_maps",
)


def _serper_configured() -> bool:
    from ..settings_store import get_serper_api_key

    return bool(get_serper_api_key().strip())


def _gmaps_configured() -> bool:
    # gosom / paid Maps providers, or OSM Overpass as the always-available free fallback.
    return True


def _rpa_channels_enabled() -> bool:
    from ..settings_store import get_public_settings

    return bool(get_public_settings().get("rpa_channels_enabled", False))


def normalize_channel(value: Any) -> str:
    key = str(value or "").strip().lower()
    return _ALIASES.get(key, "unknown")


def channel_label(value: Any) -> str:
    return CHANNEL_LABELS[normalize_channel(value)]


def serialize_pluggable_channel(
    spec: PluggableChannelSpec,
    *,
    serper_ready: bool | None = None,
    rpa_runtime: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from .rpa import build_rpa_install_guide, detect_rpa_runtime

    if serper_ready is None:
        serper_ready = _serper_configured()
    if rpa_runtime is None and spec.key_provider in {"rpa_maps", "rpa_search"}:
        rpa_runtime = detect_rpa_runtime()

    install_guide: dict[str, Any] | None = None
    if not spec.implemented:
        configured = False
        status = "pending"
        hint = spec.config_hint_unconfigured
    elif spec.key_provider == "serper":
        if spec.id == "google_maps":
            configured = bool(serper_ready or _gmaps_configured())
            hint = (
                spec.config_hint_ready
                if serper_ready
                else "未配置付费 Key 时，将按优先级使用 gosom；若均不可用则回退 OpenStreetMap 免费检索。"
            )
        else:
            configured = bool(serper_ready)
            hint = spec.config_hint_ready if configured else spec.config_hint_unconfigured
        status = "ready" if configured else "needs_config"
    elif spec.key_provider == "rpa_maps":
        configured = bool((rpa_runtime or {}).get("google_maps_rpa_ready"))
        status = "ready" if configured else "needs_install"
        hint = spec.config_hint_ready if configured else spec.config_hint_unconfigured
        install_guide = build_rpa_install_guide("google_maps_rpa")
    elif spec.key_provider == "rpa_search":
        configured = bool((rpa_runtime or {}).get("google_search_rpa_ready"))
        status = "ready" if configured else "needs_install"
        hint = spec.config_hint_ready if configured else spec.config_hint_unconfigured
        install_guide = build_rpa_install_guide("google_search_rpa")
    else:
        configured = True
        status = "ready"
        hint = spec.config_hint_ready

    is_rpa_channel = spec.key_provider in {"rpa_maps", "rpa_search"}
    rpa_enabled = _rpa_channels_enabled() if is_rpa_channel else True
    if is_rpa_channel and not rpa_enabled:
        # Runtime may be installed, but a disabled RPA channel must not report ready.
        status = "pending" if status == "ready" else status
        hint = "RPA 渠道默认禁用。请先在设置中启用 rpa_channels_enabled 后再使用。"

    payload: dict[str, Any] = {
        "id": spec.id,
        "name": spec.name,
        "category": spec.category,
        "requires_api_key": spec.requires_api_key,
        "configured": configured,
        "runtime_ready": bool(configured),
        "status": status,
        "enabled": bool(rpa_enabled) if is_rpa_channel else bool(configured),
        "default_enabled": False if is_rpa_channel else True,
        "quality_note": spec.quality_note,
        "recommended": spec.recommended,
        "config_hint": hint,
    }
    if is_rpa_channel:
        payload["placeholder"] = not rpa_enabled
        payload["is_placeholder"] = True
        payload["placeholder_status"] = "placeholder"
        payload["ui_status"] = "placeholder" if not rpa_enabled else status
    if install_guide is not None:
        payload["install_guide"] = install_guide
    if spec.id == "google_maps":
        from .rpa import get_gosom_status

        payload["gosom"] = get_gosom_status()
    return payload


def list_pluggable_channels() -> list[dict[str, Any]]:
    from .rpa import detect_rpa_runtime

    serper_ready = _serper_configured()
    rpa_runtime = detect_rpa_runtime()
    return [
        serialize_pluggable_channel(spec, serper_ready=serper_ready, rpa_runtime=rpa_runtime)
        for spec in PLUGGABLE_CHANNELS
    ]


def list_channels() -> list[dict[str, Any]]:
    """兼容既有前端 /api/v1/pipeline/channels 卡片结构（key / label / status: live|pending|placeholder / note）。"""
    from .rpa import detect_rpa_runtime

    serper_ready = _serper_configured()
    gmaps_ready = bool(serper_ready or _gmaps_configured())
    rpa_runtime = detect_rpa_runtime()
    rpa_enabled = _rpa_channels_enabled()
    return [
        {
            "key": "web_search",
            "label": "网页搜索",
            "status": "live",
            "note": "默认免费免 Key 使用 DuckDuckGo 公开网页搜索，仅读取公开结果页",
        },
        {
            "key": "osm_overpass",
            "label": "OpenStreetMap POI",
            "status": "live",
            "note": "免费免 Key 全球开源商业地图 POI 数据源",
        },
        {
            "key": "google_maps_rpa",
            "label": "Google Maps (免Key RPA)",
            "status": "placeholder" if not rpa_enabled else ("live" if rpa_runtime["google_maps_rpa_ready"] else "pending"),
            "enabled": rpa_enabled,
            "default_enabled": False,
            "placeholder": not rpa_enabled,
            "note": (
                "可选占位（默认禁用，RPA 保留空入口）"
                if not rpa_enabled
                else ("本机 RPA 已就绪" if rpa_runtime["google_maps_rpa_ready"] else "需安装 Playwright 或 google-maps-scraper")
            ),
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
            "status": "live" if gmaps_ready else "pending",
            "note": (
                "已配置 Google Maps 数据源，可按优先级路由检索"
                if serper_ready
                else "无 Key / 无 gosom 时回退 OpenStreetMap 免费检索"
            )
            if gmaps_ready
            else GOOGLE_MAPS_PENDING,
            "gosom": gosom_status_block(),
        },
    ]


def gosom_status_block() -> dict[str, Any]:
    from .rpa import get_gosom_status

    return get_gosom_status()


def validate_pipeline_channel(channel: str | None) -> str | None:
    """校验单个流水线渠道参数；未安装 RPA 抛 RpaNotInstalledError，未配置/待接入抛 ChannelConfigError。"""
    from .rpa import RpaNotInstalledError, build_rpa_install_guide, detect_rpa_runtime

    raw = (channel or "").strip().lower()
    if not raw:
        return None
    canonical = _ALIASES.get(raw)
    if canonical is None:
        raise ChannelConfigError(f"未知获客途径：{channel}")
    if canonical in {"web_search", "duckduckgo", "bing", "osm_overpass", "customs_import", "manual_url", "csv_import"}:
        return canonical
    if canonical == "google_search":
        if not _serper_configured():
            raise ChannelConfigError(GOOGLE_SEARCH_NEEDS_KEY)
        return "google_search"
    if canonical == "google_maps":
        if not (_serper_configured() or _gmaps_configured()):
            raise ChannelConfigError(GOOGLE_MAPS_PENDING)
        return "google_maps"
    if canonical == "google_maps_rpa":
        if not _rpa_channels_enabled():
            raise ChannelConfigError("Google Maps RPA 渠道默认禁用，请先在设置中启用 RPA 渠道")
        runtime = detect_rpa_runtime()
        if not runtime["google_maps_rpa_ready"]:
            raise RpaNotInstalledError("google_maps_rpa", build_rpa_install_guide("google_maps_rpa"))
        return "google_maps_rpa"
    if canonical == "google_search_rpa":
        if not _rpa_channels_enabled():
            raise ChannelConfigError("Google 搜索 RPA 渠道默认禁用，请先在设置中启用 RPA 渠道")
        runtime = detect_rpa_runtime()
        if not runtime["google_search_rpa_ready"]:
            raise RpaNotInstalledError("google_search_rpa", build_rpa_install_guide("google_search_rpa"))
        return "google_search_rpa"
    if canonical in {"linkedin_search", "b2b_directory"}:
        spec = PLUGGABLE_BY_ID[canonical]
        raise ChannelConfigError(f"{spec.name}渠道待接入：{spec.config_hint_unconfigured}")
    if canonical == "customer_import":
        raise ChannelConfigError("名单/展会/黄页导入与搜索获客解耦，请调用独立导入接口 /api/v1/crm/import/customers")
    raise ChannelConfigError(f"未知获客途径：{channel}")


def resolve_pipeline_channels(
    channel: str | None = None,
    channels: list[str] | str | None = None,
) -> list[str]:
    """解析单渠道或多渠道勾选/全选请求，返回按序去重的有效渠道列表（空列表代表使用默认 web_search）。"""
    if channel is not None and not isinstance(channel, str):
        raise ChannelConfigError("channel 参数必须是字符串")
    raw_items: list[str] = []
    if channels is None:
        pass
    elif isinstance(channels, str):
        if channels.strip():
            raw_items.extend(part.strip() for part in channels.split(",") if part.strip())
    elif isinstance(channels, (list, tuple)):
        for item in channels:
            if not isinstance(item, str):
                raise ChannelConfigError("channels 列表元素必须是字符串")
            if item.strip():
                raw_items.append(item.strip())
    else:
        raise ChannelConfigError("channels 参数必须是字符串或字符串列表")

    if not raw_items and channel and channel.strip():
        raw_items.append(channel.strip())

    if not raw_items:
        return []

    if any(item.lower() in {"all", "*"} for item in raw_items):
        rpa_enabled = _rpa_channels_enabled()
        ready_map = {
            c["id"]: c
            for c in list_pluggable_channels()
            if c["status"] == "ready"
            and (rpa_enabled or c["id"] not in {"google_maps_rpa", "google_search_rpa"})
        }
        selected = [cid for cid in BATCH_SEARCHABLE_ORDER if cid in ready_map]
        return selected or ["duckduckgo"]

    resolved: list[str] = []
    for item in raw_items:
        valid = validate_pipeline_channel(item)
        if valid and valid not in resolved:
            resolved.append(valid)
    return resolved
