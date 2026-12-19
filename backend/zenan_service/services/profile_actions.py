"""M1-03 二期画像写操作：字段人工修改（写证据+锁）与潜在→正式合并。

两者均注册到 M3-12 通用写操作网关：LLM 只能 preview，员工确认后经过独立审计再在
同一事务内写库；本模块不直接 commit。
"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.zenan_service.errors import (
    ConflictError,
    NotFoundError,
    PermissionDenied,
    ValidationFailed,
)
from backend.zenan_service.models import (
    CrmLead,
    CustomerProfile,
    PotentialCustomerProfile,
    ProfileReview,
    ProfileRule,
)
from backend.zenan_service.services.profile_evidence_service import (
    _get_subject_row,
    _load_subject_state,
    append_manual_field_evidence,
    evaluate_and_write_cache,
    merge_potential_to_formal,
)
from backend.zenan_service.services.profile_engine import compute_field_states
from backend.zenan_service.services.profile_rule_service import validate_rule_payload
from backend.zenan_service.services.profile_fields import (
    FIELD_LABELS,
    FIELD_ORDER,
    normalize_field,
)
from backend.zenan_service.services.write_actions import (
    ActionContext,
    OperatorContext,
    WriteAction,
    WritePlan,
    build_changes,
)

SUBJECT_LABELS = {"potential": "潜在画像", "formal": "正式画像"}


def _check_write_permission(
    session: Session,
    operator: OperatorContext,
    subject_type: str,
    row: Any,
) -> str:
    """按 m04165 决策 3A 校验画像写权限，返回可写入审计载荷的授权说明。"""
    role = operator.operator_role
    label = SUBJECT_LABELS.get(subject_type, subject_type)
    if role in ("admin", "manager"):
        return f"角色 {role} 允许修改{label}"
    if role not in ("team_leader", "employee"):
        raise PermissionDenied(f"权限不足：角色 {role} 不能修改客户画像")
    if subject_type == "potential":
        if role == "team_leader":
            return "角色 team_leader 允许修改潜在画像"
        raise PermissionDenied(
            "权限不足：employee 不能修改潜在画像，仅 team_leader/manager/admin 可修改"
        )
    # 正式画像：先看是否关联 crm_lead
    leads = session.execute(
        select(CrmLead).where(CrmLead.customer_profile_id == row.id)
    ).scalars().all()
    if role == "team_leader":
        if not leads:
            raise PermissionDenied(
                "权限不足：该正式画像未关联 crm_lead，仅 manager/admin 可修改"
            )
        return f"角色 team_leader 允许修改正式画像（关联 crm_lead {len(leads)} 条）"
    # employee：仅本人负责的 crm_lead 关联的正式画像
    if not leads:
        raise PermissionDenied(
            "权限不足：employee 仅可修改本人负责 crm_lead 关联的正式画像"
        )
    if not any(
        int(lead.owner_employee_id) == int(operator.operator_id) for lead in leads
    ):
        raise PermissionDenied(
            "权限不足：employee 仅可修改本人负责 crm_lead 关联的正式画像"
        )
    return (
        f"角色 employee 且为关联 crm_lead 负责员工（operator_id={operator.operator_id}），"
        "允许修改正式画像"
    )


def _field_label(field_key: str) -> str:
    labels = FIELD_LABELS.get(field_key)
    if labels:
        return labels[0]
    return field_key


def _subject_label(subject_type: str, row: Any) -> str:
    name = getattr(row, "customer_name", None) or "未命名"
    kind = SUBJECT_LABELS.get(subject_type, subject_type)
    return f"{kind}「{name}」#{row.id}"


def _load_subject_for_update(
    session: Session, subject_type: str, subject_id: Any
) -> Any:
    if subject_type not in ("potential", "formal"):
        raise ValidationFailed("subject_type 必须是 potential 或 formal")
    if isinstance(subject_id, bool) or subject_id is None:
        raise ValidationFailed("缺少参数 subject_id")
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        raise ValidationFailed("subject_id 必须是整数")
    if sid <= 0:
        raise ValidationFailed("subject_id 必须是正整数")
    row = _get_subject_row(session, subject_type, sid, for_update=True)
    if row is None:
        raise NotFoundError(f"{SUBJECT_LABELS.get(subject_type, subject_type)}不存在：id={sid}")
    return row


class ProfileFieldUpdateAction(WriteAction):
    action_id = "profile.field.update"
    module_name = "zenan"
    title = "人工修改画像字段并锁定"
    description = (
        "修改客户画像（潜在/正式）的标准字段值：写入 employee_verified 证据并加人工锁，"
        "覆盖自动抽取值，直到下一次员工修改；M1-02 后续自动抽取不会覆盖人工锁值。"
        "只生成预览，必须用户确认且通过独立模型审计后才会写入。"
    )
    target_table = "profile_evidence"
    input_schema = {
        "type": "object",
        "properties": {
            "subject_type": {
                "type": "string",
                "enum": ["potential", "formal"],
                "description": "subject_type：potential=潜在画像，formal=正式画像",
            },
            "subject_id": {"type": "integer", "description": "画像主键"},
            "field_key": {
                "type": "string",
                "enum": list(FIELD_ORDER),
                "description": "标准字段名（22 字段之一）",
            },
            "value": {"description": "新值，按字段口径归一化后写入"},
        },
        "required": ["subject_type", "subject_id", "field_key", "value"],
        "additionalProperties": False,
    }

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        subject_type = params.get("subject_type")
        row = _load_subject_for_update(session, subject_type, params.get("subject_id"))
        authorization = _check_write_permission(session, operator, subject_type, row)
        if subject_type == "potential" and row.formal_profile_id:
            raise ConflictError(
                f"潜在画像 #{row.id} 已合并到正式画像 #{row.formal_profile_id}，请修改正式画像"
            )

        field_key = params.get("field_key")
        if not isinstance(field_key, str) or field_key not in FIELD_ORDER:
            raise ValidationFailed(
                "参数 field_key 非法，可选值：" + "/".join(FIELD_ORDER)
            )
        if "value" not in params:
            raise ValidationFailed("缺少参数 value")
        normalized = normalize_field(field_key, params.get("value"))
        if normalized is None:
            raise ValidationFailed(f"字段「{_field_label(field_key)}」的新值不合法或为空")
        new_value = normalized[0]

        state = _load_subject_state(session, subject_type, int(row.id))
        field_states = compute_field_states(
            state["fields"],
            state["evidence"],
            source_type=state["default_source_type"],
        )["fields"]
        current = field_states.get(field_key) or {}
        before = {
            "value": current.get("value"),
            "is_manual_lock": bool(current.get("locked")),
        }
        after = {"value": new_value, "is_manual_lock": True}
        if before == after:
            raise ValidationFailed(
                f"字段「{_field_label(field_key)}」已经锁定为该值，无需重复修改"
            )

        changes = build_changes(
            before, after, {"value": _field_label(field_key), "is_manual_lock": "人工锁定"}
        )
        warnings: list[str] = []
        if current.get("needs_review"):
            warnings.append("该字段当前存在多个冲突来源，本次人工值将作为锁定值覆盖冲突")
        if current.get("locked"):
            warnings.append("该字段此前已有人工锁定值，本次修改会解除旧锁定并写入新值")
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(row.id),
            target_label=_subject_label(subject_type, row),
            before=before,
            after=after,
            changes=changes,
            summary=(
                f"将{_subject_label(subject_type, row)}的「{_field_label(field_key)}」"
                f"由「{before.get('value')}」改为「{new_value}」并锁定"
            ),
            risk_level="high",
            action_type="high_risk",
            requires_reason=True,
            reversible=False,
            warnings=warnings,
            scope=[
                {
                    "table": "profile_evidence",
                    "target_id": f"{subject_type}:{row.id}",
                    "purpose": (
                        f"追加 employee_verified 证据并锁定字段 {field_key}；"
                        "如已有旧锁定值则将其标记 superseded"
                    ),
                },
                {
                    "table": (
                        "potential_customer_profile"
                        if subject_type == "potential"
                        else "customer_profile"
                    ),
                    "target_id": str(row.id),
                    "purpose": "按更新后的证据账本重算画像字段/维度/产品匹配并回写缓存字段",
                },
            ],
            metadata={
                "subject_type": subject_type,
                "subject_id": int(row.id),
                "field_key": field_key,
                "value": new_value,
                "request_id": ctx.request_id,
                "permission_check": authorization,
            },
        )

    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        subject_type = plan.metadata.get("subject_type")
        subject_id = int(plan.metadata.get("subject_id"))
        field_key = plan.metadata.get("field_key")
        value = plan.metadata.get("value")
        row = _load_subject_for_update(session, subject_type, subject_id)
        if subject_type == "potential" and row.formal_profile_id:
            raise ConflictError(
                f"潜在画像 #{row.id} 已合并到正式画像 #{row.formal_profile_id}，请修改正式画像"
            )
        evidence = append_manual_field_evidence(
            session,
            subject_type=subject_type,
            subject_id=subject_id,
            field_key=field_key,
            value=value,
            operator_id=operator.operator_id,
            request_id=plan.metadata.get("request_id"),
        )
        cache = evaluate_and_write_cache(
            session, subject_type, subject_id, operator_id=operator.operator_id
        )
        return {
            "subject_type": subject_type,
            "subject_id": subject_id,
            "field_key": field_key,
            "value": value,
            "evidence_id": evidence.id if evidence is not None else None,
            "cache": cache,
        }


class ProfileMergeAction(WriteAction):
    action_id = "profile.merge"
    module_name = "zenan"
    title = "潜在画像合并到正式画像"
    description = (
        "把潜在画像的证据账本复制到指定正式画像，并在正式画像上重算维度/产品匹配缓存；"
        "潜在画像证据标记 merged 保留，formal_profile_id 回填。确认后才会执行。"
    )
    target_table = "potential_customer_profile"
    input_schema = {
        "type": "object",
        "properties": {
            "potential_id": {"type": "integer", "description": "潜在画像主键"},
            "formal_profile_id": {"type": "integer", "description": "候选正式画像主键"},
        },
        "required": ["potential_id", "formal_profile_id"],
        "additionalProperties": False,
    }

    def _load_potential_for_update(self, session: Session, potential_id: Any) -> PotentialCustomerProfile:
        if isinstance(potential_id, bool) or potential_id is None:
            raise ValidationFailed("缺少参数 potential_id")
        try:
            pid = int(potential_id)
        except (TypeError, ValueError):
            raise ValidationFailed("potential_id 必须是整数")
        if pid <= 0:
            raise ValidationFailed("potential_id 必须是正整数")
        stmt = select(PotentialCustomerProfile).where(PotentialCustomerProfile.id == pid).with_for_update()
        row = session.scalars(stmt).first()
        if row is None:
            raise NotFoundError(f"潜在画像不存在：potential_id={pid}")
        return row

    def _load_formal_for_update(self, session: Session, formal_profile_id: Any) -> CustomerProfile:
        if isinstance(formal_profile_id, bool) or formal_profile_id is None:
            raise ValidationFailed("缺少参数 formal_profile_id")
        try:
            fid = int(formal_profile_id)
        except (TypeError, ValueError):
            raise ValidationFailed("formal_profile_id 必须是整数")
        if fid <= 0:
            raise ValidationFailed("formal_profile_id 必须是正整数")
        stmt = select(CustomerProfile).where(CustomerProfile.id == fid).with_for_update()
        row = session.scalars(stmt).first()
        if row is None:
            raise NotFoundError(f"正式画像不存在：formal_profile_id={fid}")
        return row

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        potential = self._load_potential_for_update(session, params.get("potential_id"))
        formal = self._load_formal_for_update(session, params.get("formal_profile_id"))
        auth_potential = _check_write_permission(session, operator, "potential", potential)
        auth_formal = _check_write_permission(session, operator, "formal", formal)
        if potential.formal_profile_id:
            if int(potential.formal_profile_id) == int(formal.id):
                raise ValidationFailed(
                    f"潜在画像 #{potential.id} 已合并到正式画像 #{formal.id}，无需重复合并"
                )
            raise ConflictError(
                f"潜在画像 #{potential.id} 已合并到正式画像 #{potential.formal_profile_id}，不能再合并到 #{formal.id}"
            )
        before = {
            "formal_profile_id": None,
            "formal_customer_name": formal.customer_name or potential.customer_name,
        }
        after = {
            "formal_profile_id": int(formal.id),
            "formal_customer_name": formal.customer_name or potential.customer_name,
        }
        changes = build_changes(
            before, after, {"formal_profile_id": "关联正式画像"}
        )
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(potential.id),
            target_label=_subject_label("potential", potential),
            before=before,
            after=after,
            changes=changes,
            summary=(
                f"将{_subject_label('potential', potential)}合并到"
                f"{_subject_label('formal', formal)}：回填 formal_profile_id、"
                "把潜在证据账本复制到正式画像并将原证据标记 merged、重算并回写正式画像匹配缓存"
            ),
            risk_level="high",
            action_type="high_risk",
            requires_reason=True,
            reversible=False,
            warnings=[
                "合并后潜在画像的 active 证据标记为 merged 并保留，正式画像获得同值证据"
            ],
            scope=[
                {
                    "table": "potential_customer_profile",
                    "target_id": str(potential.id),
                    "purpose": "回填 formal_profile_id，关联到目标正式画像",
                },
                {
                    "table": "profile_evidence",
                    "target_id": f"potential:{potential.id}->formal:{formal.id}",
                    "purpose": (
                        "复制潜在画像当前 active 证据到正式画像账本；"
                        "把潜在画像原证据状态标记为 merged（保留不删除）"
                    ),
                },
                {
                    "table": "customer_profile",
                    "target_id": str(formal.id),
                    "purpose": "按合并后的证据账本重算并回写正式画像缓存字段",
                },
            ],
            metadata={
                "potential_id": int(potential.id),
                "formal_profile_id": int(formal.id),
                "request_id": ctx.request_id,
                "permission_check": f"{auth_potential}；{auth_formal}",
            },
        )

    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        potential = self._load_potential_for_update(session, plan.metadata.get("potential_id"))
        formal = self._load_formal_for_update(session, plan.metadata.get("formal_profile_id"))
        merged = merge_potential_to_formal(session, potential, formal)
        return {
            "potential_id": int(potential.id),
            "formal_id": int(formal.id),
            "formal_profile_id": int(potential.formal_profile_id or formal.id),
            "merged_evidence": merged.get("merged_evidence", 0),
            "cache": merged.get("cache"),
        }


def _bump_rule_version(version: Any) -> str:
    text = str(version or "").strip()
    parts = text.split(".") if text else []
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        return f"{parts[0]}.{parts[1]}.{int(parts[2]) + 1}"
    if text:
        return f"{text}.1"
    return "0.0.1"


def _require_rule_role(operator: OperatorContext) -> str:
    role = operator.operator_role
    if role not in ("admin", "manager"):
        raise PermissionDenied(f"权限不足：角色 {role} 不能修改画像规则")
    return f"角色 {role} 允许修改画像规则"


class ProfileRuleUpdateAction(WriteAction):
    """M1-05 人工复核后修改画像规则：走写操作网关，保留修改日志。"""

    action_id = "profile.rule.update"
    module_name = "zenan"
    title = "修改画像规则"
    description = "修改某条画像规则的 rule_content / 名称 / 提示词 / 优先级（版本自动提升），保留修改日志"
    target_table = "profile_rule"
    input_schema = {
        "type": "object",
        "properties": {
            "rule_id": {"type": "integer", "description": "profile_rule 主键"},
            "rule_content": {"type": "object", "description": "修改后的完整 rule_content"},
            "rule_name": {"type": "string", "description": "可选，修改后的规则名称"},
            "match_prompt": {"type": "string", "description": "可选，修改后的匹配提示词"},
            "priority": {"type": "integer", "description": "可选，修改后的优先级"},
            "change_summary": {"type": "string", "description": "可选，这次修改的自然语言说明"},
        },
        "required": ["rule_id", "rule_content"],
        "additionalProperties": False,
    }

    def _load_rule(self, session: Session, rule_id: Any) -> ProfileRule:
        if isinstance(rule_id, bool) or rule_id is None:
            raise ValidationFailed("缺少参数 rule_id")
        try:
            rid = int(rule_id)
        except (TypeError, ValueError):
            raise ValidationFailed("rule_id 必须是整数")
        if rid <= 0:
            raise ValidationFailed("rule_id 必须是正整数")
        row = session.scalars(
            select(ProfileRule).where(ProfileRule.id == rid).with_for_update()
        ).first()
        if row is None:
            raise NotFoundError(f"画像规则不存在：rule_id={rid}")
        return row

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        auth = _require_rule_role(operator)
        rule = self._load_rule(session, params.get("rule_id"))
        proposed = params.get("rule_content")
        if not isinstance(proposed, dict):
            raise ValidationFailed("rule_content 必须是 JSON 对象")
        content = copy.deepcopy(proposed)
        version_bumped = False
        old_content = rule.rule_content if isinstance(rule.rule_content, dict) else {}
        if not str(content.get("rule_version") or "").strip() or content.get("rule_version") == old_content.get("rule_version"):
            content["rule_version"] = _bump_rule_version(old_content.get("rule_version"))
            version_bumped = True
        if not content.get("product_line"):
            content["product_line"] = rule.product_line

        rule_name = params.get("rule_name")
        if rule_name is None:
            rule_name = rule.rule_name
        rule_name = str(rule_name or "").strip()
        if not rule_name:
            raise ValidationFailed("rule_name 不能为空")
        match_prompt = params.get("match_prompt")
        if match_prompt is None:
            match_prompt = rule.match_prompt
        priority = params.get("priority")
        if priority is None:
            priority = rule.priority
        try:
            priority_value = int(priority or 0)
        except (TypeError, ValueError):
            raise ValidationFailed("priority 必须是整数")

        check = validate_rule_payload(
            content,
            product_line=rule.product_line,
            rule_name=rule_name,
            priority=priority_value,
        )
        if not check["valid"]:
            raise ValidationFailed("规则校验失败：" + "；".join(check["errors"]))

        change_summary = str(params.get("change_summary") or "").strip()
        before = {
            "rule_name": rule.rule_name,
            "product_line": rule.product_line,
            "priority": rule.priority,
            "status": rule.status,
            "rule_version": old_content.get("rule_version"),
            "match_prompt": rule.match_prompt,
            "rule_content": old_content,
        }
        after = {
            "rule_name": rule_name,
            "product_line": rule.product_line,
            "priority": priority_value,
            "status": rule.status,
            "rule_version": content.get("rule_version"),
            "match_prompt": match_prompt,
            "rule_content": content,
        }
        if before == after:
            raise ValidationFailed("规则内容没有任何变化")
        changes = build_changes(
            before,
            after,
            {
                "rule_name": "规则名称",
                "priority": "优先级",
                "rule_version": "规则版本",
                "match_prompt": "匹配提示词",
                "rule_content": "规则内容",
            },
        )
        summary = (
            f"修改画像规则「{rule_name}」#{rule.id}（产品线 {rule.product_line}）："
            f"{change_summary or '调整规则条件/阈值，版本提升为 ' + str(content.get('rule_version'))}"
        )
        warnings: list[str] = []
        if version_bumped:
            warnings.append(
                f"未提供新版本号，已自动把 rule_version 从 {old_content.get('rule_version')} 提升为 {content.get('rule_version')}"
            )
        warnings.append("规则修改只影响之后的新评估；历史 profile_eval_snapshot 不会自动重算")
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(rule.id),
            target_label=f"画像规则「{rule_name}」#{rule.id}",
            before=before,
            after=after,
            changes=changes,
            summary=summary,
            risk_level="high",
            action_type="high_risk",
            requires_reason=True,
            reversible=False,
            warnings=warnings,
            scope=[
                {
                    "table": "profile_rule",
                    "target_id": str(rule.id),
                    "purpose": "更新规则内容、名称、匹配提示词、优先级和版本",
                }
            ],
            metadata={
                "rule_id": int(rule.id),
                "product_line": rule.product_line,
                "request_id": ctx.request_id,
                "permission_check": auth,
                "change_summary": change_summary,
                "resolved_params": {
                    "rule_id": int(rule.id),
                    "rule_content": content,
                    "rule_name": rule_name,
                    "match_prompt": match_prompt,
                    "priority": priority_value,
                    "change_summary": change_summary,
                },
            },
        )

    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        rule = self._load_rule(session, plan.metadata.get("rule_id"))
        content = copy.deepcopy(plan.after.get("rule_content"))
        if not isinstance(content, dict):
            raise ValidationFailed("预案缺少 rule_content")
        check = validate_rule_payload(
            content,
            product_line=rule.product_line,
            rule_name=plan.after.get("rule_name"),
            priority=plan.after.get("priority"),
        )
        if not check["valid"]:
            raise ValidationFailed("规则校验失败：" + "；".join(check["errors"]))
        rule.rule_name = str(plan.after.get("rule_name") or rule.rule_name)
        rule.match_prompt = plan.after.get("match_prompt")
        rule.priority = int(plan.after.get("priority") or 0)
        rule.rule_content = content
        return {
            "rule_id": int(rule.id),
            "product_line": rule.product_line,
            "rule_name": rule.rule_name,
            "rule_version": content.get("rule_version"),
            "status": rule.status,
        }


class ProfileReviewDecideAction(WriteAction):
    """M1-05 人工复核结论：通过 / 改判 / 标记无效，判定误判样本并留痕。"""

    action_id = "profile.review.decide"
    module_name = "zenan"
    title = "提交画像复核结论"
    description = "对人工复核任务给出结论（approved 通过 / overridden 改判 / rejected 无效），并标记是否为误判样本"
    target_table = "profile_review"
    input_schema = {
        "type": "object",
        "properties": {
            "review_id": {"type": "integer", "description": "profile_review 主键"},
            "review_decision": {
                "type": "string",
                "enum": ["approved", "overridden", "rejected"],
                "description": "approved 自动结果正确 / overridden 改判 / rejected 样本无效",
            },
            "review_note": {"type": "string", "description": "复核说明"},
            "is_misjudgment": {
                "type": "boolean",
                "description": "可选，是否误判样本；overridden 默认 true，其余默认 false",
            },
            "override_result_json": {
                "type": "object",
                "description": "改判结论（overridden 必填），如 {product_line, auto_eligibility, override_eligibility, reason}",
            },
        },
        "required": ["review_id", "review_decision", "review_note"],
        "additionalProperties": False,
    }

    DECISIONS = ("approved", "overridden", "rejected")

    def _load_review(self, session: Session, review_id: Any) -> ProfileReview:
        if isinstance(review_id, bool) or review_id is None:
            raise ValidationFailed("缺少参数 review_id")
        try:
            rid = int(review_id)
        except (TypeError, ValueError):
            raise ValidationFailed("review_id 必须是整数")
        if rid <= 0:
            raise ValidationFailed("review_id 必须是正整数")
        row = session.scalars(
            select(ProfileReview).where(ProfileReview.id == rid).with_for_update()
        ).first()
        if row is None:
            raise NotFoundError(f"复核任务不存在：review_id={rid}")
        return row

    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        params = dict(params or {})
        role = operator.operator_role
        if role not in ("admin", "manager", "team_leader"):
            raise PermissionDenied(f"权限不足：角色 {role} 不能提交复核结论")
        review = self._load_review(session, params.get("review_id"))
        if review.review_status != "pending":
            raise ConflictError(f"复核任务 #{review.id} 已处理（{review.review_status}），不能重复提交")
        decision = str(params.get("review_decision") or "").strip()
        if decision not in self.DECISIONS:
            raise ValidationFailed("review_decision 必须是 approved / overridden / rejected")
        note = str(params.get("review_note") or "").strip()
        if not note:
            raise ValidationFailed("review_note 不能为空")
        override = params.get("override_result_json")
        if override is not None and not isinstance(override, dict):
            raise ValidationFailed("override_result_json 必须是 JSON 对象")
        if decision == "overridden" and not override:
            raise ValidationFailed("review_decision=overridden 时必须提供 override_result_json")
        if decision != "overridden" and override:
            raise ValidationFailed("只有 review_decision=overridden 才能提供 override_result_json")
        if "is_misjudgment" in params and params.get("is_misjudgment") is not None:
            is_misjudgment = bool(params.get("is_misjudgment"))
        else:
            is_misjudgment = decision == "overridden"

        before = {
            "review_status": review.review_status,
            "review_decision": review.review_decision,
            "review_note": review.review_note,
            "is_misjudgment": bool(review.is_misjudgment),
            "override_result_json": review.override_result_json,
        }
        after = {
            "review_status": "reviewed",
            "review_decision": decision,
            "review_note": note,
            "is_misjudgment": is_misjudgment,
            "override_result_json": override,
        }
        changes = build_changes(
            before,
            after,
            {
                "review_status": "复核状态",
                "review_decision": "复核结论",
                "review_note": "复核说明",
                "is_misjudgment": "误判样本",
                "override_result_json": "改判结果",
            },
        )
        decision_label = {"approved": "通过（自动结果正确）", "overridden": "改判（自动结果错误）", "rejected": "无效样本"}[decision]
        summary = (
            f"复核任务 #{review.id}（{SUBJECT_LABELS.get(review.subject_type, review.subject_type)}"
            f" #{review.subject_id}，产品线 {review.product_line or '全部'}）：{decision_label}"
            f"{'，标记为误判样本' if is_misjudgment else ''}；说明：{note[:120]}"
        )
        return WritePlan(
            action_id=self.action_id,
            module_name=self.module_name,
            target_table=self.target_table,
            target_id=str(review.id),
            target_label=f"复核任务 #{review.id}",
            before=before,
            after=after,
            changes=changes,
            summary=summary,
            risk_level="medium",
            action_type="manual_override",
            requires_reason=False,
            reversible=False,
            warnings=["复核结论与误判标记会保留，作为规则优化与回测的样本依据"],
            scope=[
                {
                    "table": "profile_review",
                    "target_id": str(review.id),
                    "purpose": "写入复核状态、复核结论、复核说明、误判标记与改判结果",
                }
            ],
            metadata={
                "review_id": int(review.id),
                "subject_type": review.subject_type,
                "subject_id": int(review.subject_id),
                "product_line": review.product_line,
                "request_id": ctx.request_id,
                "permission_check": f"角色 {role} 允许提交复核结论",
            },
        )

    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        review = self._load_review(session, plan.metadata.get("review_id"))
        if review.review_status != "pending":
            raise ConflictError(f"复核任务 #{review.id} 已处理（{review.review_status}），不能重复提交")
        review.review_status = "reviewed"
        review.review_decision = plan.after.get("review_decision")
        review.review_note = plan.after.get("review_note")
        review.is_misjudgment = bool(plan.after.get("is_misjudgment"))
        review.override_result_json = plan.after.get("override_result_json")
        review.reviewer_id = int(operator.operator_id)
        review.reviewer_role = operator.operator_role
        review.reviewed_at = datetime.now()
        return {
            "review_id": int(review.id),
            "review_status": review.review_status,
            "review_decision": review.review_decision,
            "is_misjudgment": bool(review.is_misjudgment),
            "reviewed_at": review.reviewed_at.isoformat(sep=" ", timespec="seconds"),
        }
