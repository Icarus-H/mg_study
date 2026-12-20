"""企微身份绑定、对话路由、移动工作台及材料收发。"""

import logging
import re
import secrets
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import HTTPException
from pymysql.err import MySQLError

from app.adapters import wecom
from app.adapters.base import DeliveryFailure
from app.clients import dify
from app.core.auth import IDENTITY_FIELDS, profile
from app.core.config import settings
from app.core.db import transaction
from app.core.security import digest
from app.repositories import accounts
from app.repositories import integration as repo
from app.repositories.business import LEAVE, TICKET, inbox, records
from app.repositories.clean import clean
from app.schemas.dify import Chat
from app.services import assistant, auth, signup, wecom_media
from app.services import wecom_portal as portal

logger = logging.getLogger(__name__)
_roles = {
    "访客": "visitor",
    "潜客": "prospect",
    "张明宇": "student",
    "陈顾问": "employee",
    "林班主任": "team_leader",
    "张经理": "manager",
    "管理员": "admin",
}
_role_names = {
    "prospect": "注册潜客",
    "student": "学生",
    "team_leader": "班主任",
    "manager": "经理",
    "admin": "管理员",
    "employee": "员工",
}
_features = {
    "leave.view": "请假进度",
    "leave.create": "申请请假",
    "leave.approve": "请假审批",
    "feedback.view": "投诉工单",
    "feedback.create": "提交投诉",
    "feedback.follow": "工单跟进",
    "feedback.escalated_follow": "升级工单跟进",
    "score.view": "成绩查询",
    "score.edit": "成绩维护",
    "integration.manage": "集成管理",
    "assistant.chat": "智能问答",
}
_changed = "绑定或登录状态已变更，请重新发送。"
# 同一成员的切换、对话及媒体消息串行执行。
_locks = [Lock() for _ in range(64)]
_sessions = {}
_pending = {}
_tickets = OrderedDict()
_state_lock = Lock()


def create_h5_ticket(user_id, sender, view):
    ticket = secrets.token_urlsafe(32)
    with _state_lock:
        _tickets[digest(ticket)] = {
            "user_id": user_id,
            "sender": sender,
            "view": view,
            "expires_at": monotonic() + 120,
        }
        if len(_tickets) > 2048:
            _tickets.popitem(last=False)
    return ticket


def exchange_h5_ticket(db, ticket):
    with _state_lock:
        entry = _tickets.pop(digest(ticket), None)
    if (
        not settings.wecom_h5_bridge_enabled
        or not entry
        or entry["expires_at"] <= monotonic()
    ):
        raise HTTPException(403, "免密链接已失效，请从企微重新打开")
    uid, sender = entry["user_id"], entry["sender"]
    # 持锁至新会话提交，防止并发换绑漏撤销刚兑换的登录态。
    if repo.wecom_userid(db, uid, lock=True) != sender:
        raise HTTPException(403, _changed)
    account = repo.find_user_by_wecom(db, sender)
    if not account or account["user_id"] != uid:
        raise HTTPException(403, _changed)
    result = auth.issue(db, account, "wecom_h5")
    result["identity"] = {k: result[k] for k in IDENTITY_FIELDS}
    result["view"] = entry["view"]
    result["target_path"], result["target_hash"] = _web_target(result, entry["view"])
    return result


def _after_bind(sender, *user_ids):
    for uid in user_ids:
        _sessions.pop(uid, None)
    with _state_lock:
        _pending.pop(sender, None)
        for key, entry in list(_tickets.items()):
            if entry["sender"] == sender or entry["user_id"] in user_ids:
                del _tickets[key]


def _switch(sender, name):
    role = _roles.get(name)
    if not role:
        return "可切换的演示身份有" + "、".join(_roles) + "。"
    if role == "visitor":
        with transaction() as db:
            uid = repo.unbind_wecom(db, sender)
        _after_bind(sender, uid)
        if uid is None:
            return "当前已是访客身份，可以直接开始留学咨询。"
        return "已切回未绑定访客身份，可以开始新的留学咨询对话。"
    with transaction() as db:
        account = (
            auth.demo_prospect(db)
            if role == "prospect"
            else accounts.find_account(db, username=auth.ACCOUNTS[role])
        )
        if not account or account["role_code"] != role:
            return "演示账号不可用。"
        affected = repo.bind_wecom(db, account["user_id"], sender)
        if not affected:
            return "演示账号不可用。"
    _after_bind(sender, *affected)
    return f"已切换为{name}，可以开始新的对话。"


