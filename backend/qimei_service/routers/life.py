"""生活支持（M4-06）路由。"""
from __future__ import annotations

from typing import Literal
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, require_non_guardian, require_own_student, require_student_user, require_teacher
from exceptions import ok
from services import forum_chat, life_service

router = APIRouter(prefix="/life", tags=["life"])


class KnowledgeRequest(BaseModel):
    country: str | None = None
    category: str | None = None
    title: str | None = None
    content: str | None = None
    status: int | bool | None = None


@router.get("/countries")
def countries(user: AuthUser = Depends(require_non_guardian), db: Session = Depends(get_db)):
    return ok({"items": life_service.list_countries(db)})


@router.get("/knowledge")
def knowledge_list(
    country: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(
        life_service.list_knowledge(db, country=country, category=category, keyword=keyword)
    )


@router.get("/knowledge/{knowledge_id}")
def knowledge_detail(
    knowledge_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    from exceptions import ApiError
    from models import OverseasLifeKnowledge

    k = db.get(OverseasLifeKnowledge, knowledge_id)
    if k is None or (k.status or 0) != 1:
        raise ApiError("知识条目不存在", code=4001, http_status=404)
    from services.evidence import guide_reviews
    return ok(life_service.knowledge_to_dict(k, guide_reviews(db, [k]).get(k.id)))


@router.get("/emergency")
def emergency(
    country: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(life_service.emergency_info(db, country))


@router.post("/knowledge")
def create_knowledge(
    body: KnowledgeRequest,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(life_service.create_knowledge(db, user, body.model_dump()))


@router.put("/knowledge/{knowledge_id}")
def update_knowledge(
    knowledge_id: int,
    body: KnowledgeRequest,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(
        life_service.update_knowledge(
            db, user, knowledge_id, body.model_dump(exclude_unset=True)
        )
    )


@router.delete("/knowledge/{knowledge_id}")
def delete_knowledge(
    knowledge_id: int,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(life_service.delete_knowledge(db, user, knowledge_id))


# ---------------- 升学政策 / 宣传视频（学生可读） ----------------
@router.get("/policies")
def policies(
    country: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    items = life_service.list_policies(db, country=country)
    return ok({"items": items, "total": len(items)})


@router.get("/videos")
def videos(
    country: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    items = life_service.list_videos(db, country=country)
    return ok({"items": items, "total": len(items)})


# ---------------- 学生升学兴趣 / 政策选择 ----------------
class InterestDecision(BaseModel):
    interested: bool


class InterestCountry(BaseModel):
    country: str


@router.get("/interests")
def my_interests(
    student_id: int | None = None,
    status: str | None = None,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    items = life_service.list_interests(db, user, student_id=student.id, status=status)
    return ok({"items": items, "total": len(items)})


@router.post("/interests/{interest_id}/decision")
def decide_interest(
    interest_id: int,
    body: InterestDecision,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(life_service.mark_interest(db, student, interest_id, body.interested))


@router.post("/interests/{interest_id}/country")
def choose_country(
    interest_id: int,
    body: InterestCountry,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(life_service.recommend_for_country(db, student, interest_id, body.country))


# ---------------- 学生社区（贴吧式帖子 / 回复） ----------------
class ForumPostRequest(BaseModel):
    country: str | None = None
    category: str | None = None
    title: str | None = None
    content: str | None = None
    visibility: str | None = None
    status: Literal["open"] | None = None


class ForumReplyRequest(BaseModel):
    content: str | None = None


class PrivateMessageRequest(BaseModel):
    content: str | None = None


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for") or ""
    if fwd:
        return fwd.split(",")[0].strip()
    real = request.headers.get("x-real-ip") or ""
    if real:
        return real.strip()
    return request.client.host if request.client else ""


@router.get("/forum/countries")
def forum_countries(
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok({"items": life_service.list_forum_countries(db, student)})


@router.get("/forum/posts")
def forum_posts(
    country: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    mine: bool = False,
    limit: int = 20,
    offset: int = 0,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(
        life_service.list_forum_posts(
            db,
            student,
            country=country,
            category=category,
            keyword=keyword,
            mine=mine,
            limit=limit,
            offset=offset,
        )
    )


@router.get("/forum/posts/{post_id}")
def forum_post_detail(
    post_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(life_service.get_forum_post(db, student, post_id))


@router.post("/forum/posts")
def forum_create_post(
    body: ForumPostRequest,
    request: Request,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    ip_country = None
    return ok(life_service.create_forum_post(db, student, user, body.model_dump(), ip_country))


@router.put("/forum/posts/{post_id}")
def forum_update_post(
    post_id: int,
    body: ForumPostRequest,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(
        life_service.update_forum_post(db, student, user, post_id, body.model_dump(exclude_unset=True))
    )


@router.delete("/forum/posts/{post_id}")
def forum_delete_post(
    post_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(life_service.delete_forum_post(db, student, post_id))


@router.post("/forum/posts/{post_id}/replies")
def forum_create_reply(
    post_id: int,
    body: ForumReplyRequest,
    request: Request,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    ip_country = None
    return ok(life_service.create_forum_reply(db, student, user, post_id, body.content, ip_country))


@router.put("/forum/replies/{reply_id}")
def forum_update_reply(reply_id: int, body: ForumReplyRequest,
                       user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    return ok(life_service.update_forum_reply(db, require_own_student(db, user), reply_id, body.content))


@router.delete("/forum/replies/{reply_id}")
def forum_delete_reply(
    reply_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(life_service.delete_forum_reply(db, student, reply_id))


# ---------------- 同学公开资料与一对一私信 ----------------
@router.get("/forum/students/{student_id}/profile")
def forum_student_profile(
    student_id: int,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    """仅返回公开昵称、公开帖数量和当前查看者的私聊权限。"""
    student = require_own_student(db, user)
    return ok(life_service.forum_public_profile(db, student, student_id))


class PrivateSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool | None = None
    anti_harassment: StrictBool | None = None
    show_online: StrictBool | None = None


class PresenceRequest(BaseModel):
    online: StrictBool


class ReadRequest(BaseModel):
    message_id: int = Field(gt=0, strict=True, lt=2**63)


def _chat_student(user=Depends(require_student_user), db=Depends(get_db)):
    student = require_own_student(db, user)
    if student.status != "active":
        from exceptions import ApiError
        raise ApiError("账号不可用", http_status=403)
    return student


@router.get("/forum/private/settings")
def private_settings(student=Depends(_chat_student), db=Depends(get_db)):
    return ok(forum_chat.preferences(db, student.id))


@router.patch("/forum/private/settings")
def change_private_settings(body: PrivateSettings, student=Depends(_chat_student), db=Depends(get_db)):
    return ok(forum_chat.save(db, student.id, body.model_dump(exclude_unset=True)))


@router.post("/forum/private/presence")
def private_presence(body: PresenceRequest, student=Depends(_chat_student), db=Depends(get_db)):
    return ok(forum_chat.heartbeat(db, student.id, body.online))


@router.get("/forum/private/blocks")
def private_blocks(student=Depends(_chat_student), db=Depends(get_db)):
    return ok({"items": forum_chat.block_list(db, student.id)})


@router.put("/forum/private/blocks/{student_id}")
def block_student(student_id: int, student=Depends(_chat_student), db=Depends(get_db)):
    return ok(forum_chat.block(db, student.id, student_id, True))


@router.delete("/forum/private/blocks/{student_id}")
def unblock_student(student_id: int, student=Depends(_chat_student), db=Depends(get_db)):
    return ok(forum_chat.block(db, student.id, student_id, False))


@router.get("/forum/private/contact/{kind}/{key}/profile")
def author_profile(kind: Literal["post", "reply"], key: int, student=Depends(_chat_student), db=Depends(get_db)):
    return ok(life_service.author_profile(db, student, kind, key))


@router.get("/forum/private/contact/{kind}/{key}")
def contact_status(kind: Literal["post", "reply"], key: int, student=Depends(_chat_student), db=Depends(get_db)):
    peer = life_service.contact_author(db, student, kind, key)
    return ok(forum_chat.status(db, student.id, peer))


@router.post("/forum/private/contact/{kind}/{key}")
def contact_author(kind: Literal["post", "reply"], key: int, body: PrivateMessageRequest,
                   student=Depends(_chat_student), user=Depends(require_student_user), db=Depends(get_db)):
    peer = life_service.contact_author(db, student, kind, key)
    return ok(life_service.send_private_message(db, student, user, peer, body.content))


@router.post("/forum/private/{student_id}/read")
def private_read(student_id: int, body: ReadRequest, student=Depends(_chat_student), db=Depends(get_db)):
    life_service._private_peer(db, student, student_id)
    return ok(forum_chat.mark_read(db, student.id, student_id, body.message_id))


@router.get("/forum/private/conversations")
def private_conversations(
    student=Depends(_chat_student),
    db: Session = Depends(get_db),
):
    items = life_service.list_private_conversations(db, student)
    return ok({"items": items, "total": len(items), "unread_count": sum(i["unread_count"] for i in items)})


@router.get("/forum/private/{student_id}/messages")
def private_messages(
    student_id: int,
    before_id: int | None = Query(None, gt=0, lt=2**63),
    limit: int = Query(500, ge=1, le=500),
    student=Depends(_chat_student),
    db: Session = Depends(get_db),
):
    return ok(life_service.get_private_messages(db, student, student_id, before_id=before_id, limit=limit))


@router.post("/forum/private/{student_id}/messages")
def private_send(
    student_id: int,
    body: PrivateMessageRequest,
    student=Depends(_chat_student),
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    return ok(life_service.send_private_message(db, student, user, student_id, body.content))

@router.post("/community-actions")
def community_actions(body: dict, user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    return ok(life_service.community_action(db,require_own_student(db,user),body))


@router.get("/community-actions")
def my_actions(user=Depends(require_student_user), db=Depends(get_db)):
    return ok({"items":life_service.action_history(db,user)})


@router.post("/community-actions/{key}/withdraw")
def withdraw_action(key: int, user=Depends(require_student_user), db=Depends(get_db)):
    return ok(life_service.review_action(db,user,key,{"outcome":"withdrawn"}))
