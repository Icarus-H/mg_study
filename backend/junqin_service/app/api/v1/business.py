from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query

from app.clients.dify import summarize
from app.core.auth import current_user, require
from app.core.db import get_db
from app.repositories import business as repo
from app.repositories.business import LEAVE, SCORE, TICKET
from app.schemas import business as schema
from app.services import business as service

router = APIRouter(tags=["学生业务"])
User = Annotated[dict, Depends(current_user)]
DB = Annotated[object, Depends(get_db, scope="function")]
Token = Annotated[str, Header(alias="X-Session-Token")]


@router.get("/notifications")
def notifications(db: DB, user: User):
    return repo.inbox(db, user)


@router.get("/todos")
def todos(db: DB, user: User):
    return repo.inbox(db, user, True)


@router.get("/students")
def students(db: DB, user: User):
    return repo.students(db, user)


@router.get("/leave/requests")
def leaves(db: DB, user: User, filters: Annotated[schema.LeaveFilter, Query()]):
    return repo.records(db, user, LEAVE, filters=filters)


@router.get("/leave/requests/{item_id}")
def leave(item_id: int, db: DB, user: User):
    return service.detail(db, user, LEAVE, item_id)


@router.post("/leave/requests")
def apply(data: schema.Leave, db: DB, user: User):
    return service.create(db, user, LEAVE, data)


@router.post("/leave/requests/{item_id}/preview")
def preview(item_id: int, data: schema.Approval, db: DB, user: User, token: Token):
    return service.review(db, user, token, LEAVE, item_id, data, draft=True)


@router.post("/leave/requests/{item_id}/approve")
def approve(item_id: int, data: schema.Approval, db: DB, user: User, token: Token):
    return service.review(db, user, token, LEAVE, item_id, data)


@router.post("/leave/requests/{item_id}/cancel")
def cancel(item_id: int, data: schema.Cancellation, db: DB, user: User):
    return service.leave_end(db, user, item_id, data, True)


@router.post("/leave/requests/{item_id}/return")
def back(item_id: int, data: schema.Version, db: DB, user: User):
    return service.leave_end(db, user, item_id, data, False)


@router.get("/feedback/tickets")
def tickets(db: DB, user: User):
    return repo.records(db, user, TICKET)


@router.get("/feedback/tickets/{item_id}")
def ticket(item_id: int, db: DB, user: User):
    return service.detail(db, user, TICKET, item_id)


@router.post("/feedback/preview")
def summary(data: schema.Feedback, user: User):
    require(user, "student", "admin")
    return summarize(data.content, user["user_id"])


@router.post("/feedback/tickets")
def submit(data: schema.Feedback, db: DB, user: User):
    return service.create(db, user, TICKET, data)


@router.patch("/feedback/tickets/{item_id}")
def follow(item_id: int, data: schema.Follow, db: DB, user: User):
    return service.ticket_change(db, user, item_id, data, "follow")


@router.post("/feedback/tickets/{item_id}/supplement")
def supplement(item_id: int, data: schema.Supplement, db: DB, user: User):
    return service.ticket_change(db, user, item_id, data, "supplement")


@router.post("/feedback/tickets/{item_id}/rate")
def rate(item_id: int, data: schema.Rating, db: DB, user: User):
    return service.ticket_change(db, user, item_id, data, "rate")


@router.get("/scores")
def scores(db: DB, user: User):
    return repo.records(db, user, SCORE)


@router.get("/scores/{item_id}")
def score(item_id: int, db: DB, user: User):
    return service.detail(db, user, SCORE, item_id)


@router.post("/scores")
def record(data: schema.NewScore, db: DB, user: User):
    return service.create(db, user, SCORE, data)


@router.post("/scores/{item_id}/preview")
def correction(item_id: int, data: schema.Correction, db: DB, user: User, token: Token):
    return service.review(db, user, token, SCORE, item_id, data, draft=True)


@router.put("/scores/{item_id}")
def correct(item_id: int, data: schema.Correction, db: DB, user: User, token: Token):
    return service.review(db, user, token, SCORE, item_id, data)
