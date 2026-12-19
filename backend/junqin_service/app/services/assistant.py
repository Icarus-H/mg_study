"""Dify 仅提供意图与字段。确认、权限与状态仍由业务服务裁决。"""

import re
from collections import OrderedDict
from threading import Lock

from fastapi import HTTPException
from pydantic import PositiveInt, TypeAdapter, ValidationError

from app.clients.dify import invoke, strip_think
from app.core.auth import allowed_actions, require
from app.core.config import settings
from app.core.security import digest
from app.repositories import preview
from app.repositories.business import LEAVE, SCORE, TICKET, records, students
from app.repositories.clean import clean
from app.schemas import business as schema
from app.services import business

LISTS = {"leave_list": LEAVE, "feedback_list": TICKET, "score_list": SCORE}
CREATES = {
    "leave_create": (LEAVE, schema.Leave, "申请请假"),
    "feedback_create": (TICKET, schema.Feedback, "提交反馈"),
    "score_create": (SCORE, schema.NewScore, "录入成绩"),
}
UPDATES = {
    "leave_cancel": (schema.Cancellation, "cancel", "撤销请假"),
    "leave_return": (schema.Version, "return", "销假"),
    "feedback_supplement": (schema.Supplement, "supplement", "补充工单"),
    "feedback_rate": (schema.Rating, "rate", "评价工单"),
    "feedback_update": (schema.Follow, "follow", "跟进工单"),
}
TOPICS = {"工单": "feedback_list", "请假": "leave_list", "成绩": "score_list"}
# 单进程本地兜底只暂存查询主题，不保留原始令牌、输入文本或待写参数。
_queues = OrderedDict()
_queue_lock = Lock()
STATES = {
    "pending": "待处理",
    "approved": "已通过",
    "rejected": "已驳回",
    "returned": "已销假",
    "cancelled": "已撤销",
    "processing": "跟进中",
    "resolved": "已解决",
    "closed": "已结案",
}
CHOICES = {
    "leave_type": {"sick": "病假", "personal": "事假", "emergency": "紧急请假"},
    "ticket_type": {"suggestion": "建议", "complaint": "投诉", "consult": "咨询"},
    "status": STATES,
}


def help_text(actions):
    topics = [name for name, action in TOPICS.items() if action in actions]
    text = "可查询" + "、".join(topics) + "。" if topics else "请说明要办理的事项。"
    if "leave_preview" in actions:
        text += "输入「同意请假 #单号」查看审批预览。"
    if "feedback_update" in actions:
        text += "可在综管页跟进负责的工单。"
    return text


def listing(db, user, table, status=None):
    rows = records(db, user, table)
    if status == "pending" and table != SCORE:
        rows = [row for row in rows if row["status"] == status]
    lines = (
        [f"共 {len(rows)} 条记录，以下为最近 {min(5, len(rows))} 条。"]
        if rows
        else ["暂无记录。"]
    )
    for r in rows[:5]:
        desc = (
            r.get("course_name")
            or r.get("title")
            or r.get("reason")
            or r.get("content")
            or ""
        )
        value = r["score"] if table == SCORE else STATES.get(r["status"], "待核对")
        lines.append(f"#{r['id']} {r['student_name']} · {desc[:32]} · {value}")
    return "\n".join(lines)


def confirm(db, user, token):
    saved = preview.pending(db, token)
    if not saved["chat"]:
        raise HTTPException(409, "请返回原表单确认")
    action, item_id, params = saved["action"], saved["id"], saved["params"]
    intent = {"approve": "leave_preview", "correct": "score_preview"}.get(
        action, action
    )
    if intent not in allowed_actions(user["capabilities"]):
        raise HTTPException(403, "当前身份没有此操作权限")
    if action in ("approve", "correct"):
        table, model = (
            (LEAVE, schema.Approval)
            if action == "approve"
            else (SCORE, schema.Correction)
        )
        return business.review(
            db, user, token, table, item_id, model(**params), chat=True
        )
    preview.consume(db, token, action, item_id, params, None, chat=True)
    if action in CREATES:
        table, model, _ = CREATES[action]
        return business.create(db, user, table, model(**params))
    model, op, _ = UPDATES[action]
    data = model(**params)
    if action.startswith("leave_"):
        return business.leave_end(db, user, item_id, data, op == "cancel")
    return business.ticket_change(db, user, item_id, data, op)


def draft(db, token, action, item_id, data, title):
    params = data.model_dump(mode="json")
    preview.save(db, token, action, item_id, params, chat=True)
    details = " · ".join(
        CHOICES[k][v] if k in CHOICES else str(v)
        for k, v in clean(params).items()
        if k != "version" and v not in (None, "", [])
    )
    return f"请核对「{title}」{details}\n5 分钟内单独回复「确认」后生效。"


