"""Persistence for the transactional outbox and its delivery receipts."""

import json
from uuid import uuid4

from app.core.config import settings
from app.core.security import digest
from app.repositories import accounts
from app.repositories.clean import clean

_PUBLIC_LOG_FIELDS = """
    id, LEFT(SHA2(idempotency_key,256),12) AS key_hint, connector_code, direction, biz_type, biz_id, action,
    attempt_count, retry_count, attempt_log, status, reconcile_status,
    latency_ms, error_message, create_time, update_time
"""


def insert_job(db, code, biz_type, biz_id, action, payload, key):
    db.execute(
        """INSERT INTO integration_sync_log
           (idempotency_key, connector_code, biz_type, biz_id, action, request_payload, attempt_log)
           VALUES (%s,%s,%s,%s,%s,%s,JSON_ARRAY())
           ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)""",
        (
            key,
            code,
            biz_type,
            biz_id,
            action,
            json.dumps(payload, ensure_ascii=False, default=str),
        ),
    )
    return db.lastrowid


def claim(db):
    # The lease expires if a worker exits mid-request. Other workers skip locked rows.
    db.execute(
        """SELECT id, idempotency_key, connector_code, biz_type, biz_id, action,
                  request_payload, attempt_count, retry_count
           FROM integration_sync_log
           WHERE status IN ('pending','retrying') AND next_attempt_at <= NOW(3)
             AND biz_type <> %s
           ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED""",
        ("remote_notify" if settings.mock_base_services else "notification_log",),
    )
    job = db.fetchone()
    if not job:
        return None
    job["lease_token"] = uuid4().hex
    db.execute(
        """UPDATE integration_sync_log SET lease_token=%s, next_attempt_at=NOW(3)+INTERVAL 2 MINUTE
           WHERE id=%s""",
        (job["lease_token"], job["id"]),
    )
    db.execute(
        """SELECT connector_code, mode, base_url, auth_type, sim_behavior, sim_delay_ms, max_retries, timeout_ms, enabled
           FROM integration_connector_config WHERE connector_code=%s""",
        (job["connector_code"],),
    )
    job["config"] = db.fetchone() or {"enabled": False, "max_retries": 0}
    job["payload"] = json.loads(job.pop("request_payload"))
    return job


def record_attempt(db, job, status, latency, error, retry_delay_us):
    retry = status == "retrying"
    receipt = json.dumps({"ok": not error, "error": error}, ensure_ascii=False)
    db.execute(
        """UPDATE integration_sync_log
           SET attempt_log=JSON_ARRAY_APPEND(attempt_log, '$',
                   JSON_OBJECT('attempt',attempt_count+1,'latency_ms',%s,
                               'status',%s,'at',NOW(3),'error',%s)),
               attempt_count=attempt_count+1, retry_count=retry_count+%s,
               latency_ms=%s, response_payload=%s, error_message=%s, status=%s,
               reconcile_status=%s, lease_token=NULL,
               next_attempt_at=NOW(3)+INTERVAL %s MICROSECOND
           WHERE id=%s AND lease_token=%s""",
        (
            latency,
            status,
            error,
            int(retry),
            latency,
            receipt,
            error,
            status,
            {"success": "matched", "failed": "mismatch", "retrying": "unreconciled"}[
                status
            ],
            retry_delay_us,
            job["id"],
            job["lease_token"],
        ),
    )
    if db.rowcount != 1:
        return  # An expired lease has been reclaimed.
    db.execute(
        """UPDATE integration_connector_config
           SET last_health_check_at=NOW(3), last_health_status=%s WHERE connector_code=%s""",
        (
            {"success": "healthy", "failed": "unhealthy", "retrying": "retrying"}[
                status
            ],
            job["connector_code"],
        ),
    )
    if job["biz_type"] == "notification_log":
        db.execute(
            """UPDATE notification_log SET status=%s,error_message=%s,retry_count=%s,
               send_time=IF(%s,NOW(),NULL),next_retry_time=IF(%s,NOW(3)+INTERVAL %s MICROSECOND,NULL) WHERE id=%s""",
            (
                {"success": "sent", "failed": "failed", "retrying": "pending"}[status],
                error,
                job["retry_count"] + int(retry),
                status == "success",
                retry,
                retry_delay_us,
                job["biz_id"],
            ),
        )


