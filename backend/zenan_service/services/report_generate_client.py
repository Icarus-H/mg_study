"""M1-06 报告叙述生成通道：调用 Dify 工作流 EX-06_report_generate（blocking 模式）。

规则引擎的匹配结论是唯一裁决；LLM 只基于规则简报生成面向客户/顾问的自然语言叙述
（summary + sections），不改结论、不加承诺。失败时上层回退模板叙述，不阻断报告生成。
输入不包含客户姓名/联系方式，也不包含内部维度、权重、置信度、覆盖度等算法口径。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.zenan_service.config import Settings
from backend.zenan_service.services.dify_workflow_common import (
    call_dify_workflow,
    parse_workflow_json,
)

NARRATIVE_BANNED_TOKENS = (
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


def sanitize_narrative(raw: Any, *, max_sections: int = 6) -> dict[str, Any] | None:
    """清洗 LLM 叙述：summary 一句、sections 若干 {title, content}，过滤禁用词/空项。"""
    if not isinstance(raw, dict):
        return None
    summary = raw.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return None
    summary = summary.strip()
    if len(summary) > 600 or any(tok in summary for tok in NARRATIVE_BANNED_TOKENS):
        return None
    sections: list[dict[str, str]] = []
    for item in raw.get("sections") or []:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        content = item.get("content")
        if not isinstance(title, str) or not isinstance(content, str):
            continue
        title, content = title.strip(), content.strip()
        if not title or not content:
            continue
        if len(title) > 60 or len(content) > 800:
            continue
        if any(tok in title or tok in content for tok in NARRATIVE_BANNED_TOKENS):
            continue
        sections.append({"title": title, "content": content})
        if len(sections) >= max_sections:
            break
    if not sections:
        return None
    return {"summary": summary, "sections": sections}


@dataclass
class ReportGenerateResult:
    mode: str = "mock"
    ok: bool = False
    summary: str = ""
    sections: list[dict[str, str]] = field(default_factory=list)
    error: str | None = None
    error_message: str | None = None
    model: str = ""
    latency_ms: int = 0
    raw_text: str = ""


class MockReportGenerateClient:
    """离线模式：不调用 Dify，由规则简报拼出确定性模板叙述（mode=mock）。"""

    mode = "mock"

    def __init__(self, settings: Settings):
        self.settings = settings

    def generate(
        self,
        *,
        brief: dict[str, Any],
        operator_id: int | str | None = None,
    ) -> ReportGenerateResult:
        summary = str(brief.get("summary_hint") or "").strip() or (
            f"该客户当前对「{brief.get('product_line') or '产品线'}」的研判结论为"
            f"「{brief.get('eligibility_label') or brief.get('eligibility') or '未知'}」。"
        )
        sections: list[dict[str, str]] = []
        tracks = brief.get("matched_tracks") or []
        if tracks:
            names = "、".join(
                str(t.get("track_name") or t.get("name") or "") for t in tracks if t
            )
            if names:
                sections.append({"title": "命中培养通道", "content": names})
        reasons = brief.get("base_reasons") or []
        if reasons:
            sections.append(
                {
                    "title": "推荐依据",
                    "content": "；".join(str(r) for r in reasons if r)[:800],
                }
            )
        questions = brief.get("next_questions") or []
        if questions:
            sections.append(
                {
                    "title": "下一步建议",
                    "content": "；".join(str(q) for q in questions if q)[:800],
                }
            )
        if not sections:
            sections.append({"title": "说明", "content": "暂无更多可展示信息，建议补充画像后再生成。"})
        cleaned = sanitize_narrative({"summary": summary, "sections": sections}) or {
            "summary": summary[:600] or "暂无叙述",
            "sections": [{"title": "说明", "content": "暂无更多可展示信息。"}],
        }
        return ReportGenerateResult(
            mode="mock",
            ok=True,
            summary=cleaned["summary"],
            sections=cleaned["sections"],
            model="mock",
        )


class DifyReportGenerateClient:
    """真实 Dify 工作流 EX-06 调用：失败不抛异常，上层回退模板叙述。"""

    mode = "dify"

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http = http_client

    def generate(
        self,
        *,
        brief: dict[str, Any],
        operator_id: int | str | None = None,
    ) -> ReportGenerateResult:
        result = call_dify_workflow(
            self.settings,
            api_key=self.settings.report_generate_api_key,
            timeout_seconds=self.settings.report_generate_timeout_seconds,
            label="报告叙述生成",
            inputs={"brief": json.dumps(brief, ensure_ascii=False)},
            user=f"zenan-report-generate-{operator_id or 'system'}",
            http_client=self._http,
        )
        if not result.ok:
            return ReportGenerateResult(
                mode="dify",
                error=result.error,
                error_message=result.error_message,
                latency_ms=result.latency_ms,
            )
        parsed, raw_text = parse_workflow_json(
            result.outputs, ("report_json", "narrative_json", "narrative")
        )
        if parsed is None:
            return ReportGenerateResult(
                mode="dify",
                error="invalid_json",
                error_message="Dify 报告叙述工作流输出不是合法 JSON",
                latency_ms=result.latency_ms,
                raw_text=raw_text[:2000],
            )
        cleaned = sanitize_narrative(parsed)
        if cleaned is None:
            return ReportGenerateResult(
                mode="dify",
                error="invalid_output",
                error_message="Dify 报告叙述工作流没有返回可用的叙述",
                latency_ms=result.latency_ms,
                raw_text=raw_text[:2000],
            )
        model = str(result.outputs.get("model") or "")
        return ReportGenerateResult(
            mode="dify",
            ok=True,
            summary=cleaned["summary"],
            sections=cleaned["sections"],
            model=model,
            latency_ms=result.latency_ms,
            raw_text=raw_text[:2000],
        )