def _bind(sender, text):
    if not (settings.demo_enabled and settings.sms_test_code):
        return "请联系管理员绑定账号，或在演示环境开启模拟验证码。"
    if text.startswith("绑定"):
        match = re.fullmatch(r"绑定\s+(1[3-9][0-9]{9})", text)
        if not match:
            return "请发送「绑定 11位手机号」。"
        phone = match[1]
        with transaction() as db:
            message = auth.send_sms(db, phone)["message"]
        with _state_lock:
            now = monotonic()
            for member, (_, expiry) in list(_pending.items()):
                if expiry <= now:
                    del _pending[member]
            _pending[sender] = (phone, now + 300)
        return message + "。请发送「验证 6位验证码」。"

    match = re.fullmatch(r"验证\s+(?:(1[3-9][0-9]{9})\s+)?([0-9]{6})", text)
    if not match:
        return "请发送「验证 6位验证码」或「验证 11位手机号 6位验证码」。"
    with _state_lock:
        phone, expiry = _pending.get(sender, (None, 0))
    if expiry <= monotonic() or (match[1] and match[1] != phone):
        return "绑定请求已失效或手机号不匹配，请重新发送「绑定 11位手机号」。"
    with transaction() as db:
        account = accounts.find_account(db, phone=phone)
        if not account or not accounts.consume_code(db, phone, match[2]):
            return "验证码错误或已过期，请核对后重试。"
        affected = repo.bind_wecom(db, account["user_id"], sender)
        if not affected:
            raise HTTPException(403, "账号不可用，请联系管理员。")
    _after_bind(sender, *affected)
    return "绑定成功。\n" + _home(profile(account))


def _available(flow_id, flow):
    return flow["enabled"] and (
        flow_id == "junqin_main" or bool(settings.wecom_flow_keys.get(flow_id))
    )


def _modules(role):
    return [
        {"flow_id": key, "name": flow["name"], "connected": _available(key, flow)}
        for key, flow in portal.get_portal()["flows"].items()
        if role in flow["allowed_roles"]
    ]


def portal_preview(db, user):
    uid, role = user["user_id"], user["role_code"]
    flow = portal.resolve_flow(role, uid, repo.wecom_userid(db, uid))
    return {
        "role_code": role,
        "flow_id": flow["flow_id"],
        "visible_modules": user["visible_modules"],
        "modules": _modules(role),
        "max_upload_mb": settings.wecom_max_upload_mb,
    }


def _presets(role):
    return [item for item in portal.get_presets(role) if item["enabled"]]


def _questions(role):
    lines = [f"{i}. {item['label']}" for i, item in enumerate(_presets(role), 1)]
    return (
        "快捷提问（回复数字）\n" + "\n".join(lines)
        if lines
        else "暂无快捷提问，可直接输入问题。"
    )


def _identity(user):
    if not user:
        return "访客 · 尚未绑定账号"
    name = user["real_name"] or ""
    return f"{name[:1]}** · {_role_names[user['role_code']]} · {user['phone'] or '未留手机号'}"


def _features_text(user):
    if not user:
        return "留学咨询、账号绑定"
    return "、".join(
        title for cap, title in _features.items() if cap in user["capabilities"]
    )


def _home(user):
    role = user["role_code"] if user else "prospect"
    return f"镁学助手 · {_identity(user)}\n可用功能：{_features_text(user)}\n{_questions(role)}"


def _binding_help(*, show_switch=False):
    text = "请联系管理员绑定账号。"
    if settings.demo_enabled and settings.sms_test_code:
        text = "发送「绑定 11位手机号」，再发送「验证 6位验证码」。"
    if show_switch and (settings.demo_enabled or settings.demo_quick_login):
        text += (
            "\n演示切换：发送「切换 姓名」，可选"
            + "、".join(_roles)
            + "。发送「解绑」可切回访客。"
        )
    return text


