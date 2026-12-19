"""M1-07 客户归并写操作 Action（crm.lead.merge）。

合并走 M3-12 通用写操作网关：preview → 用户确认 → 独立模型审计 → 事务写库。
本模块只声明预案与执行逻辑，不直接 commit；不覆盖目标线索已有的非空字段。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.zenan_service.errors import (
    ConflictError,
    NotFoundError,
    PermissionDenied,
    ValidationFailed,
)
from backend.zenan_service.models import CrmFollowUp, CrmLead, CustomerMergeLog
from backend.zenan_service.services.crm_actions import (
    CRM_WRITE_ROLES,
    _int_param,
    _lead_label,
)
from backend.zenan_service.services.lead_dedupe import (
    MATCH_SUSPECTED,
    extract_phone,
    match_lead,
    normalize_name,
)
from backend.zenan_service.services.write_actions import (
    ActionContext,
    OperatorContext,
    WriteAction,
    WritePlan,
    build_changes,
)

# 目标线索为空时，可从来源线索补齐的字段（不覆盖非空值，不碰 status/lost_reason/owner）。
MERGE_FILL_FIELDS = (
    "contact_info",
    "gender",
    "age",
    "education_level",
    "intended_country",
    "intended_major",
    "background_info",
    "customer_profile_id",
    "source_channel",
    "remark",
)

MERGE_FIELD_LABELS = {
    "contact_info": "联系方式",
    "gender": "性别",
    "age": "年龄",
    "education_level": "学历",
    "intended_country": "意向国家",
    "intended_major": "意向专业",
    "background_info": "客户背景",
    "customer_profile_id": "客户画像ID",
    "source_channel": "来源渠道",
    "remark": "备注",
}

_PLAN_LABELS = {
    "source_is_merged": "来源线索已合并标记",
    "source_merged_into_id": "来源线索并入目标",
    "follow_up_lead_id": "跟进记录归属线索",
    "target_fields": "目标线索字段（补齐空值）",
}


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _serialize_lead(lead: CrmLead) -> dict[str, Any]:
    """把线索整行序列化为可 JSON 存储的快照（datetime → ISO 字符串）。"""
    snapshot: dict[str, Any] = {}
    for column in CrmLead.__table__.columns:
        value = getattr(lead, column.name)
        if isinstance(value, datetime):
            value = value.isoformat(timespec="seconds")
        snapshot[column.name] = value
    return snapshot


class CrmLeadMergeAction(WriteAction):
    """把来源线索合并进目标线索：迁移跟进记录、补齐目标空字段、来源留痕不删除。"""

    action_id = "crm.lead.merge"
    module_name = "zenan"
    title = "合并重复的意向客户线索"
    description = (
        "把来源线索（source_lead_id）合并进目标线索（target_lead_id）：来源线索的跟进记录迁移到目标线索，"
        "目标线索的空字段由来源线索补齐（不覆盖目标已有值），来源线索标记为已合并并写入 customer_merge_log 留痕。"
        "属于高风险写操作，只生成预览；必须填写 reason、用户确认且通过独立模型审计后才会写入；不支持自动补偿。"
    )
    target_table = "crm_lead"
    input_schema = {
        "type": "object",
        "properties": {
            "source_lead_id": {"type": "integer", "description": "被合并的来源线索 crm_lead.id"},
            "target_lead_id": {"type": "integer", "description": "保留的目标线索 crm_lead.id"},
        },
        "required": ["source_lead_id", "target_lead_id"],
        "additionalProperties": False,
    }

    @staticmethod
    def _load_lead(session: Session, lead_id: Any, label: str) -> CrmLead:
        lead = session.execute(
            select(CrmLead).where(CrmLead.id == lead_id).with_for_update()
        ).scalars().first()
        if lead is None:
            raise NotFoundError(f"{label}不存在：lead_id={lead_id}")
        return lead

    @staticmethod
    def _check_permission(source: CrmLead, target: CrmLead, operator: OperatorContext) -> str:
        role = operator.operator_role
        if role not in CRM_WRITE_ROLES:
            raise PermissionDenied(f"权限不足：角色 {role} 不能合并客户线索")
        if role in ("admin", "manager"):
            return f"角色 {role} 允许合并任意客户线索"
        source_owner = int(source.owner_employee_id) if source.owner_employee_id else 0
        target_owner = int(target.owner_employee_id) if target.owner_employee_id else 0
        if source_owner == int(operator.operator_id) and target_owner == int(operator.operator_id):
            return f"角色 employee 且为来源与目标线索的共同负责员工（operator_id={operator.operator_id}），允许合并"
        raise PermissionDenied("权限不足：员工只能合并本人负责的两条线索")

    @staticmethod
    def _follow_ups(session: Session, lead_id: int) -> list[CrmFollowUp]:
        return list(
            session.execute(
                select(CrmFollowUp)
                .where(CrmFollowUp.lead_id == int(lead_id))
                .order_by(CrmFollowUp.id.asc())
            ).scalars().all()
        )

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        source_id = _int_param(params, "source_lead_id", "来源线索ID")
        target_id = _int_param(params, "target_lead_id", "目标线索ID")
        if source_id == target_id:
            raise ValidationFailed("来源线索与目标线索不能是同一条线索")

        source = self._load_lead(session, source_id, "来源线索")
        target = self._load_lead(session, target_id, "目标线索")
        authorization = self._check_permission(source, target, operator)

        if int(source.is_merged or 0) != 0:
            raise ValidationFailed(f"来源线索 #{source.id} 已合并，不能重复合并")
        if int(target.is_merged or 0) != 0:
            raise ValidationFailed(f"目标线索 #{target.id} 已合并，不能作为合并目标")

        match = match_lead(target, normalize_name(source.customer_name), extract_phone(source.contact_info))
        if match is None:
            raise ValidationFailed(
                "来源线索与目标线索的姓名和手机号都不一致，拒绝合并；请人工核对后重试"
            )

        target_before: dict[str, Any] = {}
        target_after: dict[str, Any] = {}
        filled_fields: list[str] = []
        for field in MERGE_FILL_FIELDS:
            current = getattr(target, field)
            target_before[field] = current
            value = current
            if _is_empty(current):
                source_value = getattr(source, field)
                if not _is_empty(source_value):
                    value = source_value
                    filled_fields.append(field)
            target_after[field] = value

        follow_ups = self._follow_ups(session, int(source.id))
        follow_up_ids = [int(row.id) for row in follow_ups]

        before = {
            "source_is_merged": int(source.is_merged or 0),
            "source_merged_into_id": source.merged_into_id,
            "target_fields": target_before,
            "follow_up_lead_id": int(source.id),
        }
        after = {
            "source_is_merged": 1,
            "source_merged_into_id": int(target.id),
            "target_fields": target_after,
            "follow_up_lead_id": int(target.id),
        }
        changes = build_changes(before, after, _PLAN_LABELS)

        warnings = [
            "合并后来源线索会标记为已合并（is_merged=1，merged_into_id 指向目标线索），原记录保留不删除",
            "来源线索的跟进记录会迁移到目标线索；目标线索已有的非空字段不会被覆盖",
            "合并留痕写入 customer_merge_log（含来源线索合并前完整快照），不支持自动补偿，如需恢复请按快照人工处理",
        ]
        if match.get("match_level") == MATCH_SUSPECTED:
            warnings.append(
                "仅命中姓名或手机号其中一项（疑似重复），请确认确为同一客户后再合并"
            )

        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(target.id),
            target_label=f"{_lead_label(target)}（并入来源线索 #{source.id}）",
            before=before,
            after=after,
            changes=changes,
            summary=(
                f"将来源线索{_lead_label(source)}合并进目标线索{_lead_label(target)}："
                f"迁移跟进记录 {len(follow_up_ids)} 条，补齐目标空字段 {len(filled_fields)} 个"
                + (
                    "（" + "、".join(MERGE_FIELD_LABELS[f] for f in filled_fields) + "）"
                    if filled_fields
                    else ""
                )
                + "；来源线索标记为已合并并保留原记录"
            ),
            risk_level="high",
            action_type="high_risk",
            requires_reason=True,
            reversible=False,
            warnings=warnings,
            scope=[
                {
                    "table": "crm_lead",
                    "target_id": str(source.id),
                    "purpose": "来源线索标记为已合并（is_merged=1、merged_into_id=目标线索）",
                },
                {
                    "table": "crm_lead",
                    "target_id": str(target.id),
                    "purpose": "目标线索补齐来源线索的非空字段（仅空字段）",
                },
                {
                    "table": "crm_follow_up",
                    "target_id": f"lead:{source.id}",
                    "purpose": "来源线索的跟进记录迁移到目标线索",
                },
                {
                    "table": "customer_merge_log",
                    "target_id": f"new:{source.id}->{target.id}",
                    "purpose": "写入合并留痕（含来源线索合并前完整快照）",
                },
            ],
            metadata={
                "action": "merge",
                "source_lead_id": int(source.id),
                "target_lead_id": int(target.id),
                "source_customer_name": source.customer_name,
                "target_customer_name": target.customer_name,
                "filled_fields": filled_fields,
                "follow_up_ids": follow_up_ids,
                "follow_up_count": len(follow_up_ids),
                "match_level": match.get("match_level"),
                "matched_by": match.get("matched_by"),
                "request_id": ctx.request_id,
                "permission_check": authorization,
                "resolved_params": {
                    "source_lead_id": int(source.id),
                    "target_lead_id": int(target.id),
                },
            },
        )

    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        meta = plan.metadata or {}
        source_id = int(meta.get("source_lead_id") or 0)
        target_id = int(meta.get("target_lead_id") or 0)
        source = session.execute(
            select(CrmLead).where(CrmLead.id == source_id).with_for_update()
        ).scalars().first()
        target = session.execute(
            select(CrmLead).where(CrmLead.id == target_id).with_for_update()
        ).scalars().first()
        if source is None:
            raise NotFoundError(f"来源线索不存在：lead_id={source_id}")
        if target is None:
            raise NotFoundError(f"目标线索不存在：lead_id={target_id}")
        if int(source.is_merged or 0) != 0 or int(target.is_merged or 0) != 0:
            raise ConflictError("线索状态已变化（已被合并），请重新发起合并")

        # 合并前快照（来源线索整行）与跟进记录 ID 先取，再改数据
        snapshot_lead = _serialize_lead(source)
        follow_ups = self._follow_ups(session, source_id)
        follow_up_ids = [int(row.id) for row in follow_ups]

        # 目标线索只补齐空字段，不覆盖已有非空值
        filled_fields: list[str] = []
        target_fields_after = plan.after.get("target_fields") or {}
        for field in MERGE_FILL_FIELDS:
            if field not in target_fields_after:
                continue
            new_value = target_fields_after[field]
            if _is_empty(getattr(target, field)) and not _is_empty(new_value):
                setattr(target, field, new_value)
                filled_fields.append(field)

        if follow_up_ids:
            session.execute(
                update(CrmFollowUp)
                .where(CrmFollowUp.lead_id == source_id)
                .values(lead_id=target_id)
            )

        source.is_merged = 1
        source.merged_into_id = target_id
        source.update_time = datetime.now()

        request_id = meta.get("request_id") or ""
        log_row = CustomerMergeLog(
            entity_type="lead",
            source_id=source_id,
            target_id=target_id,
            snapshot_json={
                "lead": snapshot_lead,
                "target_lead_id": target_id,
                "follow_up_ids": follow_up_ids,
                "filled_fields": filled_fields,
                "merged_by_request_id": request_id,
                "merged_at": datetime.now().isoformat(timespec="seconds"),
            },
            operator_id=int(operator.operator_id),
            request_id=request_id or None,
        )
        session.add(log_row)
        session.flush()
        return {
            "source_lead_id": source_id,
            "target_lead_id": target_id,
            "merged": True,
            "moved_follow_ups": len(follow_up_ids),
            "filled_fields": filled_fields,
            "merge_log_id": int(log_row.id),
        }
