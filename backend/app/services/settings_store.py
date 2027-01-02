"""设置读写：公开配置进 SQLite，API Key 仅存 data/settings.local.json。"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..config import settings_local_path
from ..db import dumps, get_conn, loads
from ..logging_setup import get_redacting_filter, mask_secret
from ..timeutil import now_iso, today_iso
from .modules import default_module_toggles, normalize_stored_toggles

logger = logging.getLogger(__name__)

SERPER_DEFAULT_FREE_QUOTA = 2500
SERPAPI_DEFAULT_FREE_QUOTA = 500
DEFAULT_GMAPS_PROVIDER_PRIORITY: list[str] = [
    "free_first",
    "serper",
    "serpapi",
    "dataforseo",
    "gosom",
]
VALID_GMAPS_PRIORITY_TOKENS = (
    "free_first",
    "serper",
    "serpapi",
    "dataforseo",
    "gosom",
    "osm_overpass",
    "rpa",
)
DEFAULT_GMAPS_QUOTA_LIMITS: dict[str, int] = {
    "serper": SERPER_DEFAULT_FREE_QUOTA,
    "serpapi": SERPAPI_DEFAULT_FREE_QUOTA,
    "dataforseo": 0,
}
DEFAULT_SENDER_EMAIL_CONFIG: dict[str, Any] = {
    "display_name": "",
    "email": "",
    "smtp_host": "",
    "smtp_port": 587,
    "smtp_tls": True,
    "smtp_ssl": False,
    "smtp_username": "",
}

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
    "gmaps_provider_priority": list(DEFAULT_GMAPS_PROVIDER_PRIORITY),
    "gmaps_quota_limits": dict(DEFAULT_GMAPS_QUOTA_LIMITS),
    "rpa_channels_enabled": False,
    "sender_email_config": dict(DEFAULT_SENDER_EMAIL_CONFIG),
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


def get_serpapi_api_key() -> str:
    key = str(_read_local_secrets().get("serpapi_api_key") or "")
    if key:
        get_redacting_filter().add_secret(key)
    return key


def get_dataforseo_login() -> str:
    login = str(_read_local_secrets().get("dataforseo_login") or "")
    if login:
        get_redacting_filter().add_secret(login)
    return login


def get_dataforseo_password() -> str:
    pwd = str(_read_local_secrets().get("dataforseo_password") or "")
    if pwd:
        get_redacting_filter().add_secret(pwd)
    return pwd


def get_sender_smtp_password() -> str:
    pwd = str(_read_local_secrets().get("sender_smtp_password") or "")
    if pwd:
        get_redacting_filter().add_secret(pwd)
    return pwd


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


def set_serpapi_api_key(serpapi_api_key: str | None) -> None:
    secrets = _read_local_secrets()
    if serpapi_api_key is None:
        return
    cleaned = serpapi_api_key.strip()
    if cleaned == "":
        secrets.pop("serpapi_api_key", None)
    else:
        secrets["serpapi_api_key"] = cleaned
        get_redacting_filter().add_secret(cleaned)
    _write_local_secrets(secrets)


def set_dataforseo_login(login: str | None) -> None:
    secrets = _read_local_secrets()
    if login is None:
        return
    cleaned = login.strip()
    if cleaned == "":
        secrets.pop("dataforseo_login", None)
    else:
        secrets["dataforseo_login"] = cleaned
        get_redacting_filter().add_secret(cleaned)
    _write_local_secrets(secrets)


def set_dataforseo_password(password: str | None) -> None:
    secrets = _read_local_secrets()
    if password is None:
        return
    cleaned = password.strip()
    if cleaned == "":
        secrets.pop("dataforseo_password", None)
    else:
        secrets["dataforseo_password"] = cleaned
        get_redacting_filter().add_secret(cleaned)
    _write_local_secrets(secrets)


def set_sender_smtp_password(password: str | None) -> None:
    secrets = _read_local_secrets()
    if password is None:
        return
    cleaned = password.strip()
    if cleaned == "":
        secrets.pop("sender_smtp_password", None)
    else:
        secrets["sender_smtp_password"] = cleaned
        get_redacting_filter().add_secret(cleaned)
    _write_local_secrets(secrets)


def normalize_gmaps_provider_priority(raw: Any) -> list[str]:
    if raw is None:
        return list(DEFAULT_GMAPS_PROVIDER_PRIORITY)
    if not isinstance(raw, (list, tuple)):
        raise ValueError("gmaps_provider_priority 必须是字符串列表")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("gmaps_provider_priority 列表元素必须是字符串")
        token = item.strip().lower()
        if not token:
            continue
        if token not in VALID_GMAPS_PRIORITY_TOKENS:
            raise ValueError(f"不支持的 Google Maps 数据源优先级项：{item}")
        if token not in out:
            out.append(token)
    return out or list(DEFAULT_GMAPS_PROVIDER_PRIORITY)


def normalize_gmaps_quota_limits(raw: Any, existing: dict[str, Any] | None = None) -> dict[str, int]:
    merged = dict(DEFAULT_GMAPS_QUOTA_LIMITS)
    if isinstance(existing, dict):
        for k, v in existing.items():
            if k in merged and isinstance(v, (int, float)) and not isinstance(v, bool) and int(v) >= 0:
                merged[k] = int(v)
    if raw is None:
        return merged
    if not isinstance(raw, dict):
        raise ValueError("gmaps_quota_limits 必须是字典对象")
    for k, v in raw.items():
        key = str(k or "").strip().lower()
        if key not in {"serper", "serpapi", "dataforseo"}:
            raise ValueError(f"不支持配置额度的 provider：{k}")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) < 0:
            raise ValueError(f"{key} 的免费额度必须是非负整数")
        merged[key] = int(v)
    return merged


def current_month_key() -> str:
    return today_iso()[:7]


def record_provider_usage(
    provider: str,
    count: int = 1,
    *,
    month_key: str | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    norm_provider = str(provider or "").strip().lower()
    if not norm_provider:
        return {}
    inc = max(0, int(count or 0))
    eff_month = (month_key or current_month_key()).strip()[:7]
    stamp = now_iso()
    if inc > 0:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO provider_quota_usage (workspace_id, provider, month_key, request_count, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, provider, month_key)
                DO UPDATE SET request_count = provider_quota_usage.request_count + excluded.request_count,
                              updated_at = excluded.updated_at
                """,
                (workspace_id, norm_provider, eff_month, inc, stamp),
            )
    return get_provider_quotas(month_key=eff_month, workspace_id=workspace_id).get(norm_provider, {})


