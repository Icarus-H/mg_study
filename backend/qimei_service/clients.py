"""跨组服务客户端：俊杰审计 / 吕清 LLM / 文浩通知 / 泽南 CRM 线索。

约定（见 docs/TEAM_DEV_GUIDE.md）：
- 审计 POST /api/junjie/audit/check
- LLM  POST /api/lvqing/llm/invoke
- 通知 POST /api/wenhao/notify/send
- 仅当 MOCK_BASE_SERVICES=true 时模拟审计、通知；真实回包异常不自动放行，
  Mock 调用会打印 [MOCK] 日志以便演示确认。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from config import settings
from services.assistant_policy import local_only, public_prompt
from exceptions import ApiError
from models import StudentNotifyOutbox

logger = logging.getLogger("qimei.clients")


def _mock_log(service: str, action: str, payload: dict[str, Any]) -> None:
    logger.warning("[MOCK] %s %s %s", service, action, payload)


def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    req = urlrequest.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    if settings.wenhao_notify_key and url == settings.wenhao_base_url.rstrip("/") + "/api/wenhao/notify/send":
        endpoint = urlsplit(url)
        if (endpoint.username is not None or endpoint.password is not None or not endpoint.hostname
                or endpoint.query or endpoint.fragment or endpoint.scheme not in ("http", "https")
                or (endpoint.scheme == "http" and endpoint.hostname not in ("localhost", "127.0.0.1", "::1"))):
            raise ValueError("通知凭据只允许用于本机或 HTTPS 通知地址")
        req.add_unredirected_header("X-Service-Key", settings.wenhao_notify_key)
    try:
        with urlrequest.urlopen(req, timeout=settings.http_timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urlerror.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError(f"HTTP {exc.code}: {detail or exc.reason}") from exc
    except urlerror.URLError as exc:
        raise RuntimeError(f"无法连接 {url}: {exc.reason}") from exc


# ------------------------------------------------------------
# 审计
# ------------------------------------------------------------
def _receipt(result: Any, *, expected_code: int = 0) -> dict[str, Any]:
    # bool 是 int 的子类，不能让 false 冒充业务码 0。
    if not isinstance(result, dict) or type(result.get("code")) is not int or result["code"] != expected_code:
        raise ValueError("业务码无效")
    data = result.get("data")
    if not isinstance(data, dict) or not data or result.get("success", True) is not True:
        raise ValueError("回执无效")
    # 对端可在降级时同时给出 code=0、业务编号和模拟成功标记。
    for part in (result, data):
        if any(part.get(flag, False) is not False for flag in ("mock", "is_mock", "degraded")):
            raise ValueError("模拟或降级回执")
        if any(str(part.get(key, "")).strip().lower() == "mock" for key in ("source", "audit_source")):
            raise ValueError("模拟来源")
    return data


def _valid_id(value: Any) -> bool:
    return type(value) is int and 0 < value < 2**63


class AuditError(ApiError):
    """调用方可据此保留紧急求助入口，不能绕过审计写库。"""


class AuditPending(AuditError):
    """人工复核尚无放行结论。"""


def audit_check(
    operator_id: int | str,
    target_table: str,
    primary_model: str,
    payload: dict[str, Any] | str,
    *,
    action_type: str = "db_write",
    module_name: str = "qimei",
) -> dict[str, Any]:
    body = {
        "module_name": module_name,
        "operator_id": operator_id,
        "action_type": action_type,
        "target_table": target_table,
        "primary_model": primary_model,
        "payload": payload,
    }
    if settings.mock_base_services:
        _mock_log("junjie", "audit/check", {"action": action_type, "table": target_table})
        return {
            "audit_status": "approved",
            "audit_model": "mock-audit",
            "audit_reason": "[MOCK] 本地演示自动通过",
            "audit_log_id": None,
        }
    if operator_id == "system":
        value = settings.audit_system_operator_id
        if not (value.isascii() and value.isdecimal() and len(value) <= 19 and _valid_id(int(value))):
            logger.error("定时审计缺少有效的 QIMEI_AUDIT_SYSTEM_OPERATOR_ID")
            raise AuditError("定时任务未配置有效审计账号，写入已拦截", code=5000, http_status=503)
        body["operator_id"] = int(value)
    try:
        result = _post_json(
            settings.junjie_base_url.rstrip("/") + "/api/junjie/audit/check", body
        )
        if isinstance(result, dict) and result.get("code") == 4003:
            denial = _receipt(result, expected_code=4003)
            if denial.get("audit_status") == "pending" and _valid_id(denial.get("audit_log_id")):
                return {"audit_status": "pending"}
            if denial.get("audit_status") == "rejected":
                return {"audit_status": "rejected", "audit_reason": "操作未通过审计校验"}
            raise ValueError("审计未放行")
        data = _receipt(result)
        status = data.get("audit_status")
        if status == "rejected":
            return {"audit_status": status, "audit_reason": "操作未通过审计校验"}
        if (status != "approved" or data.get("success", True) is not True
                or not _valid_id(data.get("audit_log_id"))):
            raise ValueError("缺少明确审计通过凭据")
        return {key: data.get(key) for key in ("audit_status", "audit_model", "audit_reason", "audit_log_id")}
    except Exception as exc:
        logger.warning("审计未获有效回执，已阻止写入 (%s)", type(exc).__name__)
        raise AuditError("审计服务暂不可用，写入已拦截", code=5000, http_status=503) from exc


def audit_write_or_raise(
    operator_id: int | str,
    target_table: str,
    primary_model: str,
    payload: dict[str, Any] | str,
    *,
    action_type: str = "db_write",
) -> dict[str, Any]:
    res = audit_check(operator_id, target_table, primary_model, payload, action_type=action_type)
    if res.get("audit_status") == "pending":
        raise AuditPending("审计待人工复核，写入已拦截", code=4003, http_status=403)
    if res.get("audit_status") != "approved":
        raise AuditError(
            res.get("audit_reason") or "操作未通过审计校验",
            code=4003,
            http_status=403,
        )
    return res


# ------------------------------------------------------------
# LLM 调用（用于心理疏导话术、学业建议、增值话术等）
# ------------------------------------------------------------
def llm_invoke(
    scene: str,
    prompt: str,
    *,
    fallback_text: str = "",
    messages: list[dict[str, str]] | None = None,
    allow_fallback: bool = True,
) -> dict[str, Any]:
    body = {
        "scene": scene,
        "prompt": prompt,
        "messages": messages or [],
        "allow_fallback": allow_fallback,
    }
    # 业务场景均使用调用方提供的本地规则，禁止通用模型改判。
    if settings.mock_base_services or scene != "public_study" or not settings.public_model_enabled or not public_prompt(prompt):
        _mock_log("lvqing", "llm/invoke", {"scene": scene})
        return {"reply": fallback_text, "model_used": "mock-rule", "is_fallback": True}
    try:
        body.update(prompt=public_prompt(prompt), messages=[])
        result = _post_json(
            settings.lvqing_base_url.rstrip("/") + "/api/lvqing/llm/invoke", body
        )
        data = _receipt(result)
        reply = data.get("reply")
        if (isinstance(reply, str) and reply.strip() and data.get("success", True) is True
                and type(data.get("is_fallback", False)) is bool):
            return {
                "reply": reply,
                "model_used": data.get("model_used", "lvqing"),
                "is_fallback": data.get("is_fallback", False),
            }
        raise ValueError("LLM 未返回有效文本")
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM 服务不可用 (%s)", type(exc).__name__)
        if allow_fallback:
            return {"reply": fallback_text, "model_used": "local-rule", "is_fallback": True}
        raise ApiError("AI 服务暂不可用，请稍后再试", code=5000, http_status=503) from exc


# ------------------------------------------------------------
# DeepSeek-V4.1-Flash 兜底模型（OpenAI 兼容 /chat/completions）
# ------------------------------------------------------------
_OUTBOUND_PII_PATTERNS = (
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d(?:[-\s]?\d){8}(?!\d)"),
    re.compile(r"(?<!\d)\d{6}(?:[-\s]?\d){11}(?:[-\s]?[\dXx])(?!\d)"),
    re.compile(r"(?<!\d)(?:\d[-\s]?){15,18}\d(?!\d)"),
    re.compile(r"(?<![A-Za-z0-9])[EeGgDdSsPp]\d{7,8}(?![A-Za-z0-9])"),
    re.compile(r"(?<!\d)\d{11,}(?!\d)"),
)


def _sanitize_external_text(text: Any, limit: int) -> str:
    """发往外部模型前的最后一道脱敏：去除控制字符与常见 PII，并限制长度。"""
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(text or ""))
    for pattern in _OUTBOUND_PII_PATTERNS:
        cleaned = pattern.sub("[已脱敏]", cleaned)
    cleaned = cleaned.strip()
    return cleaned[: max(0, int(limit or 0))]


def deepseek_chat(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    max_tokens: int | None = None,
    temperature: float = 0.6,
    trusted_context: bool = False,
    private_query: bool = False,
) -> dict[str, Any]:
    """调用 DeepSeek 对话接口。

    仅用于学生提问经业务数据库/知识库无法回答、且与常见问题不相关时的兜底回答。
    未启用、未配置 API Key 或调用失败时返回 ok=False，由调用方降级为原有规则/模板回复。

    trusted_context/private_query 只能由内部兜底编排显式传入，并且都要求
    settings.memory_external_enabled=true（隐私策略批准后的受控路径）：
    - trusted_context：允许发送经 memory_service 脱敏装配的系统背景资料；
    - private_query：允许发送非公共白名单的学生兜底问题（同样先脱敏）。
    未传这两个参数时保持旧的公共问法白名单边界。
    """
    model_name = model or settings.deepseek_model
    last = messages[-1] if messages and messages[-1].get("role") == "user" else None
    raw_user = str(last.get("content") or "") if last else ""
    public = public_prompt(raw_user)
    prompt: str | None = None
    if public:
        prompt = public
    elif private_query and settings.memory_external_enabled and not local_only(raw_user):
        prompt = _sanitize_external_text(raw_user, 2000)
    if settings.mock_base_services or not settings.public_model_enabled or not prompt or not settings.deepseek_enabled:
        return {"ok": False, "reply": "", "model": model_name, "error": "disabled"}
    api_key = (settings.deepseek_api_key or "").strip()
    if not api_key:
        logger.warning("DeepSeek API Key 未配置，跳过兜底模型调用")
        return {"ok": False, "reply": "", "model": model_name, "error": "no_api_key"}
    url = settings.deepseek_api_url.strip()
    if not url:
        return {"ok": False, "reply": "", "model": model_name, "error": "no_api_url"}
    outbound: list[dict[str, str]] = []
    if trusted_context and settings.memory_external_enabled:
        for item in messages[:-1]:
            if item.get("role") == "system":
                text = _sanitize_external_text(item.get("content"), settings.memory_external_max_chars)
                if text:
                    outbound.append({"role": "system", "content": text})
    outbound.append({"role": "user", "content": prompt})
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": outbound,
        "temperature": temperature,
        "max_tokens": max_tokens or settings.deepseek_max_tokens,
        "stream": False,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urlrequest.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urlrequest.urlopen(req, timeout=settings.deepseek_timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        result = json.loads(raw) if raw else {}
        choices = result.get("choices") or []
        content = ""
        if choices:
            message = choices[0].get("message") or {}
            raw_content = message.get("content")
            if isinstance(raw_content, str):
                content = raw_content.strip()
        if not content:
            raise ValueError("DeepSeek 返回为空")
        return {
            "ok": True,
            "reply": content,
            "model": result.get("model") or model_name,
            "usage": result.get("usage") or {},
        }
    except Exception as exc:
        logger.warning("公开问答未取得结果 (%s)", type(exc).__name__)
        return {"ok": False, "reply": "", "model": model_name, "error": type(exc).__name__}


# ------------------------------------------------------------
# 通知（文浩）
# ------------------------------------------------------------
def _record_outbox(
    db: Session,
    *,
    user_id: int,
    notification_type: str,
    title: str,
    content: str,
    target_url: str | None,
    channels: list[str] | None,
    related_type: str | None,
    related_id: int | None,
    status: str,
    is_mock: bool,
    response: str | None,
) -> StudentNotifyOutbox:
    row = StudentNotifyOutbox(
        user_id=user_id,
        notification_type=notification_type,
        title=title[:255],
        content=content,
        target_url=target_url,
        channels=channels or ["system"],
        related_type=related_type,
        related_id=related_id,
        status=status,
        is_mock=1 if is_mock else 0,
        response=response,
    )
    db.add(row)
    db.flush()  # 由业务调用方提交，禁止连带提交尚未审计的变更。
    return row


def _notification_status(data: dict[str, Any]) -> str:
    """中心受理只说明已接管渠道重试，不能推断发送成功。"""
    status = data.get("send_status")
    accepted = data.get("accepted")
    if "accepted" in data and type(accepted) is not bool:
        return "unknown"
    if "log_id" in data and data["log_id"] is not None and not _valid_id(data["log_id"]):
        return "unknown"
    if status in ("not_accepted", "failed") and (status == "not_accepted" or accepted is False):
        if accepted is True or data.get("log_id") is not None or data.get("success") is True:
            return "unknown"
        return "not_accepted"
    if accepted is False:
        return "unknown"
    if status == "failed":
        return "failed"
    if not _valid_id(data.get("log_id")) or data.get("success", True) is not True:
        return "unknown"
    if status == "accepted":
        return "accepted"
    count = data.get("retry_count")
    if status == "sent" and type(count) is int and count >= 0:
        return "sent"
    return "unknown"


def notify_send(
    db: Session,
    *,
    user_id: int,
    notification_type: str,
    title: str,
    content: str,
    target_url: str | None = None,
    channels: list[str] | None = None,
    related_type: str | None = None,
    related_id: int | None = None,
    track_acceptance: bool = False,
    urgent: bool = False,
) -> dict[str, Any]:
    from services.student_events import link
    target_url = link(db, target_url, related_type, notification_type, related_id)
    channels = channels or ["system"]
    body = {
        "user_id": user_id,
        "notification_type": notification_type,
        "title": title,
        "content": content,
        "target_url": target_url,
        "channels": channels,
        "related_type": related_type,
        "related_id": related_id,
    }
    mock = settings.mock_base_services
    status, retries, log_id = "unknown", 0, None
    if mock:
        _mock_log("wenhao", "notify/send", {"type": notification_type})
        status = "sent"
    else:
        try:
            # 通知中心仅接受站内路径。原始定位参数留在本模块，跨服务按关联类型和编号定位。
            target = (target_url or "/qimei/").partition("?")[0]
            if not re.fullmatch(r"/[a-zA-Z0-9_/-]*(?:#[a-zA-Z0-9_/-]+)?", target) or "//" in target:
                target = "/qimei/"
            request_body = {**body, "target_url": target}
            if urgent:
                request_body["priority"] = "urgent"
                request_body["notification_type"] = "psych_alert"
            elif notification_type == "refund_alert":
                request_body["priority"] = "high"
            if related_type == "student_human_handover" and related_id:
                request_body["idempotency_key"] = f"qimei:{notification_type}:{related_id}:{user_id}"
            data = _receipt(_post_json(settings.wenhao_base_url.rstrip("/") + "/api/wenhao/notify/send", request_body))
            if "deliveries" in data:
                deliveries = data["deliveries"]
                if (not isinstance(deliveries, list) or len(deliveries) != len(set(channels))
                        or not all(isinstance(d, dict) and d.get("mock") is False
                                   and _valid_id(d.get("log_id")) and d.get("send_status") == data.get("send_status")
                                   for d in deliveries)
                        or {d.get("channel") for d in deliveries} != set(channels)
                        or data.get("log_id") != deliveries[0]["log_id"]):
                    raise ValueError("通知中心渠道回执不一致")
                if data.get("send_status") == "pending":
                    data = {**data, "send_status": "accepted"}
            count = data.get("retry_count")
            status = _notification_status(data)
            if not track_acceptance:
                # 保留非 C2 调用方约定的三态。
                if status == "accepted":
                    status = "unknown"
                elif status == "not_accepted":
                    status = "failed"
            if type(count) is int and count >= 0:
                retries = count
            if _valid_id(data.get("log_id")):
                log_id = data["log_id"]
        except Exception as exc:
            # 通知中心在入队前校验服务凭据。仅明确的本接口 401 能判为未受理。
            cause = exc.__cause__
            if ((urgent or notification_type == "refund_alert") and track_acceptance
                    and isinstance(cause, urlerror.HTTPError)
                    and cause.code == 401
                    and cause.filename == settings.wenhao_base_url.rstrip("/") + "/api/wenhao/notify/send"):
                status = "not_accepted"
                logger.warning("站内通知未受理，请核对通知服务凭据")
            else:
                logger.warning("通知结果待核实 (%s)", type(exc).__name__)

    if status == "sent" and not mock:
        # 仅复用同一中心回执，不能把另一接收人/业务对象的回执算入本次。
        previous = db.scalar(select(StudentNotifyOutbox).where(
            StudentNotifyOutbox.is_mock == 0, StudentNotifyOutbox.status == "sent",
            StudentNotifyOutbox.response.like(f'{{"log_id": {log_id},%'),
        ))
        if previous is not None:
            if not track_acceptance and all(getattr(previous, k) == v for k, v in body.items()):
                return {"send_status": "sent", "log_id": log_id, "retry_count": retries,
                        "outbox_id": previous.id, "duplicate": True, "is_mock": False}
            status = "unknown"
    receipt = {"log_id": log_id, "send_status": status, "retry_count": retries, "is_mock": mock}
    row = _record_outbox(db, **body, status=status, is_mock=mock,
                         response="[MOCK] 本地已记录，未真实发送" if mock else json.dumps(receipt))
    return {**receipt, "outbox_id": row.id}


# ------------------------------------------------------------
# 泽南 CRM 线索推送（等待 zenan 提供 API，未提供前不真正写入 crm_lead）
# ------------------------------------------------------------
def push_lead_to_zenan(lead_payload: dict[str, Any]) -> dict[str, Any]:
    path = settings.zenan_lead_push_path or "/api/zenan/crm/lead"
    base = settings.zenan_base_url.rstrip("/")
    if settings.mock_base_services:
        _mock_log("zenan", "crm/lead/push", {"note": "Mock 模式，等待 zenan 提供接口"})
        return {
            "success": False,
            "status": "waiting_api",
            "zenan_lead_id": None,
            "message": "zenan CRM 线索接口尚未提供（Mock 模式），线索已保留在齐镁本地台账，待接口提供后推送。",
        }
    if not base:
        _mock_log("zenan", "crm/lead/push", {"note": "未配置 ZENAN_BASE_URL"})
        return {
            "success": False,
            "status": "waiting_api",
            "zenan_lead_id": None,
            "message": "zenan CRM 线索接口尚未提供/未配置，线索已保留在齐镁本地台账，待接口提供后推送。",
        }
    try:
        result = _post_json(base + path, lead_payload)
        data = _receipt(result)
        if data.get("success") is False:
            return {"success": False, "status": "push_failed", "zenan_lead_id": None,
                    "message": "CRM 未接受线索，已保留待处理。"}
        lead_id = data.get("lead_id")
        if "local_lead_id" in data and (not _valid_id(data["local_lead_id"])
                                        or data["local_lead_id"] != lead_payload.get("local_lead_id")):
            raise ValueError("CRM 回执对象不匹配")
        if (data.get("success") is not True or not _valid_id(lead_id)
                or data.get("status", "pushed") not in ("pushed", "success")):
            raise ValueError("CRM 回执不完整或冲突")
        return {"success": True, "status": "pushed", "zenan_lead_id": lead_id, "message": "已推送"}
    except Exception as exc:
        logger.warning("CRM 未确认接收 (%s)", type(exc).__name__)
        return {"success": False, "status": "push_unknown", "zenan_lead_id": None,
                "message": "CRM 结果待核实，线索已保留，请先核对再处理。"}
