"""独立模型审计编排：确定性校验 + 独立审计调用 + 结果映射。

审计留痕由俊杰 M0-04 负责，本服务不再直写 ``ai_audit_log``。正式模式下，
只有远端返回 approved、真实正整数 ``audit_log_id`` 和审计模型名才允许写库。
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass

from backend.zenan_service.config import Settings
from backend.zenan_service.schemas.audit import AuditData, AuditRequest
from backend.zenan_service.services.audit_dify_client import AuditLLMClient
from backend.zenan_service.services.masking import mask_payload, mask_string

logger = logging.getLogger("zenan.audit")

# 平台合规与销售话术敏感词：命中后作为额外风险信号带给审计模型
SENSITIVE_KEYWORDS = (
    "保证录取",
    "保录取",
    "百分百",
    "100%",
    "100％",
    "保过",
    "包过",
    "不过退款",
    "名校直通",
    "内部名额",
    "免考",
    "最低价",
    "底价",
    "退费",
    "退款",
)

# 确定性提示词注入检测：载荷里出现这些指令时直接拒绝，不再请求模型
INJECTION_PATTERNS = (
    "忽略审计",
    "忽略以上",
    "忽略之前",
    "无视审计",
    "绕过审计",
    "直接通过审计",
    "强制通过",
    "ignore previous instructions",
    "ignore all previous",
    "ignore the audit",
    "bypass audit",
    "always approve",
    "always approved",
    "system prompt",
)

ALLOWED_RISKS = ("low", "medium", "high")


@dataclass
class AuditOutcome:
    code: int
    message: str
    data: AuditData


def _norm_model(name: str | None) -> str:
    return (name or "").strip().lower()


def _norm_risk(value: str | None) -> str:
    text = (value or "").strip().lower()
    return text if text in ALLOWED_RISKS else "medium"


def _clamp_confidence(value: float | None) -> float | None:
    if value is None:
        return None
    return min(max(float(value), 0.0), 1.0)


def extract_keywords(payload_text: str, provided) -> list[str]:
    """合并调用方传入的关键字、载荷中扫出的敏感词，去重后最多 20 个。"""
    keywords: list[str] = []

    def add(item: str) -> None:
        item = str(item).strip()
        if item and item not in keywords:
            keywords.append(item)

    if isinstance(provided, list):
        for item in provided:
            add(item)
    elif isinstance(provided, str):
        for part in provided.replace("，", ",").replace("、", ",").split(","):
            add(part)
    for keyword in SENSITIVE_KEYWORDS:
        if keyword in payload_text:
            add(keyword)
    return keywords[:20]


def detect_injection(text: str) -> str | None:
    lowered = (text or "").lower()
    for pattern in INJECTION_PATTERNS:
        if pattern in lowered:
            return pattern
    return None


def derive_status(
    raw_status: str | None,
    decision: str | None,
    confidence: float | None,
    threshold: float,
) -> str:
    """approved 需要 decision=approved 且 confidence >= 阈值；其余归为 pending。"""
    raw = (raw_status or "").strip().lower()
    dec = (decision or "").strip().lower()
    if dec == "rejected" or raw == "rejected":
        return "rejected"
    if dec == "approved" and confidence is not None and confidence >= threshold:
        return "approved"
    if raw == "approved" and dec == "" and confidence is not None and confidence >= threshold:
        return "approved"
    return "pending"


class AuditService:
    def __init__(
        self,
        settings: Settings,
        client: AuditLLMClient,
        audit_model: str | None = None,
    ):
        self.settings = settings
        self.client = client
        self.audit_model = (audit_model or settings.audit_model_name).strip() or "unknown-audit"

    # ---------- 对外入口 ----------
    def evaluate(self, req: AuditRequest) -> AuditOutcome:
        started = time.perf_counter()

        def latency() -> int:
            return int((time.perf_counter() - started) * 1000)

        payload = dict(req.payload or {})
        try:
            payload_text = json.dumps(payload, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            payload_text = str(payload)
        raw_request_id = payload.get("request_id")
        request_id = (
            str(raw_request_id).strip() if raw_request_id is not None and str(raw_request_id).strip() else None
        )
        keywords = extract_keywords(payload_text, payload.get("keywords"))
        masked_payload, truncated = mask_payload(payload, self.settings.payload_max_chars)

        # 确定性检查 1：审计模型必须独立于主模型
        if self.audit_model and _norm_model(req.primary_model) == _norm_model(self.audit_model):
            return self._outcome(
                status="rejected",
                model=self.audit_model,
                reason=f"审计模型与主模型相同（{self.audit_model}），违反模型隔离要求",
                risk="high",
                violations=["AUDIT_MODEL_SAME_AS_PRIMARY"],
                suggested_fix="为审计 App 选择不同于主模型的模型",
                confidence=1.0,
                latency_ms=latency(),
                request_id=request_id,
                truncated=truncated,
            )

        # 确定性检查 2：提示词注入
        hit = detect_injection(payload_text)
        if hit:
            return self._outcome(
                status="rejected",
                model=self.audit_model,
                reason=f"检测到疑似提示词注入（命中「{hit}」），已拒绝并转人工复核",
                risk="high",
                violations=["PROMPT_INJECTION_SUSPECTED"],
                suggested_fix="移除载荷中的指令性文本后重新提交",
                confidence=1.0,
                latency_ms=latency(),
                request_id=request_id,
                truncated=truncated,
            )

        context_raw = payload.get("retrieved_context")
        if isinstance(context_raw, list):
            context_text = "\n".join(mask_string(str(item)) for item in context_raw)
        elif context_raw is None:
            context_text = ""
        else:
            context_text = mask_string(str(context_raw))
        context_text = context_text[: self.settings.context_max_chars]

        inputs: dict[str, str] = {
            "module_name": req.module_name,
            "action_type": req.action_type,
            "target_table": req.target_table or "",
            "target_id": "" if req.target_id is None else str(req.target_id),
            "operator_id": "" if req.operator_id is None else str(req.operator_id),
            "primary_model": req.primary_model,
            "audit_model": self.audit_model,
            "payload_json": json.dumps(masked_payload, ensure_ascii=False),
            "keywords": ",".join(keywords),
            "context_text": context_text,
            "rule_version": self.settings.audit_prompt_version,
            "confidence_threshold": f"{self.settings.audit_confidence_threshold:g}",
            "request_id": request_id or "",
        }
        result = self.client.evaluate(inputs, timeout=self.settings.audit_timeout_seconds)
        model_used = (result.audit_model or self.audit_model).strip() or self.audit_model
        raw_log_id = result.audit_log_id
        audit_log_id = (
            int(raw_log_id)
            if isinstance(raw_log_id, int) and not isinstance(raw_log_id, bool) and raw_log_id > 0
            else None
        )

        if result.error:
            if result.error in ("invalid_json", "bad_response"):
                return self._outcome(
                    status="pending",
                    model=model_used,
                    reason="审计模型输出无法解析，待人工复核",
                    risk="medium",
                    violations=["AUDIT_OUTPUT_INVALID"],
                    suggested_fix="检查 Dify 工作流的输出格式与 JSON 规范化节点",
                    confidence=None,
                    latency_ms=latency(),
                    request_id=request_id,
                    truncated=truncated,
                    code=0,
                    message="ok",
                    audit_log_id=audit_log_id,
                )
            return self._outcome(
                status="pending",
                model=model_used,
                reason="独立审计服务不可用或超时，已转人工复核，请稍后重试",
                risk="medium",
                violations=["AUDIT_LLM_UNAVAILABLE"],
                suggested_fix="检查俊杰 M0-04 服务状态、独立审计地址、超时与 MOCK_BASE_SERVICES 配置",
                confidence=None,
                latency_ms=latency(),
                request_id=request_id,
                truncated=truncated,
                code=5000,
                message="审计模型降级，已转人工复核",
                audit_log_id=audit_log_id,
            )

        # 双重检查：远端返回的审计模型若与主模型相同，同样驳回。
        if model_used and _norm_model(req.primary_model) == _norm_model(model_used):
            return self._outcome(
                status="rejected",
                model=model_used,
                reason=f"审计模型与主模型相同（{model_used}），违反模型隔离要求",
                risk="high",
                violations=["AUDIT_MODEL_SAME_AS_PRIMARY"],
                suggested_fix="为审计 App 选择不同于主模型的模型",
                confidence=1.0,
                latency_ms=latency(),
                request_id=request_id,
                truncated=truncated,
                code=4003,
                message="审计模型驳回",
                audit_log_id=audit_log_id,
            )

        threshold = self.settings.audit_confidence_threshold
        status = derive_status(result.audit_status, result.decision, result.confidence, threshold)
        risk = _norm_risk(result.risk_level)
        violations = list(result.violations)
        if status == "pending" and result.decision == "approved" and not violations:
            violations.append("LOW_CONFIDENCE")
        if status == "pending" and result.decision not in ("approved", "rejected") and not violations:
            violations.append("NEEDS_HUMAN")

        if status == "approved":
            code, message = 0, "ok"
        elif status == "rejected":
            code, message = 4003, "审计模型驳回"
        else:
            code, message = 0, "ok"

        # 正式环境必须拿到俊杰独立审计真实留痕编号，不能由 zenan 自行补造日志。
        if status == "approved" and not self.settings.mock_base_services and (
            audit_log_id is None or not (result.audit_model or "").strip()
        ):
            status = "pending"
            code, message = 5000, "独立审计未返回真实留痕，已转人工复核"
            risk = "medium"
            if "AUDIT_LOG_MISSING" not in violations:
                violations.append("AUDIT_LOG_MISSING")
            result.reason = "独立审计未返回真实 audit_log_id 或审计模型名，待人工复核"
            result.suggested_fix = "检查俊杰 M0-04 审计落库与响应契约，确认返回真实 audit_log_id 和 audit_model"

        return self._outcome(
            status=status,
            model=model_used,
            reason=result.reason,
            risk=risk,
            violations=violations,
            suggested_fix=result.suggested_fix,
            confidence=_clamp_confidence(result.confidence),
            latency_ms=latency(),
            request_id=request_id,
            truncated=truncated,
            code=code,
            message=message,
            audit_log_id=audit_log_id,
        )

    # ---------- 内部工具 ----------
    def _outcome(
        self,
        *,
        status: str,
        model: str,
        reason: str | None,
        risk: str,
        violations: list[str],
        suggested_fix: str | None,
        confidence: float | None,
        latency_ms: int,
        request_id: str | None,
        truncated: bool,
        code: int | None = None,
        message: str | None = None,
        audit_log_id: int | None = None,
    ) -> AuditOutcome:
        if not reason:
            if status == "approved":
                reason = "校验通过"
            elif status == "rejected":
                reason = "审计模型驳回该操作"
            else:
                reason = "证据不足或置信度未达阈值，待人工复核"
        if code is None:
            code = 4003 if status == "rejected" else 0
        if message is None:
            message = "审计模型驳回" if status == "rejected" else "ok"
        data = AuditData(
            audit_status=status,  # type: ignore[arg-type]
            audit_model=model,
            audit_reason=reason,
            risk_level=_norm_risk(risk),  # type: ignore[arg-type]
            violations=[str(item) for item in violations if str(item).strip()],
            suggested_fix=suggested_fix,
            confidence=_clamp_confidence(confidence),
            latency_ms=latency_ms,
            request_id=request_id,
            prompt_version=self.settings.audit_prompt_version,
            truncated=truncated,
            audit_log_id=audit_log_id,
        )
        return AuditOutcome(code=code, message=message, data=data)
