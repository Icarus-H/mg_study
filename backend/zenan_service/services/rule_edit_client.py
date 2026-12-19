"""M1-05 自然语言规则修改通道：调用 Dify 工作流 EX-04_rule_edit（blocking 模式）。

LLM 只负责把“人工复核时提出的自然语言修改意见”转换成结构化 rule_content 草案；
草案不会直接写库，必须再经过 M3-12 写操作网关（profile.rule.update）preview → confirm → 审计。
"""
from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.zenan_service.config import Settings
from backend.zenan_service.services.dify_extract_client import parse_llm_json


@dataclass
class RuleEditResult:
    mode: str = "mock"
    ok: bool = False
    proposed_rule_content: dict[str, Any] | None = None
    summary: str = ""
    error: str | None = None
    error_message: str | None = None
    model: str = ""
    latency_ms: int = 0
    raw_text: str = ""
    warnings: list[str] = field(default_factory=list)


def _bump_patch_version(version: Any) -> str:
    text = str(version or "").strip()
    parts = text.split(".") if text else []
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        return f"{parts[0]}.{parts[1]}.{int(parts[2]) + 1}"
    if text:
        return f"{text}.1"
    return "0.0.1"


class MockRuleEditClient:
    """离线模式：不调用 Dify，不做语义修改，只返回可校验的草案框架。

    测试或本地结构化修改可通过 proposed_rule_content 直接传入草案（服务层负责校验）。
    """

    mode = "mock"

    def __init__(self, settings: Settings):
        self.settings = settings

    def draft(
        self,
        *,
        rule_content: dict[str, Any],
        match_prompt: str | None,
        instruction: str,
        product_line: str,
        operator_id: int | str | None = None,
        proposed_rule_content: dict[str, Any] | None = None,
    ) -> RuleEditResult:
        content = copy.deepcopy(proposed_rule_content if proposed_rule_content is not None else rule_content)
        if proposed_rule_content is None:
            content["rule_version"] = _bump_patch_version(rule_content.get("rule_version"))
            summary = (
                f"[mock] 未调用 Dify，规则未做语义修改，仅把版本提升为 {content['rule_version']}；"
                "如需按自然语言修改规则，请配置 Dify 规则修改应用或在请求中直接提交 proposed_rule_content"
            )
        else:
            content["rule_version"] = str(content.get("rule_version") or _bump_patch_version(rule_content.get("rule_version")))
            summary = f"按人工意见修改规则：{instruction[:200]}"
        return RuleEditResult(
            mode="mock",
            ok=True,
            proposed_rule_content=content,
            summary=summary,
            warnings=["mock 模式未调用 LLM 做语义修改"],
        )