def _read_quota_limits_from_db() -> dict[str, int]:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'gmaps_quota_limits'").fetchone()
    stored = loads(row["value"], {}) if row is not None else {}
    return normalize_gmaps_quota_limits(None, stored if isinstance(stored, dict) else {})


def get_provider_quotas(
    *,
    month_key: str | None = None,
    workspace_id: str = "default",
    quota_limits: dict[str, int] | None = None,
) -> dict[str, dict[str, Any]]:
    from .pipeline.rpa import _discover_gmaps_scraper_cli

    eff_month = (month_key or current_month_key()).strip()[:7]
    limits = quota_limits if quota_limits is not None else _read_quota_limits_from_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT provider, month_key, request_count FROM provider_quota_usage WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
        cli_row = conn.execute("SELECT value FROM settings WHERE key = 'gmaps_scraper_cli_path'").fetchone()
    configured_cli = str(loads(cli_row["value"], "") if cli_row is not None else "").strip()
    gosom_ready = bool(_discover_gmaps_scraper_cli(configured_cli))

    monthly_map: dict[str, int] = {}
    total_map: dict[str, int] = {}
    for row in rows:
        prov = str(row["provider"] or "").strip().lower()
        cnt = int(row["request_count"] or 0)
        total_map[prov] = total_map.get(prov, 0) + cnt
        if str(row["month_key"] or "") == eff_month:
            monthly_map[prov] = monthly_map.get(prov, 0) + cnt

    serper_key = get_serper_api_key()
    serpapi_key = get_serpapi_api_key()
    dfs_login = get_dataforseo_login()
    dfs_pwd = get_dataforseo_password()

    def _build_entry(
        prov: str,
        *,
        configured: bool,
        masked: str,
        limit_val: int | None,
        period: str,
        free_tier: bool,
    ) -> dict[str, Any]:
        m_used = monthly_map.get(prov, 0)
        t_used = total_map.get(prov, 0)
        if limit_val is None:
            rem: int | None = None
        elif period == "monthly":
            rem = max(0, int(limit_val) - m_used)
        else:
            rem = max(0, int(limit_val) - t_used)
        return {
            "provider": prov,
            "configured": configured,
            "key_masked": masked,
            "month_key": eff_month,
            "monthly_requests": m_used,
            "monthly_used": m_used,
            "total_requests": t_used,
            "total_used": t_used,
            "free_quota_limit": limit_val,
            "free_quota_remaining": rem,
            "quota_period": period,
            "is_free_source": free_tier,
        }

    return {
        "serper": _build_entry(
            "serper",
            configured=bool(serper_key),
            masked=mask_secret(serper_key) if serper_key else "",
            limit_val=int(limits.get("serper", SERPER_DEFAULT_FREE_QUOTA)),
            period="total",
            free_tier=False,
        ),
        "serpapi": _build_entry(
            "serpapi",
            configured=bool(serpapi_key),
            masked=mask_secret(serpapi_key) if serpapi_key else "",
            limit_val=int(limits.get("serpapi", SERPAPI_DEFAULT_FREE_QUOTA)),
            period="monthly",
            free_tier=False,
        ),
        "dataforseo": {
            **_build_entry(
                "dataforseo",
                configured=bool(dfs_login and dfs_pwd),
                masked=mask_secret(dfs_pwd) if dfs_pwd else "",
                limit_val=int(limits.get("dataforseo", 0)),
                period="total",
                free_tier=False,
            ),
            "login_configured": bool(dfs_login),
            "login_masked": mask_secret(dfs_login) if dfs_login else "",
            "password_configured": bool(dfs_pwd),
            "password_masked": mask_secret(dfs_pwd) if dfs_pwd else "",
        },
        "gosom": _build_entry(
            "gosom",
            configured=gosom_ready,
            masked="",
            limit_val=None,
            period="unlimited",
            free_tier=True,
        ),
        "osm_overpass": _build_entry(
            "osm_overpass",
            configured=True,
            masked="",
            limit_val=None,
            period="unlimited",
            free_tier=True,
        ),
    }


