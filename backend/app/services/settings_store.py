"""设置读写：公开配置进 SQLite，API Key 仅存 data/settings.local.json。"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..config import settings_local_path
from ..db import dumps, get_conn, loads
from ..logging_setup import get_redacting_filter, mask_secret
from ..timeutil import now_iso
from .modules import default_module_toggles, normalize_stored_toggles

logger = logging.getLogger(__name__)

DEFAULT_WEB_AI_TARGETS = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "url": "https://chat.deepseek.com/",
        "enabled": True,
    },
    {
        "id": "qwen",
        "name": "通义千问",
        "url": "https://www.tongyi.com/",
        "enabled": True,
    },
    {
        "id": "chatgpt",
        "name": "ChatGPT",
        "url": "https://chatgpt.com/",
        "enabled": True,
    },
    {
        "id": "gemini",
        "name": "Gemini",
        "url": "https://gemini.google.com/",
        "enabled": True,
    },
    {
        "id": "custom",
        "name": "自定义网址",
        "url": "",
        "enabled": True,
    },
]

DEFAULT_PUBLIC_SETTINGS: dict[str, Any] = {
    "ai_mode": "A",
    "web_ai_targets": DEFAULT_WEB_AI_TARGETS,
    "default_web_ai_id": "deepseek",
    "api_provider": "openai_compat",
    "api_base_url": "https://api.deepseek.com/v1",
    "api_model": "deepseek-chat",
    "cli_name": "",
    "cli_path": "",
    "local_cli_provider": "gemini",
    "local_cli_model": "",
    "local_cli_timeout_sec": 60,
    "local_cli_custom_paths": {},
    "follow_up_schedule_days": [3, 7, 14],
    "generic_email_prefixes": [
        "info",
        "sales",
        "contact",
        "support",
        "service",
        "admin",
        "office",
        "hello",
        "marketing",
        "export",
        "inquiry",
    ],
    "exclusion_keywords": [
        "manufacturer",
        "factory",
        "producer",
        "freight",
        "forwarder",
        "logistics",
        "customs broker",
        "clearance",
    ],
    "current_profile_id": None,
    "seed_baoyang_initialized": False,
    "seed_tumbler_initialized": False,
    "module_toggles": default_module_toggles(),
    "noise_filter_domains": [],
    "gmaps_scraper_cli_path": "",
    "robot_report_config": {
        "enabled": False,
        "recipient_email": "",
        "webhook_type": "",
        "push_time": "18:00",
    },
}


def _read_local_secrets() -> dict[str, Any]:
    path = settings_local_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        logger.warning("settings.local.json 无法解析，已忽略")
        return {}


def _write_local_secrets(data: dict[str, Any]) -> None:
    path = settings_local_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
        path.parent.chmod(0o700)
    except OSError:
        pass


def get_api_key() -> str:
    key = str(_read_local_secrets().get("api_key") or "")
    if key:
        get_redacting_filter().add_secret(key)
    return key


def _url_binding(url: str) -> str:
    from .pipeline.safe_url import normalize_llm_base_url
    from urllib.parse import urlparse

    normalized = normalize_llm_base_url(url)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if port and port not in {80, 443}:
        return f"{parsed.scheme}://{host}:{port}"
    return f"{parsed.scheme}://{host}"


def get_api_key_for_base_url(base_url: str) -> str:
    """只把已保存的 Key 发给当初绑定的接口主机。"""
    secrets = _read_local_secrets()
    key = str(secrets.get("api_key") or "")
    if not key:
        return ""
    get_redacting_filter().add_secret(key)
    bound = str(secrets.get("api_key_binding") or "")
    try:
        current = _url_binding(base_url)
    except ValueError:
        return ""
    if not bound:
        return ""
    if bound != current:
        return ""
    return key


def get_hunter_key() -> str:
    key = str(_read_local_secrets().get("hunter_key") or "")
    if key:
        get_redacting_filter().add_secret(key)
    return key


def get_serper_api_key() -> str:
    key = str(_read_local_secrets().get("serper_api_key") or "")
    if key:
        get_redacting_filter().add_secret(key)
    return key


def get_robot_report_webhook_url() -> str:
    url = str(_read_local_secrets().get("robot_report_webhook_url") or "")
    if url:
        get_redacting_filter().add_secret(url)
    return url


def set_api_key(api_key: str | None, base_url: str | None = None) -> None:
    secrets = _read_local_secrets()
    if api_key is None:
        return
    if api_key == "":
        secrets.pop("api_key", None)
        secrets.pop("api_key_binding", None)
    else:
        secrets["api_key"] = api_key
        get_redacting_filter().add_secret(api_key)
        bind_url = (base_url or get_public_settings().get("api_base_url") or "").strip()
        if bind_url:
            secrets["api_key_binding"] = _url_binding(bind_url)
    _write_local_secrets(secrets)


def set_hunter_key(hunter_key: str | None) -> None:
    secrets = _read_local_secrets()
    if hunter_key is None:
        return
    if hunter_key == "":
        secrets.pop("hunter_key", None)
    else:
        secrets["hunter_key"] = hunter_key
        get_redacting_filter().add_secret(hunter_key)
    _write_local_secrets(secrets)


def set_serper_api_key(serper_api_key: str | None) -> None:
    secrets = _read_local_secrets()
    if serper_api_key is None:
        return
    cleaned = serper_api_key.strip()
    if cleaned == "":
        secrets.pop("serper_api_key", None)
    else:
        secrets["serper_api_key"] = cleaned
        get_redacting_filter().add_secret(cleaned)
    _write_local_secrets(secrets)


def set_robot_report_webhook_url(webhook_url: str | None) -> None:
    secrets = _read_local_secrets()
    if webhook_url is None:
        return
    cleaned = webhook_url.strip()
    if cleaned == "":
        secrets.pop("robot_report_webhook_url", None)
    else:
        secrets["robot_report_webhook_url"] = cleaned
        get_redacting_filter().add_secret(cleaned)
    _write_local_secrets(secrets)


def bind_unbound_api_key() -> None:
    """升级时把尚未绑定的旧 Key 固定到当时已保存的接口地址。"""
    secrets = _read_local_secrets()
    key = str(secrets.get("api_key") or "")
    if not key or str(secrets.get("api_key_binding") or "").strip():
        return
    seed_default_settings()
    saved_url = ""
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'api_base_url'").fetchone()
    if row is not None:
        saved_url = str(loads(row["value"], "") or "").strip()
    bind_url = saved_url or str(DEFAULT_PUBLIC_SETTINGS["api_base_url"])
    try:
        secrets["api_key_binding"] = _url_binding(bind_url)
    except ValueError:
        secrets["api_key_binding"] = _url_binding(str(DEFAULT_PUBLIC_SETTINGS["api_base_url"]))
    _write_local_secrets(secrets)


def seed_default_settings() -> None:
    stamp = now_iso()
    with get_conn() as conn:
        for key, value in DEFAULT_PUBLIC_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES (?, ?, ?)",
                (key, dumps(value), stamp),
            )


def build_ai_modes_metadata(
    *,
    api_key_set: bool,
    mode_c_available: bool,
    mode_c_note: str,
) -> list[dict[str, Any]]:
    """构建统一编号的 AI 模式元数据（A=网页联动, B=API直连, C=本机CLI），供设置页/抽屉直接使用。"""
    return [
        {
            "code": "A",
            "id": "A",
            "value": "A",
            "aliases": ["A"],
            "number": 1,
            "badge": "模式 A",
            "name": "网页联动",
            "title": "模式 A · 网页联动",
            "summary": "免 API Key，生成标准提示词一键跳转网页 AI，粘贴 JSON 回填结果。",
            "available": True,
            "configured": True,
            "requires_api_key": False,
            "fields": [
                {
                    "key": "default_web_ai_id",
                    "label": "默认网页 AI",
                    "type": "select",
                    "options_from": "web_ai_targets",
                },
                {
                    "key": "web_ai_targets",
                    "label": "网页 AI 快捷目标",
                    "type": "target_list",
                },
            ],
        },
        {
            "code": "B",
            "id": "B",
            "value": "B",
            "aliases": ["B"],
            "number": 2,
            "badge": "模式 B",
            "name": "API 直连",
            "title": "模式 B · API 直连",
            "summary": "通过 OpenAI 兼容接口直连大模型自动完成清洗、背调与草稿生成（密钥仅存本机）。",
            "available": True,
            "configured": api_key_set,
            "requires_api_key": True,
            "fields": [
                {
                    "key": "api_provider",
                    "label": "接口协议",
                    "type": "select",
                    "options": [{"value": "openai_compat", "label": "OpenAI 兼容接口"}],
                },
                {
                    "key": "api_base_url",
                    "label": "API Base URL",
                    "type": "url",
                    "placeholder": "https://api.deepseek.com/v1",
                },
                {
                    "key": "api_model",
                    "label": "模型名称",
                    "type": "text",
                    "placeholder": "deepseek-chat",
                },
                {
                    "key": "api_key",
                    "label": "API Key",
                    "type": "secret",
                    "masked_key": "api_key_masked",
                    "configured_key": "api_key_set",
                },
            ],
        },
        {
            "code": "C",
            "id": "C",
            "value": "C",
            "aliases": ["C", "local_cli"],
            "legacy_values": ["local_cli"],
            "number": 3,
            "badge": "模式 C",
            "name": "本机 CLI",
            "title": "模式 C · 本机 CLI",
            "summary": mode_c_note,
            "available": mode_c_available,
            "configured": mode_c_available,
            "requires_api_key": False,
            "discovery_endpoint": "/api/v1/settings/local-clis",
            "test_endpoint": "/api/v1/settings/local-clis/test",
            "fields": [
                {
                    "key": "local_cli_provider",
                    "label": "本机 CLI 工具",
                    "type": "select",
                    "options": [
                        {"value": "gemini", "label": "Gemini CLI"},
                        {"value": "codex", "label": "Codex CLI"},
                        {"value": "claude", "label": "Claude Code CLI"},
                        {"value": "grok", "label": "Grok CLI"},
                    ],
                },
                {
                    "key": "local_cli_model",
                    "label": "指定模型（可选）",
                    "type": "text",
                    "placeholder": "留空使用 CLI 默认模型",
                },
                {
                    "key": "local_cli_timeout_sec",
                    "label": "调用超时（秒）",
                    "type": "number",
                    "min": 10,
                    "max": 300,
                },
                {
                    "key": "local_cli_custom_paths",
                    "label": "自定义可执行路径（可选）",
                    "type": "key_value_paths",
                },
            ],
        },
    ]


def get_public_settings() -> dict[str, Any]:
    from ..config import data_dir_ephemeral
    from .ai.local_cli import local_cli_disabled
    from .ai.providers import normalize_mode

    seed_default_settings()
    result = dict(DEFAULT_PUBLIC_SETTINGS)
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    for row in rows:
        result[row["key"]] = loads(row["value"], row["value"])
    result["module_toggles"] = normalize_stored_toggles(result.get("module_toggles"))
    api_key = get_api_key()
    hunter_key = get_hunter_key()
    serper_key = get_serper_api_key()
    result["api_key_masked"] = mask_secret(api_key) if api_key else ""
    result["api_key_set"] = bool(api_key)
    result["hunter_key_masked"] = mask_secret(hunter_key) if hunter_key else ""
    result["hunter_key_set"] = bool(hunter_key)
    result["serper_api_key_masked"] = mask_secret(serper_key) if serper_key else ""
    result["serper_api_key_configured"] = bool(serper_key)
    result["serper_api_key_set"] = bool(serper_key)

    cli_disabled = local_cli_disabled()
    mode_c_available = not cli_disabled
    mode_c_note = (
        "模式 C（本机 CLI）：复用本机已安装并登录的官方 AI 命令行工具（Gemini / Codex / Claude / Grok），"
        "对外统一编号为模式 C，内部无缝兼容已存 C 与 local_cli。"
        if mode_c_available
        else "模式 C（本机 CLI）：当前为云端发布环境，已按安全策略禁用本机命令行调用，请改用模式 A 或模式 B。"
    )
    canonical_code = normalize_mode(str(result.get("ai_mode") or "A"))
    if canonical_code not in {"A", "B", "C"}:
        canonical_code = "A"
    result["ai_mode_code"] = canonical_code
    result["ai_mode_display"] = canonical_code
    result["mode_c_available"] = mode_c_available
    result["mode_c_note"] = mode_c_note
    result["ai_modes"] = build_ai_modes_metadata(
        api_key_set=bool(api_key),
        mode_c_available=mode_c_available,
        mode_c_note=mode_c_note,
    )
    result["data_dir_ephemeral"] = data_dir_ephemeral()
    return result


def update_public_settings(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = set(DEFAULT_PUBLIC_SETTINGS.keys())
    stamp = now_iso()
    with get_conn() as conn:
        for key, value in payload.items():
            if key not in allowed:
                continue
            conn.execute(
                """
                INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, dumps(value), stamp),
            )
    if "api_key" in payload:
        current = get_public_settings()
        set_api_key(payload.get("api_key"), base_url=str(current.get("api_base_url") or ""))
    if "hunter_key" in payload:
        set_hunter_key(payload.get("hunter_key"))
    if "serper_api_key" in payload:
        set_serper_api_key(payload.get("serper_api_key"))
    logger.info("已更新公开设置（密钥不以明文记录）")
    return get_public_settings()


def export_settings_without_secrets() -> dict[str, Any]:
    public = get_public_settings()
    public.pop("api_key_masked", None)
    public.pop("hunter_key_masked", None)
    public.pop("serper_api_key_masked", None)
    public["api_key_set"] = False
    public["hunter_key_set"] = False
    public["serper_api_key_configured"] = False
    public["serper_api_key_set"] = False
    public["backup_note"] = "备份默认不含 API Key / Hunter Key / Serper Key"
    return public
