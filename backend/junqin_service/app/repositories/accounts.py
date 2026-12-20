from app.core.config import settings
from app.core.security import digest

IDENTITY = """
SELECT u.id AS user_id,u.real_name,r.role_code,i.id AS student_id,u.phone,
       u.user_type,u.department,i.student_no,i.school,i.major,i.grade,i.abroad_country,
       teacher.real_name AS class_teacher_name{extra}
FROM sys_user u JOIN sys_role r ON r.id=u.role_id AND r.status=1
LEFT JOIN student_info i ON i.user_id=u.id AND r.role_code='student'
LEFT JOIN sys_user teacher ON teacher.id=i.class_teacher_id
"""
ACTIVE = " u.status='normal' AND (r.role_code!='student' OR i.status='active') "
STUDENT_FIELDS = (
    "student_no",
    "school",
    "major",
    "grade",
    "abroad_country",
    "class_teacher_name",
)


def _account(row):
    if not row:
        return None
    student = {name: row.pop(name) for name in STUDENT_FIELDS}
    if row["role_code"] == "student":
        row["basic_profile"] = student
    elif row["role_code"] == "prospect":
        row["basic_profile"] = {}
    else:
        row["basic_profile"] = {
            "department": row["department"],
            "user_type": row["user_type"],
        }
    return row


def find_by_id(db, user_id):
    db.execute(
        IDENTITY.format(extra="") + f"WHERE {ACTIVE} AND u.id=%s",
        (user_id,),
    )
    return _account(db.fetchone())


def phone_taken(db, phone):
    # 团队增量只加列，不回填既有用户的手机号。
    db.execute(
        """SELECT 1 FROM sys_user WHERE phone=%s
        OR ((phone IS NULL OR phone='') AND contact_info=%s) LIMIT 1""",
        (phone, phone),
    )
    return db.fetchone() is not None


def find_account(db, *, phone=None, username=None, wecom_id=None):
    condition, value = ("u.phone=%s", phone) if phone else ("u.username=%s", username)
    if wecom_id is not None:
        condition, value = "BINARY u.wecom_userid=%s", wecom_id
    db.execute(
        IDENTITY.format(extra="" if wecom_id is not None else ",u.password_hash")
        + f"WHERE {ACTIVE} AND {condition} LIMIT 2",
        (value,),
    )
    rows = db.fetchall()
    return _account(rows[0]) if len(rows) == 1 else None


def session_user(db, token):
    if not token:
        return None
    db.execute(
        IDENTITY.format(extra="")
        + """
        JOIN sys_auth_session s ON s.user_id=u.id AND s.role_code=r.role_code
        WHERE s.session_token=%s AND s.expire_time>NOW() AND s.revoked=0 AND """
        + ACTIVE,
        (digest(token),),
    )
    return _account(db.fetchone())


def student_summary(db, student_id):
    # 只取最新阶段和未来七天未完成的个人及通用节点数。
    db.execute(
        """SELECT
        (SELECT stage FROM application_progress WHERE student_id=%s
         ORDER BY update_time DESC,id DESC LIMIT 1) AS application_stage,
        (SELECT COUNT(*) FROM academic_deadline
         WHERE (student_id=%s OR student_id IS NULL) AND status IN ('pending','reminded')
         AND deadline BETWEEN NOW() AND NOW()+INTERVAL 7 DAY) AS upcoming_deadline_count""",
        (student_id, student_id),
    )
    return db.fetchone()


def save_session(db, token, user, channel):
    db.execute(
        """INSERT INTO sys_auth_session
        (session_token,user_id,role_code,login_channel,expire_time)
        VALUES (%s,%s,%s,%s,NOW()+INTERVAL %s HOUR)""",
        (
            digest(token),
            user["user_id"],
            user["role_code"],
            channel,
            settings.session_hours,
        ),
    )


def revoke_session(db, token):
    db.execute(
        "UPDATE sys_auth_session SET revoked=1 WHERE session_token=%s AND revoked=0",
        (digest(token),),
    )


def save_code(db, phone, code, scene="login"):
    db.execute(
        """INSERT INTO sys_auth_sms_code (phone,code,scene,expire_time)
        VALUES (%s,%s,%s,NOW()+INTERVAL 5 MINUTE)""",
        (phone, digest(code), scene),
    )


def consume_code(db, phone, code, scene="login"):
    db.execute(
        """SELECT id FROM sys_auth_sms_code WHERE phone=%s AND scene=%s
                 ORDER BY id DESC LIMIT 1 FOR UPDATE""",
        (phone, scene),
    )
    row = db.fetchone()
    if not row:
        return False
    return (
        db.execute(
            """UPDATE sys_auth_sms_code SET used=1 WHERE id=%s AND code=%s
                       AND used=0 AND expire_time>NOW()""",
            (row["id"], digest(code)),
        )
        == 1
    )
