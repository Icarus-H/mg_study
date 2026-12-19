import logging

from app.core.config import settings
from app.repositories.business import LEAVE


def overdue(db, table):
    if table == LEAVE:
        db.execute(
            """SELECT id,approver_id AS recipient,create_time+INTERVAL %s MINUTE AS deadline
            FROM student_admin_service WHERE service_type='leave' AND status='pending'
            AND approver_id IS NOT NULL AND create_time<=NOW()-INTERVAL %s MINUTE
            AND (timeout_reminded_at IS NULL OR timeout_reminded_at<=NOW()-INTERVAL %s MINUTE)
            ORDER BY id LIMIT 200 FOR UPDATE SKIP LOCKED""",
            (
                settings.leave_timeout_minutes,
                settings.leave_timeout_minutes,
                settings.reminder_cooldown_minutes,
            ),
        )
    else:
        db.execute(
            """SELECT id,assignee_id AS recipient,due_time AS deadline,student_id,escalated_level
            FROM student_feedback_ticket WHERE status IN ('pending','processing')
            AND assignee_id IS NOT NULL AND due_time<=NOW()
            AND (last_reminded_at IS NULL OR last_reminded_at<=NOW()-INTERVAL %s MINUTE)
            ORDER BY id LIMIT 200 FOR UPDATE SKIP LOCKED""",
            (settings.reminder_cooldown_minutes,),
        )
    return db.fetchall()


def supervisor(db, sid):
    db.execute(
        """SELECT o.manager_id AS id FROM student_info i
        JOIN sys_user teacher ON teacher.id=i.class_teacher_id
        JOIN sys_organization o ON o.org_name=teacher.department AND o.status=1
        JOIN sys_user m ON o.manager_id=m.id AND m.status='normal'
        JOIN sys_role r ON m.role_id=r.id AND r.role_code='manager' AND r.status=1
        WHERE i.id=%s ORDER BY o.id LIMIT 1""",
        (sid,),
    )
    if not (row := db.fetchone()):
        db.execute("""SELECT u.id FROM sys_user u JOIN sys_role r ON u.role_id=r.id
            WHERE r.role_code='admin' AND u.status='normal' AND r.status=1 ORDER BY u.id LIMIT 1""")
        row = db.fetchone()
    return row["id"] if row else None


def remind(db, table, row, uid, kind, title, escalated):
    # 同一业务行在扫描及终态更新时均已加锁，无须对全组 todo_item 施加唯一性约束。
    if table == LEAVE:
        db.execute(
            """UPDATE student_admin_service SET timeout_reminded_at=NOW(),
            remind_count=remind_count+1 WHERE id=%s""",
            (row["id"],),
        )
    else:
        db.execute(
            """UPDATE student_feedback_ticket SET last_reminded_at=NOW(),
            escalated_level=LEAST(2,escalated_level+1) WHERE id=%s""",
            (row["id"],),
        )
    if not settings.mock_base_services:
        return
    logging.getLogger("uvicorn.error").info("[MOCK] 催办 %s #%s", table, row["id"])
    db.execute(
        """SELECT id FROM todo_item WHERE related_type=%s AND related_id=%s
        AND todo_type=%s AND status IN ('pending','in_progress') LIMIT 1 FOR UPDATE""",
        (table, row["id"], kind),
    )
    priority = "urgent" if escalated else "high"
    if item := db.fetchone():
        db.execute(
            "UPDATE todo_item SET assignee_id=%s,title=%s,priority=%s,due_time=%s WHERE id=%s",
            (uid, title, priority, row["deadline"], item["id"]),
        )
    else:
        db.execute(
            """INSERT INTO todo_item
            (assignee_id,todo_type,title,related_type,related_id,priority,due_time)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (uid, kind, title, table, row["id"], priority, row["deadline"]),
        )
