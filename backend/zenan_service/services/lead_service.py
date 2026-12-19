"""M3-01/M3-02/M3-03 意向客户服务：录入预览、查重提醒、查询、详情与状态历史。

设计要点：
- 录入预览只读：文本/语音 → 字段抽取（复用 M1-02 ExtractionService / Dify ASR）→ 字段映射、
  必填校验、查重提醒、建议参数；真正写入必须走 M3-12 写操作网关
  ``POST /api/zenan/write-ops/preview``（action_id=``crm.lead.create``）→ 确认 → 审计 → 执行。
- 查询按角色限制可见范围：admin/manager 全部；team_leader 同部门；employee 仅自己负责的线索。
- 状态历史来自 write_operation_log 的已执行记录（操作人、时间、原因、前后状态）。
- 输出中的手机号/邮箱由全局脱敏中间件统一掩码。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.zenan_service.config import Settings
from backend.zenan_service.db import Database
from backend.zenan_service.errors import (
    NotFoundError,
    PermissionDenied,
    ValidationFailed,
    WriteOpsError,
)
from backend.zenan_service.models import (
    CrmFollowUp,
    CrmLead,
    CustomerProfile,
    CustomerReport,
    SysUser,
    WriteOperationLog,
)
from backend.zenan_service.services.asr_client import AsrError, DifyAsrClient
from backend.zenan_service.services.crm_actions import (
    LEAD_STATUSES,
    STATUS_LABELS,
)
from backend.zenan_service.services.extraction_service import ExtractionService
from backend.zenan_service.services.lead_dedupe import find_duplicates
from backend.zenan_service.services.profile_fields import (
    EDUCATION_LABELS,
    FIELD_ORDER,
    normalize_gender,
)

LEAD_VISIBLE_ROLES = ("admin", "manager", "team_leader", "employee")
LEAD_WRITE_ROLES = ("admin", "manager", "employee")
AUDIO_EXTENSIONS = (".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".wav", ".webm", ".ogg")

# 抽取字段 → 线索字段
_LEAD_FIELD_MAP = {
    "name": "customer_name",
    "phone": "contact_info",
    "email": "contact_info",
    "gender": "gender",
    "age": "age",
    "education": "education_level",
    "intended_country": "intended_country",
    "intended_major": "intended_major",
    "source_channel": "source_channel",
    "profile_summary": "background_info",
}
# 未映射到 crm_lead 列、但需要保留在 background_info 里的画像字段
_BACKGROUND_FIELDS = [
    "school",
    "major",
    "gpa",
    "ielts",
    "toefl",
    "german_level",
    "language_scores",
    "intended_degree",
    "budget",
    "timeline",
    "location",
    "core_demand",
]

_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")
_STATUS_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("已签约", "签约", "签单"), "signed"),
    (("已流失", "流失"), "lost"),
    (("有意向", "有意向客户", "合格"), "qualified"),
    (("跟进中", "跟进"), "contacting"),
    (("新线索", "未跟进", "新客户"), "new"),
]
_COUNTRY_KEYWORDS = [
    "新加坡", "德国", "香港", "英国", "澳大利亚", "澳洲", "美国", "加拿大",
    "马来西亚", "日本", "韩国", "法国", "荷兰", "爱尔兰", "新西兰",
]
_NL_STOPWORDS = [
    "帮我", "查一下", "查询", "查一下客户", "查客户", "看一下", "看看", "找一下", "找",
    "最近的", "最近", "跟进记录", "跟进情况", "跟进历史", "跟进", "记录", "情况",
    "的所有", "所有", "全部", "列表", "名单", "档案", "详情",
    "信息", "资料", "当前状态", "状态", "客户档案", "怎么样", "有哪些", "是谁",
]
_NAME_PREFIXES = (
    "帮我查一下", "帮我查询", "帮我查", "帮我", "请帮我", "请",
    "查一下", "查询", "查查", "查下", "查", "找一下", "找",
    "看一下", "看看", "搜索", "搜一下", "搜",
)
_NAME_SUFFIXES = (
    "的客户", "的所有信息", "的所有", "客户", "所有", "全部",
    "列表", "名单", "档案", "详情", "信息", "资料",
    "当前状态", "状态", "怎么样", "有哪些", "是谁", "的",
)


def _strip_name_scaffolding(text: str) -> str:
    """只清理姓名前后的查询用语，避免把姓名中间的「客户」等字误删。"""
    text = text.strip()
    changed = True
    while changed and text:
        changed = False
        for prefix in _NAME_PREFIXES:
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
                changed = True
                break
        for suffix in _NAME_SUFFIXES:
            if text.endswith(suffix):
                text = text[: -len(suffix)].strip()
                changed = True
                break
        text = text.strip()
    return text


def _field_value(fields: dict[str, Any], key: str) -> Any:
    item = fields.get(key)
    if isinstance(item, dict):
        return item.get("value")
    return item


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return value


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    for candidate in (text, text.replace("Z", "+00:00")):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            continue
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValidationFailed(f"时间格式不合法：{text}（示例 2026-01-01 或 2026-01-01T10:00:00）")


class LeadService:
    """意向客户服务：M3-01/M3-02/M3-03。"""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        extraction_service: ExtractionService | None = None,
        asr_client: Any = None,
        query_client: Any = None,
        intake_client: Any = None,
    ):
        self.settings = settings
        self.db = database
        self.extraction_service = extraction_service or ExtractionService(settings)
        self.asr_client = asr_client
        if query_client is None:
            from backend.zenan_service.services.lead_query_client import (
                DifyLeadQueryClient,
                MockLeadQueryClient,
            )

            query_client = (
                MockLeadQueryClient(settings)
                if settings.mock_base_services
                else DifyLeadQueryClient(settings)
            )
        self.query_client = query_client
        if intake_client is None:
            from backend.zenan_service.services.lead_intake_client import (
                DifyLeadIntakeClient,
                MockLeadIntakeClient,
            )

            intake_client = (
                MockLeadIntakeClient(settings)
                if settings.mock_base_services
                else DifyLeadIntakeClient(settings)
            )
        self.intake_client = intake_client

    # ---------- 通用 ----------
    def _session(self) -> Session:
        return self.db.session()

    @staticmethod
    def _owner_label(owner: SysUser | None) -> str | None:
        if owner is None:
            return None
        return (
            (owner.real_name or "").strip()
            or (owner.username or "").strip()
            or f"员工#{owner.id}"
        )

    def _load_operator(self, session: Session, operator_id: int) -> SysUser | None:
        return session.execute(
            select(SysUser).where(SysUser.id == int(operator_id))
        ).scalars().first()

    def _resolve_owner(
        self,
        session: Session,
        operator_id: int,
        operator_role: str,
        raw_owner_id: Any,
    ) -> tuple[int, str]:
        if operator_role not in LEAD_WRITE_ROLES:
            raise PermissionDenied(
                f"权限不足：角色 {operator_role} 不能录入意向客户"
            )
        if operator_role == "employee" and raw_owner_id in (None, ""):
            owner_id = int(operator_id)
        else:
            if raw_owner_id in (None, ""):
                raise ValidationFailed("缺少参数 owner_employee_id（跟进员工ID）")
            try:
                owner_id = int(raw_owner_id)
            except (TypeError, ValueError):
                raise ValidationFailed("owner_employee_id 必须是正整数")
            if owner_id <= 0:
                raise ValidationFailed("owner_employee_id 必须是正整数")
        if operator_role == "employee" and owner_id != int(operator_id):
            raise PermissionDenied("权限不足：员工只能把新线索的跟进人设为自己")
        owner = session.execute(
            select(SysUser).where(SysUser.id == owner_id)
        ).scalars().first()
        if owner is None:
            raise NotFoundError(f"跟进人员工不存在：owner_employee_id={owner_id}")
        if (owner.user_type or "") != "employee":
            raise ValidationFailed("跟进人必须是员工账号（sys_user.user_type=employee）")
        if (owner.status or "") != "normal":
            raise ValidationFailed("跟进人账号状态必须为 normal")
        return owner_id, self._owner_label(owner) or f"员工#{owner_id}"

    # ---------- M3-01 录入预览 ----------
    def _map_extraction_to_lead(
        self,
        fields: dict[str, Any],
        *,
        text: str | None,
        explicit_fields: dict[str, Any] | None,
    ) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for source_key in FIELD_ORDER:
            value = _clean(_field_value(fields, source_key))
            if value is not None:
                values[source_key] = value
        params: dict[str, Any] = {}
        name = explicit_fields.get("customer_name") if explicit_fields else None
        if name in (None, ""):
            name = explicit_fields.get("name") if explicit_fields else None
        if name in (None, ""):
            name = values.get("name")
        contact = explicit_fields.get("contact_info") if explicit_fields else None
        if contact in (None, "") and explicit_fields:
            contact = explicit_fields.get("phone") or explicit_fields.get("email")
        if contact in (None, ""):
            contact = values.get("phone") or values.get("email")
        gender = explicit_fields.get("gender") if explicit_fields else None
        if gender in (None, ""):
            gender = values.get("gender")
        if gender not in (None, ""):
            params["gender"] = normalize_gender(gender) or "U"
        age = explicit_fields.get("age") if explicit_fields else None
        if age in (None, ""):
            age = values.get("age")
        if age in (None, ""):
            params["age"] = None
        else:
            try:
                params["age"] = int(age)
            except (TypeError, ValueError):
                raise ValidationFailed("age 必须是整数")
        raw_edu = (
            explicit_fields.get("education_level")
            if explicit_fields and explicit_fields.get("education_level")
            else values.get("education")
        )
        if raw_edu not in (None, ""):
            edu_text = str(raw_edu).strip()
            params["education_level"] = EDUCATION_LABELS.get(edu_text, edu_text)
        else:
            params["education_level"] = None
        country = explicit_fields.get("intended_country") if explicit_fields else None
        if country in (None, ""):
            country = values.get("intended_country")
        major = explicit_fields.get("intended_major") if explicit_fields else None
        if major in (None, ""):
            major = values.get("intended_major")
        source_channel = explicit_fields.get("source_channel") if explicit_fields else None
        if source_channel in (None, ""):
            source_channel = values.get("source_channel")
        background = {}
        for key in _BACKGROUND_FIELDS:
            val = values.get(key)
            if val not in (None, "", [], {}):
                background[key] = val
        if explicit_fields and explicit_fields.get("background_info"):
            background["background_info"] = explicit_fields["background_info"]
        if text:
            background["raw_text"] = text[:4000]
        if not background and explicit_fields and explicit_fields.get("remark"):
            background["remark"] = explicit_fields["remark"]
        params["customer_name"] = _clean(name)
        params["contact_info"] = _clean(contact)
        params["gender"] = params.get("gender") or "U"
        params["intended_country"] = _clean(country)
        params["intended_major"] = _clean(major)
        params["source_channel"] = _clean(source_channel)
        params["background_info"] = (
            json.dumps(background, ensure_ascii=False, default=str) if background else None
        )
        params["remark"] = _clean(explicit_fields.get("remark")) if explicit_fields else None
        return params

    def intake_preview(
        self,
        *,
        text: str | None = None,
        fields: dict[str, Any] | None = None,
        operator_id: int,
        operator_role: str,
        owner_employee_id: int | None = None,
        source_channel: str | None = None,
    ) -> dict[str, Any]:
        """M3-01 录入预览（只读）：抽取/映射字段、必填校验、重复提醒、建议写入参数。"""
        text = (text or "").strip() or None
        explicit = dict(fields or {})
        if not text and not explicit:
            raise ValidationFailed("缺少录入内容：text 或 fields 至少提供一个")
        extraction: dict[str, Any] | None = None
        intake_llm: dict[str, Any] = {
            "mode": "template",
            "ok": False,
            "model": "",
            "error": None,
            "error_message": None,
        }
        follow_up_questions: list[str] = []
        intake_confidence: float | None = None
        if text:
            extraction = self.extraction_service.extract(text, operator_id=str(operator_id))
            extracted_fields = dict(extraction.get("fields") or {})
            # M3-01 EX-08：线索录入专用解析，补充 EX-02 漏掉/可追问的字段；
            # 合并优先级：显式传入 fields > EX-08 > EX-02。
            intake_result = self.intake_client.parse(
                text=text,
                fields_hint={k: v for k, v in explicit.items() if v not in (None, "")},
                operator_id=str(operator_id),
            )
            if intake_result.ok and intake_result.fields:
                for key, value in intake_result.fields.items():
                    if value not in (None, "", [], {}):
                        extracted_fields[key] = value
                follow_up_questions = list(intake_result.follow_up_questions or [])
                intake_confidence = intake_result.confidence
                intake_llm = {
                    "mode": intake_result.mode,
                    "ok": True,
                    "model": intake_result.model,
                    "error": None,
                    "error_message": None,
                }
            else:
                intake_llm = {
                    "mode": "template",
                    "ok": False,
                    "model": getattr(intake_result, "model", "") or "",
                    "error": intake_result.error,
                    "error_message": intake_result.error_message,
                }
        else:
            extracted_fields = {}
        params = self._map_extraction_to_lead(
            extracted_fields, text=text, explicit_fields=explicit or None
        )
        if source_channel:
            params["source_channel"] = source_channel
        if owner_employee_id is not None:
            params["owner_employee_id"] = int(owner_employee_id)

        validation_errors: list[str] = []
        if not params.get("customer_name"):
            validation_errors.append("缺少必填字段：客户姓名（customer_name / name）")
        if not params.get("contact_info"):
            validation_errors.append("缺少必填字段：联系方式（contact_info / phone / email）")
        if params.get("contact_info") and len(str(params["contact_info"])) > 128:
            validation_errors.append("联系方式超过 128 字符")

        owner_resolved: dict[str, Any] | None = None
        owner_error: str | None = None
        session = self._session()
        try:
            try:
                owner_id, owner_label = self._resolve_owner(
                    session, operator_id, operator_role, params.get("owner_employee_id")
                )
            except WriteOpsError as exc:
                owner_error = exc.message
                owner_id, owner_label = None, None
            if owner_id is not None:
                params["owner_employee_id"] = owner_id
                owner_resolved = {"owner_employee_id": owner_id, "owner_name": owner_label}
            else:
                validation_errors.append(owner_error or "跟进人校验失败")

            duplicates = {
                "is_duplicate": False,
                "match_level": "none",
                "candidates": [],
                "suggested_action": "create_new",
            }
            if params.get("customer_name") or params.get("contact_info"):
                duplicates = find_duplicates(
                    session, params.get("customer_name"), params.get("contact_info")
                )
        finally:
            session.close()
        duplicate_warnings: list[str] = []
        if duplicates.get("is_duplicate"):
            duplicate_warnings.append(
                "发现重复客户：姓名+手机号与已有线索命中，建议先合并/更新，不直接新建"
            )
        elif duplicates.get("match_level") == "suspected":
            duplicate_warnings.append(
                "疑似重复：存在同名或同手机号线索，请人工确认合并或新建"
            )

        suggested = dict(params)
        suggested.setdefault("allow_duplicate", False)
        extraction_summary = None
        if extraction is not None:
            extraction_summary = {
                "warnings": extraction.get("warnings") or [],
                "missing_fields": extraction.get("missing_fields") or [],
                "ambiguous_fields": extraction.get("ambiguous_fields") or [],
                "meta": extraction.get("meta") or {},
            }
        return {
            "preview": {
                "customer_name": params.get("customer_name"),
                "contact_info": params.get("contact_info"),
                "gender": params.get("gender"),
                "age": params.get("age"),
                "education_level": params.get("education_level"),
                "intended_country": params.get("intended_country"),
                "intended_major": params.get("intended_major"),
                "source_channel": params.get("source_channel"),
                "owner": owner_resolved,
                "background_info": params.get("background_info"),
                "remark": params.get("remark"),
            },
            "extracted_fields": {
                key: _field_value(extracted_fields, key)
                for key in FIELD_ORDER
                if _field_value(extracted_fields, key) not in (None, "")
            },
            "extraction": extraction_summary,
            "intake_llm": intake_llm,
            "intake_confidence": intake_confidence,
            "follow_up_questions": follow_up_questions,
            "missing_required": [
                item
                for item in validation_errors
                if item.startswith("缺少必填字段")
            ],
            "validation_errors": validation_errors,
            "duplicates": duplicates,
            "duplicate_warnings": duplicate_warnings,
            "suggested_params": suggested,
            "write_op": {
                "action_id": "crm.lead.create",
                "params": suggested,
                "next_step": (
                    "POST /api/zenan/write-ops/preview 提交 action_id=crm.lead.create，"
                    "用户确认后再 POST /api/zenan/write-ops/confirm 完成写入"
                ),
            },
            "needs_confirmation": True,
        }

    def intake_voice_preview(
        self,
        content: bytes,
        filename: str,
        *,
        operator_id: int,
        operator_role: str,
        owner_employee_id: int | None = None,
        source_channel: str | None = None,
    ) -> dict[str, Any]:
        """M3-01 语音录入预览：Dify ASR 转写（不落库）→ 文本抽取 → 预览。"""
        name = (filename or "").strip()
        lower = name.lower()
        if not any(lower.endswith(ext) for ext in AUDIO_EXTENSIONS):
            raise ValidationFailed(
                "语音文件格式不支持，支持：" + "/".join(e.lstrip(".") for e in AUDIO_EXTENSIONS)
            )
        if not content:
            raise ValidationFailed("语音文件为空")
        if len(content) > self.settings.max_audio_bytes:
            raise ValidationFailed(
                f"语音文件超过大小上限（{max(1, self.settings.max_audio_bytes // (1024 * 1024))}MB）"
            )
        client = self.asr_client or DifyAsrClient(self.settings)
        try:
            asr = client.transcribe(content, name, operator_id=str(operator_id))
        except AsrError as exc:
            raise WriteOpsError(
                f"语音转写失败：{exc.message}",
                code=5000,
                http_status=getattr(exc, "http_status", 502),
            ) from exc
        result = self.intake_preview(
            text=asr.transcript,
            operator_id=operator_id,
            operator_role=operator_role,
            owner_employee_id=owner_employee_id,
            source_channel=source_channel,
        )
        result["voice"] = {
            "transcript": asr.transcript,
            "filename": name,
            "model": asr.model,
            "latency_ms": asr.latency_ms,
        }
        return result

    # ---------- M3-02 查询 ----------
    def _visible_owner_ids(
        self,
        session: Session,
        operator_id: int,
        operator_role: str,
    ) -> set[int] | None:
        """返回可见 owner_employee_id 集合；None 表示不限制。"""
        if operator_role in ("admin", "manager"):
            return None
        if operator_role == "employee":
            return {int(operator_id)}
        if operator_role == "team_leader":
            operator = self._load_operator(session, operator_id)
            if operator is None:
                raise PermissionDenied("权限不足：无法确认操作人所属部门")
            department = (operator.department or "").strip()
            if not department:
                raise PermissionDenied("权限不足：操作人未设置部门，无法确定可见范围")
            rows = session.execute(
                select(SysUser.id).where(SysUser.department == department)
            ).scalars().all()
            return {int(item) for item in rows}
        raise PermissionDenied(
            f"权限不足：角色 {operator_role} 不能查询意向客户"
        )

    def _lead_item(
        self, lead: CrmLead, owner_name: str | None = None
    ) -> dict[str, Any]:
        return {
            "id": int(lead.id),
            "customer_name": lead.customer_name,
            "contact_info": lead.contact_info,
            "gender": lead.gender,
            "age": lead.age,
            "education_level": lead.education_level,
            "intended_country": lead.intended_country,
            "intended_major": lead.intended_major,
            "source_channel": lead.source_channel,
            "status": lead.status,
            "status_label": STATUS_LABELS.get(lead.status or "", lead.status),
            "owner_employee_id": int(lead.owner_employee_id),
            "owner_name": owner_name,
            "customer_profile_id": int(lead.customer_profile_id) if lead.customer_profile_id else None,
            "last_contact_time": _iso(lead.last_contact_time),
            "lost_reason": lead.lost_reason,
            "create_time": _iso(lead.create_time),
            "update_time": _iso(lead.update_time),
        }

    def _owner_names(self, session: Session, leads: list[CrmLead]) -> dict[int, str]:
        ids = {int(lead.owner_employee_id) for lead in leads}
        if not ids:
            return {}
        rows = session.execute(select(SysUser).where(SysUser.id.in_(ids))).scalars().all()
        return {int(u.id): (self._owner_label(u) or f"员工#{u.id}") for u in rows}

    def list_leads(
        self,
        *,
        operator_id: int,
        operator_role: str,
        name: str | None = None,
        phone: str | None = None,
        owner_employee_id: int | None = None,
        status: str | None = None,
        intended_country: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        keyword: str | None = None,
        mine: bool = False,
        include_merged: bool = False,
        sort_recent: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        if status not in (None, "") and status not in LEAD_STATUSES:
            raise ValidationFailed("status 非法，可选值：" + "/".join(LEAD_STATUSES))
        start_dt = _parse_dt(start_time)
        end_dt = _parse_dt(end_time)
        session = self._session()
        try:
            owner_ids = self._visible_owner_ids(session, operator_id, operator_role)
            if mine:
                if operator_role in ("admin", "manager"):
                    owner_ids = {int(operator_id)} if owner_ids is None else (owner_ids & {int(operator_id)})
                elif operator_role_can_query(operator_role):
                    owner_ids = {int(operator_id)}
            stmt = select(CrmLead)
            if not include_merged:
                stmt = stmt.where(CrmLead.is_merged == 0)
            if owner_ids is not None:
                stmt = stmt.where(CrmLead.owner_employee_id.in_(sorted(owner_ids)))
            if owner_employee_id is not None:
                if owner_ids is not None and int(owner_employee_id) not in owner_ids:
                    raise PermissionDenied("权限不足：不能查看该跟进人的客户")
                stmt = stmt.where(CrmLead.owner_employee_id == int(owner_employee_id))
            if name:
                stmt = stmt.where(CrmLead.customer_name.like(f"%{name.strip()}%"))
            if phone:
                stmt = stmt.where(CrmLead.contact_info.like(f"%{phone.strip()}%"))
            if status:
                stmt = stmt.where(CrmLead.status == status)
            if intended_country:
                stmt = stmt.where(CrmLead.intended_country.like(f"%{intended_country.strip()}%"))
            if start_dt is not None:
                stmt = stmt.where(CrmLead.create_time >= start_dt)
            if end_dt is not None:
                stmt = stmt.where(CrmLead.create_time <= end_dt)
            if keyword:
                kw = f"%{keyword.strip()}%"
                stmt = stmt.where(
                    or_(
                        CrmLead.customer_name.like(kw),
                        CrmLead.contact_info.like(kw),
                        CrmLead.intended_country.like(kw),
                        CrmLead.intended_major.like(kw),
                        CrmLead.remark.like(kw),
                    )
                )
            order_by = (
                (CrmLead.last_contact_time.desc(), CrmLead.id.desc())
                if sort_recent
                else (CrmLead.id.desc(),)
            )
            all_rows = session.execute(stmt.order_by(*order_by)).scalars().all()
            total = len(all_rows)
            rows = all_rows[int(offset): int(offset) + int(limit)]
            names = self._owner_names(session, rows)
            items = [self._lead_item(lead, names.get(int(lead.owner_employee_id))) for lead in rows]
        finally:
            session.close()
        return {
            "total": total,
            "items": items,
            "limit": int(limit),
            "offset": int(offset),
            "scope": {
                "role": operator_role,
                "owner_employee_id": None if owner_ids is None else sorted(owner_ids),
            },
        }

    def _follow_ups(self, session: Session, lead_id: int, limit: int = 50) -> list[dict[str, Any]]:
        rows = (
            session.execute(
                select(CrmFollowUp)
                .where(CrmFollowUp.lead_id == int(lead_id))
                .order_by(CrmFollowUp.create_time.desc(), CrmFollowUp.id.desc())
                .limit(limit)
            )
            .scalars()
            .all()
        )
        employee_ids = {int(row.employee_id) for row in rows}
        employees = {}
        if employee_ids:
            users = session.execute(
                select(SysUser).where(SysUser.id.in_(employee_ids))
            ).scalars().all()
            employees = {int(u.id): self._owner_label(u) for u in users}
        return [
            {
                "id": int(row.id),
                "lead_id": int(row.lead_id),
                "employee_id": int(row.employee_id),
                "employee_name": employees.get(int(row.employee_id)),
                "follow_type": row.follow_type,
                "content": row.content,
                "next_plan": row.next_plan,
                "create_time": _iso(row.create_time),
            }
            for row in rows
        ]

    def status_history(self, session: Session, lead_id: int) -> list[dict[str, Any]]:
        logs = (
            session.execute(
                select(WriteOperationLog)
                .where(WriteOperationLog.target_table == "crm_lead")
                .where(WriteOperationLog.target_id == str(int(lead_id)))
                .where(WriteOperationLog.status == "executed")
                .where(
                    WriteOperationLog.action_id.in_(
                        ("crm.lead.update_status", "crm.lead.create")
                    )
                )
                .order_by(WriteOperationLog.id.asc())
            )
            .scalars()
            .all()
        )
        operator_ids = {int(log.operator_id) for log in logs if log.operator_id}
        names = {}
        if operator_ids:
            users = session.execute(
                select(SysUser).where(SysUser.id.in_(operator_ids))
            ).scalars().all()
            names = {int(u.id): self._owner_label(u) for u in users}
        out = []
        for log in logs:
            before = log.before_json if isinstance(log.before_json, dict) else {}
            after = log.after_json if isinstance(log.after_json, dict) else {}
            out.append(
                {
                    "request_id": log.request_id,
                    "action_id": log.action_id,
                    "action": "create" if log.action_id == "crm.lead.create" else "update_status",
                    "operator_id": int(log.operator_id) if log.operator_id else None,
                    "operator_name": names.get(int(log.operator_id)) if log.operator_id else None,
                    "operator_role": log.operator_role,
                    "from_status": before.get("status"),
                    "to_status": after.get("status"),
                    "from_status_label": STATUS_LABELS.get(before.get("status") or "", before.get("status")),
                    "to_status_label": STATUS_LABELS.get(after.get("status") or "", after.get("status")),
                    "lost_reason": after.get("lost_reason"),
                    "reason": log.reason,
                    "user_confirmation": log.user_confirmation,
                    "audit_status": log.audit_status,
                    "audit_model": log.audit_model,
                    "audit_log_id": int(log.audit_log_id) if log.audit_log_id else None,
                    "confirmed_at": _iso(log.confirmed_at),
                    "finished_at": _iso(log.update_time),
                    "create_time": _iso(log.create_time),
                }
            )
        return out

    def _check_lead_visible(
        self, session: Session, lead: CrmLead, operator_id: int, operator_role: str
    ) -> None:
        owner_ids = self._visible_owner_ids(session, operator_id, operator_role)
        if owner_ids is not None and int(lead.owner_employee_id) not in owner_ids:
            raise PermissionDenied("权限不足：不能查看该客户的档案")

    def get_lead(
        self,
        lead_id: int,
        *,
        operator_id: int,
        operator_role: str,
    ) -> dict[str, Any]:
        session = self._session()
        try:
            lead = session.execute(
                select(CrmLead).where(CrmLead.id == int(lead_id))
            ).scalars().first()
            if lead is None:
                raise NotFoundError(f"意向客户线索不存在：lead_id={int(lead_id)}")
            self._check_lead_visible(session, lead, operator_id, operator_role)
            owner = session.execute(
                select(SysUser).where(SysUser.id == int(lead.owner_employee_id))
            ).scalars().first()
            profile_summary = None
            if lead.customer_profile_id:
                profile = session.execute(
                    select(CustomerProfile).where(CustomerProfile.id == int(lead.customer_profile_id))
                ).scalars().first()
                if profile is not None:
                    profile_summary = {
                        "id": int(profile.id),
                        "customer_name": profile.customer_name,
                        "contact_info": profile.contact_info,
                        "profile_stage": profile.profile_stage,
                        "match_result": profile.match_result,
                    }
            latest_report = None
            report_stmt = select(CustomerReport)
            if lead.customer_profile_id:
                report_stmt = report_stmt.where(
                    CustomerReport.subject_type == "formal",
                    CustomerReport.subject_id == int(lead.customer_profile_id),
                )
                report = session.execute(
                    report_stmt.order_by(CustomerReport.id.desc())
                ).scalars().first()
                if report is not None:
                    report_json = report.report_json if isinstance(report.report_json, dict) else {}
                    result = report_json.get("result") if isinstance(report_json.get("result"), dict) else {}
                    latest_report = {
                        "report_id": int(report.id),
                        "product_line": report.product_line,
                        "eligibility": result.get("eligibility"),
                        "create_time": _iso(report.create_time),
                    }
            item = self._lead_item(lead, self._owner_label(owner))
            item.update(
                {
                    "remark": lead.remark,
                    "background_info": lead.background_info,
                    "merged_into_id": int(lead.merged_into_id) if lead.merged_into_id else None,
                    "is_merged": int(lead.is_merged or 0),
                    "owner": {
                        "id": int(owner.id) if owner else int(lead.owner_employee_id),
                        "name": self._owner_label(owner),
                        "department": owner.department if owner else None,
                    }
                    if owner
                    else None,
                    "profile": profile_summary,
                    "latest_report": latest_report,
                    "follow_ups": self._follow_ups(session, int(lead.id)),
                    "status_history": self.status_history(session, int(lead.id)),
                }
            )
        finally:
            session.close()
        return item

    def search_leads(
        self,
        *,
        query: str,
        operator_id: int,
        operator_role: str,
        limit: int = 20,
    ) -> dict[str, Any]:
        """M3-02 自然语言查询：规则解析姓名/手机号/状态/国家/我的客户/最近跟进。

        EX-07 只在规则没解析出的字段上补漏（规则优先）；权限范围始终由 list_leads 服务端强制。
        """
        parsed = parse_natural_query(query)
        filters = parsed["filters"]
        query_llm: dict[str, Any] = {
            "mode": "template",
            "ok": False,
            "model": "",
            "error": None,
            "error_message": None,
        }
        llm_result = self.query_client.parse(
            query=query,
            rule_filters=dict(filters),
            operator_id=str(operator_id),
        )
        if llm_result.ok:
            merged = False
            for key, value in (llm_result.filters or {}).items():
                if value in (None, "", [], {}):
                    continue
                if key == "mine":
                    if value and not filters.get("mine"):
                        filters["mine"] = True
                        parsed["mine"] = True
                        merged = True
                    continue
                if key == "include_followups":
                    if value and not parsed.get("include_followups"):
                        parsed["include_followups"] = True
                        merged = True
                    continue
                if key == "sort":
                    if value and parsed.get("sort") in (None, "default"):
                        parsed["sort"] = value
                        merged = True
                    continue
                if key == "country":
                    if not filters.get("country"):
                        filters["country"] = value
                        merged = True
                    continue
                if key == "status":
                    if not filters.get("status"):
                        filters["status"] = value
                        merged = True
                    continue
                if not filters.get(key):
                    filters[key] = value
                    merged = True
            query_llm = {
                "mode": llm_result.mode,
                "ok": True,
                "model": llm_result.model,
                "confidence": llm_result.confidence,
                "merged": merged,
                "error": None,
                "error_message": None,
            }
        else:
            query_llm = {
                "mode": "template",
                "ok": False,
                "model": getattr(llm_result, "model", "") or "",
                "error": llm_result.error,
                "error_message": llm_result.error_message,
            }
        parsed["llm"] = query_llm
        result = self.list_leads(
            operator_id=operator_id,
            operator_role=operator_role,
            name=filters.get("name"),
            phone=filters.get("phone"),
            status=filters.get("status"),
            intended_country=filters.get("country"),
            mine=bool(filters.get("mine")),
            keyword=filters.get("keyword"),
            sort_recent=parsed.get("sort") == "recent",
            limit=limit,
        )
        if parsed.get("include_followups"):
            detailed = []
            for item in result["items"]:
                try:
                    detail = self.get_lead(item["id"], operator_id=operator_id, operator_role=operator_role)
                except WriteOpsError:
                    detail = item
                detailed.append(
                    {
                        **item,
                        "follow_ups": detail.get("follow_ups", []),
                        "status_history": detail.get("status_history", []),
                        "follow_up_count": len(detail.get("follow_ups", [])),
                    }
                )
            result["items"] = detailed
        return {
            "query": query,
            "parsed": parsed,
            "result": result,
        }


def operator_role_can_query(role: str) -> bool:
    return role in LEAD_VISIBLE_ROLES


def parse_natural_query(query: str) -> dict[str, Any]:
    """把口语化查询解析成结构化过滤条件（无 LLM，规则稳定可预测）。"""
    text = (query or "").strip()
    if not text:
        raise ValidationFailed("查询内容不能为空")
    filters: dict[str, Any] = {}
    notes: list[str] = []
    include_followups = False
    mine = False

    phone_match = _PHONE_RE.search(text)
    if phone_match:
        filters["phone"] = phone_match.group(1)
        notes.append(f"识别手机号：{phone_match.group(1)}")
        text = text.replace(phone_match.group(1), " ")

    for keywords, status in _STATUS_KEYWORDS:
        for kw in keywords:
            if kw in text:
                filters["status"] = status
                notes.append(f"识别状态：{STATUS_LABELS.get(status)}（{status}）")
                text = text.replace(kw, " ")
                break
        if filters.get("status"):
            break

    for country in _COUNTRY_KEYWORDS:
        if country in text:
            filters["country"] = country
            notes.append(f"识别意向国家/地区：{country}")
            text = text.replace(country, " ")
            break

    if "我的" in text or "我负责" in text or "自己" in text:
        mine = True
        notes.append("识别为本人负责的客户（mine=true）")
        text = text.replace("我的", " ").replace("我负责", " ").replace("自己", " ")

    for marker in ("跟进记录", "跟进情况", "跟进历史", "最近跟进", "历史跟进"):
        if marker in text:
            include_followups = True
            notes.append("需要附带历史跟进记录")
            break
    for stop in _NL_STOPWORDS:
        text = text.replace(stop, " ")
    text = _strip_name_scaffolding(text)
    name_candidates = re.findall(r"[\u4e00-\u9fa5A-Za-z·]{2,20}", text)
    if name_candidates:
        candidate = name_candidates[0].strip()
        if candidate and len(candidate) <= 20:
            filters["name"] = candidate
            notes.append(f"识别姓名关键词：{candidate}")

    filters["mine"] = mine
    return {
        "query": query,
        "filters": filters,
        "include_followups": include_followups,
        "mine": mine,
        "notes": notes,
        "sort": "recent" if "最近" in query else "default",
    }
