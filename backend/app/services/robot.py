"""AI 机器人自动运行模式服务：状态机、实时滚动日志、红灯人工介入与每日工作报告。

产品铁律：
- 自动运行仅涵盖：获客搜索、官网清洗、智能去重合并、背调分级、生成开发信草稿。
- 严禁自动发送任何邮件或外部消息（强制 auto_send=False、requires_human_gate=True）。
- 报告推送 Webhook 严格执行 HTTPS + 公网 IP SSRF 防护，且 GET 接口绝不回显明文 Webhook URL/Token。
"""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urlparse, urlunparse

from ..db import dumps, get_conn, loads, row_to_dict
from ..timeutil import now_iso, today_iso
from .pipeline.safe_url import BLOCKED_HOSTS, BLOCKED_SUFFIXES
from .settings_store import (
    get_public_settings,
    get_robot_report_webhook_url,
    set_robot_report_webhook_url,
    update_public_settings,
)

ROBOT_STATES = ("idle", "running", "needs_human", "paused")
WEBHOOK_TYPES = ("", "feishu", "dingtalk", "wecom", "slack", "generic")

_EXPLICIT_BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _ensure_state_row(workspace_id: str = "default") -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM robot_state WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO robot_state (
                    workspace_id, status, is_alert, current_task, current_run_id,
                    config_json, stats_json, updated_at
                ) VALUES (?, 'idle', 0, '', NULL, '{}', '{}', ?)
                """,
                (workspace_id, stamp),
            )
            row = conn.execute(
                "SELECT * FROM robot_state WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
    return row_to_dict(row) or {}


def append_robot_log(
    message: str,
    *,
    level: str = "info",
    category: str = "system",
    run_id: str | None = None,
    detail: dict[str, Any] | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    stamp = now_iso()
    lvl = level if level in {"info", "warn", "error", "alert", "success"} else "info"
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO robot_logs (
                workspace_id, run_id, level, category, message, detail_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                run_id,
                lvl,
                category or "system",
                str(message)[:500],
                dumps(detail) if detail is not None else None,
                stamp,
            ),
        )
        log_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM robot_logs WHERE id = ?", (log_id,)).fetchone()
    return _serialize_log(row_to_dict(row) or {})


def _serialize_log(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["detail"] = loads(item.pop("detail_json", None), None)
    return item


def list_robot_logs(
    *,
    limit: int = 50,
    after_id: int = 0,
    level: str | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    capped = max(1, min(int(limit or 50), 500))
    after = max(0, int(after_id or 0))
    params: list[Any] = [workspace_id]
    level_clause = ""
    if level:
        level_clause = " AND level = ?"
        params.append(level.strip().lower())

    with get_conn() as conn:
        if after > 0:
            rows = conn.execute(
                f"""
                SELECT * FROM robot_logs
                WHERE workspace_id = ?{level_clause} AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (*params, after, capped),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""
                SELECT * FROM (
                    SELECT * FROM robot_logs
                    WHERE workspace_id = ?{level_clause}
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (*params, capped),
            ).fetchall()
    items = [_serialize_log(row_to_dict(r) or {}) for r in rows]
    latest_id = items[-1]["id"] if items else after
    return {"items": items, "latest_id": latest_id, "count": len(items)}


