"""开发信模板（outreach_templates）存储、预置通用外贸模板初始化与默认模板互斥服务。"""

from __future__ import annotations

import sqlite3
from typing import Any

from ...db import get_conn, row_to_dict
from ...timeutil import now_iso

OUTREACH_TEMPLATE_VARIABLES: list[dict[str, str]] = [
    {"key": "company_name", "token": "{{company_name}}", "label": "买家公司名称"},
    {"key": "contact_name", "token": "{{contact_name}}", "label": "联系人称呼"},
    {"key": "country", "token": "{{country}}", "label": "买家国家/市场"},
    {"key": "website", "token": "{{website}}", "label": "买家官网"},
    {"key": "hook", "token": "{{hook}}", "label": "官网背调切入点"},
    {"key": "product", "token": "{{product}}", "label": "我方主推产品线"},
    {"key": "selling_point", "token": "{{selling_point}}", "label": "核心合规卖点"},
    {"key": "signature", "token": "{{signature}}", "label": "发件人署名"},
]

# 3 条通用外贸预置模板：严禁硬编码任何具体客户或示例种子名，严禁包含任何承诺/报价红线词
BUILTIN_OUTREACH_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "name": "简洁破冰开发信",
        "subject_template": "{{product}} supply inquiry for {{company_name}}",
        "body_en_template": (
            "Hello {{company_name}} team,\n\n"
            "We noticed {{hook}} and wanted to briefly introduce our {{product}} lines. "
            "We support {{selling_point}} for B2B buyers. "
            "Would a quick introductory chat be helpful for your sourcing team?\n\n"
            "Best regards,\n{{signature}}"
        ),
        "body_zh_template": (
            "您好，关注到贵司「{{hook}}」，特此简要介绍我方公开产品线中的{{product}}"
            "（支持{{selling_point}}），不知是否便于与贵司采购团队简短交流？"
        ),
        "is_default": True,
    },
    {
        "name": "产品目录与样品邀请",
        "subject_template": "{{product}} catalog & sample options for {{company_name}}",
        "body_en_template": (
            "Hello {{company_name}} team,\n\n"
            "Following {{hook}}, we thought our {{product}} collection might complement your lineup. "
            "We support {{selling_point}}. "
            "Would you like us to share our latest catalog or arrange a sample discussion?\n\n"
            "Best regards,\n{{signature}}"
        ),
        "body_zh_template": (
            "您好，结合贵司「{{hook}}」业务方向，我们的{{product}}系列或可匹配贵司产品线。"
            "如需查阅最新电子目录或沟通打样事宜，欢迎随时告知。"
        ),
        "is_default": False,
    },
    {
        "name": "官网切入定制开发信",
        "subject_template": "OEM/ODM {{product}} collaboration for {{company_name}}",
        "body_en_template": (
            "Hello {{company_name}} team,\n\n"
            "I saw {{hook}} on your website and believe our {{product}} solutions could fit your portfolio in {{country}}. "
            "We support {{selling_point}}. "
            "Could we share tailored specification sheets for your review?\n\n"
            "Best regards,\n{{signature}}"
        ),
        "body_zh_template": (
            "您好，在贵司网站浏览到「{{hook}}」，结合贵司在{{country}}的市场布局，"
            "我们可围绕{{product}}提供定制化规格资料供评估，期待您的反馈。"
        ),
        "is_default": False,
    },
)


