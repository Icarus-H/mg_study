"""通用写操作 Action 协议与注册表（M3-12）。

各业务模块为自己的表实现 WriteAction 并注册；通用引擎负责预案、确认、幂等、
审计、事务、事件日志与补偿编排。LLM 只能看到 catalog 中的 action_id/input_schema，
只能触发 proposal（preview），不能直接写库。
"""
from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from backend.zenan_service.errors import ValidationFailed

VALID_ROLES = ("admin", "employee", "manager", "team_leader", "student")
RISK_LEVELS = ("low", "medium", "high")
ACTION_TYPES = ("db_write", "db_read", "llm_audit", "manual_override", "high_risk")
DEFAULT_PRIMARY_MODEL = "qwen-plus"


@dataclass(frozen=True)
class OperatorContext:
    operator_id: int
    operator_role: str


@dataclass(frozen=True)
class ActionContext:
    conversation_id: str
    turn_id: str
    user_message: str = ""
    reason: str = ""
    primary_model: str = DEFAULT_PRIMARY_MODEL
    request_id: str = ""
    operation_kind: str = "normal"
    confirm_turn_id: str = ""
    user_confirmation: str = ""


@dataclass(frozen=True)
class PreviousOperation:
    """补偿时提供给 Action 的原操作快照（与应用层解耦）。"""

    request_id: str
    action_id: str
    module_name: str
    target_table: str
    target_id: str | None
    target_label: str | None
    before: dict[str, Any]
    after: dict[str, Any]
    params: dict[str, Any]
    risk_level: str
    action_type: str
    confirmed_at: Any = None


@dataclass
class WritePlan:
    action_id: str
    module_name: str
    target_table: str
    target_id: str | None
    target_label: str
    before: dict[str, Any]
    after: dict[str, Any]
    changes: list[dict[str, Any]]
    summary: str
    risk_level: str = "high"
    action_type: str = "high_risk"
    requires_reason: bool = False
    reversible: bool = False
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    # 本次操作声明要写的全部（表, 目标行, 目的）；多表操作必须逐表申报，
    # 审计模型据此核对 summary/changes 与实际写入范围，防止未申报的跨表写入。
    scope: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.target_id is not None:
            self.target_id = str(self.target_id)


def make_change(field_name: str, label: str, before: Any, after: Any) -> dict[str, Any]:
    return {"field": field_name, "label": label, "before": before, "after": after}


def build_changes(
    before: dict[str, Any],
    after: dict[str, Any],
    labels: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    labels = labels or {}
    keys: list[str] = list(before.keys())
    for key in after:
        if key not in keys:
            keys.append(key)
    changes: list[dict[str, Any]] = []
    for key in keys:
        old = before.get(key)
        new = after.get(key)
        if old != new:
            changes.append(make_change(key, labels.get(key, key), old, new))
    return changes


def plan_fingerprint(plan: WritePlan) -> str:
    """预案内容指纹：确认时重算并比对，防止目标数据被并发修改后仍按旧预案写库。"""
    payload = {
        "action_id": plan.action_id,
        "module_name": plan.module_name,
        "target_table": plan.target_table,
        "target_id": plan.target_id,
        "before": plan.before,
        "after": plan.after,
        "changes": plan.changes,
        "risk_level": plan.risk_level,
        "action_type": plan.action_type,
        "requires_reason": bool(plan.requires_reason),
        "reversible": bool(plan.reversible),
        "scope": plan.scope,
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_plan(plan: WritePlan) -> None:
    if not plan.action_id or not plan.module_name:
        raise ValidationFailed("写操作预案缺少 action_id / module_name")
    if not plan.target_table:
        raise ValidationFailed("写操作预案缺少 target_table")
    if not isinstance(plan.before, dict) or not isinstance(plan.after, dict):
        raise ValidationFailed("写操作预案的 before/after 必须是对象")
    if not isinstance(plan.changes, list) or not isinstance(plan.warnings, list):
        raise ValidationFailed("写操作预案的 changes/warnings 必须是数组")
    if plan.risk_level not in RISK_LEVELS:
        raise ValidationFailed(f"写操作预案 risk_level 非法：{plan.risk_level}")
    if plan.action_type not in ACTION_TYPES:
        raise ValidationFailed(f"写操作预案 action_type 非法：{plan.action_type}")
    if not plan.summary:
        raise ValidationFailed("写操作预案缺少 summary")
    if not isinstance(plan.scope, list):
        raise ValidationFailed("写操作预案 scope 必须是数组")
    for item in plan.scope:
        if not isinstance(item, dict):
            raise ValidationFailed("写操作预案 scope 每项必须是对象")
        if not str(item.get("table") or "").strip():
            raise ValidationFailed("写操作预案 scope 每项缺少 table")
        target_id = item.get("target_id")
        if target_id is None or str(target_id).strip() == "":
            raise ValidationFailed("写操作预案 scope 每项缺少 target_id")
        if not str(item.get("purpose") or "").strip():
            raise ValidationFailed("写操作预案 scope 每项缺少 purpose")


class WriteAction(ABC):
    """业务写操作适配器协议。实现者只负责本模块的表。"""

    action_id: str = ""
    module_name: str = ""
    title: str = ""
    description: str = ""
    target_table: str = ""
    input_schema: dict[str, Any] = {}

    @abstractmethod
    def build_plan(
        self,
        session: Session,
        params: dict[str, Any],
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        """只读：校验参数/权限/状态机并计算 before/after/changes，绝不写库。"""

    @abstractmethod
    def apply(self, session: Session, plan: WritePlan, operator: OperatorContext) -> dict[str, Any]:
        """在调用方事务内执行写库，不 commit；返回值会写入 result_json。"""

    def resolve_target_id(self, result: dict[str, Any]) -> Any:
        """执行后从结果中解析新建目标的主键（默认无，适合 create 类 Action）。"""
        return None

    def build_compensate_plan(
        self,
        session: Session,
        original: PreviousOperation,
        operator: OperatorContext,
        ctx: ActionContext,
    ) -> WritePlan:
        """返回补偿预案；不支持自动补偿时抛出 ValidationFailed。"""
        raise ValidationFailed(f"操作「{self.action_id}」不支持自动补偿/回滚，请人工处理")

    def catalog_entry(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "module_name": self.module_name,
            "title": self.title,
            "description": self.description,
            "target_table": self.target_table,
            "input_schema": self.input_schema,
            "requires_manual_confirm": True,
            "risk_levels": list(RISK_LEVELS),
        }


class ActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[str, WriteAction] = {}

    def register(self, action: WriteAction) -> None:
        if not action.action_id:
            raise ValueError("WriteAction.action_id 不能为空")
        if action.action_id in self._actions:
            raise ValueError(f"WriteAction 重复注册：{action.action_id}")
        self._actions[action.action_id] = action

    def get(self, action_id: str) -> WriteAction | None:
        return self._actions.get(action_id)

    def list(self) -> list[WriteAction]:
        return list(self._actions.values())
