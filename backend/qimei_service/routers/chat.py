"""学生端“学生智能助手”对话路由（心理/学业/进度/生活/增值 一问直达）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, StrictBool
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, require_own_student, require_student_user
from exceptions import ok
from services import chat_service, dify_service, language_service, memory_service

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatRequest(BaseModel):
    content: str
    session_id: int | None = None
    language: str | None = None


class FeedbackRequest(BaseModel):
    message_id: int
    rating: int
    comment: str | None = None


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for") or ""
    if fwd:
        return fwd.split(",")[0].strip()
    real = request.headers.get("x-real-ip") or ""
    if real:
        return real.strip()
    return request.client.host if request.client else ""


@router.post("/messages")
def send_message(
    body: ChatRequest,
    request: Request,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    return ok(
        chat_service.handle_chat(
            db,
            user,
            content=body.content,
            session_id=body.session_id,
            language=body.language,
            client_ip=_client_ip(request),
        )
    )


@router.get("/handovers")
def my_handovers(user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    from services import psych_service
    return ok({"items": psych_service.my_handovers(db, user)})


@router.get("/popular-questions")
def popular_questions(user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    require_own_student(db, user)
    return ok({"items": chat_service.popular_questions(db), "days": 30})


@router.get("/language")
def language(
    language: str | None = None,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    """当前学生助手语言配置（按留学国家自动解析，可传 language 覆盖）。"""
    student = require_own_student(db, user)
    return ok(language_service.language_payload(student, language))


@router.get("/sessions")
def sessions(user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    items = chat_service.list_sessions(db, user)
    return ok({"items": items, "total": len(items)})


@router.get("/sessions/{session_id}/messages")
def messages(
    session_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    return ok(chat_service.get_messages(db, user, session_id))


@router.post("/feedback")
def feedback(
    body: FeedbackRequest,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    """学生对助手回复的体验反馈（1=有帮助，-1=没帮上）。"""
    return ok(chat_service.submit_feedback(db, user, body.message_id, body.rating, body.comment))


@router.get("/memories")
def memories(
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
    status: str = "active",
):
    """查看助手记住的长期偏好/目标/事实（仅本人）；status=active/proposed/all。"""
    student = require_own_student(db, user)
    items = memory_service.list_memories(db, student.id, status=status)
    return ok({"items": items, "total": len(items)})


@router.post("/memories/{memory_id}/confirm")
def confirm_memory(
    memory_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    """学生确认一条待确认候选记忆（确认后才可被检索与注入）。"""
    student = require_own_student(db, user)
    return ok(memory_service.confirm_memory(db, student.id, memory_id))


class Correction(BaseModel):
    content: str
    confirmed: StrictBool = False


@router.post("/memories/{memory_id}/correct")
def correct_memory(memory_id: int, body: Correction, user: AuthUser = Depends(require_student_user),
                   db: Session = Depends(get_db)):
    student = require_own_student(db, user)
    return ok(memory_service.correct_memory(db, student.id, memory_id, body.content, body.confirmed))


@router.post("/memories/{memory_id}/reject")
def reject_memory(
    memory_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    """学生拒绝一条待确认候选记忆（不生效、不再重复提议）。"""
    student = require_own_student(db, user)
    return ok(memory_service.reject_memory(db, student.id, memory_id))


@router.delete("/memories")
def delete_all_memories(
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    """彻底删除本人全部长期记忆与会话摘要（不改动聊天原文）。"""
    student = require_own_student(db, user)
    return ok(memory_service.purge_memories(db, student.id))


@router.delete("/memories/{memory_id}")
def delete_memory(
    memory_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
    hard: bool = False,
):
    """删除本人一条长期记忆；默认软删除保留审计痕迹，hard=true 物理删除内容。"""
    student = require_own_student(db, user)
    return ok(memory_service.forget(db, student.id, memory_id, hard=hard))


class DifyMessage(BaseModel):
    binding_code: str
    dify_user: str
    conversation_id: str
    content: str
    language: str | None = None


@router.post("/dify/bindings")
def issue_binding(
    request: Request,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    return ok(dify_service.issue(db, user, getattr(request.state, "demo_expires_at", 0)))


@router.post("/dify/messages")
def dify_message(body: DifyMessage, request: Request, db: Session = Depends(get_db)):
    return ok(dify_service.send(
        db, request.headers.get("authorization", ""), body.binding_code,
        body.dify_user, body.conversation_id, body.content, language=body.language,
    ))

@router.get("/evidence")
def verified_evidence(country: str, topic: str, school: str | None = None, project: str | None = None,
                      intake: str | None = None, user: AuthUser = Depends(require_student_user),
                      db: Session = Depends(get_db)):
    from services.evidence import search
    require_own_student(db,user)
    return ok(search(db,country=country,topic=topic,school=school,project=project,intake=intake))