def serialize_outreach_template(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": int(row["id"]),
        "workspace_id": str(row.get("workspace_id") or "default"),
        "name": str(row.get("name") or ""),
        "subject_template": str(row.get("subject_template") or ""),
        "body_en_template": str(row.get("body_en_template") or ""),
        "body_zh_template": str(row.get("body_zh_template") or ""),
        "is_default": bool(int(row.get("is_default") or 0)),
        "is_builtin": bool(int(row.get("is_builtin") or 0)),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _seed_with_conn(conn: sqlite3.Connection, *, workspace_id: str = "default") -> None:
    meta_key = f"outreach_templates_seeded:{workspace_id}"
    seeded = conn.execute("SELECT value FROM schema_meta WHERE key = ?", (meta_key,)).fetchone()
    existing_count_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM outreach_templates WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()
    existing_count = int(existing_count_row["cnt"] or 0) if existing_count_row else 0
    if seeded is not None and existing_count > 0:
        return
    if existing_count > 0:
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, '1')",
            (meta_key,),
        )
        return
    if seeded is not None:
        return

    stamp = now_iso()
    for spec in BUILTIN_OUTREACH_TEMPLATES:
        conn.execute(
            """
            INSERT INTO outreach_templates (
                workspace_id, name, subject_template, body_en_template, body_zh_template,
                is_default, is_builtin, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                workspace_id,
                spec["name"],
                spec["subject_template"],
                spec["body_en_template"],
                spec["body_zh_template"],
                1 if spec.get("is_default") else 0,
                stamp,
                stamp,
            ),
        )
    conn.execute(
        "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, '1')",
        (meta_key,),
    )


def seed_outreach_templates(
    conn: sqlite3.Connection | None = None,
    *,
    workspace_id: str = "default",
) -> None:
    if conn is not None:
        _seed_with_conn(conn, workspace_id=workspace_id)
        return
    with get_conn() as own_conn:
        _seed_with_conn(own_conn, workspace_id=workspace_id)


def list_outreach_templates(*, workspace_id: str = "default") -> list[dict[str, Any]]:
    with get_conn() as conn:
        _seed_with_conn(conn, workspace_id=workspace_id)
        rows = conn.execute(
            """
            SELECT * FROM outreach_templates
            WHERE workspace_id = ?
            ORDER BY is_default DESC, is_builtin DESC, id ASC
            """,
            (workspace_id,),
        ).fetchall()
    return [serialize_outreach_template(row_to_dict(r) or {}) or {} for r in rows]


def get_outreach_template(template_id: int, *, workspace_id: str = "default") -> dict[str, Any] | None:
    with get_conn() as conn:
        _seed_with_conn(conn, workspace_id=workspace_id)
        row = conn.execute(
            "SELECT * FROM outreach_templates WHERE id = ? AND workspace_id = ?",
            (int(template_id), workspace_id),
        ).fetchone()
    return serialize_outreach_template(row_to_dict(row))


def get_default_outreach_template(*, workspace_id: str = "default") -> dict[str, Any] | None:
    with get_conn() as conn:
        _seed_with_conn(conn, workspace_id=workspace_id)
        row = conn.execute(
            """
            SELECT * FROM outreach_templates
            WHERE workspace_id = ?
            ORDER BY is_default DESC, is_builtin DESC, id ASC
            LIMIT 1
            """,
            (workspace_id,),
        ).fetchone()
    return serialize_outreach_template(row_to_dict(row))


def _validate_template_text(value: Any, *, field_label: str, required: bool, max_len: int) -> str:
    text = str(value if value is not None else "").strip()
    if required and not text:
        raise ValueError(f"请填写{field_label}")
    if len(text) > max_len:
        raise ValueError(f"{field_label}不能超过 {max_len} 个字符")
    return text


def create_outreach_template(payload: dict[str, Any], *, workspace_id: str = "default") -> dict[str, Any]:
    name = _validate_template_text(payload.get("name"), field_label="开发信模板名称", required=True, max_len=120)
    subject_tpl = _validate_template_text(
        payload.get("subject_template"),
        field_label="邮件主题模板",
        required=True,
        max_len=300,
    )
    body_en_tpl = _validate_template_text(
        payload.get("body_en_template"),
        field_label="英文正文模板",
        required=True,
        max_len=8000,
    )
    body_zh_tpl = _validate_template_text(
        payload.get("body_zh_template"),
        field_label="中文对照说明模板",
        required=False,
        max_len=8000,
    )
    is_default = bool(payload.get("is_default"))
    stamp = now_iso()

    with get_conn() as conn:
        _seed_with_conn(conn, workspace_id=workspace_id)
        cur = conn.execute(
            """
            INSERT INTO outreach_templates (
                workspace_id, name, subject_template, body_en_template, body_zh_template,
                is_default, is_builtin, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                workspace_id,
                name,
                subject_tpl,
                body_en_tpl,
                body_zh_tpl,
                1 if is_default else 0,
                stamp,
                stamp,
            ),
        )
        template_id = int(cur.lastrowid)
        if is_default:
            conn.execute(
                """
                UPDATE outreach_templates
                SET is_default = 0, updated_at = ?
                WHERE workspace_id = ? AND id != ?
                """,
                (stamp, workspace_id, template_id),
            )
    created = get_outreach_template(template_id, workspace_id=workspace_id)
    assert created is not None
    return created


