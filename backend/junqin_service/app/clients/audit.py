"""M0-04 写前审计。远端决策或留痕不可用时，中止写入。"""

import json
import logging
import re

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
    try:
        response = httpx.post(
            settings.audit_url, json=event, timeout=4, trust_env=False
        )
        result = response.json()
        if result.get("code") == 4003:
            raise HTTPException(403, "远程审计未通过")
        response.raise_for_status()
        if result["code"] != 0:
            raise ValueError
        data = result["data"]
        if data["audit_status"] == "rejected":
            raise HTTPException(
                403, clean(data.get("audit_reason") or "远程审计未通过")
            )
        if (
            data["audit_status"] != "approved"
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
        remote({**event, "payload": payload})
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
