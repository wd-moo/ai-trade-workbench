"""发布环境核对登录访客。本机运行不依赖 Node，也不改变本地打开方式。"""

from __future__ import annotations

import os
from typing import Any

import jwt
from fastapi import HTTPException, Request
from jwt import PyJWKClient

IDENTITY_HEADER = "x-cursor-identity-v2"
PERSON_HEADER = "x-cursor-identity"
DEFAULT_ISSUER = "https://api.cursor.com/apps/identity"

_jwk_clients: dict[str, PyJWKClient] = {}


def published_host() -> bool:
    return bool(os.environ.get("CURSOR_APP_ID", "").strip() or os.environ.get("VERCEL", "").strip())


def require_request_viewer(request: Request) -> dict[str, Any] | None:
    if not published_host():
        return None
    token = (request.headers.get(IDENTITY_HEADER) or request.headers.get(PERSON_HEADER) or "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="请先登录后再使用工作台")
    try:
        return _verify_token(token)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="登录状态无效，请重新登录") from exc


def _verify_token(token: str) -> dict[str, Any]:
    app_id = os.environ.get("CURSOR_APP_ID", "").strip()
    if not app_id:
        raise HTTPException(status_code=401, detail="登录状态无效，请重新登录")
    issuer = (os.environ.get("CURSOR_APP_IDENTITY_ISSUER") or DEFAULT_ISSUER).strip().rstrip("/")
    client = _jwk_clients.get(issuer)
    if client is None:
        client = PyJWKClient(f"{issuer}/keys", cache_keys=True, lifespan=300)
        _jwk_clients[issuer] = client
    signing_key = client.get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],
        audience=app_id,
        issuer=issuer,
        leeway=60,
        options={"require": ["exp", "iss", "aud", "sub"]},
    )
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="登录状态无效，请重新登录")
    return claims
