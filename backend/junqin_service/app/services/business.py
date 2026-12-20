"""表单和对话入口共享行级授权、状态机、审计及通知。"""

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pymysql.err import IntegrityError, MySQLError

from app.clients.audit import audit, reason_for_rejection
from app.clients.dify import summarize
from app.clients.notification import notify
from app.core.auth import STAFF_ROLES, require
from app.core.config import settings
from app.core.security import digest
from app.repositories import accounts, preview
from app.repositories import business as repo
from app.repositories.business import LEAVE, SCORE, TICKET
from app.repositories.clean import clean
from app.services.integration import enqueue

VIEWS = {LEAVE: "leave", TICKET: "feedback", SCORE: "scores"}


def now():
    return datetime.now(timezone(timedelta(hours=8))).replace(
        tzinfo=None, microsecond=0
    )


def inform(db, uid, table, item_id, title, text, kind="business") -> bool:
    """返回本地入队结果，最终送达由通知中心确认。"""
    if not uid:
        raise HTTPException(409, "请先配置负责老师")
    # 真实收件箱只展示 system。站内投递不依赖微信绑定状态。
    db.execute("SAVEPOINT before_notice")
    queued = False
    try:
        url = "/portal/#student"
        if table in VIEWS:
            recipient = accounts.find_by_id(db, uid)
            staff = recipient and recipient["role_code"] in STAFF_ROLES
            url = ("/workbench/#manage/" if staff else "/portal/#student/") + VIEWS[
                table
            ]
        notify(
            db,
            uid,
            title,
            text,
            table,
            item_id,
            channel="wechat"
            if settings.mock_base_services and table in VIEWS
            else "system",
            target_url=url,
            notification_type=kind,
        )
        queued = True
    except (MySQLError, ValueError, TypeError) as exc:
        # 只回滚通知部分。若连接或整个事务已丢失，回滚失败必须向上抛出。
        db.execute("ROLLBACK TO SAVEPOINT before_notice")
        logging.getLogger("uvicorn.error").error(
            "通知入队失败 %s #%s (%s)", table, item_id, type(exc).__name__
        )
    db.execute("RELEASE SAVEPOINT before_notice")
    return queued


def inform_enrollment(db, student):
    inform(
        db,
        student["user_id"],
        "student_info",
        student["student_id"],
        "学籍已激活",
        "正式学生服务已开通，请进入学生中心查看。",
    )


def detail(db, user, table, item_id):
    return clean(repo.records(db, user, table, item_id=item_id))


def load(db, user, table, item_id, version, lock=True):
    row = repo.records(db, user, table, item_id=item_id, lock=lock)
    if row["version"] != version:
        raise HTTPException(409, "该记录已变更，请刷新后再试")
    return row


def create(db, user, table, data, *, confirmed=False):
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
    audit_id = audit(db, user, table, "create", payload, confirmed=confirmed)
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
    payload["before"] = (
        {"status": row["status"]}
        if table == LEAVE
        else {"course_name": row["course_name"], "score": str(row["score"])}
    )
    # 预览统一绑定 approve，审计需区分批准和驳回。
    audit_action = "reject" if table == LEAVE and data.status == "rejected" else action
    audit(
        db, user, table, audit_action, payload, item_id, confirmed=True, invalid=invalid
    )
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


def leave_end(db, user, item_id, data, cancel, *, confirmed=False):
    require(user, "student", "admin")
    row = load(db, user, LEAVE, item_id, data.version)
    expected, target = ("pending", "cancelled") if cancel else ("approved", "returned")
    if not cancel and row["status"] == expected:
        # 团队基线的四值枚举尚未迁移时，即使非严格 SQL 模式也不能写入空状态。
        db.execute("SHOW COLUMNS FROM student_admin_service LIKE 'status'")
        column_type = db.fetchone()["Type"].lower()
        if column_type.startswith("enum(") and "'returned'" not in column_type:
            raise HTTPException(409, "当前数据库尚未开通销假，请联系管理员核对状态枚举")
    extra = {"cancel_reason": data.cancel_reason} if cancel else {"return_time": now()}
    payload = data.model_dump()
    if not cancel:
        payload["return_time"] = extra["return_time"].isoformat()
    audit(
        db,
        user,
        LEAVE,
        target,
        {
            **payload,
            "before": {
                "status": row["status"],
                "approval_time": row["approval_time"].isoformat()
                if row["approval_time"]
                else None,
            },
            "status": target,
            "required_status": expected,
            "operation": (
                "撤销待审批申请"
                if cancel
                else "返校销假，登记返校时间并保留原审批结果，returned 为销假终态"
            ),
        },
        item_id,
        confirmed=confirmed,
        invalid="" if row["status"] == expected else "当前状态不支持此操作",
    )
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


def ticket_change(db, user, item_id, data, action, *, confirmed=False):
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
            fields.update(solution=data.solution, resolved_time=now())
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
        {
            **data.model_dump(mode="json"),
            "before": {"status": state, "satisfaction": row["satisfaction"]},
            "allowed_next_status": NEXT.get(state) if action == "follow" else None,
        },
        item_id,
        confirmed=confirmed,
        invalid="" if valid else "当前工单状态不支持此操作",
    )
    queued = inform(
        db,
        recipient,
        TICKET,
        item_id,
        title,
        fields.get("solution") or row["title"] or "请查看工单。",
    )
    if fields.get("status") == "resolved":
        fields["is_notified"] = int(queued)
    repo.change(db, TICKET, row, fields)
    if fields.get("status") in ("resolved", "closed"):
        repo.finish_todo(db, TICKET, item_id)
        enqueue(db, "crm", TICKET, item_id, data.status, {"status": data.status})
    return detail(db, user, TICKET, item_id)
