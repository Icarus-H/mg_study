"""学生社区私聊。双方按学生编号顺序加锁，锁内重新检查屏蔽、开关与首条限制。"""
from datetime import timedelta

from sqlalchemy import select
from exceptions import ApiError
from models import (
    StudentCommunityAction as Action, StudentForumChatRead as Cursor,
    StudentForumChatSetting as Setting, StudentForumPrivateMessage as Message,
    StudentInfo,
)
from utils import now

DEFAULTS = {"enabled": True, "anti_harassment": False, "show_online": True}
CLOSED = "该学生未开放聊天对话"
WAITING = "已发送一条私信，请等待对方回复"
UNAVAILABLE = "当前无法联系该同学"


def presence(visible, last_seen, current):
    if not visible:
        return "hidden"
    if last_seen and timedelta(0) <= current - last_seen < timedelta(seconds=90):
        return "online"
    return "offline"


def _lock(db, *ids):
    for sid in sorted(set(ids)):
        if db.scalar(select(StudentInfo.id).where(StudentInfo.id == sid).with_for_update()) is None:
            raise ApiError(UNAVAILABLE, http_status=404)


def _options(row):
    return {key: getattr(row, key) for key in DEFAULTS} if row else DEFAULTS.copy()


def preferences(db, sid):
    return _options(db.get(Setting, sid))


def _edit(db, sid):
    _lock(db, sid)
    row = db.get(Setting, sid, with_for_update=True, populate_existing=True)
    if row is None:
        row = Setting(student_id=sid, **DEFAULTS)
        db.add(row)
    return row


def save(db, sid, changes):
    if not changes or any(k not in DEFAULTS or type(v) is not bool for k, v in changes.items()):
        raise ApiError("请提供有效的私聊设置", http_status=400)
    row = _edit(db, sid)
    for key, value in changes.items():
        setattr(row, key, value)
    if not row.enabled or not row.show_online:
        row.last_seen = None
    db.commit()
    return _options(row)


def heartbeat(db, sid, online):
    row = _edit(db, sid)
    # MySQL DATETIME(0) 会把小数秒四舍五入到下一秒，读回时可能误判为未来心跳。
    current = now().replace(microsecond=0)
    row.last_seen = current if online and row.enabled and row.show_online else None
    db.commit()
    return {"presence": presence(row.enabled and row.show_online, row.last_seen, current),
            "expires_in": 90 if row.last_seen else 0}


def block_list(db, sid):
    ids = db.scalars(select(Action.peer_id).filter_by(
        student_id=sid, action="block", status="active"
    ).where(Action.peer_id.is_not(None)).distinct().order_by(Action.peer_id))
    return [{"student_id": peer} for peer in ids]


def block(db, sid, peer, enabled, *, kind="student", key=None):
    if sid == peer:
        raise ApiError("不能拉黑自己", http_status=400)
    _lock(db, sid, peer)
    rows = db.scalars(select(Action).filter_by(
        student_id=sid, peer_id=peer, action="block", status="active"
    ).with_for_update().execution_options(populate_existing=True)).all()
    if enabled and not rows:
        row = Action(student_id=sid, peer_id=peer, action="block", target_type=kind,
                     target_id=key or peer, status="active")
        db.add(row)
        rows = [row]
    if not enabled:
        for row in rows:
            row.status = "withdrawn"
    db.commit()
    return {"id": rows[0].id if rows else None, "student_id": peer, "blocked": enabled,
            "status": "active" if enabled else "withdrawn", "notice": "已拉黑" if enabled else "已解除拉黑"}


def availability(me, them, outgoing, incoming):
    mine, theirs = _options(me), _options(them)
    notice = ""
    if not theirs["enabled"]:
        notice = CLOSED
    elif not mine["enabled"]:
        notice = "请先开放自己的聊天对话"
    elif theirs["anti_harassment"] and outgoing and not incoming:
        notice = WAITING
    # 不让单方面发起的陌生人请求探测对方是否在线。
    visible = mine["enabled"] and theirs["enabled"] and theirs["show_online"] and incoming
    return {"can_send": not notice, "notice": notice,
            "presence": presence(visible, them.last_seen if them else None, now())}


def check_send(db, sid, peer):
    _lock(db, sid, peer)
    blocked = db.scalar(select(Action.id).where(
        Action.action == "block", Action.status == "active",
        Action.student_id.in_([sid, peer]), Action.peer_id.in_([sid, peer]),
    ).limit(1).with_for_update())
    if blocked is not None:
        raise ApiError(UNAVAILABLE, http_status=403)
    prefs = {k: db.get(Setting, k, with_for_update=True, populate_existing=True) for k in (sid, peer)}
    def sent(a, b):
        return db.scalar(select(Message.id).filter_by(sender_student_id=a, receiver_student_id=b)
                         .limit(1).with_for_update()) is not None
    state = availability(prefs[sid], prefs[peer], sent(sid, peer), sent(peer, sid))
    if not state["can_send"]:
        raise ApiError(state["notice"], http_status=403)


def status(db, sid, peer):
    def sent(a, b):
        return db.scalar(select(Message.id).filter_by(sender_student_id=a, receiver_student_id=b)
                         .limit(1)) is not None
    return availability(db.get(Setting, sid), db.get(Setting, peer), sent(sid, peer), sent(peer, sid))


def mark_read(db, sid, peer, message_id):
    _lock(db, sid, peer)
    item = db.get(Message, message_id)
    if not item or (item.receiver_student_id, item.sender_student_id) != (sid, peer):
        raise ApiError("消息不可用", http_status=404)
    cursor = db.get(Cursor, (sid, peer), with_for_update=True, populate_existing=True)
    if cursor is None:
        cursor = Cursor(student_id=sid, peer_id=peer, read_through_id=message_id)
        db.add(cursor)
    else:
        cursor.read_through_id = max(cursor.read_through_id, message_id)
    db.commit()
    return {"read_through_id": cursor.read_through_id}
