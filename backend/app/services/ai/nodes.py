"""6 大标准 AI 能力节点：prepare / apply / execute。"""

from __future__ import annotations

import json
import logging
from typing import Any

from jsonschema import Draft202012Validator

from ...db import dumps, get_conn, loads, row_to_dict
from ...timeutil import now_iso
from ..profiles import apply_sourcing_result, get_profile
from ..settings_store import get_public_settings
from .json_extract import JsonExtractError, extract_json
from .providers import build_provider, normalize_mode
from .schemas import AI_NODES, HS_STATUS, NODE_SCHEMAS
from .templates import FILTERING_PROMPT_SUFFIX, get_template_for_node

logger = logging.getLogger(__name__)

CONTACT_LEAK_KEYS = {
    "email",
    "emails",
    "phone",
    "phones",
    "mobile",
    "whatsapp",
    "contact_email",
    "contact_phone",
}


class NodeError(ValueError):
    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.details = details


def ensure_node(node: str) -> str:
    if node not in AI_NODES:
        raise NodeError(f"未知 AI 节点：{node}，可选：{', '.join(AI_NODES)}")
    return node


def create_job(
    *,
    node: str,
    mode: str,
    profile_id: int | None,
    lead_id: int | None,
    status: str,
    prompt_text: str | None = None,
    json_schema: dict | None = None,
    input_json: Any = None,
) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO ai_jobs
            (node, mode, profile_id, lead_id, status, prompt_text, json_schema, input_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                node,
                mode,
                profile_id,
                lead_id,
                status,
                prompt_text,
                dumps(json_schema) if json_schema is not None else None,
                dumps(input_json) if input_json is not None else None,
                stamp,
                stamp,
            ),
        )
        job_id = int(cur.lastrowid)
    job = get_job(job_id)
    assert job is not None
    return job