def _sanitize_sender_email_view(raw_cfg: Any) -> dict[str, Any]:
    cfg = dict(DEFAULT_SENDER_EMAIL_CONFIG)
    if isinstance(raw_cfg, dict):
        for k in DEFAULT_SENDER_EMAIL_CONFIG:
            if k in raw_cfg and raw_cfg[k] is not None:
                cfg[k] = raw_cfg[k]
    display_name = str(cfg.get("display_name") or "").strip()
    email = str(cfg.get("email") or "").strip()
    smtp_host = str(cfg.get("smtp_host") or "").strip()
    try:
        smtp_port = int(cfg.get("smtp_port") or 587)
    except (TypeError, ValueError):
        smtp_port = 587
    smtp_tls = bool(cfg.get("smtp_tls", True))
    smtp_ssl = bool(cfg.get("smtp_ssl", False))
    smtp_username = str(cfg.get("smtp_username") or "").strip() or email
    pwd = get_sender_smtp_password()
    masked_pwd = mask_secret(pwd) if pwd else ""
    return {
        "display_name": display_name,
        "sender_name": display_name,
        "email": email,
        "email_address": email,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_tls": smtp_tls,
        "use_tls": smtp_tls,
        "smtp_ssl": smtp_ssl,
        "smtp_username": smtp_username,
        "smtp_password_configured": bool(pwd),
        "smtp_password_set": bool(pwd),
        "smtp_password_masked": masked_pwd,
        "password_configured": bool(pwd),
        "password_masked": masked_pwd,
        "configured": bool(email and smtp_host and pwd),
        "auto_send": False,
        "requires_human_gate": True,
    }


def get_sender_email_config() -> dict[str, Any]:
    seed_default_settings()
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'sender_email_config'").fetchone()
    raw_cfg = loads(row["value"], {}) if row is not None else {}
    return _sanitize_sender_email_view(raw_cfg)


