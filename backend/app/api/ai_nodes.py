"""6 大标准 AI 能力节点统一 REST 接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services.ai.nodes import (
    NodeError,
    apply_node,
    execute_node,
    get_job,
    list_jobs,
    prepare_node,
)
from ..services.ai.schemas import AI_NODES, NODE_SCHEMAS

router = APIRouter(prefix="/api/v1/ai-nodes", tags=["ai-nodes"])


class PrepareRequest(BaseModel):
    profile_id: int | None = None
    lead_id: int | None = None
    mode: str | None = None
    web_ai_id: str | None = None
    variant: str | None = Field(default=None, description="outreach 可用 follow_up 切换 P6")
    payload: dict[str, Any] | None = None


class ApplyRequest(BaseModel):
    job_id: int | None = None
    profile_id: int | None = None
    lead_id: int | None = None
    mode: str | None = None
    raw_text: str | None = None
    result: dict[str, Any] | list[Any] | None = None


class ExecuteRequest(PrepareRequest):
    pass


def _raise(exc: NodeError) -> None:
    raise HTTPException(
        status_code=400,
        detail={"message": str(exc), "details": exc.details},
    ) from exc


@router.get("")
def api_list_nodes() -> dict[str, Any]:
    catalog = [
        {"node": "sourcing", "name": "AI 获客", "template": "P1", "m1": "complete"},
        {"node": "cleaning", "name": "AI 清洗", "template": "P2", "m1": "skeleton"},
        {"node": "filtering", "name": "AI 筛选", "template": "P2", "m1": "skeleton"},
        {"node": "research", "name": "AI 调研", "template": "P3", "m1": "skeleton"},
        {"node": "scoring", "name": "AI 分级", "template": "P4", "m1": "skeleton"},
        {"node": "outreach", "name": "AI 开发", "template": "P5/P6", "m1": "skeleton"},
    ]
    return {"nodes": catalog, "schemas": {k: NODE_SCHEMAS[k]["title"] for k in AI_NODES}}


@router.get("/jobs")
def api_list_jobs(node: str | None = None, limit: int = 50) -> dict[str, Any]:
    return {"items": list_jobs(node=node, limit=limit)}


@router.get("/jobs/{job_id}")
def api_get_job(job_id: int) -> dict[str, Any]:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@router.post("/{node}/prepare")
def api_prepare(node: str, body: PrepareRequest | None = None) -> dict[str, Any]:
    try:
        return prepare_node(node, (body or PrepareRequest()).model_dump())
    except NodeError as exc:
        _raise(exc)
        raise


@router.post("/{node}/apply")
def api_apply(node: str, body: ApplyRequest) -> dict[str, Any]:
    try:
        return apply_node(node, body.model_dump())
    except NodeError as exc:
        _raise(exc)
        raise


@router.post("/{node}/execute")
def api_execute(node: str, body: ExecuteRequest | None = None) -> dict[str, Any]:
    try:
        return execute_node(node, (body or ExecuteRequest()).model_dump())
    except NodeError as exc:
        _raise(exc)
        raise
