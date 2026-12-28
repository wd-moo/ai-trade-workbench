"""AI 机器人自动运行模式、人工介入处理与每日工作报告 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel

from ..services.pipeline.channels import ChannelConfigError
from ..services.pipeline.rpa import RpaNotInstalledError
from ..services.pipeline.search import SearchProviderError
from ..services.robot import (
    build_daily_report,
    get_report_config,
    get_robot_status,
    list_robot_logs,
    resolve_intervention,
    start_robot,
    stop_robot,
    update_report_config,
)

router = APIRouter(prefix="/api/v1/robot", tags=["robot"])


class RobotStopRequest(BaseModel):
    mode: str = "paused"
    reason: str = ""


class InterventionResolveRequest(BaseModel):
    action: str = "resume"
    resolution: str = ""
    note: str = ""


@router.post("/start")
def api_robot_start(payload: Any = Body(default=None)) -> dict[str, Any]:
    if payload is not None and not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        return start_robot(payload or {})
    except RpaNotInstalledError as exc:
        raise HTTPException(status_code=400, detail=exc.install_guide) from exc
    except (ChannelConfigError, SearchProviderError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop")
def api_robot_stop(payload: RobotStopRequest | None = Body(default=None)) -> dict[str, Any]:
    body = payload or RobotStopRequest()
    return stop_robot(mode=body.mode, reason=body.reason)


@router.get("/status")
def api_robot_status() -> dict[str, Any]:
    return get_robot_status()


@router.get("/logs")
def api_robot_logs(limit: int = 50, after_id: int = 0, level: str | None = None) -> dict[str, Any]:
    return list_robot_logs(limit=limit, after_id=after_id, level=level)


@router.post("/interventions/{intervention_id}/resolve")
def api_robot_resolve_intervention(
    intervention_id: int,
    payload: InterventionResolveRequest | None = Body(default=None),
) -> dict[str, Any]:
    body = payload or InterventionResolveRequest()
    text = body.resolution or body.note
    try:
        return resolve_intervention(intervention_id, action=body.action, resolution=text)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/daily-report")
def api_robot_daily_report(date: str | None = None, profile_id: int | None = None) -> dict[str, Any]:
    try:
        return build_daily_report(date=date, profile_id=profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/report-config")
def api_get_report_config() -> dict[str, Any]:
    return get_report_config()


@router.put("/report-config")
def api_put_report_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        return update_report_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
