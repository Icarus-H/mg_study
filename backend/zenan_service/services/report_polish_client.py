"""M1-06 推荐理由润色通道：调用 Dify 工作流 EX-05_report_polish（blocking 模式）。

LLM 只负责把规则引擎给出的「规则级推荐理由」改写为面向客户/顾问的可读句子；
输入不包含客户姓名/联系方式，也不包含内部维度、权重、置信度、覆盖度等算法口径；
任何失败由调用方回退为模板理由，不影响报告生成与导出。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.zenan_service.config import Settings
from backend.zenan_service.services.dify_extract_client import parse_llm_json

# 用户可见推荐理由中不允许出现的内部算法口径词（出现时丢弃该句，全部丢弃则回退模板）
REASON_BANNED_TOKENS = (
    "权重",
    "维度",
    "置信度",
    "覆盖度",
    "适配分",
    "fit_score",
    "fit_confidence",
    "coverage",
    "score_model",
    "算法规则",
)


def sanitize_reasons(reasons: Any) -> list[str]:
    """过滤空项/非字符串/超长以及含内部算法口径的句子。"""
    result: list[str] = []
    if not isinstance(reasons, (list, tuple)):
        return result
    for item in reasons:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text or len(text) > 300:
            continue
        if any(token in text for token in REASON_BANNED_TOKENS):
            continue
        if text not in result:
            result.append(text)
        if len(result) >= 6:
            break
    return result


@dataclass
class ReportPolishResult:
    mode: str = "mock"
    ok: bool = False
    reasons: list[str] = field(default_factory=list)
    error: str | None = None
    error_message: str | None = None
    model: str = ""
    latency_ms: int = 0
    raw_text: str = ""


class MockReportPolishClient:
    """离线模式：不调用 Dify，直接返回规则级模板理由（mode=mock）。"""

    mode = "mock"

    def __init__(self, settings: Settings):
        self.settings = settings

    def polish(
        self,
        *,
        product_line: str,
        eligibility: str,
        eligibility_label: str,
        match_label: str,
        match_score: Any,
        base_reasons: list[str],
        matched_tracks: list[dict[str, Any]],
        next_questions: list[str],
        operator_id: int | str | None = None,
    ) -> ReportPolishResult:
        return ReportPolishResult(
            mode="mock",
            ok=True,
            reasons=sanitize_reasons(base_reasons),
            model="mock",
        )


class DifyReportPolishClient:
    """真实 Dify 工作流调用：任何失败都不抛异常，由上层回退模板理由。"""

    mode = "dify"

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http = http_client

    def polish(
        self,
        *,
        product_line: str,
        eligibility: str,
        eligibility_label: str,
        match_label: str,
        match_score: Any,
        base_reasons: list[str],
        matched_tracks: list[dict[str, Any]],
        next_questions: list[str],
        operator_id: int | str | None = None,
    ) -> ReportPolishResult:
        started = time.perf_counter()
        base = self.settings.dify_base_url_normalized
        key = self.settings.report_polish_api_key
        if not base or not key:
            return ReportPolishResult(
                mode="dify",
                error="not_configured",
                error_message="未配置 Dify 报告润色应用地址或 Key（DIFY_API_KEY_ZENAN_REPORT_POLISH）",
            )
        brief = {
            "product_line": product_line,
            "eligibility": eligibility,
            "eligibility_label": eligibility_label,
            "match_label": match_label,
            "match_score": match_score,
            "base_reasons": list(base_reasons),
            "matched_tracks": [
                {
                    "track_name": track.get("track_name") or track.get("name"),
                    "sub_projects": track.get("sub_projects") or [],
                    "reasons": track.get("reasons") or [],
                }
                for track in matched_tracks
            ],
            "next_questions": list(next_questions),
        }
        payload = {
            "inputs": {"brief": json.dumps(brief, ensure_ascii=False)},
            "response_mode": "blocking",
            "user": f"zenan-report-polish-{operator_id or 'system'}",
        }
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        url = f"{base}/workflows/run"
        try:
            if self._http is not None:
                resp = self._http.post(
                    url, json=payload, headers=headers, timeout=self.settings.report_polish_timeout_seconds
                )
            else:
                with httpx.Client(timeout=self.settings.report_polish_timeout_seconds) as client:
                    resp = client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException:
            return self._fail("timeout", "Dify 报告润色工作流调用超时", started)
        except httpx.HTTPError as exc:
            return self._fail("network", f"Dify 报告润色工作流网络异常: {exc}", started)

        latency = int((time.perf_counter() - started) * 1000)
        if resp.status_code != 200:
            return ReportPolishResult(
                mode="dify",
                error=f"http_{resp.status_code}",
                error_message=f"Dify 报告润色工作流返回 HTTP {resp.status_code}: {resp.text[:200]}",
                latency_ms=latency,
            )
        try:
            body = resp.json()
        except ValueError:
            return ReportPolishResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 报告润色工作流返回不是 JSON",
                latency_ms=latency,
            )
        if not isinstance(body, dict):
            return ReportPolishResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 报告润色工作流返回结构异常",
                latency_ms=latency,
            )
        data = body.get("data") or {}
        if not isinstance(data, dict) or data.get("status") != "succeeded":
            err = body.get("message") or (data.get("error") if isinstance(data, dict) else None) or "工作流执行失败"
            return ReportPolishResult(
                mode="dify",
                error="workflow_failed",
                error_message=str(err)[:300],
                latency_ms=latency,
            )
        outputs = data.get("outputs") or {}
        if not isinstance(outputs, dict):
            return ReportPolishResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 报告润色工作流 outputs 结构异常",
                latency_ms=latency,
            )
        raw = outputs.get("reasons")
        if raw is None:
            raw = outputs.get("reasons_json")
        if raw is None:
            return ReportPolishResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 报告润色工作流缺少 reasons 输出",
                latency_ms=latency,
            )
        if isinstance(raw, str):
            parsed = parse_llm_json(raw)
            if parsed is None:
                return ReportPolishResult(
                    mode="dify",
                    error="invalid_json",
                    error_message="Dify 报告润色工作流输出不是合法 JSON",
                    latency_ms=latency,
                    raw_text=raw[:2000],
                )
            raw_text = raw
        elif isinstance(raw, list):
            parsed = {"reasons": raw}
            raw_text = json.dumps(raw, ensure_ascii=False)
        elif isinstance(raw, dict):
            parsed = raw
            raw_text = json.dumps(raw, ensure_ascii=False)
        else:
            return ReportPolishResult(
                mode="dify",
                error="bad_response",
                error_message="Dify 报告润色工作流输出类型异常",
                latency_ms=latency,
            )
        reasons = sanitize_reasons(parsed.get("reasons") if isinstance(parsed, dict) else None)
        if not reasons:
            return ReportPolishResult(
                mode="dify",
                error="invalid_output",
                error_message="Dify 报告润色工作流没有返回可用的推荐理由",
                latency_ms=latency,
                raw_text=raw_text[:2000],
            )
        model = str(outputs.get("model") or parsed.get("model") or "") if isinstance(parsed, dict) else ""
        return ReportPolishResult(
            mode="dify",
            ok=True,
            reasons=reasons,
            model=model,
            latency_ms=latency,
            raw_text=raw_text,
        )

    def _fail(self, code: str, message: str, started: float) -> ReportPolishResult:
        return ReportPolishResult(
            mode="dify",
            error=code,
            error_message=message,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
