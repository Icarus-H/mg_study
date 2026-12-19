"""M3-06 组织架构只读查询服务。

Design constraints:
- Only SELECT statements against a fixed whitelist of columns; no model calls.
- Only active organizations (status=1) and active employees (user_type='employee',
  status='normal') are exposed. Shared `sys_user` rows are never modified.
- Contact details are masked before leaving this module.
"""

from __future__ import annotations

import re
from typing import Any

from common import CODE_PARAM
from config import Settings
from db import db_cursor

_PHONE_RE = re.compile(r"(?<!\d)(\+?86[- ]?)?(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class OrgServiceError(Exception):
    """Business error converted to the unified response envelope by the router."""

    def __init__(self, message: str, code: int = CODE_PARAM) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def mask_contact_info(value: Any) -> str | None:
    """Mask mobile numbers and e-mails in a work contact field."""

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return ""
    text = _PHONE_RE.sub(
        lambda match: f"{match.group(1) or ''}{match.group(2)}****{match.group(3)}",
        text,
    )
    text = _EMAIL_RE.sub(
        lambda match: f"{match.group(0)[0]}***@{match.group(0).rsplit('@', 1)[1]}",
        text,
    )
    return text


def escape_like(keyword: str) -> str:
    """Escape LIKE wildcards using `!` so user input is matched literally."""

    return keyword.replace("!", "!!").replace("%", "!%").replace("_", "!_")


# ---------------------------------------------------------------------------
# Fixed SQL (all identifiers are constants; all user values use %s placeholders)
# ---------------------------------------------------------------------------

_DEPT_SELECT = """
    SELECT
        o.id,
        o.org_name,
        o.parent_id,
        o.org_level,
        o.duty,
        o.manager_id,
        o.sort_order,
        m.real_name AS manager_name,
        parent_org.org_name AS parent_name,
        (
            SELECT COUNT(*)
            FROM sys_user u
            WHERE u.department = o.org_name
              AND u.user_type = 'employee'
              AND u.status = 'normal'
        ) AS member_count
    FROM sys_organization o
    LEFT JOIN sys_user m
      ON m.id = o.manager_id
     AND m.user_type IN ('employee', 'admin')
    LEFT JOIN sys_organization parent_org
      ON parent_org.id = o.parent_id
     AND parent_org.status = 1
"""

_TREE_SQL = _DEPT_SELECT + """
    WHERE o.status = 1
    ORDER BY o.sort_order ASC, o.id ASC
"""

_DEPT_SEARCH_SQL = _DEPT_SELECT + """
    WHERE o.status = 1
      AND (
          o.org_name LIKE %s ESCAPE '!'
          OR COALESCE(o.duty, '') LIKE %s ESCAPE '!'
      )
    ORDER BY o.sort_order ASC, o.id ASC
"""

_DEPT_DETAIL_SQL = _DEPT_SELECT + """
    WHERE o.id = %s
      AND o.status = 1
    LIMIT 1
"""

_EMPLOYEE_SELECT = """
    SELECT
        u.id AS user_id,
        u.real_name,
        u.department,
        u.contact_info,
        u.wecom_userid,
        p.position_name,
        p.job_duty
    FROM sys_user u
    LEFT JOIN org_position p ON p.user_id = u.id
"""

_DEPT_MEMBERS_SQL = _EMPLOYEE_SELECT + """
    WHERE u.user_type = 'employee'
      AND u.status = 'normal'
      AND u.department = %s
    ORDER BY u.id ASC
"""

_EMPLOYEE_SEARCH_SQL = _EMPLOYEE_SELECT + """
    WHERE u.user_type = 'employee'
      AND u.status = 'normal'
      AND (
          u.real_name LIKE %s ESCAPE '!'
          OR COALESCE(u.department, '') LIKE %s ESCAPE '!'
          OR COALESCE(p.position_name, '') LIKE %s ESCAPE '!'
          OR COALESCE(p.job_duty, '') LIKE %s ESCAPE '!'
      )
    ORDER BY u.department ASC, u.id ASC
"""

_STATS_SQL = """
    SELECT
        (
            SELECT COUNT(*)
            FROM sys_organization o
            WHERE o.status = 1
        ) AS department_count,
        (
            SELECT COUNT(*)
            FROM (
                SELECT p.position_name
                FROM org_position p
                INNER JOIN sys_user u ON u.id = p.user_id
                WHERE u.user_type = 'employee'
                  AND u.status = 'normal'
                  AND p.position_name IS NOT NULL
                  AND p.position_name <> ''
                GROUP BY p.position_name
            ) AS distinct_positions
        ) AS position_count,
        (
            SELECT COUNT(*)
            FROM sys_user u
            WHERE u.user_type = 'employee'
              AND u.status = 'normal'
        ) AS employee_count
"""


def _optional_int(value: Any) -> int | None:
    return int(value) if value is not None else None


def _department_out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "org_name": row.get("org_name"),
        "parent_id": _optional_int(row.get("parent_id")),
        "parent_name": row.get("parent_name"),
        "org_level": _optional_int(row.get("org_level")),
        "duty": row.get("duty"),
        "manager_id": _optional_int(row.get("manager_id")),
        "manager_name": row.get("manager_name"),
        "sort_order": int(row.get("sort_order") or 0),
        "member_count": int(row.get("member_count") or 0),
    }


