"""数字员工最小契约：任务状态机与事件。"""

from __future__ import annotations

from typing import Any

from ..db import dumps, get_conn, loads, row_to_dict
from ..timeutil import now_iso

STATUSES = (
    "queued",
    "running",
    "needs_review",
    "approved",
    "rejected",
    "completed",
    "failed",
)

ALLOWED_TRANSITIONS = {
    "queued": {"running", "failed"},
    "running": {"needs_review", "completed", "failed", "queued"},
    "needs_review": {"approved", "rejected", "failed"},
    "approved": {"completed", "failed"},
    "rejected": {"queued", "completed", "failed"},
    "completed": set(),
    "failed": {"queued", "running"},
}

STAGES = ("intake", "plan", "execute", "review", "deliver")
EXECUTORS = ("api_ai", "browser_rpa", "desktop_rpa")


class JobStateError(ValueError):
    pass


def create_contract_job(
    *,
    node: str,
    mode: str = "pipeline",
    profile_id: int | None = None,
    lead_id: int | None = None,
    workflow_run_id: str | None = None,
    upstream_job_id: int | None = None,
    role_id: str | None = None,
    step_stage: str | None = None,
    executor_type: str = "api_ai",
    requires_human_gate: bool = False,
    workspace_id: str = "default",
    input_json: Any = None,
) -> dict[str, Any]:
    stamp = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO ai_jobs (
                node, mode, profile_id, lead_id, status, input_json,
                workspace_id, workflow_run_id, upstream_job_id, role_id, step_stage,
                executor_type, requires_human_gate, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                node,
                mode,
                profile_id,
                lead_id,
                dumps(input_json) if input_json is not None else None,
                workspace_id,
                workflow_run_id,
                upstream_job_id,
                role_id,
                step_stage,
                executor_type,
                1 if requires_human_gate else 0,
                stamp,
                stamp,
            ),
        )
        job_id = int(cur.lastrowid)
    record_event(job_id, None, "queued", "created", workflow_run_id=workflow_run_id, lead_id=lead_id)
    job = get_contract_job(job_id)
    assert job is not None
    return job


def get_contract_job(job_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM ai_jobs WHERE id = ?", (job_id,)).fetchone()
    return _decode(row_to_dict(row))


def transition_job(
    job_id: int,
    to_status: str,
    *,
    artifacts: Any = None,
    review_result: Any = None,
    error_message: str | None = None,
    requires_human_gate: bool | None = None,
    detail: Any = None,
) -> dict[str, Any]:
    job = get_contract_job(job_id)
    if job is None:
        raise JobStateError(f"任务不存在：{job_id}")
    current = job["status"]
    if to_status not in STATUSES:
        raise JobStateError(f"未知状态：{to_status}")
    if to_status != current and to_status not in ALLOWED_TRANSITIONS.get(current, set()):
        raise JobStateError(f"不允许从 {current} 转到 {to_status}")
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE ai_jobs SET
                status = ?,
                artifacts = COALESCE(?, artifacts),
                review_result = COALESCE(?, review_result),
                error_message = ?,
                requires_human_gate = COALESCE(?, requires_human_gate),
                updated_at = ?
            WHERE id = ?
            """,
            (
                to_status,
                dumps(artifacts) if artifacts is not None else None,
                dumps(review_result) if review_result is not None else None,
                error_message,
                None if requires_human_gate is None else (1 if requires_human_gate else 0),
                stamp,
                job_id,
            ),
        )
    record_event(
        job_id,
        current,
        to_status,
        "status_changed",
        workflow_run_id=job.get("workflow_run_id"),
        lead_id=job.get("lead_id"),
        detail=detail or {"error": error_message} if error_message else detail,
    )
    updated = get_contract_job(job_id)
    assert updated is not None
    return updated


def update_job_review(
    job_id: int,
    *,
    review_result: Any = None,
    artifacts: Any = None,
    detail: Any = None,
) -> dict[str, Any]:
    job = get_contract_job(job_id)
    if job is None:
        raise JobStateError(f"任务不存在：{job_id}")
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE ai_jobs SET
                artifacts = COALESCE(?, artifacts),
                review_result = COALESCE(?, review_result),
                updated_at = ?
            WHERE id = ?
            """,
            (
                dumps(artifacts) if artifacts is not None else None,
                dumps(review_result) if review_result is not None else None,
                stamp,
                job_id,
            ),
        )
    record_event(
        job_id,
        job["status"],
        job["status"],
        "review_updated",
        workflow_run_id=job.get("workflow_run_id"),
        lead_id=job.get("lead_id"),
        detail=detail,
        workspace_id=job.get("workspace_id") or "default",
    )
    updated = get_contract_job(job_id)
    assert updated is not None
    return updated


def reopen_job_for_review(
    job_id: int,
    *,
    review_result: Any = None,
    artifacts: Any = None,
    detail: Any = None,
) -> dict[str, Any]:
    job = get_contract_job(job_id)
    if job is None:
        raise JobStateError(f"任务不存在：{job_id}")
    current = job["status"]
    stamp = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE ai_jobs SET
                status = 'needs_review',
                artifacts = COALESCE(?, artifacts),
                review_result = COALESCE(?, review_result),
                requires_human_gate = 1,
                updated_at = ?
            WHERE id = ?
            """,
            (
                dumps(artifacts) if artifacts is not None else None,
                dumps(review_result) if review_result is not None else None,
                stamp,
                job_id,
            ),
        )
        conn.execute(
            "UPDATE ai_jobs SET step_stage = COALESCE(step_stage, 'review') WHERE id = ?",
            (job_id,),
        )
    record_event(
        job_id,
        current,
        "needs_review",
        "reopened_for_review",
        workflow_run_id=job.get("workflow_run_id"),
        lead_id=job.get("lead_id"),
        detail=detail or {"requires_human_gate": True, "auto_send": False},
        workspace_id=job.get("workspace_id") or "default",
    )
    updated = get_contract_job(job_id)
    assert updated is not None
    return updated


def record_event(
    job_id: int | None,
    from_status: str | None,
    to_status: str,
    event_type: str,
    *,
    workflow_run_id: str | None = None,
    lead_id: int | None = None,
    detail: Any = None,
    webhook_url: str | None = None,
    workspace_id: str = "default",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO job_events (
                workspace_id, job_id, workflow_run_id, lead_id, from_status, to_status,
                event_type, detail_json, webhook_url, webhook_status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?)
            """,
            (
                workspace_id,
                job_id,
                workflow_run_id,
                lead_id,
                from_status,
                to_status,
                event_type,
                dumps(detail) if detail is not None else None,
                webhook_url,
                now_iso(),
            ),
        )


def list_events(workflow_run_id: str | None = None, job_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    sql = "SELECT * FROM job_events WHERE 1=1"
    params: list[Any] = []
    if workflow_run_id:
        sql += " AND workflow_run_id = ?"
        params.append(workflow_run_id)
    if job_id:
        sql += " AND job_id = ?"
        params.append(job_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    items = []
    for row in rows:
        item = row_to_dict(row) or {}
        item["detail_json"] = loads(item.get("detail_json"), None)
        items.append(item)
    return items


def _decode(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if not data:
        return None
    data["input_json"] = loads(data.get("input_json"), None)
    data["result_json"] = loads(data.get("result_json"), None)
    data["json_schema"] = loads(data.get("json_schema"), {})
    data["artifacts"] = loads(data.get("artifacts"), None)
    data["review_result"] = loads(data.get("review_result"), None)
    data["requires_human_gate"] = bool(data.get("requires_human_gate"))
    return data