def list_interventions(
    *,
    status: str | None = "pending",
    workspace_id: str = "default",
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM robot_interventions WHERE workspace_id = ?"
    params: list[Any] = [workspace_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY id DESC"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_dict(r) or {} for r in rows]


def trigger_human_intervention(
    *,
    kind: str,
    title: str,
    detail: str = "",
    run_id: str | None = None,
    channel: str = "",
    workspace_id: str = "default",
) -> dict[str, Any]:
    """触发红灯人工介入状态（例如 RPA 验证码/反爬拦截或人工确认门禁告警）。"""
    _ensure_state_row(workspace_id)
    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO robot_interventions (
                workspace_id, run_id, channel, kind, status, title, detail, created_at
            ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (
                workspace_id,
                run_id,
                channel,
                kind or "captcha",
                str(title)[:200],
                str(detail)[:1000],
                stamp,
            ),
        )
        intervention_id = int(cur.lastrowid)
        conn.execute(
            """
            UPDATE robot_state
            SET status = 'needs_human', is_alert = 1, current_task = ?, current_run_id = COALESCE(?, current_run_id), updated_at = ?
            WHERE workspace_id = ?
            """,
            (f"等待人工介入：{title[:80]}", run_id, stamp, workspace_id),
        )
        row = conn.execute("SELECT * FROM robot_interventions WHERE id = ?", (intervention_id,)).fetchone()
    append_robot_log(
        f"红灯告警：{title}",
        level="alert",
        category="intervention",
        run_id=run_id,
        detail={"intervention_id": intervention_id, "kind": kind, "channel": channel, "detail": detail[:300]},
        workspace_id=workspace_id,
    )
    return row_to_dict(row) or {}


def resolve_intervention(
    intervention_id: int,
    *,
    action: str = "resume",
    resolution: str = "",
    workspace_id: str = "default",
) -> dict[str, Any]:
    act = (action or "resume").strip().lower()
    if act not in {"resume", "skip_channel", "pause"}:
        raise ValueError("action 只能是 resume / skip_channel / pause")
    _ensure_state_row(workspace_id)
    stamp = now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM robot_interventions WHERE id = ? AND workspace_id = ?",
            (int(intervention_id), workspace_id),
        ).fetchone()
        if row is None:
            raise LookupError("人工介入记录不存在")
        item = row_to_dict(row) or {}
        if item.get("status") == "resolved":
            raise ValueError("该人工介入记录已处理，请勿重复提交")

        note = str(resolution or "").strip()[:500] or "人工已完成处理并确认恢复"
        conn.execute(
            """
            UPDATE robot_interventions
            SET status = 'resolved', resolution = ?, resolved_action = ?, resolved_at = ?
            WHERE id = ?
            """,
            (note, act, stamp, int(intervention_id)),
        )
        pending_left = conn.execute(
            "SELECT COUNT(*) AS cnt FROM robot_interventions WHERE workspace_id = ? AND status = 'pending'",
            (workspace_id,),
        ).fetchone()["cnt"]

        if int(pending_left) == 0:
            next_status = "paused" if act == "pause" else "running"
            next_task = "已由人工暂停" if next_status == "paused" else "人工介入已解除，继续自动运行中"
            conn.execute(
                """
                UPDATE robot_state
                SET status = ?, is_alert = 0, current_task = ?, updated_at = ?
                WHERE workspace_id = ?
                """,
                (next_status, next_task, stamp, workspace_id),
            )
            if item.get("run_id"):
                conn.execute(
                    "UPDATE workflow_runs SET needs_human_intervention = 0, updated_at = ? WHERE run_id = ?",
                    (stamp, item["run_id"]),
                )
        updated_row = conn.execute("SELECT * FROM robot_interventions WHERE id = ?", (int(intervention_id),)).fetchone()

    append_robot_log(
        f"已处理人工介入 #{intervention_id}（动作：{act}）：{note}",
        level="success",
        category="intervention",
        run_id=item.get("run_id"),
        detail={"intervention_id": int(intervention_id), "action": act},
        workspace_id=workspace_id,
    )
    return {
        "ok": True,
        "intervention": row_to_dict(updated_row) or {},
        "robot": get_robot_status(workspace_id=workspace_id),
    }


def get_robot_status(workspace_id: str = "default") -> dict[str, Any]:
    raw = _ensure_state_row(workspace_id)
    pending = list_interventions(status="pending", workspace_id=workspace_id)
    status = str(raw.get("status") or "idle")
    if status not in ROBOT_STATES:
        status = "idle"
    if pending and status == "running":
        status = "needs_human"
    is_alert = bool(raw.get("is_alert")) or status == "needs_human" or len(pending) > 0
    config = loads(raw.get("config_json"), {})
    config["auto_send"] = False
    config["requires_human_gate"] = True
    stats = loads(raw.get("stats_json"), {})
    return {
        "status": status,
        "is_alert": is_alert,
        "red_light": is_alert,
        "needs_human": status == "needs_human" or len(pending) > 0,
        "current_task": raw.get("current_task") or "",
        "current_run_id": raw.get("current_run_id"),
        "config": config,
        "stats": stats,
        "pending_interventions_count": len(pending),
        "pending_interventions": pending,
        "started_at": raw.get("started_at"),
        "paused_at": raw.get("paused_at"),
        "updated_at": raw.get("updated_at"),
        "compliance": {
            "auto_send": False,
            "requires_human_gate": True,
            "note": "AI 机器人仅自动执行找客、清洗、去重、背调与开发信草稿生成；对外发送必须经人工审核门禁，严禁自动发信。",
        },
    }


def start_robot(payload: dict[str, Any] | None = None, *, workspace_id: str = "default") -> dict[str, Any]:
    if payload is not None and not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    data = dict(payload or {})
    if data.get("auto_send") not in (None, False):
        raise ValueError("安全红线拦截：严禁开启自动发信（auto_send=true），所有开发信必须由人工审核确认")
    if data.get("task_name") is not None and not isinstance(data.get("task_name"), str):
        raise ValueError("task_name 必须是字符串")

    from .pipeline.channels import resolve_pipeline_channels
    from .pipeline.runner import (
        current_profile_id,
        get_or_create_quick_profile,
        normalize_countries,
        normalize_keywords,
        run_pipeline,
    )
    from .profiles import get_profile, list_profiles

    # 1. 写库前先严格校验 profile_id、channels 白名单/密钥/安装态、countries 与 keywords，杜绝非法参数留脏状态
    raw_pid = data.get("profile_id")
    explicit_pid: int | None = None
    if raw_pid is not None and raw_pid != "":
        if isinstance(raw_pid, bool) or not isinstance(raw_pid, (int, str)):
            raise ValueError("profile_id 必须是有效的正整数 ID")
        try:
            explicit_pid = int(raw_pid)
        except ValueError as exc:
            raise ValueError("profile_id 必须是有效的正整数 ID") from exc
        if explicit_pid <= 0 or get_profile(explicit_pid) is None:
            raise ValueError("指定的客户画像不存在")

    resolved_channels = resolve_pipeline_channels(
        channel=data.get("channel"),
        channels=data.get("channels"),
    )
    effective_channels = resolved_channels or ["duckduckgo"]

    raw_market = data.get("target_market") if data.get("target_market") is not None else data.get("country")
    resolved_countries = normalize_countries(data.get("countries"), raw_market)
    kws = normalize_keywords(data.get("keywords"))

    prev_state = _ensure_state_row(workspace_id)
    stamp = now_iso()

    config = {
        "profile_id": explicit_pid,
        "channels": effective_channels,
        "countries": resolved_countries,
        "keywords": kws,
        "auto_clean": bool(data.get("auto_clean", True)),
        "auto_research": bool(data.get("auto_research", True)),
        "auto_draft": bool(data.get("auto_draft", True)),
        "requires_human_gate": True,
        "auto_send": False,
    }
    task_desc = str(data.get("task_name") or "多源自动获客、清洗、背调与草稿生成（人工发信门禁开启）")[:160]

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE robot_state
            SET status = 'running', is_alert = 0, current_task = ?, config_json = ?,
                started_at = COALESCE(started_at, ?), paused_at = NULL, updated_at = ?
            WHERE workspace_id = ?
            """,
            (task_desc, dumps(config), stamp, stamp, workspace_id),
        )

    append_robot_log(
        f"AI 机器人已启动：{task_desc}",
        level="info",
        category="lifecycle",
        detail={"channels": config["channels"], "countries": config["countries"], "auto_send": False},
        workspace_id=workspace_id,
    )

    run_result: dict[str, Any] | None = None
    if data.get("execute_now"):
        if explicit_pid is not None:
            pid = explicit_pid
        else:
            active_pid = current_profile_id()
            if active_pid and get_profile(int(active_pid)) is not None:
                pid = int(active_pid)
            else:
                existing = list_profiles()
                pid = int(existing[0]["id"]) if existing else int(get_or_create_quick_profile(kws or ["B2B importer"])["id"])

        try:
            run_result = run_pipeline(
                pid,
                use_keyword_search=bool(not kws),
                keywords=kws or None,
                channels=config["channels"],
                countries=config["countries"] or None,
            )
        except Exception as exc:
            rollback_status = str(prev_state.get("status") or "idle")
            if rollback_status not in ROBOT_STATES or rollback_status == "running":
                rollback_status = "idle"
            with get_conn() as conn:
                conn.execute(
                    """
                    UPDATE robot_state
                    SET status = ?, is_alert = ?, current_task = ?, config_json = ?,
                        started_at = ?, paused_at = ?, updated_at = ?
                    WHERE workspace_id = ?
                    """,
                    (
                        rollback_status,
                        int(prev_state.get("is_alert") or 0),
                        str(prev_state.get("current_task") or ""),
                        str(prev_state.get("config_json") or "{}"),
                        prev_state.get("started_at"),
                        prev_state.get("paused_at"),
                        now_iso(),
                        workspace_id,
                    ),
                )
            append_robot_log(
                f"AI 机器人启动执行失败，已回滚至 {rollback_status} 状态：{exc.__class__.__name__}",
                level="error",
                category="lifecycle",
                workspace_id=workspace_id,
            )
            raise

        run_id = (run_result.get("run") or {}).get("run_id")
        stats = run_result.get("stats") or {}
        needs_review_cnt = int(stats.get("needs_review") or 0)
        with get_conn() as conn:
            conn.execute(
                "UPDATE robot_state SET current_run_id = ?, stats_json = ?, updated_at = ? WHERE workspace_id = ?",
                (run_id, dumps(stats), now_iso(), workspace_id),
            )
        if needs_review_cnt > 0:
            append_robot_log(
                f"本轮已生成 {needs_review_cnt} 封开发信草稿，已停在人工确认门禁（requires_human_gate=true，未自动发送）",
                level="info",
                category="human_gate",
                run_id=run_id,
                detail={"needs_review": needs_review_cnt, "auto_send": False},
                workspace_id=workspace_id,
            )

    state = get_robot_status(workspace_id=workspace_id)
    if run_result is not None:
        state["last_execution"] = run_result
    return state


def stop_robot(*, mode: str = "paused", reason: str = "", workspace_id: str = "default") -> dict[str, Any]:
    target = "idle" if str(mode or "").strip().lower() == "idle" else "paused"
    _ensure_state_row(workspace_id)
    stamp = now_iso()
    label = "已停止并回到待机" if target == "idle" else "已暂停自动运行"
    if reason:
        label = f"{label}（{str(reason).strip()[:100]}）"
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE robot_state
            SET status = ?, is_alert = 0, current_task = ?, paused_at = ?, updated_at = ?
            WHERE workspace_id = ?
            """,
            (target, label, stamp, stamp, workspace_id),
        )
    append_robot_log(label, level="info", category="lifecycle", workspace_id=workspace_id)
    return get_robot_status(workspace_id=workspace_id)


