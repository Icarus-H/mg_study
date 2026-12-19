"""表单和对话入口共享行级授权、状态机、审计及通知。"""

import json
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pymysql.err import IntegrityError

from app.clients.audit import audit, reason_for_rejection
from app.clients.dify import summarize
from app.clients.notification import notify
from app.core.auth import require
from app.core.config import settings
from app.core.security import digest
from app.repositories import business as repo
from app.repositories import preview
from app.repositories.business import LEAVE, SCORE, TICKET
from app.repositories.clean import clean
from app.services.integration import enqueue

VIEWS = {LEAVE: "leave", TICKET: "feedback", SCORE: "scores"}


def now():
    return datetime.now(timezone(timedelta(hours=8))).replace(
        tzinfo=None, microsecond=0
    )


def inform(db, uid, table, item_id, title, text, kind="business"):
    if not uid:
        raise HTTPException(409, "请先配置负责老师")
    url = f"/wechat_app/h5/?view={VIEWS[table]}&id={item_id}"
    notify(db, uid, title, text, table, item_id, target_url=url, notification_type=kind)


def detail(db, user, table, item_id):
    return clean(repo.records(db, user, table, item_id=item_id))


def load(db, user, table, item_id, version, lock=True):
    row = repo.records(db, user, table, item_id=item_id, lock=lock)
    if row["version"] != version:
        raise HTTPException(409, "该记录已变更，请刷新后再试")
    return row


def create(db, user, table, data):
    if table == SCORE:
        require(user, "team_leader", "admin")
    else:
        require(user, "student")
    sid = data.student_id if table == SCORE else user["student_id"]
    student = repo.students(db, user, sid)
    key = (
        digest(f"{user['user_id']}:{table}:{data.idempotency_key}")
        if data.idempotency_key
        else None
    )
    if key and (existing := repo.records(db, user, table, key=key)):
        return existing[0]
    teacher = student["class_teacher_id"]
    payload = data.model_dump(mode="json", exclude={"idempotency_key"})
    fields = {"student_id": sid, "idempotency_key": key}
    if table == TICKET:
        result = summarize(data.content, user["user_id"])
        payload.update(result)
        fields.update(
            ticket_type=data.ticket_type,
            title=data.title or result["summary"][:40],
            content=result["summary"],
            detail=data.content,
            category=result["category"],
            summary_source=result["summary_source"],
            attachment_urls=json.dumps(payload["attachment_urls"]),
            assignee_id=teacher,
            due_time=now() + timedelta(hours=settings.ticket_sla_hours),
        )
    elif table == LEAVE:
        fields.update(
            payload,
            service_type="leave",
            approver_id=teacher,
            start_time=data.start_time,
            end_time=data.end_time,
        )
    else:
        fields.update(payload, recorded_by=user["user_id"])
    audit_id = audit(db, user, table, "create", payload)
    try:
        item_id = repo.insert(db, table, fields)
    except IntegrityError as exc:
        if exc.args[0] != 1062:
            raise
        db.connection.rollback()
        if key and (existing := repo.records(db, user, table, key=key)):
            return existing[0]
        raise HTTPException(409, "该学期课程已录入，请使用成绩修改") from None
    if audit_id:
        repo.link_audit(db, audit_id, item_id)
    if table == LEAVE:
        inform(
            db,
            teacher,
            table,
            item_id,
            "请假申请待审批",
            f"{user['real_name']} 提交了新申请，请查看时间与事由。",
        )
    elif table == TICKET:
        inform(db, teacher, table, item_id, "收到新工单", fields["title"])
        enqueue(
            db,
            "crm",
            table,
            item_id,
            "create",
            {"status": "pending", "category": fields["category"]},
        )
    else:
        inform(db, student["user_id"], table, item_id, "成绩已录入", data.course_name)
    return detail(db, user, table, item_id)