def _extra_chat(flow, query, uid, token, conversation_id=None):
    return _extra_chat_result(flow, query, uid, token, conversation_id)["answer"]


def _extra_chat_result(flow, query, uid, token, conversation_id=None):
    flow_id = flow["flow_id"]
    if not _available(flow_id, flow):
        return {"answer": f"【{flow['name']} · 预留】\n{flow['placeholder_reply']}"}
    if flow.get("kind") == "dify_workflow":
        outputs = dify.workflow(
            settings.wecom_flow_keys[flow_id],
            uid,
            {flow.get("input_field", "text"): clean(query)},
        )
        if answer := dify.workflow_answer(outputs):
            return {"answer": answer}
    else:
        params = {
            "inputs": {"session_token": token, "flow_id": flow_id},
            "user": f"uid_{uid}",
            "query": clean(query),
        }
        if conversation_id and token:
            params["conversation_id"] = conversation_id
        response = dify.invoke(
            "chat-messages", settings.wecom_flow_keys[flow_id], params
        )
        answer = response.get("answer")
        if isinstance(answer, str) and (answer := dify.strip_think(answer)):
            return {
                "answer": clean(answer),
                "conversation_id": response.get("conversation_id"),
            }
    return {"answer": f"{flow['name']}暂时无法响应，请稍后重试。"}


def _chat(sender, text):
    if (settings.demo_enabled or settings.demo_quick_login) and (
        text.startswith("切换 ") or text == "解绑"
    ):
        return _switch(sender, "访客" if text == "解绑" else text[3:].strip())
    if re.match(r"^(绑定|验证)(\s|[0-9]|$)", text):
        return _bind(sender, text)
    with transaction() as db:
        account = repo.find_user_by_wecom(db, sender)
        user = profile(account) if account else None
        role = user["role_code"] if user else "prospect"
        uid = user["user_id"] if user else None
        module = None
        if role == "prospect":
            result = signup.turn(
                db, repo.conversation_key(sender, uid), text, wecom=True, uid=uid or 0
            )
            if result:
                return result["answer"]
        if text.isdecimal():
            items = _presets(role)
            index = int(text) if len(text) <= 2 else 0
            if not 1 <= index <= len(items):
                return _questions(role)
            item = items[index - 1]
            text, module = item["query"], item["module"]
        flow = portal.resolve_flow(role, uid, sender, module)
        main = flow["flow_id"] == "junqin_main"
        if not user:
            answer = (
                _extra_chat(flow, text, "guest_" + digest(sender), "")
                if not main
                else ""
            )
            return f"{answer}\n尚未绑定账号。{_binding_help()}\n{_questions(role)}"
        if not _available(flow["flow_id"], flow):
            return _extra_chat(flow, text, uid, "")
        key = repo.conversation_key(sender, uid)
        cached_key, token = _sessions.get(uid, (None, None))
        if cached_key != key or not accounts.session_user(db, token):
            token = auth.issue(db, account, "wecom")["session_token"]
            _sessions[uid] = (key, token)
        if main:
            body = Chat(query=text, conversation_id=repo.wecom_conversation(db, key))
        else:
            conversation_id = (
                repo.wecom_conversation(db, key)
                if flow.get("kind") != "dify_workflow"
                else None
            )

    # Dify 通过独立连接回调鉴权，必须先提交新会话。
    with transaction() as db:
        if main:
            result = assistant.chat(db, user, token, body)
        else:
            result = _extra_chat_result(flow, text, uid, token, conversation_id)
        if repo.wecom_userid(db, uid) != sender or not accounts.session_user(db, token):
            return _changed
        if conversation := result.get("conversation_id"):
            repo.remember_wecom(db, key, uid, conversation)
    return clean(dify.strip_think(result["answer"]))


def _web_target(user, view):
    role = user["role_code"]
    if role == "prospect":
        return "/portal/", "#account"
    if view == "upload":
        view = "feedback"
    if role == "student":
        if view in ("butler", "chat"):
            return "/portal/", "#student/butler"
        page = view if view in ("leave", "feedback", "scores") else "overview"
        return "/portal/", f"#student/{page}"
    if view in ("leave", "feedback", "scores"):
        return "/workbench/", f"#manage/{view}"
    return "/workbench/", "#assistant" if view in ("assistant", "chat") else "#today"


