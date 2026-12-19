"""课程/项目查询与个性化推荐路由（M2-03/06）。"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..deps import get_db, ok
from ..errors import AppError
from ..models import CourseProject
from ..schemas import RecommendRequest
from ..services.recommend_service import recommend
from ..services.slot_service import extract_slots

router = APIRouter(prefix="/api/lvqing", tags=["课程与推荐"])


def _tags(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return [str(v) for v in parsed]
        except json.JSONDecodeError:
            pass
        return [part.strip() for part in value.split(",") if part.strip()]
    return []


def _project_public(row: CourseProject) -> Dict[str, Any]:
    return {
        "id": row.id,
        "project_name": row.project_name,
        "category": row.category,
        "description": row.description,
        "target_audience": row.target_audience,
        "price": float(row.price) if row.price is not None else None,
        "duration": row.duration,
        "tags": _tags(row.tags),
        "status": row.status,
    }


@router.get("/projects")
def list_projects(
    request: Request,
    category: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    q = db.query(CourseProject).filter(CourseProject.status == 1)
    if category:
        q = q.filter(CourseProject.category == category)
    if keyword:
        like = f"%{keyword}%"
        q = q.filter(
            or_(
                CourseProject.project_name.ilike(like),
                CourseProject.description.ilike(like),
                CourseProject.target_audience.ilike(like),
                CourseProject.category.ilike(like),
            )
        )
    rows = q.order_by(CourseProject.id.asc()).all()
    return ok({"projects": [_project_public(r) for r in rows], "total": len(rows)})


@router.get("/projects/{project_id}")
def get_project(project_id: int, request: Request, db: Session = Depends(get_db)):
    row = (
        db.query(CourseProject)
        .filter(CourseProject.id == project_id, CourseProject.status == 1)
        .first()
    )
    if row is None:
        raise AppError("项目不存在", code=4041, http_status=404)
    return ok(_project_public(row))


@router.post("/recommend")
def recommend_projects(
    req: RecommendRequest, request: Request, db: Session = Depends(get_db)
):
    slots: Dict[str, Any] = {}
    if req.text:
        slots.update(extract_slots(req.text, {}))
    for key in ("education", "country", "major", "budget", "timeline"):
        value = getattr(req, key)
        if value:
            slots[key] = value
    if req.budget_max is not None:
        slots["budget_max"] = req.budget_max
    elif req.budget and slots.get("budget_max") is None:
        parsed = extract_slots(req.budget, {})
        if parsed.get("budget_max") is not None:
            slots["budget_max"] = parsed["budget_max"]
    result = recommend(db, slots, top_k=3)
    result["slots"] = slots
    return ok(result)