def review(db, user, session, table, item_id, data, *, draft=False, chat=False):
    require(user, "team_leader", "admin")
    payload = data.model_dump(mode="json", exclude={"preview_token"})
    action = "approve" if table == LEAVE else "correct"
    if not draft:
        preview.consume(db, session, action, item_id, payload, data.preview_token, chat)
    row = load(db, user, table, item_id, data.version, lock=not draft)
    invalid = (
        "仅待审批的请假单可审批"
        if table == LEAVE and row["status"] != "pending"
        else ""
    )
    if draft:
        if invalid:
            raise HTTPException(409, invalid)
        if table == LEAVE and data.status == "rejected" and not data.approval_comment:
            raise HTTPException(422, "驳回时请填写审批意见")
        if reason := reason_for_rejection(payload):
            raise HTTPException(403, reason)
        token = preview.save(db, session, action, item_id, payload, chat)
        return {
            "preview_token": token,
            "before": clean(row),
            "after": clean(payload),
            "expires_in": 300,
        }
    audit(db, user, table, action, payload, item_id, confirmed=True, invalid=invalid)
    if table == LEAVE:
        repo.change(
            db,
            table,
            row,
            {
                "status": data.status,
                "approval_comment": data.approval_comment,
                "approver_id": user["user_id"],
                "approval_time": now(),
            },
        )
        repo.finish_todo(db, table, item_id)
        if data.status == "approved":
            for channel in ("oa", "academic"):
                enqueue(db, channel, table, item_id, "approve", {"status": data.status})
        inform(
            db,
            row["student_user_id"],
            table,
            item_id,
            "请假已批准" if data.status == "approved" else "请假已驳回",
            data.approval_comment or "请查看审批详情。",
        )
    else:
        repo.change(
            db,
            table,
            row,
            {
                "score": data.score,
                "remark": data.remark,
                "recorded_by": user["user_id"],
            },
        )
        inform(
            db, row["student_user_id"], table, item_id, "成绩已更新", row["course_name"]
        )
    return detail(db, user, table, item_id)


def leave_end(db, user, item_id, data, cancel):
    require(user, "student", "admin")
    row = load(db, user, LEAVE, item_id, data.version)
    expected, target = ("pending", "cancelled") if cancel else ("approved", "returned")
    audit(
        db,
        user,
        LEAVE,
        target,
        data.model_dump(),
        item_id,
        invalid="" if row["status"] == expected else "当前状态不支持此操作",
    )
    extra = {"cancel_reason": data.cancel_reason} if cancel else {"return_time": now()}
    repo.change(db, LEAVE, row, dict(status=target, **extra))
    repo.finish_todo(db, LEAVE, item_id, cancel)
    inform(
        db,
        row["approver_id"],
        LEAVE,
        item_id,
        "学生已撤销请假" if cancel else "学生已销假",
        row["student_name"],
    )
    return detail(db, user, LEAVE, item_id)


NEXT = {"pending": "processing", "processing": "resolved", "resolved": "closed"}


def ticket_change(db, user, item_id, data, action):
    row = load(db, user, TICKET, item_id, data.version)
    state = row["status"]
    if action == "follow":
        require(user, "team_leader", "employee", "manager", "admin")
        if user["role_code"] == "manager" and row["escalated_level"] < 2:
            raise HTTPException(403, "只可处理已升级工单")
        valid = NEXT.get(state) == data.status
        fields = {"status": data.status}
        if data.status == "processing":
            fields.update(assignee_id=user["user_id"])
        elif data.status == "resolved":
            if valid and not data.solution:
                raise HTTPException(422, "解决工单前请填写处理方案")
            fields.update(solution=data.solution, resolved_time=now(), is_notified=1)
        title = {
            "processing": "工单已受理",
            "resolved": "工单已解决",
            "closed": "工单已结案",
        }[data.status]
        recipient = row["student_user_id"]
    else:
        require(user, "student", "admin")
        recipient = row["assignee_id"]
        if action == "supplement":
            valid = state in ("pending", "processing")
            links = row["attachment_urls"] + [str(v) for v in data.attachment_urls]
            detail_text = (row["detail"] or row["content"]) + (
                "\n补充材料：" + data.content if data.content else ""
            )
            if len(links) > 30 or len(detail_text.encode()) > 65000:
                raise HTTPException(422, "补充材料超过容量")
            fields = {"attachment_urls": json.dumps(links), "detail": detail_text}
            title = "学生补充了工单材料"
        else:
            valid = state in ("resolved", "closed") and row["satisfaction"] is None
            fields = {"satisfaction": data.satisfaction}
            title = "收到学生评价"
    audit(
        db,
        user,
        TICKET,
        action,
        data.model_dump(mode="json"),
        item_id,
        invalid="" if valid else "当前工单状态不支持此操作",
    )
    repo.change(db, TICKET, row, fields)
    if fields.get("status") in ("resolved", "closed"):
        repo.finish_todo(db, TICKET, item_id)
        enqueue(db, "crm", TICKET, item_id, data.status, {"status": data.status})
    inform(
        db,
        recipient,
        TICKET,
        item_id,
        title,
        fields.get("solution") or row["title"] or "请查看工单。",
    )
    return detail(db, user, TICKET, item_id)