def _web_url(user, view, attachment="", item_id=None, *, ticket=""):
    path, fragment = _web_target(user, view)
    params = {"wecom_ticket": ticket} if ticket else {}
    if user["role_code"] != "prospect":
        if attachment:
            params["attach"] = attachment
        if item_id is not None:
            params["id"] = item_id
    query = "?" + urlencode(params) if params else ""
    return settings.wecom_public_url.rstrip("/") + path + query + fragment


def _send_h5(sender, user, view, title, description, attachment="", item_id=None):
    if not settings.wecom_public_url.rstrip("/"):
        wecom.send_text(sender, f"{title}\n{description}\n请登录网页办理。")
        return
    ticket = ""
    if settings.wecom_h5_bridge_enabled:
        ticket = create_h5_ticket(user["user_id"], sender, view)
    url = _web_url(user, view, attachment, item_id, ticket=ticket)
    if len(description.encode()) > 512:
        wecom.send_text(sender, description)
        description = "点击查看详情"
    if settings.wecom_card_mode == "rich":
        card = {
            "card_type": "text_notice",
            "main_title": {"title": title},
            "sub_title_text": description,
            "card_action": {"type": 1, "url": url},
        }
        try:
            wecom.send_template_card(sender, card)
            return
        except DeliveryFailure:
            logger.warning("企微模板卡片不可用，改发文本卡片")
    wecom.send_textcard(sender, title, description, url)


def _progress(db, user):
    lines = ["进度与待办"]
    for cap, table, label in (
        ("leave.view", LEAVE, "请假"),
        ("feedback.view", TICKET, "工单"),
    ):
        if cap in user["capabilities"]:
            rows = records(db, user, table)
            pending = sum(row["status"] in ("pending", "processing") for row in rows)
            lines.append(f"{label}共 {len(rows)} 条，处理中 {pending} 条")
    if "M3" in user["visible_modules"]:
        todos = inbox(db, user, todos=True)
        count = sum(row["status"] in ("pending", "in_progress") for row in todos)
        lines.append(f"最近 {len(todos)} 条待办中未完成 {count} 条")
    return "\n".join(lines)


def _student_forms(sender, user, attachment=""):
    for cap, view, title, action in (
        ("leave.create", "leave", "申请请假", "填写请假申请"),
        ("feedback.create", "feedback", "提交投诉", "提交工单或补充材料"),
    ):
        if cap in user["capabilities"]:
            hint = "，可带入本次材料链接" if attachment else ""
            _send_h5(
                sender, user, view, title, action + hint + "，核对后提交。", attachment
            )


def _event(sender, event, key):
    if event == "enter_agent":
        key = "jq_menu_home"
    elif event != "click":
        return
    with transaction() as db:
        account = repo.find_user_by_wecom(db, sender)
        user = profile(account) if account else None
        if key == "jq_menu_progress" and user:
            return _progress(db, user)
    role = user["role_code"] if user else "prospect"
    match key:
        case "jq_menu_home":
            return _home(user)
        case "jq_menu_presets":
            return _questions(role)
        case "jq_menu_modules":
            lines = [
                item["name"] + ("" if item["connected"] else "（预留）")
                for item in _modules(role)
            ]
            return "更多服务模块\n" + "\n".join(lines)
        case "jq_menu_profile":
            return f"{_identity(user)}\n可用功能：{_features_text(user)}"
        case "jq_menu_bind":
            return _binding_help(show_switch=True)
        case "jq_menu_help":
            return f"可直接提问，或在「快捷提问」中选择编号回复。\n可用功能：{_features_text(user)}"
        case "jq_menu_progress" | "jq_menu_apply" | "jq_menu_upload" | "jq_menu_h5" if (
            not user
        ):
            return "尚未绑定账号。" + _binding_help()
        case "jq_menu_apply":
            if role == "student":
                _student_forms(sender, user)
            elif "feedback.view" in user["capabilities"]:
                _send_h5(sender, user, "feedback", "办理工单", "查看职责范围内的工单。")
        case "jq_menu_upload":
            _send_h5(
                sender,
                user,
                "upload",
                "上传材料",
                "选择文件上传，也可直接在企微发送图片、语音或文件。",
            )
        case "jq_menu_h5":
            _send_h5(sender, user, "inbox", "移动工作台", "查看通知和可办理的业务。")