def _employee_out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": int(row["user_id"]),
        "real_name": row.get("real_name"),
        "department": row.get("department"),
        "position_name": row.get("position_name"),
        "job_duty": row.get("job_duty"),
        "contact_info": mask_contact_info(row.get("contact_info")),
        "wecom_userid": row.get("wecom_userid"),
    }


def build_org_tree(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn ordered flat organization rows into a nested tree.

    Rows are expected in `sort_order ASC, id ASC` order; children keep that order.
    An organization whose parent is not in the visible set is returned as a root.
    """

    ids = {int(row["id"]) for row in rows}
    nodes: dict[int, dict[str, Any]] = {}
    order: list[dict[str, Any]] = []
    for row in rows:
        node = _department_out(row)
        node["children"] = []
        nodes[node["id"]] = node
        order.append(node)

    roots: list[dict[str, Any]] = []
    for node in order:
        parent_id = node["parent_id"]
        if parent_id in ids and parent_id != node["id"]:
            nodes[parent_id]["children"].append(node)
        else:
            roots.append(node)
    return roots


def get_org_tree(settings: Settings) -> list[dict[str, Any]]:
    with db_cursor(settings) as cur:
        cur.execute(_TREE_SQL)
        rows = cur.fetchall()
    return build_org_tree(list(rows))


def get_org_search(settings: Settings, keyword: str) -> dict[str, Any]:
    q = (keyword or "").strip()
    if not q:
        raise OrgServiceError("搜索关键词不能为空")
    pattern = f"%{escape_like(q)}%"

    with db_cursor(settings) as cur:
        cur.execute(_DEPT_SEARCH_SQL, (pattern, pattern))
        departments = [_department_out(row) for row in cur.fetchall()]

        cur.execute(_EMPLOYEE_SEARCH_SQL, (pattern, pattern, pattern, pattern))
        employees = [_employee_out(row) for row in cur.fetchall()]

    return {
        "query": q,
        "departments": departments,
        "employees": employees,
        "department_total": len(departments),
        "employee_total": len(employees),
    }


def get_department_detail(settings: Settings, department_id: int) -> dict[str, Any]:
    with db_cursor(settings) as cur:
        cur.execute(_DEPT_DETAIL_SQL, (department_id,))
        row = cur.fetchone()
        if not row:
            raise OrgServiceError("部门不存在或已停用")
        department = _department_out(row)

        cur.execute(_DEPT_MEMBERS_SQL, (department["org_name"],))
        members = [_employee_out(member) for member in cur.fetchall()]

    return {"department": department, "members": members}


def get_org_stats(settings: Settings) -> dict[str, int]:
    with db_cursor(settings) as cur:
        cur.execute(_STATS_SQL)
        row = cur.fetchone() or {}
    return {
        key: int(row.get(key) or 0)
        for key in ("department_count", "position_count", "employee_count")
    }