def health(db):
    db.execute(
        """SELECT c.connector_code,c.connector_name,c.mode,c.sim_behavior,c.sim_delay_ms,
                  c.max_retries,c.timeout_ms,c.enabled,c.last_health_status,c.last_health_check_at,
                  COUNT(IF(l.status='failed',1,NULL)) AS failed_count,
                  COUNT(IF(l.status='success',1,NULL)) AS success_count,
                  COUNT(IF(l.status IN ('pending','retrying'),1,NULL)) AS pending_count
           FROM integration_connector_config c
           LEFT JOIN integration_sync_log l ON l.connector_code=c.connector_code
           GROUP BY c.id ORDER BY c.id"""
    )
    return [clean(row) for row in db.fetchall()]


def set_behavior(db, code, setting):
    db.execute(
        """UPDATE integration_connector_config SET sim_behavior=%s,
           sim_delay_ms=COALESCE(%s,sim_delay_ms) WHERE connector_code=%s""",
        (setting.sim_behavior, setting.sim_delay_ms, code),
    )
    db.execute(
        """SELECT connector_code,sim_behavior,sim_delay_ms FROM integration_connector_config
           WHERE connector_code=%s""",
        (code,),
    )
    return db.fetchone()


def _log(row):
    row["attempt_log"] = json.loads(row["attempt_log"])
    return clean(row)


def logs(db, code, limit):
    db.execute(
        f"""SELECT {_PUBLIC_LOG_FIELDS} FROM integration_sync_log
            WHERE (%s IS NULL OR connector_code=%s) ORDER BY id DESC LIMIT %s""",
        (code, code, limit),
    )
    return [_log(row) for row in db.fetchall()]


def log_by_id(db, job_id):
    db.execute(
        f"SELECT {_PUBLIC_LOG_FIELDS} FROM integration_sync_log WHERE id=%s", (job_id,)
    )
    return _log(db.fetchone())


def receipts(db, code):
    db.execute(
        """SELECT l.id,l.biz_type,l.biz_id,l.status,l.reconcile_status,
                  l.request_payload->>'$.status' AS sent_status,
                  COALESCE(a.status,t.status,n.status,IF(s.id IS NULL,NULL,'recorded')) AS local_status
           FROM integration_sync_log l
           LEFT JOIN student_admin_service a ON l.biz_type='student_admin_service' AND a.id=l.biz_id
           LEFT JOIN student_feedback_ticket t ON l.biz_type='student_feedback_ticket' AND t.id=l.biz_id
           LEFT JOIN notification_log n ON l.biz_type='notification_log' AND n.id=l.biz_id
           LEFT JOIN student_score s ON l.biz_type='student_score' AND s.id=l.biz_id
           WHERE l.direction='outbound' AND l.status IN ('success','failed')
           AND (%s IS NULL OR l.connector_code=%s)
           AND l.biz_type <> %s ORDER BY l.id FOR UPDATE OF l SKIP LOCKED""",
        (
            code,
            code,
            "remote_notify" if settings.mock_base_services else "notification_log",
        ),
    )
    return db.fetchall()


def mark_receipt(db, job_id, state):
    db.execute(
        "UPDATE integration_sync_log SET reconcile_status=%s WHERE id=%s",
        (state, job_id),
    )


def requeue(db, row):
    db.execute(
        """UPDATE integration_sync_log SET status='pending',retry_count=0,
           reconcile_status='unreconciled',next_attempt_at=NOW(3),error_message=NULL WHERE id=%s""",
        (row["id"],),
    )
    if row["biz_type"] == "notification_log":
        db.execute(
            """UPDATE notification_log SET status='pending',retry_count=0,error_message=NULL,
               next_retry_time=NULL WHERE id=%s""",
            (row["biz_id"],),
        )


def insert_notification(db, payload, pending):
    db.execute(
        """INSERT INTO notification_log
           (user_id, title, content, notification_type, channel, related_type, related_id, target_url, status, retry_count, send_time)
           VALUES (%(user_id)s,%(title)s,%(content)s,%(notification_type)s,%(channel)s,
                   %(related_type)s,%(related_id)s,%(target_url)s,%(status)s,0,IF(%(status)s='sent',NOW(),NULL))""",
        {**payload, "status": "pending" if pending else "sent"},
    )
    return db.lastrowid


def openid(db, user_id):
    db.execute(
        "SELECT wechat_openid FROM sys_user WHERE id=%s AND status='normal'", (user_id,)
    )
    return (db.fetchone() or {}).get("wechat_openid")


