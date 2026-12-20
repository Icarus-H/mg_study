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
from app.services import business, slots
from app.services.signup import decision

H5_LINK = re.compile(
    r"(?:https?://[\w.:-]+)?/wechat_app/h5/\?view=[a-zA-Z0-9_&=%+.:/?~-]+"
)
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
        text += "可输入「接单 工单 #单号」或「解决工单 #单号 方案」。"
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
    if not saved["chat"] or saved["action"].startswith("collect:"):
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
        return business.create(db, user, table, model(**params), confirmed=True)
    model, op, _ = UPDATES[action]
    data = model(**params)
    if action.startswith("leave_"):
        return business.leave_end(
            db, user, item_id, data, op == "cancel", confirmed=True
        )
    return business.ticket_change(db, user, item_id, data, op, confirmed=True)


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
        if decision(query) != "confirm":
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
    if action == "leave_cancel" and not args.get("cancel_reason"):
        # 学生工作流的撤销槽位只传单号，显式事由仍在原句中。展示后再确认。
        reason = re.search(r"(?:撤销|取消)(?:事由|原因)\s*[是为：:]\s*(.+)", query)
        if reason:
            args["cancel_reason"] = reason[1].strip()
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
                re.findall(
                    "工单|请假|成绩",
                    query.replace("投诉", "工单").replace("反馈", "工单"),
                )
            )
        permitted = [name for name in topics if TOPICS[name] in actions]
        if len(permitted) > 1:
            _queues[key] = permitted[1:]
            if len(_queues) > 1024:
                _queues.popitem(last=False)
        return permitted


def card(db, user, saved, summary, question=None):
    action = {"approve": "leave_preview", "correct": "score_preview"}.get(
        saved["action"], saved["action"]
    ).removeprefix("collect:")
    values = clean(saved["params"])
    fields = {}
    if saved["id"]:
        fields["编号"] = saved["id"]
        table = (
            LEAVE
            if action.startswith("leave")
            else SCORE
            if action == "score_preview"
            else TICKET
        )
        row = business.detail(db, user, table, saved["id"])
        for key in (
            "student_name",
            "reason",
            "start_time",
            "end_time",
            "title",
            "course_name",
        ):
            if row.get(key):
                fields["学生" if key == "student_name" else slots.LABELS[key]] = clean(
                    str(row[key])
                )
    for k, v in values.items():
        if k in slots.LABELS and v not in (None, "", []):
            fields[slots.LABELS[k]] = CHOICES[k][v] if k in CHOICES else str(v)
    if action == "feedback_create" and not question:
        info = business.summarize(values["content"], user["user_id"])
        fields.update({"摘要": info["summary"], "类别": info["category"]})
    hint = (
        "回复「取消」可放弃本次办理。"
        if question
        else "请在 5 分钟内回复「确认」或「取消」。"
    )
    return {
        "action_type": action,
        "stage": "collecting" if question else "awaiting_confirm",
        "summary": clean(summary.split("\n")[0]),
        "fields": fields,
        "confirm_hint": hint,
        "revision": saved["digest"],
    }


def chat(db, user, token, body):
    actions = allowed_actions(user["capabilities"])
    if not actions:
        raise HTTPException(403, "当前身份没有此操作权限")
    query = body.query.strip()
    current = preview.chat_state(db, token)
    revision = (body.pending_action or {}).get("revision")
    if revision and (not current or revision != current["digest"]):
        raise HTTPException(409, "预览已更换或失效，请重新办理")
    response = {
        "source": "local_rule",
        "conversation_id": None,
        "followups": [],
        "visible_menus": user["visible_menus"],
    }
    cmd = decision(query)
    collecting = current and current["action"].startswith("collect:")
    if cmd:
        local_topics(token, "", actions)
        if cmd == "confirm" and collecting:
            return {
                **response,
                "answer": "请先补齐信息，再确认。",
                "pending_action": card(db, user, current, "请继续补齐信息。", True),
            }
        # 只消费本会话中已校验的预览。确认不再转发模型，避免超时重放。
        if revision:
            locked = preview.pending(db, token)
            if locked["digest"] != revision:
                raise HTTPException(409, "预览已更换，请重新核对")
        return {**response, "answer": command(db, user, token, cmd, {}, query)}

    action = (
        current["action"].removeprefix("collect:")
        if collecting
        else slots.intent(query)
    )
    if (
        query in ("请假", "反馈", "投诉")
        and user["role_code"] != "student"
        and not collecting
    ):
        action = None
    if action and action not in actions:
        raise HTTPException(403, "当前身份没有此操作权限")
    params = {
        "inputs": {"session_token": token},
        "user": f"uid_{user['user_id']}",
        "query": clean(query),
    }
    if body.conversation_id:
        params["conversation_id"] = body.conversation_id
    result = invoke("chat-messages", settings.dify_chat_api_key, params)
    answer = result.get("answer")
    remote = clean(strip_think(answer)) if isinstance(answer, str) else ""
    saved = preview.chat_state(db, token)
    if remote:
        response.update(source="dify", conversation_id=result.get("conversation_id"))
    if saved and saved != current and not saved["action"].startswith("collect:"):
        local_topics(token, "", actions)
        title = remote or "请核对本次办理信息"
        pending = card(db, user, saved, title)
    elif action:
        local_topics(token, "", actions)
        values = current["params"] if collecting else {}
        question = slots.collect(action, values, query)
        if question:
            preview.save(db, token, "collect:" + action, None, values, chat=True)
            pending = card(db, user, preview.chat_state(db, token), question, True)
            # 缺项以服务端草稿为准，保留企微生成办理卡片所需的站内路径。
            answer = question + "\n" + pending["confirm_hint"]
            if link := H5_LINK.search(remote):
                answer += "\n" + link[0]
            return {
                **response,
                "answer": answer,
                "pending_action": pending,
            }
        title = command(db, user, token, action, values, query)
        pending = card(db, user, preview.chat_state(db, token), title)
        response["source"] = "local_rule"
    elif remote:
        local_topics(token, "", actions)
        return {**response, "answer": remote}
    else:
        answer = help_text(actions)
        intents = local_topics(token, query, actions)
        if intents:
            preview.cancel_chat(db, token)
            status = "pending" if query in ("待审请假", "待处理工单") else None
            answer = command(
                db, user, token, TOPICS[intents[0]], {"status": status}, query
            )
            response["followups"] = intents[1:]
            if len(intents) > 1:
                answer += "\n回复「继续」即可办理下一项：" + intents[1] + "。"
        elif query == "继续":
            answer = "暂无待继续的事项。"
        return {**response, "answer": answer}
    details = "\n".join(f"{k}：{v}" for k, v in pending["fields"].items())
    return {
        **response,
        "answer": f"{pending['summary']}\n{details}\n{pending['confirm_hint']}",
        "pending_action": pending,
        "preview": pending["fields"],
        "pending_confirmation": True,
    }
