"""FastAPI 入口：API + 前端静态托管。"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles


from .api import (
    ai_nodes,
    crm,
    dashboard,
    followups,
    inquiries,
    outreach_templates,
    pipeline,
    profiles,
    robot,
    search_templates,
    settings,
)
from .bootstrap import bootstrap
from .config import APP_NAME, APP_VERSION, FRONTEND_DIST
from .identity import published_host, require_request_viewer

MAX_JSON_BODY_BYTES = 1_000_000
DOC_PATHS = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}

bootstrap()

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description=(
        "单机本地运行的中小外贸企业 AI 获客工作台。"
        "默认免 API Key，通过网页 AI 一键联动完成 6 大标准能力节点。"
        "系统不提供任何自动发信或发消息接口。"
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(dashboard.router)
app.include_router(profiles.router)
app.include_router(settings.router)
app.include_router(ai_nodes.router)
app.include_router(pipeline.router)
app.include_router(inquiries.router)
app.include_router(crm.router)
app.include_router(followups.router)
app.include_router(robot.router)
app.include_router(search_templates.router)
app.include_router(outreach_templates.router)


@app.middleware("http")
async def limit_json_body(request: Request, call_next):
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_JSON_BODY_BYTES:
            return JSONResponse({"detail": "请求内容过大"}, status_code=413)
        body = await request.body()
        if len(body) > MAX_JSON_BODY_BYTES:
            return JSONResponse({"detail": "请求内容过大"}, status_code=413)
    return await call_next(request)


@app.middleware("http")
async def require_api_viewer(request: Request, call_next):
    path = request.url.path
    if published_host() and path in DOC_PATHS:
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    if path.startswith("/api/"):
        try:
            require_request_viewer(request)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return await call_next(request)


def custom_openapi() -> dict:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    schema["openapi"] = "3.1.0"
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi  # type: ignore[method-assign]


@app.get("/api/v1")
def api_root() -> dict:
    return {
        "name": APP_NAME,
        "version": APP_VERSION,
        "docs": "/docs",
        "openapi": "/openapi.json",
        "ai_nodes": "/api/v1/ai-nodes",
    }


def _mount_frontend() -> None:
    dist = FRONTEND_DIST
    if not dist.exists():
        return
    assets = dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(dist / "index.html")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        if full_path.startswith("api/") or full_path in {"docs", "redoc", "openapi.json"}:
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = _safe_dist_file(dist, full_path)
        if candidate is not None:
            return FileResponse(candidate)
        index_file = dist / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return JSONResponse({"detail": "前端尚未构建，请先在 frontend 目录执行 npm run build"}, status_code=503)


_mount_frontend()


def _safe_dist_file(dist: Path, full_path: str) -> Path | None:
    if not full_path or full_path.startswith(("/", "\\")) or "\\" in full_path:
        return None
    dist_root = dist.resolve()
    candidate = (dist_root / full_path).resolve()
    try:
        candidate.relative_to(dist_root)
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    return None


def frontend_ready() -> bool:
    return (FRONTEND_DIST / "index.html").exists()
