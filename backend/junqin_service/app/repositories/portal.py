"""官网身份与学籍共用请求事务。手机号和学号没有唯一索引，分别用角色行串行化检查与写入。"""

import re

from fastapi import HTTPException
from pymysql.err import IntegrityError

from app.repositories import accounts
from app.repositories.business import insert
from app.repositories.clean import clean

STUDY_FIELDS = (
    "student_no",
    "school",
    "major",
    "grade",
    "abroad_country",
    "class_teacher_id",
)


def question_stem(text):
    return re.sub(r"\s+", "", text).rstrip("。．.！？!?，,、；;：:…")


def list_faqs(db, category: str | None = None):
    db.execute(
        """SELECT id, category, question, answer, hit_count FROM faq_item
        WHERE status = 1 AND question NOT LIKE '%常见问题变体%' ORDER BY id ASC"""
    )
    seen = set()
    categories = {}
    faqs = []
    for row in db.fetchall():
        stem = question_stem(row["question"])
        if not stem or stem in seen:
            continue
        seen.add(stem)
        item = clean(row)
        categories[item["category"]] = None
        if category is None or item["category"] == category:
            faqs.append(item)
    return {"faqs": faqs, "categories": list(categories), "total": len(faqs)}


def lock_role(db, role):
    db.execute(
        "SELECT id FROM sys_role WHERE role_code=%s AND status=1 FOR UPDATE", (role,)
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(503, "请先初始化门户角色")
    return row["id"]


def create_prospect(db, data, password_hash):
    role_id = lock_role(db, "prospect")
    if accounts.phone_taken(db, data.phone):
        raise HTTPException(409, "手机号已注册")
    try:
        return insert(
            db,
            "sys_user",
            {
                "username": (data.username or data.phone).strip(),
                "phone": data.phone,
                "contact_info": data.phone,
                "real_name": data.real_name.strip(),
                "user_type": "student",
                "role_id": role_id,
                "password_hash": password_hash,
            },
        )
    except IntegrityError as exc:
        if exc.args[0] != 1062:
            raise
        raise HTTPException(409, "用户名已注册") from None


def target(db, user_id, phone=None, *, allow_new=False):
    condition, value = ("u.id", user_id) if user_id else ("u.phone", phone)
    db.execute(
        f"""SELECT u.id AS user_id,u.phone,u.real_name,u.status,u.user_type,r.role_code
        FROM sys_user u JOIN sys_role r ON r.id=u.role_id AND r.status=1
        WHERE {condition}=%s LIMIT 2 FOR UPDATE OF u""",
        (value,),
    )
    rows = db.fetchall()
    if not rows:
        if allow_new and not user_id and not accounts.phone_taken(db, phone):
            return {"user_id": None, "phone": phone}
        raise HTTPException(404, "未找到潜客账号")
    row = rows[0]
    if len(rows) != 1 or (phone and row["phone"] != phone):
        raise HTTPException(409, "目标账号与手机号不唯一或不一致")
    if row["role_code"] == "student":
        raise HTTPException(409, "已是正式学生，无需重复激活")
    if (
        row["role_code"] != "prospect"
        or row["status"] != "normal"
        or row["user_type"] != "student"
    ):
        raise HTTPException(409, "仅可为正常的注册潜客办理学籍")
    return row


def activation_record(db, user, data):
    if data.binding_code:
        condition, args = "code=%s", (data.binding_code,)
    else:
        if data.phone != user["phone"]:
            raise HTTPException(403, "手机号与当前账号不符")
        # 预发记录尚未关联账号。只填密码的注册不能证明持有该手机。
        condition = """student_no=%s AND phone=%s AND (target_user_id=%s OR
            (target_user_id IS NULL AND EXISTS (SELECT 1 FROM sys_auth_sms_code
             WHERE phone=%s AND scene='register' AND used=1)))"""
        args = (data.student_no, data.phone, user["user_id"], data.phone)
    db.execute(
        f"""SELECT * FROM student_activation_code WHERE {condition}
        AND status='unused' AND expire_time>NOW() ORDER BY id DESC LIMIT 1 FOR UPDATE""",
        args,
    )
    row = db.fetchone()
    if not row:
        if data.binding_code:
            raise HTTPException(400, "绑定码无效、已使用或已过期")
        return None
    if (row["phone"] and row["phone"] != user["phone"]) or (
        row["target_user_id"] and row["target_user_id"] != user["user_id"]
    ):
        raise HTTPException(403, "绑定码与当前账号不匹配")
    return row


def student_record(db, uid, number, student_id=None):
    # 同时检查账号、学号及码指向的旧档，避免用合法码覆盖另一份学籍。
    db.execute(
        """SELECT id,user_id,student_no,status FROM student_info
        WHERE user_id=%s OR student_no=%s OR id=%s FOR UPDATE""",
        (uid, number, student_id),
    )
    rows = db.fetchall()
    if not rows:
        if student_id is not None:
            raise HTTPException(409, "绑定码关联的学籍不存在")
        return None
    row = rows[0]
    if (
        len(rows) > 1
        or row["user_id"] not in (0, uid)
        or (student_id is not None and student_id != row["id"])
        or (number and row["student_no"] and row["student_no"] != number)
        or row["status"] != "active"
    ):
        raise HTTPException(409, "学籍已被占用或与当前信息不符，请联系教职工核实")
    return row


def promote(db, uid, role_id, student, fields, record=None):
    if student:
        updates = "".join(f",{name}=%s" for name in fields)
        db.execute(
            f"""UPDATE student_info SET user_id=%s{updates}
            WHERE id=%s""",
            (uid, *fields.values(), student["id"]),
        )
        sid = student["id"]
    else:
        sid = insert(db, "student_info", {"user_id": uid, "status": "active", **fields})
    if record:
        db.execute(
            """UPDATE student_activation_code SET status='used',used_at=NOW(),used_by_user_id=%s,student_id=%s
            WHERE id=%s AND status='unused' AND expire_time>NOW()""",
            (uid, sid, record["id"]),
        )
        if not db.rowcount:
            raise HTTPException(400, "绑定码已失效")
    db.execute("UPDATE sys_user SET role_id=%s WHERE id=%s", (role_id, uid))
    db.execute(
        """UPDATE sys_auth_session SET revoked=1
        WHERE user_id=%s AND role_code='prospect' AND revoked=0""",
        (uid,),
    )
    return accounts.find_by_id(db, uid)