def execute(db, user, token, action, params, query):
    actions = allowed_actions(user["capabilities"])
    if action not in actions:
        raise HTTPException(403, "当前身份没有此操作权限")
    if action == "help":
        return help_text(actions)
    if action in LISTS:
        return listing(db, user, LISTS[action], params.get("status"))
    if action == "cancel":
        preview.cancel_chat(db, token)
        return "已取消本次操作。"
    if action == "confirm":
        if query != "确认":
            raise HTTPException(422, "请单独回复「确认」")
        row = confirm(db, user, token)
        return f"已确认并更新记录 #{row['id']}。"
    if action in CREATES:
        table, model, title = CREATES[action]
        data = model(**params)
        if table == SCORE:
            require(user, "team_leader", "admin")
            title += " · " + clean(students(db, user, data.student_id)["real_name"])
        else:
            require(user, "student")
        return draft(db, token, action, None, data, title)
    if action not in UPDATES and action not in ("leave_preview", "score_preview"):
        raise HTTPException(422, "无法识别操作")
    args = params.copy()
    item_id = TypeAdapter(PositiveInt).validate_python(args.pop("id", None))
    table = (
        LEAVE
        if action.startswith("leave_")
        else SCORE
        if action == "score_preview"
        else TICKET
    )
    current = business.detail(db, user, table, item_id)
    args["version"] = current["version"]
    if action in ("leave_preview", "score_preview"):
        data = schema.Approval(**args) if table == LEAVE else schema.Correction(**args)
        business.review(db, user, token, table, item_id, data, draft=True, chat=True)
        if table == LEAVE:
            text = f"{current['reason']}，拟{STATES[data.status].removeprefix('已')}。{clean(data.approval_comment)}"
        else:
            text = f"{current['course_name']} 从 {current['score']} 调整至 {data.score} 分。{clean(data.remark)}"
        return f"请核对 #{item_id} {current['student_name']} 的记录。{text}\n5 分钟内单独回复「确认」后生效。"
    if action == "feedback_update":
        require(user, "team_leader", "employee", "manager", "admin")
        if (
            "feedback.follow" not in user["capabilities"]
            and current["escalated_level"] < 2
        ):
            raise HTTPException(403, "只可处理已升级工单")
    else:
        require(user, "student", "admin")
    model, _, title = UPDATES[action]
    return draft(db, token, action, item_id, model(**args), f"{title} #{item_id}")


def command(*args):
    try:
        return execute(*args)
    except ValidationError:
        raise HTTPException(422, "请核对单号、时间、分数和必填信息") from None


def local_topics(token, query, actions):
    key = digest(token)
    with _queue_lock:
        queued = _queues.pop(key, [])
        if query == "继续":
            topics = queued
        else:
            topics = dict.fromkeys(
                re.findall("工单|请假|成绩", query.replace("投诉", "工单"))
            )
        permitted = [name for name in topics if TOPICS[name] in actions]
        if len(permitted) > 1:
            _queues[key] = permitted[1:]
            if len(_queues) > 1024:
                _queues.popitem(last=False)
        return permitted


def chat(db, user, token, body):
    actions = allowed_actions(user["capabilities"])
    if not actions:
        raise HTTPException(403, "当前身份没有此操作权限")
    params = {
        "inputs": {"session_token": token},
        "user": f"uid_{user['user_id']}",
        "query": clean(body.query),
    }
    if body.conversation_id:
        params["conversation_id"] = body.conversation_id
    result = invoke("chat-messages", settings.dify_chat_api_key, params)
    answer = result.get("answer")
    if isinstance(answer, str) and (answer := strip_think(answer)):
        local_topics(token, "", actions)
        return {
            "source": "dify",
            "answer": clean(answer),
            "conversation_id": result.get("conversation_id"),
        }
    query = body.query.strip()
    answer = help_text(actions)
    # 远端可能已完成写入但回执丢失。仅未配置 Dify 时启用本地确认。
    local = not settings.dify_chat_api_key
    followups = []
    approval = re.fullmatch(
        r"同意(?:编号为)?\s*#?(\d+)\s*(?:的)?请假|同意请假\s*#?(\d+)", query
    )
    if local and "leave_preview" in actions and approval:
        local_topics(token, "", actions)
        answer = command(
            db,
            user,
            token,
            "leave_preview",
            {"id": approval.group(1) or approval.group(2), "status": "approved"},
            query,
        )
    elif local and query == "确认":
        answer = command(db, user, token, "confirm", {}, query)
    elif query == "取消":
        local_topics(token, "", actions)
        answer = command(db, user, token, "cancel", {}, query)
    else:
        intents = local_topics(token, query, actions)
        if intents:
            preview.cancel_chat(db, token)
            status = "pending" if query in ("待审请假", "待处理工单") else None
            answer = command(
                db, user, token, TOPICS[intents[0]], {"status": status}, query
            )
            followups = intents[1:]
            if followups:
                answer += "\n回复「继续」即可办理下一项：" + followups[0] + "。"
        elif query == "继续":
            answer = "暂无待继续的事项。"
    return {
        "source": "local_rule",
        "answer": answer,
        "conversation_id": None,
        "followups": followups,
        "visible_menus": user["visible_menus"],
    }