# ---------- 每日工作报告与推送配置（含严格 SSRF 防护与脱敏） ----------


def _assert_public_webhook_ip(raw_ip: str) -> None:
    try:
        ip = ipaddress.ip_address(raw_ip)
    except ValueError as exc:
        raise ValueError("Webhook 目标 IP 地址无效") from exc
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    for net in _EXPLICIT_BLOCKED_NETWORKS:
        if ip in net:
            raise ValueError("安全拦截：Webhook 严禁指向回环、内网、链路本地或云元数据网段")
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        raise ValueError("安全拦截：Webhook 只允许公网全球可达地址，拒绝内网或保留地址")


def validate_report_webhook_url(raw_url: str | None, *, resolve_dns: bool = True) -> str:
    text = (raw_url or "").strip()
    if not text:
        return ""
    if any(ch in text for ch in ("\r", "\n", "\t", "\x00", " ")):
        raise ValueError("Webhook URL 含有非法空白或控制字符")
    parsed = urlparse(text)
    if (parsed.scheme or "").lower() != "https":
        raise ValueError("Webhook URL 必须使用 https:// 协议")
    if "@" in (parsed.netloc or "") or parsed.username is not None or parsed.password is not None:
        raise ValueError("安全拦截：Webhook URL 不得包含认证用户名、密码或 @ 凭证语法")
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise ValueError("Webhook URL 缺少有效域名")
    if host in BLOCKED_HOSTS or host.endswith(BLOCKED_SUFFIXES) or host == "localhost":
        raise ValueError("安全拦截：Webhook 严禁指向 localhost 或内网域名")
    if host.isdigit() or re.fullmatch(r"0x[0-9a-f]+", host):
        raise ValueError("安全拦截：Webhook 严禁使用整数混淆 IP 主机名")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Webhook URL 端口无效") from exc
    if port not in (None, 443):
        raise ValueError("安全拦截：Webhook URL 仅允许标准 HTTPS 443 端口")

    # 若主机本身是字面量 IP，直接做严格公网校验；若是域名，解析全部 A/AAAA 记录并逐一校验防 DNS 绑定内网
    is_literal_ip = False
    try:
        ipaddress.ip_address(host)
        is_literal_ip = True
    except ValueError:
        is_literal_ip = False

    if is_literal_ip:
        _assert_public_webhook_ip(host)
    elif resolve_dns:
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"Webhook 域名无法解析：{host}") from exc
        if not infos:
            raise ValueError(f"Webhook 域名无有效解析记录：{host}")
        for info in infos:
            _assert_public_webhook_ip(str(info[4][0]))

    netloc = f"[{host}]" if ":" in host else host
    return urlunparse(("https", netloc, parsed.path or "/", "", parsed.query, ""))


