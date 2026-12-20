"""活动报名草稿只在服务端解密。浏览器仅持有脱敏卡片与一次性版本号。"""

import json
import re
import secrets

import httpx
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings
from app.core.security import digest
from app.repositories.clean import PHONE, clean

_cipher = Fernet(settings.signup_draft_key or Fernet.generate_key())
_SEPARATORS = " \t\r\n，,。、！!？?：:"
_SELECTION = re.compile(
    r"(?:我想选|我要选|我选|选择|选|报名|参加)?\s*第?\s*(\d{1,4})\s*[场个号]?"
    r"(?:[\s，,。、！!？?：:]+([a-zA-Z\u4e00-\u9fff· ]{1,64}))?"
)


def catalog(resource):
    url = f"{settings.lvqing_base_url.rstrip('/')}/api/lvqing/{resource}"
    if resource == "events":
        url += "?include_ended=false"
    try:
        response = httpx.get(url, timeout=1.5, trust_env=False)
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict) and payload.get("code") == 0:
            data = payload.get("data")
            if isinstance(data, dict) and isinstance(data.get(resource), list):
                return [row for row in data[resource] if isinstance(row, dict)]
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        pass
    return []


def decision(text):
    if text.strip() in ("确认", "确认执行", "确认提交", "确认报名"):
        return "confirm"
    if text.strip() in ("取消", "取消操作", "取消提交", "取消本次操作", "新对话"):
        return "cancel"


def requested(text):
    """判断是否要执行活动报名，而不是咨询项目资格。"""
    text = text.strip()
    if not text or re.search(
        r"取消报名|如何报名|怎么报名|报名流程|报名条件|报名要求|报名资格|报名费|报名截止|报名记录",
        text,
    ):
        return False
    # 资格、要求和费用问题先交给客服问答。项目/计划本身也不是活动场次。
    if re.search(
        r"资格|条件|要求|流程|时间|费用|学费|政策|材料|能否|可以.*吗|是否|项目|计划|留学",
        text,
    ):
        return False
    if not re.search(r"报名|预约|参加", text):
        return False
    # 预约讲座、报名活动以及“报名英国/夏季”等场次简称保持可用。
    return bool(
        re.search(r"活动|讲座|说明会|宣讲|专场|夏季|冬季|春季|秋季", text)
        or re.search(
            r"(?:报名|预约|参加)\s*[中美英德法日澳加新加坡英国德国美国加拿大澳洲日本]",
            text,
        )
    )


def independent_query(text):
    """报名草稿存在时识别应透传给客服的独立咨询。"""
    return bool(
        re.search(
            r"费用|学费|多少钱|价格|条件|要求|资格|政策|签证|材料|项目|计划|国家|地区|留学|流程|时间",
            text,
        )
        and not requested(text)
    )


def clear(db, scope):
    db.execute(
        "DELETE FROM integration_sync_log WHERE idempotency_key=%s",
        ("signup:" + digest(scope),),
    )


def turn(db, scope, text, pending=None, *, wecom=False, uid=0):
    key = "signup:" + digest(scope)
    db.execute(
        """SELECT response_payload FROM integration_sync_log
                  WHERE idempotency_key=%s FOR UPDATE""",
        (key,),
    )
    row = db.fetchone()
    draft = {}
    if row and row["response_payload"]:
        try:
            draft = json.loads(
                _cipher.decrypt(json.loads(row["response_payload"]), ttl=86400)
            )
        except InvalidToken:
            clear(db, scope)
    cmd = decision(text)
    if cmd == "cancel":
        clear(db, scope)
        return {"answer": "已取消本次操作。"}
    if (
        not wecom
        and pending
        and (
            not draft or pending.get("payload", {}).get("revision") != draft["revision"]
        )
    ):
        if cmd == "confirm":
            return {"answer": "报名预览已失效，请重新发送「报名活动」。"}
        clear(db, scope)
        if not requested(text):
            return None
        draft = {}
    elif pending and independent_query(text):
        clear(db, scope)
        return None
    if not wecom and not pending:
        draft = {}
    if not draft and cmd:
        return {"answer": "暂无待确认的报名，请先发送「报名活动」。"}
    if not draft and not requested(text):
        return None
    if draft.get("ready") and cmd == "confirm":
        clear(db, scope)
        return {"answer": register(draft["event"]["id"], draft["args"])}

    if not draft:
        rows = catalog("events")
        options = [
            {
                k: r.get(k)
                for k in ("id", "event_name", "start_time", "remaining", "is_full")
            }
            for r in rows
            if isinstance(r.get("id"), int) and r["id"] > 0 and r.get("event_name")
        ]
        if not options:
            return {
                "answer": "暂未获取到可报名的活动，请稍后再发送「报名活动」或联系顾问核实场次。"
            }
        draft = {"options": options, "args": {}}
    question = collect(draft, text if not cmd else "")
    draft["ready"] = not question
    draft["revision"] = secrets.token_hex(16)
    encrypted = _cipher.encrypt(json.dumps(draft, ensure_ascii=False).encode()).decode()
    db.execute(
        """INSERT INTO integration_sync_log
        (idempotency_key, connector_code, direction, biz_type, biz_id, action,
         request_payload, response_payload, attempt_log, status, reconcile_status)
        VALUES (%s,%s,'inbound','event_draft',%s,'chat',JSON_OBJECT(),JSON_QUOTE(%s),
                JSON_ARRAY(),'success','matched')
        ON DUPLICATE KEY UPDATE response_payload=JSON_QUOTE(%s),biz_id=%s""",
        (key, "wecom" if wecom else "portal", uid, encrypted, encrypted, uid),
    )
    event = draft.get("event")
    args = draft["args"]
    fields = {}
    if event:
        seats = event["remaining"]
        quota = (
            "满员，可候补"
            if event["is_full"] or seats == 0
            else f"剩余 {seats} 席"
            if seats is not None
            else "以报名回执为准"
        )
        fields = {
            "活动名称": event["event_name"],
            "时间": event["start_time"] or "待公布",
            "名额": quota,
        }
    if name := args.get("customer_name"):
        fields["姓名"] = name
    if args.get("contact_info"):
        fields["联系方式"] = args["contact_info"]
    fields = clean({**fields, "备注": args.get("remark", "无")})
    hint = (
        "回复「取消」可放弃本次办理。" if question else "请回复「确认报名」或「取消」。"
    )
    summary = clean(question or "请核对活动报名信息")
    details = (
        "" if question else "\n".join(f"{k}：{v}" for k, v in fields.items()) + "\n"
    )
    return {
        "answer": f"{summary}\n{details}{hint}",
        "pending_action": {
            "action_type": "event_register",
            "stage": "collecting" if question else "awaiting_confirm",
            "summary": summary,
            "fields": fields,
            "payload": {"revision": draft["revision"]},
            "confirm_hint": hint,
        },
    }


