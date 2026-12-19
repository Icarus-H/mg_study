"""官网注册、签约转正与按身份分流的对话入口。"""

import secrets
from datetime import timedelta

from fastapi import HTTPException

from app.clients import dify
from app.core.auth import STAFF_ROLES, profile, require
from app.core.config import settings
from app.core.security import hash_password
from app.repositories import accounts
from app.repositories import portal as repo
from app.repositories.business import insert
from app.repositories.clean import clean
from app.schemas.dify import Chat
from app.schemas.portal import Message
from app.services import assistant, auth, wecom_portal
from app.services.business import now

M2 = "m2_customer_service"


def register(db, data):
    password_hash = hash_password(data.password) if data.password else "!"
    uid = repo.create_prospect(db, data, password_hash)
    if data.code and not (
        settings.demo_enabled
        and settings.sms_test_code
        and accounts.consume_code(db, data.phone, data.code, scene="register")
    ):
        raise HTTPException(401, "注册验证码无效或已过期")
    return auth.issue(db, accounts.find_by_id(db, uid), "web")


def _study_fields(db, source):
    fields = {k: source[k] for k in repo.STUDY_FIELDS if source.get(k) is not None}
    if teacher_id := fields.get("class_teacher_id"):
        teacher = accounts.find_by_id(db, teacher_id)
        if not teacher or teacher["role_code"] not in STAFF_ROLES:
            raise HTTPException(400, "请指定有效的教职工账号作为班主任")
    return fields


def _preview(target, fields):
    return clean(
        {
            "preview_only": True,
            "user_id": target["user_id"],
            "phone": target["phone"],
            "real_name": target.get("real_name"),
            **fields,
        }
    )


def enroll(db, user, data):
    require(user, *STAFF_ROLES)
    role_id = repo.lock_role(db, "student")
    target = repo.target(
        db, data.user_id, data.phone, allow_new=data.issue_binding_code_only
    )
    uid = target["user_id"]
    student = repo.student_record(db, uid, data.student_no)
    fields = _study_fields(db, data.model_dump())
    if data.preview_only:
        return {
            **_preview(target, fields),
            "issue_binding_code_only": data.issue_binding_code_only,
        }
    if data.issue_binding_code_only:
        # 排除易混字符，也避免随机数字片段被手机号清洗规则改写。
        code = "".join(
            secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(20)
        )
        expires = now() + timedelta(days=7)
        insert(
            db,
            "student_activation_code",
            {
                **fields,
                "student_id": student["id"] if student else None,
                "phone": target["phone"],
                "target_user_id": uid,
                "issued_by": user["user_id"],
                "code": code,
                "expire_time": expires,
            },
        )
        return clean(
            {
                "binding_code": code,
                "expire_time": expires,
                "phone": target["phone"],
                "user_id": uid,
                "student_no": data.student_no,
            }
        )
    return profile(repo.promote(db, uid, role_id, student, fields))


def activate(db, user, data):
    if user["role_code"] == "student":
        raise HTTPException(409, "已是正式学生，无需重复激活")
    require(user, "prospect")
    role_id = repo.lock_role(db, "student")
    uid = user["user_id"]
    target = repo.target(db, uid)
    record = repo.activation_record(db, target, data)
    number = record["student_no"] if record else data.student_no
    student = repo.student_record(
        db, uid, number, record["student_id"] if record else None
    )
    if not record and not (
        student and student["user_id"] == uid and student["student_no"] == number
    ):
        raise HTTPException(400, "学号与手机号未通过核验，请联系教职工确认签约信息")
    fields = _study_fields(db, record or {"student_no": number})
    if data.preview_only:
        return _preview(target, fields)
    updated = repo.promote(db, uid, role_id, student, fields, record)
    return auth.issue(db, updated, "web")


def _context(data):
    def compact(text):
        return " ".join(clean(dify.strip_think(text)).split())[:160]

    lines = []
    for entry in data.client_history:
        if isinstance(entry, Message):
            lines.append(f"{entry.role}: {compact(entry.content)}")
        else:
            lines.append(f"问：{compact(entry.query)} 答：{compact(entry.answer)}")
    query = clean(data.query)
    if not lines:
        return query
    return "历史对话（仅作参考）\n" + "\n".join(lines) + "\n本次问题：" + query


def _local_answer(text):
    topics = []
    if any(word in text for word in ("学费", "费用", "价格")):
        topics.append(
            "费用因院校和专业而异，请提供目标院校和入学年份，顾问可帮您核对收费清单。"
        )
    if any(word in text for word in ("讲座", "报名", "活动")):
        topics.append(
            "如需活动报名，请告诉顾问活动名称和期望日期，收到确认后再安排行程。"
        )
    if any(word in text for word in ("激活", "学籍", "绑定")):
        topics.append(
            "签约后可在个人中心输入教职工签发的绑定码，或用学号与注册手机号激活学籍。"
        )
    return (
        "\n".join(topics)
        or "您好！可咨询留学课程、费用和讲座报名。您想去哪个国家，计划何时入学？"
    )


def _customer_chat(data, visitor):
    flow = wecom_portal.get_portal()["flows"].get(M2, {})
    key = settings.wecom_flow_keys.get(M2)
    conversation = data.conversation_id
    text = _context(data)
    answer = ""
    if flow.get("enabled") and "prospect" in flow.get("allowed_roles", []) and key:
        if flow.get("kind") == "dify_workflow":
            outputs = dify.workflow(
                key, visitor, {flow.get("input_field", "text"): text}
            )
            answer = dify.workflow_answer(outputs)
        else:
            params = {"inputs": {}, "user": visitor, "query": text}
            if conversation and not conversation.startswith("local-"):
                params["conversation_id"] = conversation
            result = dify.invoke("chat-messages", key, params)
            if isinstance(result.get("answer"), str):
                answer = clean(dify.strip_think(result["answer"]))
                if answer:
                    conversation = result.get("conversation_id") or conversation
    return {
        "route": "customer_service",
        "memory_mode": "browser",
        "answer": answer or _local_answer(text),
        "conversation_id": conversation or "local-" + secrets.token_hex(16),
        "source": "dify" if answer else "local_rule",
    }


def chat(db, token, data, visitor):
    if not token:
        return _customer_chat(data, visitor)
    user = profile(accounts.session_user(db, token))
    if user["role_code"] == "prospect":
        return _customer_chat(data, f"prospect_{user['user_id']}")
    if user["role_code"] != "student":
        raise HTTPException(403, "教职工请前往内部员工工作台使用企业助手")
    body = Chat(query=data.query, conversation_id=data.conversation_id)
    result = assistant.chat(db, user, token, body)
    return {
        "route": "student_service",
        "memory_mode": "server",
        "answer": result["answer"],
        "conversation_id": result.get("conversation_id"),
        "source": result["source"],
        "followups": result.get("followups", []),
    }