def mask_webhook_url(raw_url: str | None) -> str:
    text = (raw_url or "").strip()
    if not text:
        return ""
    try:
        parsed = urlparse(text)
        host = (parsed.hostname or "").lower()
        host_disp = f"[{host}]" if ":" in host else host
        port = f":{parsed.port}" if parsed.port and parsed.port != 443 else ""
        tail = (parsed.path or "").rstrip("/").rsplit("/", 1)[-1]
        if len(tail) > 8:
            masked_tail = f"{tail[:2]}****{tail[-3:]}"
        else:
            masked_tail = "****"
        return f"https://{host_disp}{port}/.../{masked_tail}"
    except Exception:
        return "https://****"


def get_report_config() -> dict[str, Any]:
    pub = dict(get_public_settings().get("robot_report_config") or {})
    raw_webhook = get_robot_report_webhook_url()
    return {
        "enabled": bool(pub.get("enabled", False)),
        "recipient_email": str(pub.get("recipient_email") or ""),
        "webhook_type": str(pub.get("webhook_type") or ""),
        "push_time": str(pub.get("push_time") or "18:00"),
        "webhook_configured": bool(raw_webhook),
        "webhook_url_masked": mask_webhook_url(raw_webhook),
    }


def update_report_config(payload: dict[str, Any]) -> dict[str, Any]:
    current = dict(get_public_settings().get("robot_report_config") or {})
    if "enabled" in payload and payload["enabled"] is not None:
        if not isinstance(payload["enabled"], bool):
            raise ValueError("enabled 必须是布尔值")
        current["enabled"] = payload["enabled"]

    if "recipient_email" in payload and payload["recipient_email"] is not None:
        em = str(payload["recipient_email"]).strip()
        if em and (
            "@" not in em
            or "." not in em.split("@", 1)[-1]
            or any(c in em for c in (" ", "\r", "\n"))
        ):
            raise ValueError("接收报告的邮箱格式无效")
        current["recipient_email"] = em

    if "webhook_type" in payload and payload["webhook_type"] is not None:
        wtype = str(payload["webhook_type"]).strip().lower()
        if wtype not in WEBHOOK_TYPES:
            raise ValueError(f"不支持的 webhook_type：{wtype}")
        current["webhook_type"] = wtype

    if "push_time" in payload and payload["push_time"] is not None:
        ptime = str(payload["push_time"]).strip()
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", ptime):
            raise ValueError("push_time 格式应为 HH:MM（例如 18:00）")
        current["push_time"] = ptime

    if "webhook_url" in payload and payload["webhook_url"] != "__UNCHANGED__":
        raw_url = payload.get("webhook_url")
        if raw_url in (None, ""):
            set_robot_report_webhook_url("")
        else:
            validated = validate_report_webhook_url(str(raw_url), resolve_dns=True)
            set_robot_report_webhook_url(validated)

    update_public_settings({"robot_report_config": current})
    return get_report_config()