def update_outreach_template(
    template_id: int,
    payload: dict[str, Any],
    *,
    workspace_id: str = "default",
) -> dict[str, Any]:
    existing = get_outreach_template(template_id, workspace_id=workspace_id)
    if existing is None:
        raise LookupError("开发信模板不存在")

    name = (
        _validate_template_text(payload["name"], field_label="开发信模板名称", required=True, max_len=120)
        if "name" in payload and payload["name"] is not None
        else existing["name"]
    )
    subject_tpl = (
        _validate_template_text(payload["subject_template"], field_label="邮件主题模板", required=True, max_len=300)
        if "subject_template" in payload and payload["subject_template"] is not None
        else existing["subject_template"]
    )
    body_en_tpl = (
        _validate_template_text(payload["body_en_template"], field_label="英文正文模板", required=True, max_len=8000)
        if "body_en_template" in payload and payload["body_en_template"] is not None
        else existing["body_en_template"]
    )
    body_zh_tpl = (
        _validate_template_text(payload["body_zh_template"], field_label="中文对照说明模板", required=False, max_len=8000)
        if "body_zh_template" in payload and payload["body_zh_template"] is not None
        else existing["body_zh_template"]
    )
    is_default = (
        bool(payload["is_default"])
        if "is_default" in payload and payload["is_default"] is not None
        else existing["is_default"]
    )
    stamp = now_iso()

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE outreach_templates
            SET name = ?, subject_template = ?, body_en_template = ?, body_zh_template = ?,
                is_default = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (
                name,
                subject_tpl,
                body_en_tpl,
                body_zh_tpl,
                1 if is_default else 0,
                stamp,
                int(template_id),
                workspace_id,
            ),
        )
        if is_default:
            conn.execute(
                """
                UPDATE outreach_templates
                SET is_default = 0, updated_at = ?
                WHERE workspace_id = ? AND id != ?
                """,
                (stamp, workspace_id, int(template_id)),
            )
    updated = get_outreach_template(template_id, workspace_id=workspace_id)
    assert updated is not None
    return updated


def set_default_outreach_template(template_id: int, *, workspace_id: str = "default") -> dict[str, Any]:
    existing = get_outreach_template(template_id, workspace_id=workspace_id)
    if existing is None:
        raise LookupError("开发信模板不存在")
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            "UPDATE outreach_templates SET is_default = 0, updated_at = ? WHERE workspace_id = ?",
            (stamp, workspace_id),
        )
        conn.execute(
            "UPDATE outreach_templates SET is_default = 1, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (stamp, int(template_id), workspace_id),
        )
    updated = get_outreach_template(template_id, workspace_id=workspace_id)
    assert updated is not None
    return updated


def delete_outreach_template(template_id: int, *, workspace_id: str = "default") -> dict[str, Any]:
    existing = get_outreach_template(template_id, workspace_id=workspace_id)
    if existing is None:
        raise LookupError("开发信模板不存在")
    if existing.get("is_builtin"):
        raise ValueError("系统预置开发信模板不可删除，可修改内容或新建自定义模板")
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM outreach_templates WHERE id = ? AND workspace_id = ?",
            (int(template_id), workspace_id),
        )
        if existing.get("is_default"):
            fallback = conn.execute(
                """
                SELECT id FROM outreach_templates
                WHERE workspace_id = ?
                ORDER BY is_builtin DESC, id ASC
                LIMIT 1
                """,
                (workspace_id,),
            ).fetchone()
            if fallback is not None:
                conn.execute(
                    "UPDATE outreach_templates SET is_default = 1, updated_at = ? WHERE id = ?",
                    (stamp, int(fallback["id"])),
                )
    return {"ok": True, "deleted_id": int(template_id), "auto_send": False}
