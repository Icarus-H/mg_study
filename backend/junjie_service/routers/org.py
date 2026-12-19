"""M3-06 组织架构只读查询接口（挂载于 /api/junjie）。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse

from common import CODE_INTERNAL, CODE_PARAM, fail, ok
from config import Settings
from deps import get_settings
from services.org_service import (
    OrgServiceError,
    get_department_detail,
    get_org_search,
    get_org_stats,
    get_org_tree,
)

logger = logging.getLogger("junjie.org.router")

router = APIRouter(prefix="/org", tags=["M3-06 组织架构查询"])


def _business_error(exc: OrgServiceError) -> JSONResponse:
    return JSONResponse(status_code=200, content=fail(exc.code, exc.message))


def _unexpected_error(exc: Exception, context: str) -> JSONResponse:
    logger.exception("%s failed: %s", context, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content=fail(CODE_INTERNAL, "组织架构查询失败，请稍后重试"),
    )


@router.get("/tree", summary="组织树（按 sort_order、id 升序）")
def org_tree(settings: Settings = Depends(get_settings)):
    try:
        return ok(get_org_tree(settings))
    except OrgServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001 - normalize to unified envelope
        return _unexpected_error(exc, "org tree")


@router.get("/search", summary="部门 / 人名 / 岗位模糊搜索")
def org_search(
    q: str = Query(
        ...,
        min_length=1,
        max_length=50,
        description="部门名称、部门职能、人名、岗位名称或岗位职责关键词",
    ),
    settings: Settings = Depends(get_settings),
):
    keyword = q.strip()
    if not keyword:
        return JSONResponse(status_code=200, content=fail(CODE_PARAM, "搜索关键词不能为空"))
    try:
        return ok(get_org_search(settings, keyword))
    except OrgServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "org search")


@router.get("/departments/{department_id}", summary="部门详情与成员")
def org_department(
    department_id: int = Path(..., ge=1, description="sys_organization.id"),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(get_department_detail(settings, department_id))
    except OrgServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "org department")


@router.get("/stats", summary="组织统计（SQL COUNT 计算）")
def org_stats(settings: Settings = Depends(get_settings)):
    try:
        return ok(get_org_stats(settings))
    except OrgServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "org stats")