def _media(sender, kind, media_id, filename):
    with transaction() as db:
        account = repo.find_user_by_wecom(db, sender)
    if not account:
        return "请先绑定账号再上传材料。" + _binding_help()
    user = profile(account)
    uid, role = user["user_id"], user["role_code"]
    flow = portal.resolve_flow(role, uid, sender)
    flow_id = flow["flow_id"]
    dify_key = ""
    if _available(flow_id, flow):
        dify_key = (
            settings.dify_chat_api_key
            if flow_id == "junqin_main"
            else settings.wecom_flow_keys[flow_id]
        )
    try:
        remote_name, content, mime = wecom.download_media(
            media_id, settings.wecom_max_upload_mb * 1024 * 1024
        )
    except DeliveryFailure as exc:
        return str(exc)
    except (httpx.HTTPError, httpx.InvalidURL):
        return "企微材料下载失败，请稍后重试。"
    with transaction() as db:
        if repo.wecom_userid(db, uid) != sender:
            return _changed
    item = wecom_media.save_bytes(
        remote_name if Path(remote_name).suffix else filename,
        content,
        mime,
        uid,
        "wecom",
        purpose=kind,
        dify_key=dify_key,
    )
    with transaction() as db:
        if repo.wecom_userid(db, uid) != sender:
            return _changed
    lines = [f"已保存材料：{item['filename']}。"]
    if dify_key and not item["dify_file_id"]:
        lines.append("未能上传至 Dify，材料已保存在工作台。")
    link = ""
    if settings.wecom_public_url:
        link = wecom_media.download_url(item["file_id"])
        lines.append(f"持有链接即可下载，请勿转发：\n{link}")
    if role == "student":
        if link:
            wecom.send_text(sender, "\n".join(lines))
            _student_forms(sender, user, link)
            return
        lines.append("请在工作台的「材料上传」中选择材料，用于请假或投诉。")
    else:
        if "M1" in user["visible_modules"]:
            lines.append("M1 客户研判材料接口预留，未自动提交。")
        if "M3" in user["visible_modules"]:
            lines.append("M3 口述日报接口预留，未自动提交。")
    return "\n".join(lines)


def _handle(sender, process, *args):
    with _locks[hash(sender) % len(_locks)]:
        try:
            try:
                answer = process(sender, *args)
            except HTTPException as exc:
                answer = exc.detail
            except (MySQLError, OSError, ValueError) as exc:
                logger.error("企微业务处理失败 (%s)", type(exc).__name__)
                answer = "暂时无法处理，请稍后核对办理进度。"
            if answer:
                wecom.send_text(sender, answer)
        except (
            DeliveryFailure,
            httpx.HTTPError,
            httpx.InvalidURL,
            LookupError,
            ValueError,
        ) as exc:
            logger.error("企微回复投递失败 (%s)", type(exc).__name__)


def _text(sender, text):
    answer = _chat(sender, text)
    link = assistant.H5_LINK.search(answer)
    if not link:
        return answer
    description = assistant.H5_LINK.sub("", answer).strip() or "点击查看详情"
    if not settings.wecom_public_url:
        return description + "\n请登录网页办理。"
    with transaction() as db:
        user = repo.find_user_by_wecom(db, sender)
    if not user:
        return description + "\n请先绑定账号。"
    params = parse_qs(urlsplit(link[0]).query)
    _send_h5(
        sender,
        user,
        params.get("view", ["inbox"])[0],
        "镁学助手",
        description,
        params.get("attach", [""])[0],
        params.get("id", [None])[0],
    )


def handle_text(sender, text):
    _handle(sender, _text, text)


def handle_event(sender, event, key=""):
    _handle(sender, _event, event, key)


def handle_media(sender, kind, media_id, filename):
    _handle(sender, _media, kind, media_id, filename)
