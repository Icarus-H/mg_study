"""M3-12 示范 Action：crm_lead 线索状态流转（Owner: zenan，只写自己的表）。"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.zenan_service.errors import ConflictError, NotFoundError, PermissionDenied, ValidationFailed
from backend.zenan_service.models import (
    CrmLead,
    CustomerProfile,
    CustomerReport,
    SysUser,
)
from backend.zenan_service.services.profile_fields import EDUCATION_LABELS
from backend.zenan_service.services.lead_dedupe import find_duplicates
from backend.zenan_service.services.write_actions import (
    ActionRegistry,
    ActionContext,
    OperatorContext,
    PreviousOperation,
    WriteAction,
    WritePlan,
    build_changes,
)

LEAD_STATUSES = ("new", "contacting", "qualified", "signed", "lost")
STATUS_LABELS = {
    "new": "新线索",
    "contacting": "跟进中",
    "qualified": "有意向",
    "signed": "已签约",
    "lost": "已流失",
}
STATE_FIELD_LABELS = {"status": "状态", "lost_reason": "流失原因"}
# 严格状态机：只能逐级推进，或从任何非终态进入 lost；signed/lost 为终态
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "new": {"contacting", "lost"},
    "contacting": {"qualified", "lost"},
    "qualified": {"signed", "lost"},
    "signed": set(),
    "lost": set(),
}
# 角色：admin / manager 可操作任意线索；employee 只能操作自己负责的线索；
# team_leader / student 不允许写 crm_lead。
CRM_WRITE_ROLES = ("admin", "manager", "employee")
COMPENSATE_ROLES = ("admin", "manager")


def _status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def _lead_label(lead: CrmLead) -> str:
    return f"客户「{lead.customer_name}」#{lead.id}"


class CrmLeadUpdateStatusAction(WriteAction):
    action_id = "crm.lead.update_status"
    module_name = "zenan"
    title = "更新意向客户状态"
    description = (
        "修改 crm_lead.status（new→contacting→qualified→signed，任一非终态可→lost）。"
        "属于写操作，只生成预览；必须用户确认且通过独立模型审计后才会写入。"
        "状态为 signed 或 lost 时为高风险，必须填写 reason；lost 还必须填写 lost_reason。"
    )
    target_table = "crm_lead"
    input_schema = {
        "type": "object",
        "properties": {
            "lead_id": {"type": "integer", "description": "crm_lead.id"},
            "target_status": {
                "type": "string",
                "enum": list(LEAD_STATUSES),
                "description": "目标状态：new/contacting/qualified/signed/lost",
            },
            "reason": {"type": "string", "description": "变更原因；目标为 signed/lost 时必填"},
            "lost_reason": {"type": "string", "description": "流失原因；目标为 lost 时必填"},
        },
        "required": ["lead_id", "target_status"],
        "additionalProperties": False,
    }

    def _load_lead(self, session: Session, lead_id: Any) -> CrmLead:
        if isinstance(lead_id, bool) or lead_id is None:
            raise ValidationFailed("缺少参数 lead_id（crm_lead.id）")
        try:
            lead_id_int = int(lead_id)
        except (TypeError, ValueError):
            raise ValidationFailed("lead_id 必须是整数")
        if lead_id_int <= 0:
            raise ValidationFailed("lead_id 必须是正整数")
        stmt = select(CrmLead).where(CrmLead.id == lead_id_int).with_for_update()
        lead = session.execute(stmt).scalars().first()
        if lead is None:
            raise NotFoundError(f"意向客户线索不存在：lead_id={lead_id_int}")
        return lead

    @staticmethod
    def _check_write_permission(lead: CrmLead, operator: OperatorContext) -> None:
        if operator.operator_role in ("admin", "manager"):
            return
        if operator.operator_role == "employee":
            if int(lead.owner_employee_id) == operator.operator_id:
                return
            raise PermissionDenied("权限不足：只能操作自己负责的客户线索")
        raise PermissionDenied(f"权限不足：角色 {operator.operator_role} 不能修改客户线索")

    @staticmethod
    def _check_compensate_permission(operator: OperatorContext) -> None:
        if operator.operator_role not in COMPENSATE_ROLES:
            raise PermissionDenied("权限不足：只有管理员或经理可以执行补偿/回滚")

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        lead = self._load_lead(session, params.get("lead_id"))
        self._check_write_permission(lead, operator)

        target = params.get("target_status")
        if not isinstance(target, str) or target not in LEAD_STATUSES:
            raise ValidationFailed(
                "参数 target_status 非法，可选值：" + "/".join(LEAD_STATUSES)
            )
        current = (lead.status or "").strip()
        if current not in LEAD_STATUSES:
            raise ValidationFailed(f"线索当前状态异常（{current}），无法流转，请人工核查")
        if current == target:
            raise ValidationFailed(f"线索状态已经是「{_status_label(target)}」，无需重复修改")
        allowed = ALLOWED_TRANSITIONS.get(current, set())
        if target not in allowed:
            raise ValidationFailed(
                f"非法状态流转：「{_status_label(current)}」不能直接变为「{_status_label(target)}」"
            )

        lost_reason_raw = params.get("lost_reason")
        lost_reason: str | None = None
        if target == "lost":
            if not isinstance(lost_reason_raw, str) or not lost_reason_raw.strip():
                raise ValidationFailed("目标状态为 lost 时必须填写流失原因 lost_reason")
            lost_reason = lost_reason_raw.strip()
            if len(lost_reason) > 255:
                raise ValidationFailed("lost_reason 超过 255 字符")

        before = {"status": current, "lost_reason": lead.lost_reason}
        after = {
            "status": target,
            "lost_reason": lost_reason if target == "lost" else lead.lost_reason,
        }
        changes = build_changes(before, after, STATE_FIELD_LABELS)
        high_risk = target in ("signed", "lost")
        warnings: list[str] = []
        if target == "lost":
            warnings.append("标记流失会写入 lost_reason，原状态将被终态覆盖，请确认信息无误")
        if high_risk:
            warnings.append("该操作属于高风险状态变更，将要求独立模型审计通过后才会写入")
        permission_check = (
            f"角色 {operator.operator_role} 允许修改 crm_lead 状态；"
            f"线索 owner_employee_id={int(lead.owner_employee_id)}，"
            f"操作人 operator_id={int(operator.operator_id)}，"
            f"权限校验通过：{'管理员/经理可操作任意线索' if operator.operator_role in ('admin', 'manager') else '员工仅可操作本人负责的线索'}"
        )
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(lead.id),
            target_label=_lead_label(lead),
            before=before,
            after=after,
            changes=changes,
            summary=(
                f"将{_lead_label(lead)}的状态由「{_status_label(current)}」改为「{_status_label(target)}」"
                + (f"，流失原因：{lost_reason}" if lost_reason else "")
            ),
            risk_level="high" if high_risk else "medium",
            action_type="high_risk" if high_risk else "db_write",
            requires_reason=high_risk,
            reversible=True,
            warnings=warnings,
            metadata={
                "customer_name": lead.customer_name,
                "owner_employee_id": int(lead.owner_employee_id),
                "permission_check": permission_check,
            },
        )

    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        lead_id = int(plan.target_id) if plan.target_id is not None else 0
        lead = session.execute(select(CrmLead).where(CrmLead.id == lead_id)).scalars().first()
        if lead is None:
            raise NotFoundError(f"意向客户线索不存在：lead_id={lead_id}")
        lead.status = plan.after.get("status")
        lead.lost_reason = plan.after.get("lost_reason")
        return {"lead_id": int(lead.id), "status": lead.status, "lost_reason": lead.lost_reason}

    def build_compensate_plan(
        self,
        session: Session,
        original: PreviousOperation,
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        self._check_compensate_permission(operator)
        if original.target_id is None:
            raise ValidationFailed("原操作缺少目标线索 ID，无法自动补偿")
        lead = self._load_lead(session, original.target_id)
        original_before_status = original.before.get("status")
        original_after_status = original.after.get("status")
        if not isinstance(original_before_status, str) or original_before_status not in LEAD_STATUSES:
            raise ValidationFailed("原操作缺少合法的 before 状态快照，无法自动补偿")
        if not isinstance(original_after_status, str) or original_after_status not in LEAD_STATUSES:
            raise ValidationFailed("原操作缺少合法的 after 状态快照，无法自动补偿")
        current = (lead.status or "").strip()
        if current != original_after_status:
            raise ConflictError(
                f"目标线索状态已变为「{_status_label(current)}」，与原操作结果"
                f"「{_status_label(original_after_status)}」不一致，无法自动补偿，请人工处理"
            )
        before = {"status": current, "lost_reason": lead.lost_reason}
        after = {
            "status": original_before_status,
            "lost_reason": original.before.get("lost_reason"),
        }
        changes = build_changes(before, after, STATE_FIELD_LABELS)
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(lead.id),
            target_label=_lead_label(lead),
            before=before,
            after=after,
            changes=changes,
            summary=(
                f"补偿操作：将{_lead_label(lead)}的状态由「{_status_label(current)}」"
                f"恢复为「{_status_label(original_before_status)}」"
            ),
            risk_level="high",
            action_type="high_risk",
            requires_reason=True,
            reversible=False,
            warnings=["补偿操作会恢复原操作前的数据，并保留原操作记录，不会删除任何日志"],
            metadata={
                "customer_name": lead.customer_name,
                "owner_employee_id": int(lead.owner_employee_id),
                "compensate_of_request_id": original.request_id,
                "original_before_status": original_before_status,
                "original_after_status": original_after_status,
                "permission_check": f"角色 {operator.operator_role} 允许执行线索状态补偿/回滚",
            },
        )


REPORT_WRITEBACK_FIELD_LABELS = {
    "customer_name": "客户姓名",
    "contact_info": "联系方式",
    "gender": "性别",
    "age": "年龄",
    "education_level": "学历",
    "intended_country": "意向国家",
    "intended_major": "意向专业",
    "customer_profile_id": "客户画像ID",
    "source_channel": "来源渠道",
    "status": "线索状态",
    "owner_employee_id": "跟进人",
    "background_info": "客户背景",
    "remark": "备注",
}


def _int_param(params: dict[str, Any], key: str, label: str) -> int:
    raw = params.get(key)
    if isinstance(raw, bool) or raw is None:
        raise ValidationFailed(f"缺少参数 {key}（{label}）")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValidationFailed(f"{key} 必须是整数")
    if value <= 0:
        raise ValidationFailed(f"{key} 必须是正整数")
    return value


def _clean_str(value: Any, max_length: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:max_length]


def _background_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


class CrmLeadUpsertFromReportAction(WriteAction):
    """M1-06 合格客户回写 CRM 线索并分配跟进人（走 M3-12 写操作网关）。"""

    action_id = "crm.lead.upsert_from_report"
    module_name = "zenan"
    title = "合格客户回写 CRM 线索并分配跟进人"
    description = (
        "读取正式画像的单客户研判报告，若结论为合格（matched），则为该客户创建 CRM 线索并分配跟进人；"
        "若客户已有线索，则把线索跟进人改为指定员工。属于写操作，只生成预览；"
        "必须用户确认且通过独立模型审计后才会写入。"
    )
    target_table = "crm_lead"
    input_schema = {
        "type": "object",
        "properties": {
            "report_id": {"type": "integer", "description": "customer_report.id"},
            "owner_employee_id": {
                "type": "integer",
                "description": "跟进人员工ID（sys_user.id，必须是状态正常的员工账号）",
            },
        },
        "required": ["report_id", "owner_employee_id"],
        "additionalProperties": False,
    }

    def _load_report(self, session: Session, report_id: Any) -> CustomerReport:
        rid = _int_param({"report_id": report_id}, "report_id", "研判报告ID")
        row = session.execute(
            select(CustomerReport).where(CustomerReport.id == rid).with_for_update()
        ).scalars().first()
        if row is None:
            raise NotFoundError(f"研判报告不存在：report_id={rid}")
        return row

    def _load_owner(self, session: Session, owner_employee_id: Any) -> SysUser:
        oid = _int_param(
            {"owner_employee_id": owner_employee_id}, "owner_employee_id", "跟进人员工ID"
        )
        owner = session.execute(
            select(SysUser).where(SysUser.id == oid)
        ).scalars().first()
        if owner is None:
            raise NotFoundError(f"跟进人员工不存在：owner_employee_id={oid}")
        if (owner.user_type or "") != "employee":
            raise ValidationFailed("跟进人必须是员工账号（sys_user.user_type=employee）")
        if (owner.status or "") != "normal":
            raise ValidationFailed("跟进人账号状态必须为 normal")
        return owner

    @staticmethod
    def _check_permission(operator: OperatorContext, owner_id: int) -> str:
        if operator.operator_role not in CRM_WRITE_ROLES:
            raise PermissionDenied(
                f"权限不足：角色 {operator.operator_role} 不能回写 CRM 线索"
            )
        if operator.operator_role == "employee" and int(operator.operator_id) != int(owner_id):
            raise PermissionDenied("权限不足：员工只能把线索分配给自己")
        return f"角色 {operator.operator_role} 允许回写 CRM 线索并分配跟进人"

    @staticmethod
    def _owner_label(owner: SysUser) -> str:
        return (
            (owner.real_name or "").strip()
            or (owner.username or "").strip()
            or f"员工#{owner.id}"
        )

    @staticmethod
    def _report_eligibility(report: CustomerReport) -> str:
        report_json = report.report_json if isinstance(report.report_json, dict) else {}
        result = report_json.get("result") if isinstance(report_json.get("result"), dict) else {}
        return str(result.get("eligibility") or "")

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        report = self._load_report(session, params.get("report_id"))
        owner = self._load_owner(session, params.get("owner_employee_id"))
        owner_id = int(owner.id)
        authorization = self._check_permission(operator, owner_id)
        owner_label = self._owner_label(owner)

        if report.subject_type != "formal":
            raise ValidationFailed("只有正式画像（formal）的研判报告可以回写 CRM 线索")
        eligibility = self._report_eligibility(report)
        if eligibility != "matched":
            raise ValidationFailed(
                f"该报告研判结论不是合格（当前为 {eligibility or '未知'}），不能回写 CRM 线索"
            )

        profile = session.execute(
            select(CustomerProfile)
            .where(CustomerProfile.id == int(report.subject_id))
            .with_for_update()
        ).scalars().first()
        if profile is None:
            raise NotFoundError(f"正式画像不存在：subject_id={report.subject_id}")

        existing = session.execute(
            select(CrmLead)
            .where(CrmLead.customer_profile_id == int(profile.id))
            .where(CrmLead.is_merged == 0)
            .order_by(CrmLead.id.asc())
            .with_for_update()
        ).scalars().first()

        resolved_params = {
            "report_id": int(report.id),
            "owner_employee_id": owner_id,
            "owner_name": owner_label,
        }
        if existing is not None:
            current_owner_id = int(existing.owner_employee_id)
            if current_owner_id == owner_id:
                raise ValidationFailed(
                    f"线索 #{existing.id} 的跟进人已经是「{owner_label}」，无需重复分配"
                )
            before = {"owner_employee_id": current_owner_id}
            after = {"owner_employee_id": owner_id}
            changes = build_changes(
                before, after, {"owner_employee_id": "跟进人"}
            )
            return WritePlan(
                action_id=self.action_id,
                module_name=self.module_name,
                target_table=self.target_table,
                target_id=str(existing.id),
                target_label=f"线索「{existing.customer_name}」#{existing.id}",
                before=before,
                after=after,
                changes=changes,
                summary=(
                    f"将客户「{profile.customer_name or existing.customer_name or '未命名客户'}」"
                    f"的线索 #{existing.id} 跟进人由员工#{current_owner_id} 改为「{owner_label}」"
                    f"（依据研判报告 #{report.id}）"
                ),
                risk_level="medium",
                action_type="db_write",
                requires_reason=False,
                reversible=True,
                warnings=["线索已存在，本次只更新跟进人，不修改线索状态与其他字段"],
                scope=[
                    {
                        "table": "crm_lead",
                        "target_id": str(existing.id),
                        "purpose": "更新线索跟进人 owner_employee_id",
                    }
                ],
                metadata={
                    "action": "update_owner",
                    "report_id": int(report.id),
                    "profile_id": int(profile.id),
                    "owner_employee_id": owner_id,
                    "owner_name": owner_label,
                    "request_id": ctx.request_id,
                    "permission_check": authorization,
                    "resolved_params": resolved_params,
                },
            )

        background = _background_dict(profile.background_info)
        name = _clean_str(
            profile.customer_name or background.get("name") or "未命名客户", 64
        )
        contact = _clean_str(
            profile.contact_info
            or background.get("phone")
            or background.get("email")
            or background.get("wechat"),
            128,
        )
        gender_raw = _clean_str(background.get("gender"), 8)
        gender = gender_raw if gender_raw in ("M", "F", "U") else "U"
        age: int | None = None
        age_raw = background.get("age")
        if isinstance(age_raw, bool) or age_raw is None:
            age = None
        else:
            try:
                age_value = int(age_raw)
            except (TypeError, ValueError):
                age_value = 0
            if 10 <= age_value <= 70:
                age = age_value
        education_raw = _clean_str(background.get("education"), 64)
        education_level = _clean_str(
            EDUCATION_LABELS.get(education_raw, education_raw) if education_raw else None,
            64,
        )
        intended_country = _clean_str(background.get("intended_country"), 128)
        intended_major = _clean_str(background.get("intended_major"), 128)
        source_channel = _clean_str(
            report.product_line or "画像研判报告", 64
        )
        remark = (
            f"由客户研判报告 #{report.id} 回写创建"
            + (f"（产品线：{report.product_line}）" if report.product_line else "")
        )
        after = {
            "customer_name": name or "未命名客户",
            "contact_info": contact,
            "gender": gender,
            "age": age,
            "education_level": education_level,
            "intended_country": intended_country,
            "intended_major": intended_major,
            "customer_profile_id": int(profile.id),
            "source_channel": source_channel,
            "status": "new",
            "owner_employee_id": owner_id,
            "background_info": json.dumps(background, ensure_ascii=False, default=str),
            "remark": remark,
        }
        changes = build_changes({}, after, REPORT_WRITEBACK_FIELD_LABELS)
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=None,
            target_label=f"新线索「{name or '未命名客户'}」（跟进人：{owner_label}）",
            before={},
            after=after,
            changes=changes,
            summary=(
                f"为客户「{name or '未命名客户'}」创建 CRM 线索并分配跟进人「{owner_label}」"
                f"（依据研判报告 #{report.id}，产品线：{report.product_line or '未指定'}）"
            ),
            risk_level="medium",
            action_type="db_write",
            requires_reason=False,
            reversible=False,
            warnings=["将新建 crm_lead 线索，状态为 new，不会自动标记为已签约"],
            scope=[
                {
                    "table": "crm_lead",
                    "target_id": f"new:{profile.id}",
                    "purpose": "为合格正式画像创建 CRM 线索并分配跟进人",
                }
            ],
            metadata={
                "action": "create",
                "report_id": int(report.id),
                "profile_id": int(profile.id),
                "owner_employee_id": owner_id,
                "owner_name": owner_label,
                "request_id": ctx.request_id,
                "permission_check": authorization,
                "resolved_params": resolved_params,
            },
        )

    def apply(
        self, session: Session, plan: WritePlan, operator: OperatorContext
    ) -> dict[str, Any]:
        if plan.metadata.get("action") == "update_owner":
            lead_id = int(plan.target_id or 0)
            lead = session.execute(
                select(CrmLead).where(CrmLead.id == lead_id)
            ).scalars().first()
            if lead is None:
                raise NotFoundError(f"意向客户线索不存在：lead_id={lead_id}")
            lead.owner_employee_id = int(plan.after["owner_employee_id"])
            return {
                "lead_id": int(lead.id),
                "created": False,
                "owner_employee_id": int(lead.owner_employee_id),
                "customer_profile_id": int(lead.customer_profile_id or 0),
            }

        after = plan.after
        lead = CrmLead(
            customer_name=after.get("customer_name") or "未命名客户",
            contact_info=after.get("contact_info"),
            gender=after.get("gender") or "U",
            age=after.get("age"),
            education_level=after.get("education_level"),
            intended_country=after.get("intended_country"),
            intended_major=after.get("intended_major"),
            background_info=after.get("background_info"),
            status="new",
            customer_profile_id=after.get("customer_profile_id"),
            source_channel=after.get("source_channel"),
            owner_employee_id=int(after.get("owner_employee_id")),
            remark=after.get("remark"),
            is_merged=0,
        )
        session.add(lead)
        session.flush()
        return {
            "lead_id": int(lead.id),
            "created": True,
            "owner_employee_id": int(lead.owner_employee_id),
            "customer_profile_id": int(lead.customer_profile_id or 0),
        }

    def build_compensate_plan(
        self,
        session: Session,
        original: PreviousOperation,
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        if operator.operator_role not in COMPENSATE_ROLES:
            raise PermissionDenied("权限不足：只有管理员或经理可以执行补偿/回滚")
        if original.target_id is None:
            raise ValidationFailed("该操作是新建线索，不支持自动补偿，请人工处理")
        lead_id = int(original.target_id)
        lead = session.execute(
            select(CrmLead).where(CrmLead.id == lead_id).with_for_update()
        ).scalars().first()
        if lead is None:
            raise NotFoundError(f"意向客户线索不存在：lead_id={lead_id}")
        original_after = original.after.get("owner_employee_id")
        original_before = original.before.get("owner_employee_id")
        if original_before is None or original_after is None:
            raise ValidationFailed("原操作缺少跟进人快照，无法自动补偿")
        if int(lead.owner_employee_id) != int(original_after):
            raise ConflictError(
                "线索跟进人已变化，与原操作结果不一致，无法自动补偿，请人工处理"
            )
        before = {"owner_employee_id": int(lead.owner_employee_id)}
        after = {"owner_employee_id": int(original_before)}
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(lead.id),
            target_label=f"线索「{lead.customer_name}」#{lead.id}",
            before=before,
            after=after,
            changes=build_changes(before, after, {"owner_employee_id": "跟进人"}),
            summary=(
                f"补偿操作：将线索 #{lead.id} 的跟进人由员工#{before['owner_employee_id']} "
                f"恢复为员工#{after['owner_employee_id']}"
            ),
            risk_level="high",
            action_type="high_risk",
            requires_reason=True,
            reversible=False,
            warnings=["补偿操作只恢复跟进人，不删除已创建的线索或历史日志"],
            scope=[
                {
                    "table": "crm_lead",
                    "target_id": str(lead.id),
                    "purpose": "恢复原操作前的线索跟进人",
                }
            ],
            metadata={
                "action": "update_owner",
                "compensate_of_request_id": original.request_id,
                "permission_check": f"角色 {operator.operator_role} 允许补偿",
            },
        )


class CrmLeadCreateAction(WriteAction):
    """M3-01 意向客户录入：写操作网关内的线索新建（必填校验 + 重复提醒 + 录入回执）。"""

    action_id = "crm.lead.create"
    module_name = "zenan"
    title = "新增意向客户线索"
    description = (
        "按用户确认后的字段新建 crm_lead 线索（status=new）。"
        "提交前会校验必填项与跟进人权限；姓名+手机号命中重复客户时默认阻断，"
        "必须显式传 allow_duplicate=true 才能继续；疑似重复会在 warnings 中提示。"
        "属于写操作，只生成预览；必须用户确认且通过独立模型审计后才会写入。"
    )
    target_table = "crm_lead"
    input_schema = {
        "type": "object",
        "properties": {
            "customer_name": {"type": "string", "description": "客户姓名（必填）"},
            "contact_info": {"type": "string", "description": "联系方式：手机号/邮箱/微信（必填）"},
            "gender": {"type": "string", "enum": ["M", "F", "U"], "description": "性别，默认 U"},
            "age": {"type": "integer", "description": "年龄（10-70）"},
            "education_level": {"type": "string", "description": "学历背景"},
            "intended_country": {"type": "string", "description": "意向国家/地区"},
            "intended_major": {"type": "string", "description": "意向专业/项目"},
            "background_info": {"type": "string", "description": "背景信息（JSON 或文本）"},
            "source_channel": {"type": "string", "description": "来源渠道"},
            "remark": {"type": "string", "description": "备注"},
            "owner_employee_id": {
                "type": "integer",
                "description": "跟进员工ID（sys_user.id，必须是状态正常的员工账号）；员工只能填自己",
            },
            "allow_duplicate": {
                "type": "boolean",
                "description": "已确认重复仍要新建时显式传 true",
            },
        },
        "required": ["customer_name", "contact_info"],
        "additionalProperties": False,
    }

    @staticmethod
    def _resolve_owner(
        session: Session, operator: OperatorContext, raw_owner: Any
    ) -> tuple[int, str]:
        if operator.operator_role not in CRM_WRITE_ROLES:
            raise PermissionDenied(
                f"权限不足：角色 {operator.operator_role} 不能新增客户线索"
            )
        if operator.operator_role == "employee" and raw_owner in (None, ""):
            owner_id = int(operator.operator_id)
        else:
            owner_id = _int_param({"owner_employee_id": raw_owner}, "owner_employee_id", "跟进人员工ID")
        if operator.operator_role == "employee" and owner_id != int(operator.operator_id):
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
        label = (
            (owner.real_name or "").strip()
            or (owner.username or "").strip()
            or f"员工#{owner.id}"
        )
        return owner_id, label

    @staticmethod
    def _contact_duplicate(session: Session, contact_info: str | None) -> CrmLead | None:
        if not contact_info:
            return None
        return session.execute(
            select(CrmLead)
            .where(CrmLead.is_merged == 0)
            .where(CrmLead.contact_info == contact_info)
            .order_by(CrmLead.id.asc())
        ).scalars().first()

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        name = _clean_str(params.get("customer_name"), 64)
        if not name:
            raise ValidationFailed("缺少必填字段 customer_name（客户姓名）")
        contact = _clean_str(params.get("contact_info"), 128)
        if not contact:
            raise ValidationFailed("缺少必填字段 contact_info（联系方式）")
        owner_id, owner_label = self._resolve_owner(
            session, operator, params.get("owner_employee_id")
        )

        gender_raw = _clean_str(params.get("gender"), 8)
        gender = gender_raw if gender_raw in ("M", "F", "U") else "U"
        age_raw = params.get("age")
        age: int | None = None
        if age_raw not in (None, ""):
            if isinstance(age_raw, bool):
                raise ValidationFailed("age 必须是整数")
            try:
                age_value = int(age_raw)
            except (TypeError, ValueError):
                raise ValidationFailed("age 必须是整数")
            if age_value < 10 or age_value > 70:
                raise ValidationFailed("age 必须在 10-70 之间")
            age = age_value
        education_raw = _clean_str(params.get("education_level"), 64)
        education_level = _clean_str(
            EDUCATION_LABELS.get(education_raw, education_raw) if education_raw else None, 64
        )
        background_raw = params.get("background_info")
        if isinstance(background_raw, dict):
            background_info = json.dumps(background_raw, ensure_ascii=False, default=str)
        else:
            background_info = _clean_str(background_raw, 4000) if background_raw else None
        source_channel = _clean_str(params.get("source_channel"), 64)
        intended_country = _clean_str(params.get("intended_country"), 128)
        intended_major = _clean_str(params.get("intended_major"), 128)
        remark_raw = params.get("remark")
        remark = _clean_str(remark_raw, 4000) if remark_raw else None
        allow_duplicate = bool(params.get("allow_duplicate", False))

        dedupe = find_duplicates(session, name, contact)
        contact_dup = self._contact_duplicate(session, contact)
        warnings: list[str] = []
        if dedupe["is_duplicate"]:
            top = dedupe["candidates"][0]
            if not allow_duplicate:
                raise ValidationFailed(
                    f"发现重复客户：线索 #{top['lead_id']}（{top.get('note') or '姓名+手机号均匹配'}）。"
                    "请先调用查重/合并流程，或确认仍要新建时传 allow_duplicate=true"
                )
            warnings.append(
                f"已确认重复仍要新建：存在重复线索 #{top['lead_id']}（{top.get('note') or ''}）"
            )
        elif dedupe["match_level"] == "suspected":
            top = dedupe["candidates"][0]
            warnings.append(
                f"疑似重复：线索 #{top['lead_id']}（{top.get('note') or ''}），请确认是否需要合并"
            )
        if contact_dup is not None and contact_dup.id != (dedupe["candidates"][0]["lead_id"] if dedupe["candidates"] else None):
            if not allow_duplicate:
                raise ValidationFailed(
                    f"发现重复联系方式：线索 #{contact_dup.id} 已使用同一联系方式。"
                    "请先调用查重/合并流程，或确认仍要新建时传 allow_duplicate=true"
                )
            warnings.append(f"已确认重复仍要新建：联系方式与线索 #{contact_dup.id} 相同")
        if dedupe["candidates"]:
            warnings.append(
                f"查重候选 {len(dedupe['candidates'])} 条，命中方式：{','.join(dedupe.get('matched_by') or []) or '无'}"
            )

        after = {
            "customer_name": name,
            "contact_info": contact,
            "gender": gender,
            "age": age,
            "education_level": education_level,
            "intended_country": intended_country,
            "intended_major": intended_major,
            "background_info": background_info,
            "source_channel": source_channel,
            "status": "new",
            "owner_employee_id": owner_id,
            "remark": remark,
            "is_merged": 0,
        }
        changes = build_changes({}, after, REPORT_WRITEBACK_FIELD_LABELS)
        permission_check = f"角色 {operator.operator_role} 允许新增 CRM 线索，跟进人：{owner_label}"
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=None,
            target_label=f"新线索「{name}」（跟进人：{owner_label}）",
            before={},
            after=after,
            changes=changes,
            summary=(
                f"新增意向客户线索：「{name}」，联系方式 {contact}，"
                f"跟进人「{owner_label}」，初始状态「新线索」"
            ),
            risk_level="medium",
            action_type="db_write",
            requires_reason=False,
            reversible=False,
            warnings=warnings,
            scope=[
                {
                    "table": "crm_lead",
                    "target_id": f"new:{name}",
                    "purpose": "新增意向客户线索",
                }
            ],
            metadata={
                "action": "create",
                "owner_employee_id": owner_id,
                "owner_name": owner_label,
                "request_id": ctx.request_id,
                "permission_check": permission_check,
                "duplicates": dedupe.get("candidates") or [],
                "allow_duplicate": allow_duplicate,
            },
        )

    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        after = plan.after
        lead = CrmLead(
            customer_name=after.get("customer_name") or "未命名客户",
            contact_info=after.get("contact_info"),
            gender=after.get("gender") or "U",
            age=after.get("age"),
            education_level=after.get("education_level"),
            intended_country=after.get("intended_country"),
            intended_major=after.get("intended_major"),
            background_info=after.get("background_info"),
            status="new",
            source_channel=after.get("source_channel"),
            owner_employee_id=int(after.get("owner_employee_id")),
            remark=after.get("remark"),
            is_merged=0,
        )
        session.add(lead)
        session.flush()
        created_at = lead.create_time
        return {
            "lead_id": int(lead.id),
            "created": True,
            "customer_name": lead.customer_name,
            "status": lead.status,
            "owner_employee_id": int(lead.owner_employee_id),
            "receipt_no": f"CJ-{int(lead.id):06d}",
            "created_at": created_at.isoformat(timespec="seconds") if created_at else None,
        }

    def resolve_target_id(self, result: dict[str, Any]) -> Any:
        return result.get("lead_id")

    def build_compensate_plan(
        self,
        session: Session,
        original: PreviousOperation,
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        if operator.operator_role not in COMPENSATE_ROLES:
            raise PermissionDenied("权限不足：只有管理员或经理可以执行补偿/回滚")
        raise ValidationFailed("新建线索操作不支持自动补偿，请人工处理")


def build_default_registry() -> ActionRegistry:
    """构造 zenan_service 的写操作 Action 注册表（后续模块在此/各模块处注册）。"""
    from backend.zenan_service.services.dedupe_actions import CrmLeadMergeAction
    from backend.zenan_service.services.profile_actions import (
        ProfileFieldUpdateAction,
        ProfileMergeAction,
        ProfileReviewDecideAction,
        ProfileRuleUpdateAction,
    )

    registry = ActionRegistry()
    registry.register(CrmLeadUpdateStatusAction())
    registry.register(CrmLeadCreateAction())
    registry.register(CrmLeadUpsertFromReportAction())
    registry.register(CrmLeadMergeAction())
    registry.register(ProfileFieldUpdateAction())
    registry.register(ProfileMergeAction())
    registry.register(ProfileRuleUpdateAction())
    registry.register(ProfileReviewDecideAction())
    return registry
