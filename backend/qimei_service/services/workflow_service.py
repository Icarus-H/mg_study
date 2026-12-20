"""Dify 通用工作流集成：M4-03 投诉摘要 / EX-02 数字档案信息抽取。

只调用 Dify 对外发布的工作流服务接口；不修改对方工作流与业务数据。
任何工作流失败都退回本地安全降级，不阻塞学生对话。
"""
from __future__ import annotations

import json
import logging
import re
import ssl
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

from config import settings
from utils import today

logger = logging.getLogger("qimei.workflow")

COMPLAINT_CATEGORIES = ("签证办理", "院校申请", "生活服务", "其他")
PROFILE_FIELDS_HINT = (
    "gpa,gpa_scale,ielts,toefl,german_level,language_scores,intended_country,"
    "intended_major,intended_degree,education,school,major,timeline,budget,core_demand"
)
# 这些字段属于身份/联系方式或模型概括，不能由对话自动写入学生档案
IGNORED_PROFILE_FIELDS = {
    "name", "phone", "email", "gender", "age", "location", "source_channel",
    "profile_summary", "other",
}


class WorkflowError(RuntimeError):
    """Dify 工作流调用失败或返回不可用。"""


def workflow_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/v1/workflows/run"):
        return base
    if base.endswith("/v1"):
        return base + "/workflows/run"
    return base + "/v1/workflows/run"


def _ssl_context() -> ssl.SSLContext | None:
    if settings.workflow_ssl_verify:
        return None
    # 仅用于本机/内网自签 HTTPS 的 Dify；生产保持 QIMEI_WORKFLOW_SSL_VERIFY=true
    return ssl._create_unverified_context()


def _run_workflow(base_url: str, api_key: str, inputs: dict[str, Any], *, user: str, timeout: float) -> dict[str, Any]:
    url = workflow_url(base_url)
    if not url or not api_key:
        raise WorkflowError("工作流未配置")
    payload = {"inputs": inputs, "response_mode": "blocking", "user": user}
    request = urlrequest.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urlrequest.urlopen(request, timeout=timeout, context=_ssl_context()) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            body = json.loads(raw) if raw else {}
    except urlerror.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        raise WorkflowError(f"Dify HTTP {exc.code}: {detail or exc.reason}") from exc
    except (urlerror.URLError, OSError, ValueError) as exc:
        raise WorkflowError(f"Dify 调用失败: {exc}") from exc
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise WorkflowError("Dify 返回缺少 data")
    status = str(data.get("status") or "")
    if status and status != "succeeded":
        raise WorkflowError(f"Dify 工作流状态 {status}")
    outputs = data.get("outputs")
    if not isinstance(outputs, dict):
        raise WorkflowError("Dify 返回缺少 outputs")
    return outputs


def _mask_contacts(text: str) -> str:
    text = re.sub(r"(?i)([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})",
                  lambda m: m.group(1)[:1] + "***@" + m.group(2), text)
    return re.sub(r"(?<!\d)(1\d{10})(?!\d)", lambda m: m.group(1)[:3] + "****" + m.group(1)[-4:], text)


def _clean_summary(text: str, limit: int = 120) -> str:
    text = _mask_contacts(re.sub(r"\s+", " ", str(text or "")).strip())
    return text[:limit]


def fallback_complaint_summary(content: str) -> dict[str, str]:
    """M4-03 不可用时的本地摘要，仅保留分类与脱敏摘要。"""
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    if any(k in text for k in ("签证", "护照", "递签", "拒签", "面签")):
        category = "签证办理"
    elif any(k in text for k in ("申请", "选校", "院校", "offer", "录取", "文书", "专业")):
        category = "院校申请"
    elif any(k in text for k in ("住宿", "租房", "宿舍", "接机", "生活", "交通", "就医", "看病", "银行")):
        category = "生活服务"
    else:
        category = "其他"
    return {"summary": _clean_summary(text), "category": category}


def summarize_complaint(content: str, *, user: str) -> dict[str, str] | None:
    """调用 M4-03；未配置/失败返回 None，由调用方走本地降级。"""
    if not (settings.m403_enabled and settings.m403_api_key and settings.m403_base_url):
        return None
    try:
        outputs = _run_workflow(
            settings.m403_base_url, settings.m403_api_key,
            {"content": content}, user=user, timeout=settings.m403_timeout,
        )
    except Exception as exc:  # noqa: BLE001 - 工作流不可用不应影响投诉登记
        logger.warning("M4-03 投诉摘要失败，使用本地降级: %s", exc)
        return None
    summary = _clean_summary(outputs.get("summary", ""))
    category = str(outputs.get("category") or "").strip()
    if category not in COMPLAINT_CATEGORIES:
        category = "其他"
    if not summary:
        return None
    return {"summary": summary, "category": category}