def update_job(job_id: int, **fields: Any) -> dict[str, Any]:
    allowed = {
        "status",
        "prompt_text",
        "json_schema",
        "input_json",
        "result_json",
        "error_message",
        "profile_id",
        "lead_id",
    }
    sets = []
    values: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key in {"json_schema", "input_json", "result_json"} and not isinstance(value, str):
            value = dumps(value) if value is not None else None
        sets.append(f"{key} = ?")
        values.append(value)
    sets.append("updated_at = ?")
    values.append(now_iso())
    values.append(job_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE ai_jobs SET {', '.join(sets)} WHERE id = ?", values)
    job = get_job(job_id)
    if job is None:
        raise NodeError(f"任务不存在：{job_id}")
    return job


def get_job(job_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM ai_jobs WHERE id = ?", (job_id,)).fetchone()
    data = row_to_dict(row)
    if not data:
        return None
    data["json_schema"] = loads(data.get("json_schema"), {})
    data["input_json"] = loads(data.get("input_json"), None)
    data["result_json"] = loads(data.get("result_json"), None)
    return data


def list_jobs(node: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    sql = "SELECT * FROM ai_jobs"
    params: list[Any] = []
    if node:
        sql += " WHERE node = ?"
        params.append(node)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    jobs = []
    for row in rows:
        item = row_to_dict(row) or {}
        item["json_schema"] = loads(item.get("json_schema"), {})
        item["input_json"] = loads(item.get("input_json"), None)
        item["result_json"] = loads(item.get("result_json"), None)
        jobs.append(item)
    return jobs


def assemble_prompt(node: str, profile: dict[str, Any] | None, payload: dict[str, Any] | None, variant: str | None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    template = get_template_for_node(node, variant=variant)
    schema = NODE_SCHEMAS[node]
    if node == "outreach" and variant == "follow_up":
        from .schemas import FOLLOW_UP_SCHEMA

        schema = FOLLOW_UP_SCHEMA
    profile_json = json.dumps(_profile_for_prompt(profile), ensure_ascii=False, indent=2)
    payload_json = json.dumps(payload or {}, ensure_ascii=False, indent=2)
    schema_json = json.dumps(schema, ensure_ascii=False, indent=2)
    body = template["body"]
    prompt = (
        body.replace("{{profile_json}}", profile_json)
        .replace("{{payload_json}}", payload_json)
        .replace("{{json_schema}}", schema_json)
    )
    if node == "filtering":
        prompt = prompt.rstrip() + "\n" + FILTERING_PROMPT_SUFFIX
        prompt += "\n请改用以下 filtering Schema 输出：\n" + schema_json + "\n"
    prompt += (
        "\n\n请只返回符合 Schema 的 JSON。"
        "若信息不足，用空数组或「未查到」，不要编造。"
        "产品档案允许只提供品类/产品名称；公司名、官网、目标市场、买家类型缺失时仍请基于品类给出可用结果。"
        "本系统不会自动发送任何邮件或消息。\n"
    )
    return prompt, schema, template


def _profile_for_prompt(profile: dict[str, Any] | None) -> dict[str, Any]:
    if not profile:
        return {}
    keys = [
        "id",
        "name",
        "company_name",
        "website",
        "marketplace_url",
        "location",
        "positioning",
        "product_lines",
        "selling_points",
        "certifications",
        "moq",
        "lead_time",
        "price_range",
        "trade_terms",
        "target_markets",
        "buyer_types",
        "keywords",
        "hs_codes",
        "exclusion_rules",
        "pending_fields",
        "sender_signature",
        "extra",
    ]
    return {k: profile.get(k) for k in keys}


def prepare_node(node: str, body: dict[str, Any]) -> dict[str, Any]:
    node = ensure_node(node)
    settings = get_public_settings()
    mode = normalize_mode(body.get("mode") or settings.get("ai_mode") or "A")
    profile_id = body.get("profile_id") or settings.get("current_profile_id")
    lead_id = body.get("lead_id")
    variant = body.get("variant")
    payload = body.get("payload") or {}
    profile = get_profile(int(profile_id)) if profile_id else None
    if node == "sourcing" and profile is None:
        raise NodeError("生成买家画像前请先选择或创建产品档案")
    prompt, schema, template = assemble_prompt(node, profile, payload, variant)
    job = create_job(
        node=node,
        mode=mode,
        profile_id=int(profile_id) if profile_id else None,
        lead_id=int(lead_id) if lead_id else None,
        status="needs_review" if mode == "A" else "queued",
        prompt_text=prompt,
        json_schema=schema,
        input_json={"payload": payload, "variant": variant, "template_code": template["code"]},
    )
    web_targets = settings.get("web_ai_targets") or []
    selected_id = body.get("web_ai_id") or settings.get("default_web_ai_id")
    selected = next((t for t in web_targets if t.get("id") == selected_id), None)
    return {
        "job_id": job["id"],
        "node": node,
        "mode": mode,
        "status": job["status"],
        "template_code": template["code"],
        "prompt": prompt,
        "json_schema": schema,
        "web_ai_targets": web_targets,
        "selected_web_ai": selected,
        "profile_id": job["profile_id"],
        "m1_fully_implemented": node == "sourcing",
        "hint": (
            "请复制提示词，打开所选网页 AI，将返回的 JSON 粘贴回系统。"
            if mode == "A"
            else "当前为模式 B（API 直连）或模式 C（本机 CLI），可调用 execute；也可仍使用粘贴回填。"
        ),
    }


def validate_against_schema(node: str, data: Any, schema: dict[str, Any] | None = None) -> list[str]:
    schema = schema or NODE_SCHEMAS[node]
    validator = Draft202012Validator(schema)
    errors = []
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
        path = ".".join(str(p) for p in err.path) or "(root)"
        errors.append(f"{path}: {err.message}")
    return errors


def _reject_fabricated_contacts(node: str, data: Any) -> None:
    if node not in {"research", "cleaning", "filtering", "scoring"}:
        return
    leaked = _find_contact_keys(data)
    if leaked:
        raise NodeError(
            "AI 输出包含联系方式字段，系统拒绝写入（零编造联系方式）",
            details={"fields": leaked},
        )


def _find_contact_keys(data: Any, prefix: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if str(key).lower() in CONTACT_LEAK_KEYS:
                found.append(path)
            found.extend(_find_contact_keys(value, path))
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            found.extend(_find_contact_keys(item, f"{prefix}[{idx}]"))
    return found


def apply_node(node: str, body: dict[str, Any]) -> dict[str, Any]:
    node = ensure_node(node)
    job_id = body.get("job_id")
    raw = body.get("raw_text")
    if raw is None:
        raw = body.get("result")
    job = get_job(int(job_id)) if job_id else None
    if job and job["node"] != node:
        raise NodeError("任务与节点不匹配")
    try:
        parsed = extract_json(raw)
    except JsonExtractError as exc:
        if job:
            update_job(job["id"], status="failed", error_message=str(exc))
        raise NodeError(str(exc)) from exc

    schema = (job or {}).get("json_schema") or NODE_SCHEMAS[node]
    errors = validate_against_schema(node, parsed, schema if isinstance(schema, dict) else None)
    if errors:
        if job:
            update_job(
                job["id"],
                status="failed",
                error_message="Schema 校验失败",
                result_json=parsed,
            )
        raise NodeError("Schema 校验失败，请修正后重试", details={"errors": errors, "parsed": parsed})

    _reject_fabricated_contacts(node, parsed)

    profile_id = body.get("profile_id") or (job or {}).get("profile_id")
    applied: dict[str, Any] = {"stored": True, "writeback": None}

    if node == "sourcing":
        if not profile_id:
            raise NodeError("sourcing 回填需要 profile_id")
        _enforce_hs_candidates(parsed)
        profile = apply_sourcing_result(int(profile_id), parsed)
        applied["writeback"] = "product_profiles"
        applied["profile"] = profile
    elif node in {"research", "scoring"} and (body.get("lead_id") or (job or {}).get("lead_id")):
        from ..pipeline.runner import apply_research_backfill

        lead_id = int(body.get("lead_id") or (job or {}).get("lead_id"))
        applied["lead"] = apply_research_backfill(lead_id, parsed if isinstance(parsed, dict) else {})
        applied["writeback"] = "leads"
    else:
        # M1 骨架：校验通过后记入任务结果，业务表写回留给 M2/M3
        applied["writeback"] = "ai_jobs"
        applied["note"] = f"{node} 节点已完成 Schema 校验并记录任务，业务写回将在后续里程碑接通。"

    if job:
        job = update_job(
            job["id"],
            status="completed",
            result_json=parsed,
            error_message=None,
            profile_id=int(profile_id) if profile_id else job.get("profile_id"),
        )
    else:
        job = create_job(
            node=node,
            mode=(body.get("mode") or "A"),
            profile_id=int(profile_id) if profile_id else None,
            lead_id=body.get("lead_id"),
            status="completed",
            json_schema=NODE_SCHEMAS[node],
            input_json={"raw_applied": True},
        )
        job = update_job(job["id"], result_json=parsed)

    return {
        "ok": True,
        "node": node,
        "job": job,
        "result": parsed,
        "applied": applied,
    }


def _enforce_hs_candidates(parsed: dict[str, Any]) -> None:
    for item in parsed.get("hs_codes") or []:
        if isinstance(item, dict):
            item["status"] = HS_STATUS


def execute_node(node: str, body: dict[str, Any]) -> dict[str, Any]:
    node = ensure_node(node)
    settings = get_public_settings()
    mode = normalize_mode(body.get("mode") or settings.get("ai_mode") or "B")
    if mode == "A":
        raise NodeError("模式 A 请使用 prepare + 粘贴回填 apply，无需 execute")
    prepared = prepare_node(node, {**body, "mode": mode})
    job_id = prepared["job_id"]
    update_job(job_id, status="running")
    try:
        provider = build_provider(mode)
        content = provider.complete(prepared["prompt"])
        logger.info("节点 %s execute 已获得模型输出，长度=%s", node, len(content))
        applied = apply_node(
            node,
            {
                "job_id": job_id,
                "raw_text": content,
                "profile_id": prepared.get("profile_id"),
                "mode": mode,
            },
        )
        applied["raw_model_text"] = content
        return applied
    except NodeError:
        raise
    except Exception as exc:
        update_job(job_id, status="failed", error_message=str(exc))
        raise NodeError(str(exc)) from exc