class DifyRuleEditClient:
    """真实 Dify 工作流调用：任何失败都不抛异常，由上层给出可读错误。"""

    mode = "dify"

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http = http_client

    def draft(
        self,
        *,
        rule_content: dict[str, Any],
        match_prompt: str | None,
        instruction: str,
        product_line: str,
        operator_id: int | str | None = None,
        proposed_rule_content: dict[str, Any] | None = None,
    ) -> RuleEditResult:
        if proposed_rule_content is not None:
            # 结构化草案已给出，不再让 LLM 改写；由服务层校验后走写操作网关
            content = copy.deepcopy(proposed_rule_content)
            content["rule_version"] = str(
                content.get("rule_version") or _bump_patch_version(rule_content.get("rule_version"))
            )
            return RuleEditResult(
                mode="dify",
                ok=True,
                proposed_rule_content=content,
                summary=f"按人工意见修改规则：{instruction[:200]}",
            )
        started = time.perf_counter()
        base = self.settings.dify_base_url_normalized
        key = self.settings.rule_edit_api_key
        if not base or not key:
            return RuleEditResult(
                mode="dify",
                error="not_configured",
                error_message="未配置 Dify 规则修改应用地址或 Key（DIFY_API_KEY_ZENAN_RULE_EDIT）",
            )
        payload = {
            "inputs": {
                "instruction": instruction,
                "rule_json": json.dumps(rule_content, ensure_ascii=False),
                "match_prompt": match_prompt or "",
                "product_line": product_line,
            },
            "response_mode": "blocking",
            "user": f"zenan-rule-edit-{operator_id or 'system'}",
        }
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        url = f"{base}/workflows/run"
        try:
            if self._http is not None:
                resp = self._http.post(
                    url, json=payload, headers=headers, timeout=self.settings.rule_edit_timeout_seconds
                )
            else:
                with httpx.Client(timeout=self.settings.rule_edit_timeout_seconds) as client:
                    resp = client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException:
            return self._fail("timeout", "Dify 规则修改工作流调用超时", started)
        except httpx.HTTPError as exc:
            return self._fail("network", f"Dify 规则修改工作流网络异常: {exc}", started)

        latency = int((time.perf_counter() - started) * 1000)
        if resp.status_code != 200:
            return RuleEditResult(
                mode="dify",
                error=f"http_{resp.status_code}",
                error_message=f"Dify 规则修改工作流返回 HTTP {resp.status_code}: {resp.text[:200]}",
                latency_ms=latency,
            )
        try:
            body = resp.json()
        except ValueError:
            return RuleEditResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 规则修改工作流返回不是 JSON",
                latency_ms=latency,
            )
        if not isinstance(body, dict):
            return RuleEditResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 规则修改工作流返回结构异常",
                latency_ms=latency,
            )
        data = body.get("data") or {}
        if not isinstance(data, dict) or data.get("status") != "succeeded":
            err = body.get("message") or (data.get("error") if isinstance(data, dict) else None) or "工作流执行失败"
            return RuleEditResult(
                mode="dify",
                error="workflow_failed",
                error_message=str(err)[:300],
                latency_ms=latency,
            )
        outputs = data.get("outputs") or {}
        if not isinstance(outputs, dict):
            return RuleEditResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 规则修改工作流 outputs 结构异常",
                latency_ms=latency,
            )
        raw = outputs.get("edited_rule")
        if raw is None:
            raw = outputs.get("rule_content", outputs.get("result"))
        if raw is None:
            return RuleEditResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 规则修改工作流缺少 edited_rule 输出",
                latency_ms=latency,
            )
        if isinstance(raw, str):
            parsed = parse_llm_json(raw)
            if parsed is None:
                return RuleEditResult(
                    mode="dify",
                    error="invalid_json",
                    error_message="Dify 规则修改工作流输出不是合法 JSON",
                    latency_ms=latency,
                    raw_text=raw[:2000],
                )
            raw_text = raw
        elif isinstance(raw, dict):
            parsed = raw
            raw_text = json.dumps(raw, ensure_ascii=False)
        else:
            return RuleEditResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 规则修改工作流输出类型异常",
                latency_ms=latency,
            )
        content = parsed.get("rule_content") if isinstance(parsed.get("rule_content"), dict) else parsed
        if not isinstance(content, dict) or not content:
            return RuleEditResult(
                mode="dify",
                error="invalid_output",
                error_message="Dify 规则修改工作流没有返回可用的规则 JSON（可能输出为空或被截断）",
                latency_ms=latency,
                raw_text=raw_text[:2000],
            )
        summary = str(outputs.get("summary") or parsed.get("summary") or "")
        model = str(outputs.get("model") or "")
        return RuleEditResult(
            mode="dify",
            ok=True,
            proposed_rule_content=content,
            summary=summary or f"按自然语言修改规则：{instruction[:200]}",
            model=model,
            latency_ms=latency,
            raw_text=raw_text,
        )

    def _fail(self, code: str, message: str, started: float) -> RuleEditResult:
        return RuleEditResult(
            mode="dify",
            error=code,
            error_message=message,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
