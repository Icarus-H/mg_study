"""五大痛点：全链路生命周期（规划→背景→申请→跟进→行前→海外）。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, require_non_guardian
from exceptions import ok
from services import lifecycle_service, offer_changes

router = APIRouter(prefix="/lifecycle", tags=["lifecycle"])


# ---------------- 生命周期总览 ----------------
@router.get("/overview")
def get_lifecycle(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.get_lifecycle(db, user, student_id))


@router.put("/overview")
def update_lifecycle(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.update_lifecycle(db, user, body))


# ---------------- 阶段交付物 ----------------
@router.get("/deliverables")
def list_deliverables(
    student_id: int | None = None,
    stage: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.list_deliverables(db, user, student_id, stage))


@router.post("/deliverables")
def create_deliverable(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.create_deliverable(db, user, body))


@router.post("/deliverables/{deliverable_id}/deliver")
def deliver_deliverable(
    deliverable_id: int,
    body: dict = Body(default={}),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.deliver(db, user, deliverable_id, body))


@router.post("/deliverables/{deliverable_id}/accept")
def accept_deliverable(
    deliverable_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.accept_deliverable(db, user, deliverable_id))


@router.post("/deliverables/{deliverable_id}/reject")
def reject_deliverable(
    deliverable_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.reject_deliverable(db, user, deliverable_id, body))


# ---------------- Offer 管理 ----------------
@router.get("/offers")
def list_offers(
    student_id: int | None = None,
    application_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.list_offers(db, user, student_id, application_id))


@router.post("/offers")
def create_offer(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.create_offer(db, user, body))


@router.put("/offers/{offer_id}")
def update_offer(
    offer_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.update_offer(db, user, offer_id, body))


@router.post("/offers/{offer_id}/decide")
def decide_offer(
    offer_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.decide_offer(db, user, offer_id, body))


# ---------------- 行前清单 ----------------
@router.get("/predeparture")
def list_predeparture(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.list_predeparture(db, user, student_id))


@router.post("/predeparture")
def create_predeparture(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.create_predeparture(db, user, body))


@router.put("/predeparture/{item_id}")
def update_predeparture(
    item_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.update_predeparture(db, user, item_id, body))


# ---------------- 海外资源 ----------------
@router.get("/resources")
def list_resources(
    country: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.list_resources(db, country, category, keyword))


@router.post("/resources")
def create_resource(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.create_resource(db, user, body))


@router.put("/resources/{resource_id}")
def update_resource(
    resource_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.update_resource(db, user, resource_id, body))


@router.delete("/resources/{resource_id}")
def delete_resource(
    resource_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(lifecycle_service.delete_resource(db, user, resource_id))


from deps import require_student_user, require_manager


@router.post("/offers/{offer_id}/changes")
def change_offer(offer_id: int, body: dict, user=Depends(require_student_user), db=Depends(get_db)):
    return ok(offer_changes.request(db, user, offer_id, body))


@router.get("/offer-changes")
def offer_change_history(user=Depends(require_student_user), db=Depends(get_db)):
    return ok({"items": offer_changes.history(db, user)})


@router.post("/offer-changes/{key}/withdraw")
def withdraw_offer_change(key: int, user=Depends(require_student_user), db=Depends(get_db)):
    return ok(offer_changes.finish(db,user,key,"withdraw",{}))