def bind_wechat(db, user_id, open_id, union_id):
    db.execute(
        """UPDATE sys_user SET wechat_openid=%s,wechat_unionid=COALESCE(%s,wechat_unionid)
           WHERE id=%s AND status='normal' AND (wechat_openid IS NULL OR wechat_openid=%s)""",
        (open_id, union_id, user_id, open_id),
    )
    return openid(db, user_id) == open_id


def wecom_userid(db, user_id, *, lock=False):
    db.execute(
        "SELECT wecom_userid FROM sys_user WHERE id=%s AND status='normal'"
        + (" FOR UPDATE" if lock else ""),
        (user_id,),
    )
    return (db.fetchone() or {}).get("wecom_userid")


def find_user_by_wecom(db, wecom_id):
    return accounts.find_account(db, wecom_id=wecom_id) if wecom_id else None


def _clear_wecom_sessions(db, user_ids):
    # 只清除企微会话和对话，保留 Web、公众号的登录及预览。
    db.execute(
        """UPDATE sys_auth_session SET revoked=1 WHERE user_id IN %s
           AND login_channel IN ('wecom','wecom_h5') AND revoked=0""",
        (user_ids,),
    )
    db.execute(
        """UPDATE integration_sync_log SET response_payload=NULL
           WHERE direction='inbound' AND connector_code='wecom' AND biz_type IN ('wecom_conversation','event_draft') AND biz_id IN %s""",
        (user_ids,),
    )


def unbind_wecom(db, sender):
    if not sender:
        return None
    clear_guest_signup(db, sender)
    db.execute(
        "SELECT u.id FROM sys_user u WHERE BINARY u.wecom_userid = %s FOR UPDATE",
        (sender,),
    )
    if not (row := db.fetchone()):
        return None
    uid = row["id"]
    db.execute("UPDATE sys_user SET wecom_userid=NULL WHERE id=%s", (uid,))
    _clear_wecom_sessions(db, (uid,))
    return uid


def bind_wecom(db, user_id, wecom_id):
    """返回需在提交后清缓存的旧、新账号 ID，绑定失败返回空元组。"""
    db.execute(
        "SELECT id,status FROM sys_user WHERE id=%s OR BINARY wecom_userid=%s FOR UPDATE",
        (user_id, wecom_id),
    )
    rows = {row["id"]: row["status"] for row in db.fetchall()}
    if not wecom_id or rows.get(user_id) != "normal":
        return ()
    clear_guest_signup(db, wecom_id)
    user_ids = tuple(rows)
    _clear_wecom_sessions(db, user_ids)
    db.execute(
        "UPDATE sys_user SET wecom_userid=NULL WHERE BINARY wecom_userid=%s",
        (wecom_id,),
    )
    db.execute("UPDATE sys_user SET wecom_userid=%s WHERE id=%s", (wecom_id, user_id))
    return user_ids


def clear_guest_signup(db, sender):
    db.execute(
        "DELETE FROM integration_sync_log WHERE idempotency_key=%s",
        ("signup:" + digest(conversation_key(sender, None)),),
    )


def conversation_key(wecom_id, user_id):
    return "wecom:" + digest(
        f"{settings.wecom_corp_id}:{settings.wecom_agent_id}:{wecom_id}:{user_id}"
    )


def wecom_conversation(db, key):
    db.execute(
        """SELECT response_payload->>'$.conversation_id' AS conversation_id
           FROM integration_sync_log WHERE idempotency_key=%s""",
        (key,),
    )
    return (db.fetchone() or {}).get("conversation_id")


def remember_wecom(db, key, user_id, conversation_id):
    # 每个绑定仅维护一条入站回执，不记录原文、企微账号或登录凭证。
    db.execute(
        """INSERT INTO integration_sync_log
           (idempotency_key, connector_code, direction, biz_type, biz_id, action,
            request_payload, response_payload, attempt_log, status, reconcile_status)
           VALUES (%s,'wecom','inbound','wecom_conversation',%s,'chat',
                   JSON_OBJECT(),JSON_OBJECT('conversation_id',%s),JSON_ARRAY(),'success','matched')
           ON DUPLICATE KEY UPDATE response_payload=JSON_OBJECT('conversation_id',%s)""",
        (key, user_id, conversation_id, conversation_id),
    )