def update_sender_email_config(payload: dict[str, Any]) -> dict[str, Any]:
    import re

    seed_default_settings()
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'sender_email_config'").fetchone()
    stored = dict(DEFAULT_SENDER_EMAIL_CONFIG)
    if row is not None:
        loaded = loads(row["value"], {})
        if isinstance(loaded, dict):
            for k in DEFAULT_SENDER_EMAIL_CONFIG:
                if k in loaded and loaded[k] is not None:
                    stored[k] = loaded[k]

    if any(k in payload for k in ("display_name", "sender_name")):
        raw_name = payload.get("display_name") if "display_name" in payload else payload.get("sender_name")
        name_val = str(raw_name or "").strip()
        if any(ch in name_val for ch in ("\r", "\n", "\x00")) or len(name_val) > 120:
            raise ValueError("发件人显示名格式不合法")
        stored["display_name"] = name_val

    if any(k in payload for k in ("email", "email_address", "sender_email")):
        raw_em = (
            payload.get("email")
            if "email" in payload
            else (payload.get("email_address") if "email_address" in payload else payload.get("sender_email"))
        )
        em_val = str(raw_em or "").strip()
        if em_val:
            if any(ch in em_val for ch in ("\r", "\n", "\x00", " ")) or len(em_val) > 160:
                raise ValueError("发件邮箱地址格式不合法")
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", em_val):
                raise ValueError("发件邮箱地址格式不合法")
        stored["email"] = em_val

    if "smtp_host" in payload:
        host_val = str(payload.get("smtp_host") or "").strip()
        if host_val:
            if any(ch in host_val for ch in ("\r", "\n", "\x00", " ", "/")) or "://" in host_val or len(host_val) > 253:
                raise ValueError("SMTP 主机地址格式不合法")
        stored["smtp_host"] = host_val

    if "smtp_port" in payload and payload["smtp_port"] is not None:
        raw_port = payload["smtp_port"]
        if isinstance(raw_port, bool):
            raise ValueError("SMTP 端口必须是 1-65535 之间的整数")
        try:
            port_val = int(raw_port)
        except (TypeError, ValueError) as exc:
            raise ValueError("SMTP 端口必须是 1-65535 之间的整数") from exc
        if not (1 <= port_val <= 65535):
            raise ValueError("SMTP 端口必须是 1-65535 之间的整数")
        stored["smtp_port"] = port_val

    for tls_alias in ("smtp_tls", "use_tls", "tls"):
        if tls_alias in payload and payload[tls_alias] is not None:
            if not isinstance(payload[tls_alias], bool):
                raise ValueError("SMTP TLS 参数必须是布尔值")
            stored["smtp_tls"] = payload[tls_alias]
            break

    if "smtp_ssl" in payload and payload["smtp_ssl"] is not None:
        if not isinstance(payload["smtp_ssl"], bool):
            raise ValueError("SMTP SSL 参数必须是布尔值")
        stored["smtp_ssl"] = payload["smtp_ssl"]

    if "smtp_username" in payload and payload["smtp_username"] is not None:
        uname = str(payload["smtp_username"]).strip()
        if any(ch in uname for ch in ("\r", "\n", "\x00")) or len(uname) > 160:
            raise ValueError("SMTP 用户名格式不合法")
        stored["smtp_username"] = uname

    for pwd_key in ("smtp_password", "password", "app_password"):
        if pwd_key in payload:
            raw_pwd = payload.get(pwd_key)
            if raw_pwd is not None and raw_pwd != "__UNCHANGED__":
                set_sender_smtp_password(str(raw_pwd))
            break

    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO settings(key, value, updated_at) VALUES ('sender_email_config', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
            """,
            (dumps(stored), stamp),
        )
    logger.info("已更新发件邮箱配置（密码仅存本机 secrets，零自动发信）")
    return get_sender_email_config()


def get_google_maps_config() -> dict[str, Any]:
    st = get_public_settings()
    priority = normalize_gmaps_provider_priority(st.get("gmaps_provider_priority"))
    limits = normalize_gmaps_quota_limits(None, st.get("gmaps_quota_limits"))
    quotas = get_provider_quotas(quota_limits=limits)
    rpa_enabled = bool(st.get("rpa_channels_enabled", False))
    return {
        "priority": priority,
        "gmaps_provider_priority": priority,
        "free_quota_defaults": {
            "serper": SERPER_DEFAULT_FREE_QUOTA,
            "serpapi": SERPAPI_DEFAULT_FREE_QUOTA,
        },
        "quota_limits": limits,
        "quotas": quotas,
        "credentials": {
            "serper_api_key_configured": st["serper_api_key_configured"],
            "serper_api_key_masked": st["serper_api_key_masked"],
            "serpapi_api_key_configured": st["serpapi_api_key_configured"],
            "serpapi_api_key_masked": st["serpapi_api_key_masked"],
            "dataforseo_configured": st["dataforseo_configured"],
            "dataforseo_login_configured": st["dataforseo_login_configured"],
            "dataforseo_login_masked": st["dataforseo_login_masked"],
            "dataforseo_password_configured": st["dataforseo_password_configured"],
            "dataforseo_password_masked": st["dataforseo_password_masked"],
        },
        "browser_rpa": {
            "id": "google_maps_rpa",
            "status": "placeholder" if not rpa_enabled else "enabled",
            "enabled": rpa_enabled,
            "default_enabled": False,
            "note": "浏览器 RPA 保留空入口，默认禁用（暂不启用）",
        },
        "gosom": _gosom_settings_block(),
        "auto_send": False,
    }


def _gosom_settings_block() -> dict[str, Any]:
    from .pipeline.rpa import get_gosom_status

    return get_gosom_status()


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
    serpapi_key = get_serpapi_api_key()
    dfs_login = get_dataforseo_login()
    dfs_pwd = get_dataforseo_password()
    result["api_key_masked"] = mask_secret(api_key) if api_key else ""
    result["api_key_set"] = bool(api_key)
    result["hunter_key_masked"] = mask_secret(hunter_key) if hunter_key else ""
    result["hunter_key_set"] = bool(hunter_key)
    result["serper_api_key_masked"] = mask_secret(serper_key) if serper_key else ""
    result["serper_api_key_configured"] = bool(serper_key)
    result["serper_api_key_set"] = bool(serper_key)
    result["serpapi_api_key_masked"] = mask_secret(serpapi_key) if serpapi_key else ""
    result["serpapi_api_key_configured"] = bool(serpapi_key)
    result["serpapi_api_key_set"] = bool(serpapi_key)
    result["dataforseo_login_masked"] = mask_secret(dfs_login) if dfs_login else ""
    result["dataforseo_login_configured"] = bool(dfs_login)
    result["dataforseo_login_set"] = bool(dfs_login)
    result["dataforseo_password_masked"] = mask_secret(dfs_pwd) if dfs_pwd else ""
    result["dataforseo_password_configured"] = bool(dfs_pwd)
    result["dataforseo_password_set"] = bool(dfs_pwd)
    result["dataforseo_configured"] = bool(dfs_login and dfs_pwd)

    try:
        result["gmaps_provider_priority"] = normalize_gmaps_provider_priority(result.get("gmaps_provider_priority"))
    except ValueError:
        result["gmaps_provider_priority"] = list(DEFAULT_GMAPS_PROVIDER_PRIORITY)
    result["gmaps_quota_limits"] = normalize_gmaps_quota_limits(None, result.get("gmaps_quota_limits"))
    result["gmaps_quotas"] = get_provider_quotas(quota_limits=result["gmaps_quota_limits"])
    result["rpa_channels_enabled"] = bool(result.get("rpa_channels_enabled", False))
    result["sender_email_config"] = _sanitize_sender_email_view(result.get("sender_email_config"))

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
    if "serpapi_api_key" in payload:
        set_serpapi_api_key(payload.get("serpapi_api_key"))
    if "dataforseo_login" in payload:
        set_dataforseo_login(payload.get("dataforseo_login"))
    if "dataforseo_password" in payload:
        set_dataforseo_password(payload.get("dataforseo_password"))
    logger.info("已更新公开设置（密钥不以明文记录）")
    return get_public_settings()


def export_settings_without_secrets() -> dict[str, Any]:
    public = get_public_settings()
    for masked_field in (
        "api_key_masked",
        "hunter_key_masked",
        "serper_api_key_masked",
        "serpapi_api_key_masked",
        "dataforseo_login_masked",
        "dataforseo_password_masked",
    ):
        public.pop(masked_field, None)
    for flag_field in (
        "api_key_set",
        "hunter_key_set",
        "serper_api_key_configured",
        "serper_api_key_set",
        "serpapi_api_key_configured",
        "serpapi_api_key_set",
        "dataforseo_login_configured",
        "dataforseo_login_set",
        "dataforseo_password_configured",
        "dataforseo_password_set",
        "dataforseo_configured",
    ):
        public[flag_field] = False
    if isinstance(public.get("gmaps_quotas"), dict):
        sanitized_quotas: dict[str, Any] = {}
        for k, v in public["gmaps_quotas"].items():
            if isinstance(v, dict):
                entry = dict(v)
                entry["key_masked"] = ""
                entry["configured"] = bool(entry.get("is_free_source"))
                for sub_k in ("login_masked", "password_masked"):
                    if sub_k in entry:
                        entry[sub_k] = ""
                for sub_f in ("login_configured", "password_configured"):
                    if sub_f in entry:
                        entry[sub_f] = False
                sanitized_quotas[k] = entry
        public["gmaps_quotas"] = sanitized_quotas
    if isinstance(public.get("sender_email_config"), dict):
        sender_clean = dict(public["sender_email_config"])
        sender_clean["smtp_password_masked"] = ""
        sender_clean["password_masked"] = ""
        sender_clean["smtp_password_configured"] = False
        sender_clean["smtp_password_set"] = False
        sender_clean["password_configured"] = False
        sender_clean["configured"] = False
        public["sender_email_config"] = sender_clean
    public["backup_note"] = "备份默认不含 API Key / Hunter Key / Serper / SerpApi / DataForSEO / SMTP 密码"
    return public