def build_daily_report(
    *,
    date: str | None = None,
    profile_id: int | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    day = (date or today_iso()).strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("date 参数格式必须为 YYYY-MM-DD")

    profile_filter = " AND profile_id = ?" if profile_id else ""
    p_args: tuple[Any, ...] = (int(profile_id),) if profile_id else ()

    with get_conn() as conn:
        runs = [
            row_to_dict(r) or {}
            for r in conn.execute(
                f"SELECT * FROM workflow_runs WHERE workspace_id = ? AND substr(created_at, 1, 10) = ?{profile_filter} ORDER BY id DESC",
                (workspace_id, day, *p_args),
            ).fetchall()
        ]
        leads_today = [
            row_to_dict(r) or {}
            for r in conn.execute(
                f"""
                SELECT * FROM leads
                WHERE workspace_id = ? AND (substr(created_at, 1, 10) = ? OR substr(updated_at, 1, 10) = ?){profile_filter}
                """,
                (workspace_id, day, day, *p_args),
            ).fetchall()
        ]
        customers_today = [
            row_to_dict(r) or {}
            for r in conn.execute(
                f"""
                SELECT * FROM crm_customers
                WHERE workspace_id = ? AND (substr(created_at, 1, 10) = ? OR substr(updated_at, 1, 10) = ?){profile_filter}
                """,
                (workspace_id, day, day, *p_args),
            ).fetchall()
        ]
        interventions_today = [
            row_to_dict(r) or {}
            for r in conn.execute(
                "SELECT * FROM robot_interventions WHERE workspace_id = ? AND substr(created_at, 1, 10) = ? ORDER BY id DESC",
                (workspace_id, day),
            ).fetchall()
        ]
        if profile_id:
            pending_drafts = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM email_drafts d
                JOIN leads l ON l.id = d.lead_id
                WHERE d.workspace_id = ? AND d.round = 0 AND d.status IN ('needs_review', 'draft') AND l.profile_id = ?
                """,
                (workspace_id, int(profile_id)),
            ).fetchone()["cnt"]
        else:
            pending_drafts = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM email_drafts
                WHERE workspace_id = ? AND round = 0 AND status IN ('needs_review', 'draft')
                """,
                (workspace_id,),
            ).fetchone()["cnt"]

    new_leads = 0
    enriched_count = 0
    duplicate_unchanged = 0
    multi_verified = 0
    channels_breakdown: dict[str, int] = {}
    counted_lead_ids: set[int] = set()
    counted_customer_ids: set[int] = set()

    for lead in leads_today:
        if lead.get("id"):
            counted_lead_ids.add(int(lead["id"]))
        if lead.get("matched_customer_id"):
            counted_customer_ids.add(int(lead["matched_customer_id"]))
        created_today = str(lead.get("created_at") or "")[:10] == day
        d_status = str(lead.get("dedup_status") or "new")
        if created_today and d_status == "new":
            new_leads += 1
        elif d_status == "merged_enriched":
            enriched_count += 1
        elif d_status == "duplicate_unchanged":
            duplicate_unchanged += 1
        if int(lead.get("multi_source_verified") or 0) == 1:
            multi_verified += 1
        ch = str(lead.get("acquisition_channel") or "unknown")
        channels_breakdown[ch] = channels_breakdown.get(ch, 0) + 1

    for cust in customers_today:
        cid = int(cust["id"]) if cust.get("id") else 0
        linked_lid = int(cust["lead_id"]) if cust.get("lead_id") else 0
        if (cid and cid in counted_customer_ids) or (linked_lid and linked_lid in counted_lead_ids):
            continue
        c_status = str(cust.get("dedup_status") or "")
        if c_status == "merged_enriched":
            enriched_count += 1
        elif c_status == "duplicate_unchanged":
            duplicate_unchanged += 1
        if int(cust.get("multi_source_verified") or 0) == 1:
            multi_verified += 1

    suppressed_skipped = 0
    for run in runs:
        st = loads(run.get("stats_json"), {})
        suppressed_skipped += int(st.get("suppressed_skipped") or 0)

    pending_interventions = sum(1 for item in interventions_today if item.get("status") == "pending")
    summary_text = (
        f"【海鱼 AI 数字员工日报 · {day}】今日共执行找客任务 {len(runs)} 批次，"
        f"新增潜在买家线索 {new_leads} 家，非破坏性补全老客户/线索 {enriched_count} 家，"
        f"多源交叉验证客户 {multi_verified} 家，黑名单自动跳过 {suppressed_skipped} 家；"
        f"异常/验证码介入记录 {len(interventions_today)} 条（待处理 {pending_interventions} 条）；"
        f"当前共有 {int(pending_drafts)} 封开发信草稿等待人工审核确认（系统严格保持零自动发信）。"
    )

    return {
        "date": day,
        "batches_count": len(runs),
        "new_leads_count": new_leads,
        "enriched_customers_count": enriched_count,
        "duplicate_unchanged_count": duplicate_unchanged,
        "suppressed_skipped_count": suppressed_skipped,
        "multi_source_verified_count": multi_verified,
        "interventions_count": len(interventions_today),
        "pending_interventions_count": pending_interventions,
        "interventions": interventions_today,
        "pending_review_drafts_count": int(pending_drafts),
        "channels_breakdown": channels_breakdown,
        "summary_text": summary_text,
        "report_config": get_report_config(),
        "compliance": {
            "auto_send": False,
            "requires_human_gate": True,
        },
    }