def collect(draft, text):
    args = draft["args"]
    selecting = "event" not in draft
    text, sep, note = text.partition("备注")
    if sep and (note := note.strip(" ：:")):
        args["remark"] = note
    contact = PHONE.search(text) or re.search(
        r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", text, re.ASCII
    )
    if contact:
        args["contact_info"] = (
            contact[0].replace(" ", "").replace("-", "")
            if "@" not in contact[0]
            else contact[0]
        )
        text = text.replace(contact[0], "")
    selection = re.sub(r"手机号|手机|电话|联系方式|邮箱", " ", text)
    name = re.search(
        r"(?:我叫|姓名|名字)[是：:\s]*([a-zA-Z\u4e00-\u9fff·]{1,64})", selection
    )
    if name:
        args["customer_name"] = name[1]
        text = text.replace(name[0], "")
        selection = selection.replace(name[0], "")
    selection = re.sub(r"姓名|名字", " ", selection).strip(_SEPARATORS)
    if selecting:
        options = draft["options"]
        number = _SELECTION.fullmatch(selection)
        stem = re.sub(r"我想|我要|报名|预约|参加|活动|讲座|[\s，。、！,!?？]", "", text)
        matches = [
            r
            for r in options
            if r["event_name"] in text or (stem and stem in r["event_name"])
        ]
        if number and 1 <= int(number[1]) <= len(options):
            matches = [options[int(number[1]) - 1]]
            if number[2] and not args.get("customer_name"):
                args["customer_name"] = number[2].strip()
        if len(matches) != 1:
            return "请选择要报名的活动，回复序号或名称：\n" + "\n".join(
                f"{i}. {r['event_name']} · {r['start_time'] or '待公布'}"
                for i, r in enumerate(options, 1)
            )
        draft["event"] = matches[0]
        del draft["options"]
    elif not args.get("customer_name") and re.fullmatch(
        r"[a-zA-Z\u4e00-\u9fff· ]{1,64}", selection
    ):
        args["customer_name"] = selection
    if not args.get("customer_name"):
        return f"已选「{draft['event']['event_name']}」，请告诉我报名人的姓名。"
    if not args.get("contact_info"):
        return "请提供有效手机号或邮箱，可在后面加「备注：…」。"
    return ""


def register(event_id, args):
    try:
        response = httpx.post(
            f"{settings.lvqing_base_url.rstrip('/')}/api/lvqing/events/{event_id}/register",
            json=args,
            timeout=8,
            trust_env=False,
        )
        if response.status_code == 409:
            return "该联系方式已报名，请勿重复提交。"
        response.raise_for_status()
        body = response.json()
        if (
            isinstance(body, dict)
            and body.get("code") == 0
            and isinstance(body.get("data"), dict)
        ):
            receipt = body["data"]
            status = receipt.get("status") or receipt.get("registration_status")
            if status == "registered":
                number = receipt.get("registration_id") or receipt.get("id")
                return "报名成功，欢迎参加。" + (
                    f"报名编号 #{number}" if isinstance(number, int) else ""
                )
            if status == "waitlisted":
                pos = receipt.get("waitlist_position")
                return "已加入候补。" + (
                    f"当前第 {pos} 位。" if isinstance(pos, int) else ""
                )
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        pass
    return "暂时无法确认报名结果，请先联系顾问核实，避免重复提交。"
