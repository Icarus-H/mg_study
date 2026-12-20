"""M0-04 写前审计。远端决策或留痕不可用时，中止写入。"""

import json
import logging
import re
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.clients.dify import workflow
from app.core.config import settings
from app.core.db import transaction
from app.repositories.business import LEAVE, SCORE, TICKET, insert
from app.repositories.clean import clean

RISK = re.compile(
    r"绕过审计|伪造成绩|删除全部数据|篡改记录|drop\s+table\b", re.IGNORECASE
)


def reason_for_rejection(data):
    if RISK.search(json.dumps(data, ensure_ascii=False, default=str)):
        return "内容涉及高风险操作"
    if data.get("status") == "rejected" and not data.get("approval_comment"):
        return "驳回时请填写审批意见"
    if data.get("status") == "resolved" and not data.get("solution"):
        return "解决工单前请填写处理方案"
    if "score" in data and not 0 <= float(data["score"]) <= 100:
        return "分数不在有效范围内"
    return ""


def remote(event):
    headers = {}
    if settings.junjie_audit_token:
        headers["X-Audit-Token"] = settings.junjie_audit_token
    try:
        response = httpx.post(
            settings.audit_url,
            json=event,
            headers=headers,
            timeout=settings.audit_timeout,
            trust_env=False,
        )
        result = response.json()
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        if result.get("code") == 4003:
            reason = (
                data.get("audit_reason") or result.get("message") or "远程审计未通过"
            )
            raise HTTPException(403, clean(reason))
        if response.status_code >= 400:
            response.raise_for_status()
        if result.get("code") != 0:
            raise ValueError
        status = data["audit_status"]
        if status in ("rejected", "pending"):
            reason = data.get("audit_reason") or (
                "独立审计待定，未放行" if status == "pending" else "远程审计未通过"
            )
            raise HTTPException(403, clean(reason))
        if (
            status != "approved"
            or not data["audit_log_id"]
            or not data["audit_model"]
            or data["audit_model"] == event["primary_model"]
        ):
            raise ValueError
    except (
        httpx.HTTPError,
        httpx.InvalidURL,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        raise HTTPException(503, "远程审计或留痕服务暂不可用，操作未提交") from None


def audit(db, user, table, action, data, target_id=None, confirmed=False, invalid=""):
    reason = invalid or reason_for_rejection(data)
    event = {
        "module_name": {LEAVE: "M4-01", TICKET: "M4-03", SCORE: "M3-08"}[table],
        "operator_id": user["user_id"],
        "action_type": "db_write",
        "target_table": table,
        "primary_model": settings.primary_model,
    }
    payload = {
        "action": action,
        "target_id": target_id,
        "confirmed_by_human": int(confirmed),
        "data": clean(data),
    }
    if not settings.mock_base_services:
        if reason:
            raise HTTPException(409 if invalid else 403, reason)
        event["request_id"] = f"junqin-{uuid4().hex[:24]}"
        remote_payload = dict(payload)
        remote_payload["operator_role"] = user["role_code"]
        identity = f"operator_id={user['user_id']}，role_code={user['role_code']}"
        if user.get("student_id"):
            remote_payload["student_id"] = user["student_id"]
            identity += f"，student_id={user['student_id']}"
        if type(target_id) is int and target_id >= 1:
            event["target_id"] = target_id
            target = f"target_id={target_id}"
        else:
            target = "新建单条记录，落库后生成自增主键"
        submission = (
            "已完成人工预览二次确认"
            if confirmed
            else "用户本人表单直接提交（无批量或跨表操作）"
        )
        event["context_text"] = (
            f"junqin_service 已核验调用方会话凭证、角色权限与行级归属（{identity}）。"
            f"本次是对 {table} 的单行 {action} 写操作（{target}）。{submission}。"
        )[:4000]
        remote({**event, "payload": remote_payload})
        return None  # 远端独占日志写入，包括目标关联。

    logging.getLogger("uvicorn.error").info("[MOCK] 写前审计 %s %s", table, action)
    snapshot = json.dumps(payload, ensure_ascii=False, default=str)
    model = "rules"
    if settings.audit_mock_use_dify and not reason:
        out = workflow(
            settings.dify_audit_api_key, user["user_id"], {"content": snapshot}
        )
        if out.get("decision") in ("approved", "rejected"):
            model = "rules+dify"
            if out["decision"] == "rejected":
                reason = "副模型审计未通过"
    event.update(
        target_id=target_id,
        audit_model=model,
        audit_status="rejected" if reason else "approved",
        audit_reason=reason or "规则校验通过",
        manual_override=0,
        payload_snapshot=snapshot,
    )
    if reason:
        # 拒绝事件独立保存，业务事务随后回滚。
        with transaction() as log:
            insert(log, "ai_audit_log", event)
        raise HTTPException(409 if invalid else 403, reason)
    return insert(db, "ai_audit_log", event)
