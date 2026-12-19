"""M5-08 看板按需 AI 解读：只把服务端评估后的注册指标交给外部 Dify 工作流。

本服务不模拟模型输出。只有同时配置 DIFY_M5_08_API_URL 与 DIFY_M5_08_API_KEY
才发起请求；未配置时返回明确业务错误。M5-08 通用工作流不由本模块创建/发布。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from config import Settings
from services.dashboard_service import evaluate_dashboard
from services.report_permissions import Actor
from services.report_service import ReportServiceError

CODE_UNAVAILABLE = 4004
CODE_UPSTREAM = 5020


def summary_available(settings: Settings) -> bool:
    return bool((settings.dify_m5_08_api_url or "").strip() and (settings.dify_m5_08_api_key or "").strip())


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def build_summary_inputs(evaluation: dict[str, Any], dashboard_id: int) -> dict[str, str]:
    """将单次看板评估转为外部工作流的字符串入参；不接受自由文本/SQL。"""
    period = evaluation.get("period") or {}
    metrics = evaluation.get("metrics") or []
    facts = {
        "dashboard_id": dashboard_id,
        "report_type": evaluation["dashboard"]["report_type"],
        "report_date": evaluation.get("report_date"),
        "period": period,
        "metrics": [
            {
                "metric_key": metric.get("metric_key"),
                "label": metric.get("label"),
                "value": metric.get("value"),
                "unit": metric.get("unit"),
            }
            for metric in metrics
        ],
    }
    definitions = [
        {
            "metric_key": metric.get("metric_key"),
            "label": metric.get("label"),
            "unit": metric.get("unit"),
            "description": metric.get("description"),
            "formula": metric.get("formula"),
            "source_tables": metric.get("source_tables"),
        }
        for metric in metrics
    ]
    return {
        "dashboard_title": str(evaluation["dashboard"].get("title") or ""),
        "report_type": str(evaluation["dashboard"].get("report_type") or ""),
        "date_range": f"{period.get('start_date', '')}~{period.get('end_date', '')}",
        "sql_stats": _compact(facts),
        "metric_definitions": _compact(definitions),
    }


def _extract_summary(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("Dify 响应缺少 data")
    status = data.get("status")
    if status != "succeeded":
        raise ValueError(f"Dify 工作流状态为 {status or 'unknown'}")
    outputs = data.get("outputs")
    if not isinstance(outputs, dict) or outputs.get("summary_report") in (None, ""):
        raise ValueError("Dify 工作流未返回 summary_report")
    raw = outputs["summary_report"]
    text = raw if isinstance(raw, str) else _compact(raw)
    if not text.strip():
        raise ValueError("Dify summary_report 为空")
    run_id = str(data.get("workflow_run_id") or data.get("id") or "")
    elapsed = data.get("elapsed_time")
    usage = (data.get("metadata") or {}).get("usage") if isinstance(data.get("metadata"), dict) else None
    tokens = data.get("total_tokens")
    if tokens is None and isinstance(usage, dict):
        tokens = usage.get("total_tokens")
    return text.strip(), {
        "workflow_run_id": run_id,
        "elapsed_time": elapsed,
        "total_tokens": tokens,
    }


def _call_dify(settings: Settings, inputs: dict[str, str], actor: Actor) -> dict[str, Any]:
    body = _compact(
        {
            "inputs": inputs,
            "response_mode": "blocking",
            "user": f"junjie-m5-08-{actor.id}",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        settings.dify_m5_08_api_url.strip(),
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {settings.dify_m5_08_api_key.strip()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    timeout = max(1.0, float(settings.dify_m5_08_timeout_seconds))
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - configured URL only
        raw = response.read().decode("utf-8", errors="replace")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Dify 响应不是 JSON 对象")
    if payload.get("code") not in (None, 0, "0"):
        raise ValueError("Dify 返回非零业务码")
    return payload


def generate_dashboard_summary(
    settings: Settings,
    actor: Actor,
    dashboard_id: int,
    report_date: Any = None,
) -> dict[str, Any]:
    # 权限、看板归属、注册指标和日期都先由同一评估入口校验；未授权/
    # 参数非法的调用方不应借配置状态探测上游是否启用。
    evaluation = evaluate_dashboard(settings, actor, dashboard_id, report_date)
    if not summary_available(settings):
        raise ReportServiceError(
            CODE_UNAVAILABLE,
            "AI 解读服务尚未配置，请联系管理员配置 M5-08 通用分析工作流",
            {
                "available": False,
                "required_env": ["DIFY_M5_08_API_URL", "DIFY_M5_08_API_KEY"],
            },
        )
    inputs = build_summary_inputs(evaluation, int(dashboard_id))
    try:
        payload = _call_dify(settings, inputs, actor)
        summary, meta = _extract_summary(payload)
    except urllib.error.HTTPError as exc:
        raise ReportServiceError(
            CODE_UPSTREAM,
            "AI 解读服务调用失败，请稍后重试",
            {"available": True, "upstream_status": exc.code},
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError) as exc:
        raise ReportServiceError(
            CODE_UPSTREAM,
            "AI 解读服务调用失败，请稍后重试",
            {"available": True, "reason": type(exc).__name__},
        ) from exc
    return {
        "available": True,
        "summary": summary,
        "dashboard_id": int(dashboard_id),
        "report_date": evaluation.get("report_date"),
        "period": evaluation.get("period"),
        "triggered_at": datetime.now(ZoneInfo(settings.report_timezone)).isoformat(timespec="seconds"),
        **meta,
    }


__all__ = [
    "CODE_UNAVAILABLE",
    "CODE_UPSTREAM",
    "build_summary_inputs",
    "generate_dashboard_summary",
    "summary_available",
]
