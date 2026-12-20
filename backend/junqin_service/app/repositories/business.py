"""所有业务读写入口均从同一行级谓词加载记录，表名和列名仅来自服务内部常量。"""

import json

from fastapi import HTTPException

from app.core.config import settings
from app.repositories.clean import clean

LEAVE = "student_admin_service"
TICKET = "student_feedback_ticket"
SCORE = "student_score"
FROM_STUDENT = """student_info i JOIN sys_user u ON u.id=i.user_id
    LEFT JOIN sys_user teacher ON teacher.id=i.class_teacher_id"""
DEPARTMENT = """EXISTS (SELECT 1 FROM sys_organization o WHERE o.manager_id=%s
    AND o.org_name=teacher.department AND o.status=1)"""


def scope(user, table=None):
    uid = user["user_id"]
    match user["role_code"]:
        case "admin":
            return "1", ()
        case "student":
            return "i.id=%s AND i.user_id=%s", (user["student_id"], uid)
        case "team_leader":
            field = {LEAVE: "approver_id", TICKET: "assignee_id"}.get(table)
            if field:
                return f"(i.class_teacher_id=%s OR b.{field}=%s)", (uid, uid)
            return "i.class_teacher_id=%s", (uid,)
        case "employee" if table == TICKET:
            return "b.assignee_id=%s", (uid,)
        case "manager":
            return DEPARTMENT, (uid,)
    raise HTTPException(403, "当前身份没有访问权限")


def students(db, user, sid=None):
    clause, args = scope(user)
    db.execute(
        f"""SELECT i.id,i.user_id,i.student_no,u.real_name,i.class_teacher_id
        FROM {FROM_STUDENT} WHERE {clause} AND i.status='active' AND u.status='normal'
        AND (%s IS NULL OR i.id=%s) ORDER BY i.id""",
        (*args, sid, sid),
    )
    rows = db.fetchall()
    if sid is None:
        return clean(rows)
    if not rows:
        raise HTTPException(404, "找不到该学生")
    return rows[0]


def records(db, user, table, *, item_id=None, key=None, lock=False, filters=None):
    clause, args = scope(user, table)
    if table == LEAVE:
        clause += " AND b.service_type='leave'"
        if filters:
            # 筛选与给定日期相交的请假，保留跨日申请。
            for field in ("status", "leave_type", "student_id"):
                value = getattr(filters, field)
                if value is not None:
                    clause += f" AND b.{field}=%s"
                    args += (value,)
            if filters.start_date:
                clause += " AND b.end_time >= %s"
                args += (filters.start_date,)
            if filters.end_date:
                clause += " AND DATE(b.start_time) <= %s"
                args += (filters.end_date,)
    if item_id is not None:
        clause += " AND b.id=%s"
        args += (item_id,)
    if key:
        clause += " AND b.idempotency_key=%s"
        args += (key,)
    db.execute(
        f"""SELECT b.*,u.real_name AS student_name,i.user_id AS student_user_id,
            i.class_teacher_id
        FROM {table} b JOIN student_info i ON i.id=b.student_id
        JOIN sys_user u ON u.id=i.user_id LEFT JOIN sys_user teacher ON teacher.id=i.class_teacher_id
        WHERE {clause} ORDER BY b.id DESC {"FOR UPDATE OF b" if lock else ""}""",
        args,
    )
    rows = db.fetchall()
    for row in rows:
        if table == TICKET:
            links = json.loads(row.get("attachment_urls") or "[]")
            row["attachment_urls"] = (
                [
                    link
                    for link in links
                    if isinstance(link, str)
                    and link.startswith(("https://", "http://"))
                ]
                if isinstance(links, list)
                else []
            )
    if item_id is not None:
        if not rows:
            raise HTTPException(404, "记录不存在或不可访问")
        return rows[0]
    return clean(rows)


def insert(db, table, fields):
    columns = ",".join(fields)
    placeholders = ",".join(["%s"] * len(fields))
    db.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
        tuple(fields.values()),
    )
    return db.lastrowid


def change(db, table, row, fields):
    updates = ",".join(f"{key}=%s" for key in fields)
    db.execute(
        f"""UPDATE {table} SET {updates},version=version+1 WHERE id=%s AND version=%s""",
        (*fields.values(), row["id"], row["version"]),
    )
    if not db.rowcount:
        raise HTTPException(409, "资料已更新，请刷新后再操作")


def finish_todo(db, table, item_id, cancelled=False):
    if not settings.mock_base_services:
        return
    db.execute(
        """UPDATE todo_item SET status=%s,completed_time=NOW()
        WHERE related_type=%s AND related_id=%s AND todo_type=%s AND status IN ('pending','in_progress')""",
        (
            "cancelled" if cancelled else "done",
            table,
            item_id,
            "leave_approval" if table == LEAVE else "complaint_follow",
        ),
    )


def inbox(db, user, todos=False):
    sql = (
        "SELECT * FROM todo_item WHERE assignee_id=%s"
        if todos
        else "SELECT id,title,content,user_id,notification_type,related_type,related_id,channel,status,target_url,create_time FROM notification_log WHERE user_id=%s"
    )
    args = [user["user_id"]]
    if user["role_code"] == "student":
        kind = "todo_type" if todos else "notification_type"
        sql += f""" AND COALESCE({kind},'')<>'psych_alert'
                    AND COALESCE(related_type,'')<>'student_psych_alert'"""
        # 通知收件人与业务归属都必须匹配，防止错误关联泄露其他学生的内容。
        for table in (LEAVE, TICKET, SCORE):
            sql += f""" AND (related_type IS NULL OR related_type<>%s OR EXISTS
                (SELECT 1 FROM {table} b WHERE b.id=related_id AND b.student_id=%s))"""
            args.extend((table, user["student_id"]))
    db.execute(sql + " ORDER BY id DESC LIMIT 100", args)
    return clean(db.fetchall())


def link_audit(db, audit_id, item_id):
    if not settings.mock_base_services:
        return
    db.execute("UPDATE ai_audit_log SET target_id=%s WHERE id=%s", (item_id, audit_id))
