"""全局功能模块独立显示开关注册表与持久化服务。

说明：模块开关仅控制前端导航/工作台模块显示与编排，不耦合或阻断其余业务模块后端接口。
核心系统模块（如 settings）标记为 locked=True，始终开启且不可关闭。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    name: str
    description: str
    group: str
    routes: tuple[str, ...]
    order: int
    default_enabled: bool = True
    locked: bool = False
    is_sub_feature: bool = False
    parent_module: str | None = None
    nav_visible: bool = True
    embed_in: str | None = None
    tab_parent: str | None = None


MODULE_REGISTRY: tuple[ModuleSpec, ...] = (
    ModuleSpec(
        id="overview",
        name="工作台概览",
        description="全链路进度总览、今日待跟进提醒与系统状态摘要",
        group="overview",
        routes=("/overview",),
        order=10,
    ),
    ModuleSpec(
        id="quick_acquire",
        name="找客户（快速获客）",
        description="多数据源多国家批量搜索、免 Key RPA、手动网址与海关库联合找客",
        group="acquire",
        routes=("/pipeline", "/acquire"),
        order=20,
    ),
    ModuleSpec(
        id="profiles",
        name="客户画像",
        description="客户画像与产品卖点管理（可作为找客户顶部标签页挂载，支持 AI 对话引导梳理）",
        group="acquire",
        routes=("/profiles",),
        order=30,
        embed_in="discovery",
        tab_parent="discovery",
    ),
    ModuleSpec(
        id="lead_pool",
        name="客户线索池",
        description="线索汇总、官网清洗与邮箱校验、疑似同行复核、背调分级",
        group="acquire",
        routes=("/leads", "/contacts", "/peer-review", "/research"),
        order=40,
    ),
    ModuleSpec(
        id="review",
        name="开发信",
        description="首触开发信草稿人工审核、合规红线拦截与导出",
        group="outreach",
        routes=("/review", "/outreach"),
        order=50,
    ),
    ModuleSpec(
        id="followups",
        name="跟进排期",
        description="+3 / +7 / +14 天跟进排期工作台与人工发送登记",
        group="outreach",
        routes=("/followups",),
        order=60,
    ),
    ModuleSpec(
        id="suppression",
        name="退订与黑名单",
        description="作为客户管理（CRM）内部子功能：管理退订、退信、已回复与同行抑制名单",
        group="crm",
        routes=("/suppression", "/crm/suppression"),
        order=70,
        is_sub_feature=True,
        parent_module="crm",
        nav_visible=False,
    ),
    ModuleSpec(
        id="crm",
        name="客户管理",
        description="7 阶段外贸客户转化漏斗、海关数据与客户名录导入（含退订与黑名单子功能）",
        group="crm",
        routes=("/crm",),
        order=80,
    ),
    ModuleSpec(
        id="samples",
        name="样品管理",
        description="样品寄送单跟踪与签收后英文回访草稿审核",
        group="crm",
        routes=("/samples",),
        order=90,
    ),
    ModuleSpec(
        id="inquiry_quote",
        name="询盘与报价",
        description="买家询盘要素解析、FOB/CIF 成本核算与报价单草稿审核",
        group="inquiry",
        routes=("/inquiries", "/quotes"),
        order=100,
    ),
    ModuleSpec(
        id="settings",
        name="系统设置",
        description="AI 模式、本机 CLI、数据源密钥、模块显示开关与备份",
        group="system",
        routes=("/settings",),
        order=110,
        locked=True,
    ),
)

MODULE_BY_ID: dict[str, ModuleSpec] = {spec.id: spec for spec in MODULE_REGISTRY}


def default_module_toggles() -> dict[str, bool]:
    return {spec.id: True if spec.locked else bool(spec.default_enabled) for spec in MODULE_REGISTRY}


def normalize_stored_toggles(raw: Any) -> dict[str, bool]:
    merged = default_module_toggles()
    if isinstance(raw, dict):
        for key, value in raw.items():
            spec = MODULE_BY_ID.get(str(key))
            if spec is None:
                continue
            if spec.locked:
                merged[spec.id] = True
            elif isinstance(value, bool):
                merged[spec.id] = value
    return merged


def _extract_raw_patch(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or not payload:
        raise ValueError("模块配置不能为空，且必须是 JSON 对象")
    keys = set(payload.keys())
    if keys == {"modules"} and "modules" not in MODULE_BY_ID:
        inner = payload["modules"]
        if isinstance(inner, list):
            return _list_to_patch(inner)
        if not isinstance(inner, dict) or not inner:
            raise ValueError("modules 字段必须是非空对象或数组")
        return inner
    if keys == {"enabled_map"} and "enabled_map" not in MODULE_BY_ID:
        inner = payload["enabled_map"]
        if not isinstance(inner, dict) or not inner:
            raise ValueError("enabled_map 字段必须是非空对象")
        return inner
    if keys == {"items"} and "items" not in MODULE_BY_ID:
        inner = payload["items"]
        if not isinstance(inner, list) or not inner:
            raise ValueError("items 字段必须是非空数组")
        return _list_to_patch(inner)
    return payload


def _list_to_patch(items: list[Any]) -> dict[str, Any]:
    if not items:
        raise ValueError("模块列表不能为空")
    patch: dict[str, Any] = {}
    for entry in items:
        if not isinstance(entry, dict):
            raise ValueError("模块列表项必须是对象")
        mod_id = entry.get("id") if entry.get("id") is not None else entry.get("key")
        if not isinstance(mod_id, str) or not mod_id.strip():
            raise ValueError("模块列表项缺少有效的 id / key")
        if "enabled" not in entry:
            raise ValueError(f"模块 {mod_id} 缺少 enabled 布尔字段")
        patch[mod_id.strip()] = entry["enabled"]
    return patch


def validate_module_patch(payload: Any) -> dict[str, bool]:
    raw_patch = _extract_raw_patch(payload)
    validated: dict[str, bool] = {}
    for raw_key, enabled in raw_patch.items():
        key = str(raw_key).strip()
        spec = MODULE_BY_ID.get(key)
        if spec is None:
            raise ValueError(f"未知功能模块：{key}")
        if not isinstance(enabled, bool):
            raise ValueError(f"模块 {key} 的开关值必须是布尔类型（true/false）")
        if spec.locked and not enabled:
            raise ValueError(f"核心模块 {key}（{spec.name}）已锁定，不可关闭")
        validated[key] = enabled
    return validated


def serialize_modules(toggles: dict[str, bool]) -> dict[str, Any]:
    normalized = normalize_stored_toggles(toggles)
    items = [
        {
            "id": spec.id,
            "key": spec.id,
            "name": spec.name,
            "description": spec.description,
            "group": spec.group,
            "routes": list(spec.routes),
            "order": spec.order,
            "default_enabled": spec.default_enabled,
            "locked": spec.locked,
            "is_sub_feature": spec.is_sub_feature,
            "parent_module": spec.parent_module,
            "nav_visible": spec.nav_visible,
            "embed_in": spec.embed_in,
            "tab_parent": spec.tab_parent,
            "enabled": True if spec.locked else bool(normalized.get(spec.id, spec.default_enabled)),
        }
        for spec in MODULE_REGISTRY
    ]
    return {
        "items": items,
        "modules": {item["id"]: item["enabled"] for item in items},
        "enabled_map": {item["id"]: item["enabled"] for item in items},
    }


def get_modules_config() -> dict[str, Any]:
    from .settings_store import get_public_settings

    stored = get_public_settings().get("module_toggles")
    return serialize_modules(normalize_stored_toggles(stored))


def update_modules_config(payload: Any) -> dict[str, Any]:
    from .settings_store import get_public_settings, update_public_settings

    patch = validate_module_patch(payload)
    current = normalize_stored_toggles(get_public_settings().get("module_toggles"))
    current.update(patch)
    normalized = normalize_stored_toggles(current)
    update_public_settings({"module_toggles": normalized})
    return serialize_modules(normalized)
