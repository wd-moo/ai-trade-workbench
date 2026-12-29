"""常用搜索模板 CRUD API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services.pipeline.search_templates import (
    create_search_template,
    delete_search_template,
    list_search_templates,
    update_search_template,
)

router = APIRouter(prefix="/api/v1/search-templates", tags=["search-templates"])


class SearchTemplateCreate(BaseModel):
    name: str
    keywords: list[str] | str = Field(default_factory=list)
    keyword_mode: str = "separate"
    countries: list[str] | str = Field(default_factory=list)
    cities: list[str] | str = Field(default_factory=list)
    city: str | None = None
    channels: list[str] | str = Field(default_factory=list)
    profile_id: int | None = None
    is_default: bool = False


class SearchTemplateUpdate(BaseModel):
    name: str | None = None
    keywords: list[str] | str | None = None
    keyword_mode: str | None = None
    countries: list[str] | str | None = None
    cities: list[str] | str | None = None
    city: str | None = None
    channels: list[str] | str | None = None
    profile_id: int | None = None
    is_default: bool | None = None


@router.get("")
def api_list_search_templates(
    profile_id: int | str | None = None,
    include_global: bool = False,
) -> dict[str, Any]:
    try:
        items = list_search_templates(profile_id=profile_id, include_global=include_global)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"items": items}


@router.post("")
def api_create_search_template(payload: SearchTemplateCreate) -> dict[str, Any]:
    try:
        return create_search_template(payload.model_dump(exclude_unset=True))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{template_id}")
def api_update_search_template(template_id: int, payload: SearchTemplateUpdate) -> dict[str, Any]:
    try:
        return update_search_template(template_id, payload.model_dump(exclude_unset=True))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{template_id}")
def api_delete_search_template(template_id: int) -> dict[str, Any]:
    try:
        return delete_search_template(template_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