def _parse_extraction(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    if not isinstance(raw, dict):
        return None
    fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else raw
    return fields if isinstance(fields, dict) else None


def extract_profile_fields(text: str, *, user: str) -> dict[str, Any] | None:
    """调用 EX-02，返回 fields 字典；未配置/失败返回 None。"""
    if not (settings.ex02_enabled and settings.ex02_api_key and settings.ex02_base_url):
        return None
    try:
        outputs = _run_workflow(
            settings.ex02_base_url, settings.ex02_api_key,
            {"text": text, "fields_hint": PROFILE_FIELDS_HINT},
            user=user, timeout=settings.ex02_timeout,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("EX-02 档案抽取失败: %s", exc)
        return None
    return _parse_extraction(outputs.get("extraction_result"))


def _evidence_ok(item: dict[str, Any], content: str) -> bool:
    confidence = item.get("confidence")
    try:
        if confidence is None or float(confidence) < settings.ex02_min_confidence:
            return False
    except (TypeError, ValueError):
        return False
    quotes = []
    for ev in item.get("evidence") or []:
        if isinstance(ev, dict):
            quote = str(ev.get("quote") or "").strip()
        elif isinstance(ev, str):
            quote = ev.strip()
        else:
            quote = ""
        if quote:
            quotes.append(quote)
    # 必须能在学生原话中逐字核实；模型编造的证据不采用
    return any(quote in content for quote in quotes)


def _field_text(item: Any) -> str:
    if isinstance(item, dict):
        value = item.get("value")
        if value in (None, "", []):
            value = item.get("raw_value")
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value or "").strip()
    if item in (None, "", [], {}):
        return ""
    if isinstance(item, (dict, list)):
        return json.dumps(item, ensure_ascii=False)
    return str(item).strip()


def _raw_text(item: Any) -> str:
    if isinstance(item, dict):
        raw = item.get("raw_value")
        if raw in (None, ""):
            raw = item.get("value")
        if isinstance(raw, (dict, list)):
            return json.dumps(raw, ensure_ascii=False)
        return str(raw or "").strip()
    return _field_text(item)


def _field_value(fields: dict[str, Any], name: str, content: str, *, accepted: dict[str, bool]) -> str:
    item = fields.get(name)
    if not isinstance(item, dict):
        return ""
    if not _evidence_ok(item, content):
        return ""
    accepted[name] = True
    return _field_text(item)


def _language_scores(fields: dict[str, Any], content: str) -> dict[str, str]:
    scores: dict[str, str] = {}
    for name, label in (("ielts", "IELTS"), ("toefl", "TOEFL"), ("german_level", "德语")):
        value = _field_value(fields, name, content, accepted={})
        if value:
            scores[label] = value
    raw = fields.get("language_scores")
    if isinstance(raw, dict) and _evidence_ok(raw, content):
        value = raw.get("value")
        if isinstance(value, dict):
            scores.update({str(k): str(v) for k, v in value.items() if str(v).strip()})
        elif value not in (None, ""):
            scores["其他"] = _field_text(raw)
    return scores


def profile_updates_from_fields(
    fields: dict[str, Any],
    content: str,
    current: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str], list[str]]:
    """把 EX-02 fields 映射为档案字段；返回 (更新字典, 中文标签, 跳过说明)。"""
    current = current or {}
    accepted: dict[str, bool] = {}
    updates: dict[str, Any] = {}
    labels: list[str] = []
    skipped: list[str] = []

    gpa = _field_value(fields, "gpa", content, accepted=accepted)
    gpa_scale = _field_value(fields, "gpa_scale", content, accepted=accepted)
    if gpa:
        if gpa_scale and "/" not in gpa and gpa_scale not in gpa:
            gpa = f"{gpa}/{gpa_scale}"
        updates["gpa"] = gpa[:32]
        labels.append("GPA")

    scores = _language_scores(fields, content)
    if scores:
        merged = current.get("language_scores")
        merged = dict(merged) if isinstance(merged, dict) else {}
        merged.update(scores)
        updates["language_scores"] = merged
        labels.append("语言成绩")

    for name, column, label in (
        ("intended_major", "target_major", "目标专业"),
        ("core_demand", "career_goal", "职业/发展目标"),
    ):
        value = _field_value(fields, name, content, accepted=accepted)
        if value:
            limit = 128 if column == "target_major" else 255
            updates[column] = value[:limit]
            labels.append(label)

    country_item = fields.get("intended_country")
    if isinstance(country_item, dict) and _evidence_ok(country_item, content):
        value = _field_text(country_item)
        raw = _raw_text(country_item)
        if value == "其他" and raw and raw != "其他":
            value = raw
        if value:
            updates["target_country"] = value[:64]
            labels.append("目标国家")

    degree = _field_value(fields, "intended_degree", content, accepted=accepted)
    if degree:
        degree = {"bachelor": "本科", "master": "硕士", "other": "其他"}.get(degree.lower(), degree)

    background_parts = []
    for name, label in (("education", "学历"), ("school", "院校"), ("major", "专业"),
                        ("timeline", "时间线"), ("budget", "预算")):
        value = _field_value(fields, name, content, accepted=accepted)
        if value:
            background_parts.append(f"{label}：{value}")
    if degree:
        background_parts.insert(0, f"意向学位：{degree}")
    if background_parts:
        composed = "；".join(background_parts)
        existing = str(current.get("academic_background") or "").strip()
        if not existing:
            updates["academic_background"] = composed
            labels.append("学术背景")
        elif composed not in existing:
            updates["academic_background"] = f"{existing}\n{composed}"
            labels.append("学术背景")

    # 明确不允许自动入库的 PII 字段不写入档案
    for name in IGNORED_PROFILE_FIELDS:
        item = fields.get(name)
        if isinstance(item, dict) and _field_text(item):
            skipped.append(name)

    if labels:
        notes = f"助手据学生自述（{today().isoformat()}）提取，待本人确认。"
        if skipped:
            notes += f" 未自动写入敏感字段：{','.join(sorted(set(skipped)))}。"
        old_notes = str(current.get("source_notes") or "").strip()
        if notes not in old_notes:
            updates["source_notes"] = (old_notes + "\n" + notes).strip() if old_notes else notes
    return updates, labels, sorted(set(skipped))
