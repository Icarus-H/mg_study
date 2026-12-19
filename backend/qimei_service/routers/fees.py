"""五大痛点：透明收费与服务标准化（服务目录、合同、费用明细、满意度、质量指标）。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, require_non_guardian, resolve_student
from exceptions import ok
from services import fee_service

router = APIRouter(prefix="/fees", tags=["fees"])


# ---------------- 服务目录 ----------------
@router.get("/services")
def list_services(
    include_inactive: bool = False,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.list_services(db, include_inactive))


@router.post("/services")
def create_service(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.create_service(db, user, body))


@router.put("/services/{service_id}")
def update_service(
    service_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.update_service(db, user, service_id, body))


# ---------------- 合同 ----------------
@router.get("/contracts")
def list_contracts(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.list_contracts(db, user, student_id))


@router.post("/contracts")
def create_contract(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.create_contract(db, user, body))


@router.put("/contracts/{contract_id}")
def update_contract(
    contract_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.update_contract(db, user, contract_id, body))


@router.post("/contracts/{contract_id}/confirm")
def confirm_contract(
    contract_id: int,
    body: dict | None = Body(None),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.confirm_contract(db, user, contract_id, body))


# ---------------- 费用明细 ----------------
@router.get("/charges")
def list_charges(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.list_charges(db, user, student_id))


@router.post("/charges")
def create_charge(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.create_charge(db, user, body))


@router.put("/charges/{charge_id}")
def update_charge(
    charge_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.update_charge(db, user, charge_id, body))


@router.post("/charges/{charge_id}/ack")
def ack_charge(
    charge_id: int,
    body: dict | None = Body(None),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.ack_charge(db, user, charge_id, body))


# ---------------- 满意度 ----------------
@router.get("/satisfaction")
def list_satisfaction(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.list_satisfaction(db, user, student_id))


@router.post("/satisfaction")
def create_satisfaction(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.create_satisfaction(db, user, body))


# ---------------- 汇总与质量指标 ----------------
@router.get("/overview")
def fees_overview(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    student = resolve_student(db, user, student_id)
    return ok(fee_service.fees_overview(db, student.id))


@router.get("/quality-metrics")
def quality_metrics(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(fee_service.quality_metrics(db, user, student_id))
