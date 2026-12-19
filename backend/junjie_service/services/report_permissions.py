"""M5-06 报告权限：按内部角色 + 部门数据范围做简单可用控制。

规则（只认统一鉴权会话的 identity.user_id 查到的账号，不信任请求头/请求体里的自报角色、部门）：
- admin：查看、导出、生成、确认、调度所有报告；
- manager：仅允许 customer_ops / daily_summary / weekly_summary /
  complaint_weekly；可查看/导出/生成/重跑/确认/修改这些类型的全公司或本部门
  报告；不能访问其他部门的部门报告；
- team_leader（班主任）：只读本人对应部门的心理/投诉/教学类正式当前版本，
  不可导出、生成或调度；
- employee / student / 停用账号：不可访问报告模块。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import Settings
from db import db_cursor
from services.report_service import ReportServiceError

CODE_FORBIDDEN = 4003
CODE_PARAM = 4001

REPORT_TYPES = (
    "customer_ops",
    "daily_summary",
    "weekly_summary",
    "psych_weekly",
    "complaint_weekly",
)
MANAGER_REPORT_TYPES = frozenset(
    {"customer_ops", "daily_summary", "weekly_summary", "complaint_weekly"}
)
TEAM_LEADER_DEPARTMENT_TYPES: dict[str, frozenset[str]] = {
    "教务与学生服务部": frozenset({"daily_summary", "weekly_summary"}),
    "学生心理关怀中心": frozenset({"psych_weekly"}),
    "售后与投诉处理组": frozenset({"complaint_weekly"}),
}

SELECT_ACTOR_SQL = """
SELECT
    u.id,
    u.real_name,
    u.user_type,
    u.role_id,
    r.role_code,
    r.status AS role_status,
    u.department,
    u.status
FROM sys_user u
LEFT JOIN sys_role r ON r.id = u.role_id
WHERE u.id = %s
"""


@dataclass(frozen=True)
class Actor:
    id: int
    real_name: str
    user_type: str
    role_code: str | None
    role_status: int | None
    department: str | None
    status: str

    @property
    def is_admin(self) -> bool:
        return self.user_type == "admin" or self.role_code == "admin"

    @property
    def is_manager(self) -> bool:
        return self.role_code == "manager" and self.user_type in {"employee", "admin"}


def normalize_scope(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"*", "ALL", "all", "全公司"}:
        return None
    return text


def actor_from_row(row: dict[str, Any]) -> Actor:
    return Actor(
        id=int(row["id"]),
        real_name=str(row.get("real_name") or ""),
        user_type=str(row.get("user_type") or ""),
        role_code=row.get("role_code"),
        role_status=int(row["role_status"]) if row.get("role_status") is not None else None,
        department=row.get("department"),
        status=str(row.get("status") or ""),
    )


def resolve_actor(settings: Settings, user_id: int) -> Actor:
    """按已校验会话中的 user_id 查库并校验内部账号；学生/停用/不存在一律拒绝。"""
    with db_cursor(settings) as cur:
        cur.execute(SELECT_ACTOR_SQL, (user_id,))
        row = cur.fetchone()
    if not row:
        raise ReportServiceError(CODE_FORBIDDEN, "操作人不存在", {"user_id": user_id})
    actor = actor_from_row(row)
    if actor.status != "normal":
        raise ReportServiceError(CODE_FORBIDDEN, "账号已停用，不能访问报告")
    if actor.user_type not in {"employee", "admin"}:
        raise ReportServiceError(CODE_FORBIDDEN, "当前账号无权访问内部报告")
    if not actor.role_code or actor.role_status != 1:
        raise ReportServiceError(CODE_FORBIDDEN, "角色不存在或已停用，不能访问报告")
    return actor


def validate_department_scope(cur: Any, value: Any) -> str | None:
    """校验并规范化部门范围；不存在或停用的部门不允许写入。"""
    scope = normalize_scope(value)
    if scope is None:
        return None
    cur.execute(
        "SELECT id FROM sys_organization WHERE org_name = %s AND status = 1 LIMIT 1",
        (scope,),
    )
    if not cur.fetchone():
        raise ReportServiceError(
            CODE_PARAM, "department_scope 对应的部门不存在或已停用", {"department_scope": scope}
        )
    return scope


def can_query_daily_metrics(actor: Actor) -> bool:
    return actor.is_admin or actor.is_manager


def can_access_report(
    actor: Actor, report: dict[str, Any], action: str = "view"
) -> bool:
    """判断 actor 能否对一条 report_generation 记录执行 view/export/generate/confirm。"""
    if action not in {"view", "export", "generate", "confirm"}:
        return False
    if actor.is_admin:
        return True
    report_type = report.get("report_type")
    scope = normalize_scope(report.get("department_scope"))
    if actor.is_manager:
        if report_type not in MANAGER_REPORT_TYPES:
            return False
        return scope is None or scope == actor.department
    if actor.role_code == "team_leader":
        if action != "view":
            return False
        allowed_types = TEAM_LEADER_DEPARTMENT_TYPES.get(actor.department or "", ())
        if report_type not in allowed_types:
            return False
        # 班主任只看本部门且已归档的当前正式版；草稿/历史版本/全公司报告不暴露。
        return (
            scope is not None
            and scope == actor.department
            and bool(report.get("is_formal"))
            and bool(report.get("is_current"))
        )
    return False


def can_generate_report(actor: Actor, report_type: str, scope: str | None) -> bool:
    if actor.is_admin:
        return report_type in REPORT_TYPES
    if actor.is_manager:
        return report_type in MANAGER_REPORT_TYPES and (
            normalize_scope(scope) is None
            or normalize_scope(scope) == actor.department
        )
    return False


def can_view_schedule(actor: Actor, schedule: dict[str, Any]) -> bool:
    if actor.is_admin:
        return True
    if actor.is_manager:
        if schedule.get("report_type") not in MANAGER_REPORT_TYPES:
            return False
        scope = normalize_scope(schedule.get("department_scope"))
        return scope is None or scope == actor.department
    return False


def can_modify_schedule(actor: Actor, schedule: dict[str, Any] | None = None) -> bool:
    """管理员可管理全部；经理只能管理允许类型的全公司/本部门调度。"""
    if actor.is_admin:
        return True
    if not actor.is_manager or actor.department is None:
        return False
    if schedule is None:
        return True
    scope = normalize_scope(schedule.get("department_scope"))
    return schedule.get("report_type") in MANAGER_REPORT_TYPES and (
        scope is None or scope == actor.department
    )
