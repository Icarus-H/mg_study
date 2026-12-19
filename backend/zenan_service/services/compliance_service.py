"""M1-08 数据脱敏与合规服务：角色查看权限、留存期配置/清理、授权与访问留痕。

与通用脱敏工具 ``services/pii_mask.py`` 配合：
- JSON 响应统一脱敏由 ``main.py`` 中间件完成（豁免揭示接口）；
- Excel 导出在 ``ReportService._export_row`` 内脱敏；
- 本服务负责：角色能力判断、明文揭示（reveal）及留痕、授权登记/撤销、
  留存期配置与清理、访问日志查询。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func

from backend.zenan_service.errors import (
    NotFoundError,
    PermissionDenied,
    ValidationFailed,
)
from backend.zenan_service.models import (
    AiAuditLog,
    ComplianceAccessLog,
    ComplianceAuthorization,
    ComplianceRetentionConfig,
    CrmLead,
    CustomerProfile,
    CustomerSource,
    PotentialCustomerProfile,
    WriteOperationEvent,
    WriteOperationLog,
)

# ---------------------------------------------------------------------------
# 角色能力矩阵（M1-08：按角色控制查看权限）
# ---------------------------------------------------------------------------
ROLE_CAPABILITIES: dict[str, set[str]] = {
    "admin": {
        "reveal_contact",
        "manage_retention",
        "execute_cleanup",
        "manage_authorization",
        "view_access_log",
    },
    "manager": {
        "reveal_contact",
        "manage_retention",
        "manage_authorization",
        "view_access_log",
    },
    # 团队主管/顾问只能看脱敏后的列表与详情，不能看明文
    "team_leader": set(),
    "employee": set(),
    "student": set(),
}

# 留存期默认配置（天）。日志类按「原始文件与日志的留存期限可配置」要求一并纳入。
DEFAULT_RETENTION_DAYS: dict[str, int] = {
    "customer_source": 365,
    "lead": 730,
    "profile": 730,
    "ai_audit_log": 730,
    "compliance_access_log": 730,
    "write_operation_log": 730,
}

# 可自动清理的留存类型（原始文件与日志）；lead/profile 属业务数据，不自动删除
CLEANUP_SUPPORTED: set[str] = {
    "customer_source",
    "ai_audit_log",
    "compliance_access_log",
    "write_operation_log",
}

_TARGET_FIELDS: dict[str, dict[str, Any]] = {
    "lead": {"contact_info": lambda row: row.contact_info},
    "potential": {"contact_info": lambda row: row.contact_info},
    "formal": {"contact_info": lambda row: row.contact_info},
    "source": {"raw_content": lambda row: row.raw_content},
}

_TARGET_MODELS: dict[str, Any] = {
    "lead": CrmLead,
    "potential": PotentialCustomerProfile,
    "formal": CustomerProfile,
    "source": CustomerSource,
}

_AUTH_STATUS_ACTIVE = "active"
_AUTH_STATUS_REVOKED = "revoked"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _split_extra(extra_fields: str | list[str] | None) -> list[str]:
    if not extra_fields:
        return []
    if isinstance(extra_fields, str):
        return [item.strip() for item in extra_fields.split(",") if item.strip()]
    return [str(item).strip() for item in extra_fields if str(item).strip()]


class ComplianceService:
    def __init__(self, db):
        self.db = db

    # ------------------------------------------------------------------
    # 角色能力
    # ------------------------------------------------------------------
    @staticmethod
    def capabilities(operator_role: str | None) -> set[str]:
        if not operator_role or operator_role not in ROLE_CAPABILITIES:
            return set()
        return ROLE_CAPABILITIES[operator_role]

    def _require(self, operator_role: str | None, capability: str) -> None:
        if operator_role not in ROLE_CAPABILITIES:
            raise PermissionDenied(
                f"未知角色：{operator_role}，可选 admin/manager/team_leader/employee/student"
            )
        if capability not in self.capabilities(operator_role):
            raise PermissionDenied(f"角色 {operator_role} 无权执行该操作（需要 {capability}）")

    @staticmethod
    def policy() -> dict[str, Any]:
        return {
            "roles": {role: sorted(caps) for role, caps in ROLE_CAPABILITIES.items()},
            "masking": "所有 JSON 列表/详情/导出/日志默认脱敏；仅 admin/manager 可经 reveal 看明文",
            "retention_defaults": dict(DEFAULT_RETENTION_DAYS),
            "cleanup_supported": sorted(CLEANUP_SUPPORTED),
        }

    # ------------------------------------------------------------------
    # 访问日志（处理目的与授权依据留痕）
    # ------------------------------------------------------------------
    @staticmethod
    def _log_row(
        session,
        *,
        action: str,
        operator_id: int | None = None,
        operator_role: str | None = None,
        target_table: str | None = None,
        target_id: Any = None,
        fields: Any = None,
        purpose: str | None = None,
    ) -> ComplianceAccessLog:
        row = ComplianceAccessLog(
            operator_id=operator_id,
            operator_role=operator_role,
            action=action,
            target_table=target_table,
            target_id=str(target_id) if target_id is not None else None,
            fields_json=fields,
            purpose=purpose,
            create_time=datetime.now(),
        )
        session.add(row)
        session.flush()
        return row

    def log_access(
        self,
        *,
        action: str,
        operator_id: int | None = None,
        operator_role: str | None = None,
        target_table: str | None = None,
        target_id: Any = None,
        fields: Any = None,
        purpose: str | None = None,
    ) -> int:
        session = self.db.session()
        try:
            row = self._log_row(
                session,
                action=action,
                operator_id=operator_id,
                operator_role=operator_role,
                target_table=target_table,
                target_id=target_id,
                fields=fields,
                purpose=purpose,
            )
            session.commit()
            return int(row.id)
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 留存期配置
    # ------------------------------------------------------------------
    def _ensure_retention_defaults(self, session) -> None:
        existing = {
            row.data_type
            for row in session.query(ComplianceRetentionConfig).all()
        }
        now = datetime.now()
        for data_type, days in DEFAULT_RETENTION_DAYS.items():
            if data_type in existing:
                continue
            session.add(
                ComplianceRetentionConfig(
                    data_type=data_type,
                    retention_days=days,
                    enabled=True,
                    update_time=now,
                )
            )
        session.commit()

    @staticmethod
    def _retention_dict(row: ComplianceRetentionConfig) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "data_type": row.data_type,
            "retention_days": int(row.retention_days),
            "enabled": bool(row.enabled),
            "updated_by": int(row.updated_by) if row.updated_by is not None else None,
            "update_time": _iso(row.update_time),
            "cleanup_supported": row.data_type in CLEANUP_SUPPORTED,
        }

    def list_retention(self) -> list[dict[str, Any]]:
        session = self.db.session()
        try:
            self._ensure_retention_defaults(session)
            rows = (
                session.query(ComplianceRetentionConfig)
                .order_by(ComplianceRetentionConfig.data_type.asc())
                .all()
            )
            return [self._retention_dict(row) for row in rows]
        finally:
            session.close()

    def update_retention(
        self,
        data_type: str,
        *,
        retention_days: int,
        enabled: bool = True,
        operator_id: int | None = None,
        operator_role: str | None = None,
        purpose: str | None = None,
    ) -> dict[str, Any]:
        self._require(operator_role, "manage_retention")
        data_type = (data_type or "").strip()
        if data_type not in DEFAULT_RETENTION_DAYS:
            raise ValidationFailed(
                f"不支持的 data_type：{data_type}，可选 {sorted(DEFAULT_RETENTION_DAYS)}"
            )
        if not isinstance(retention_days, int) or retention_days < 1 or retention_days > 3650:
            raise ValidationFailed("retention_days 需为 1–3650 的整数")
        session = self.db.session()
        try:
            self._ensure_retention_defaults(session)
            row = (
                session.query(ComplianceRetentionConfig)
                .filter(ComplianceRetentionConfig.data_type == data_type)
                .first()
            )
            if row is None:
                row = ComplianceRetentionConfig(data_type=data_type)
                session.add(row)
            row.retention_days = int(retention_days)
            row.enabled = bool(enabled)
            row.updated_by = operator_id
            row.update_time = datetime.now()
            self._log_row(
                session,
                action="retention_update",
                operator_id=operator_id,
                operator_role=operator_role,
                target_table="compliance_retention_config",
                target_id=data_type,
                fields={"retention_days": int(retention_days), "enabled": bool(enabled)},
                purpose=purpose or "调整留存期配置",
            )
            session.commit()
            return self._retention_dict(row)
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 留存期清理（原始文件与日志）
    # ------------------------------------------------------------------
    def _cleanup_query(self, session, data_type: str, cutoff: datetime):
        if data_type == "customer_source":
            return session.query(CustomerSource).filter(CustomerSource.create_time < cutoff)
        if data_type == "ai_audit_log":
            return session.query(AiAuditLog).filter(AiAuditLog.create_time < cutoff)
        if data_type == "compliance_access_log":
            return session.query(ComplianceAccessLog).filter(
                ComplianceAccessLog.create_time < cutoff
            )
        if data_type == "write_operation_log":
            return session.query(WriteOperationLog).filter(
                WriteOperationLog.create_time < cutoff
            )
        return None

    def cleanup_retention(
        self,
        *,
        dry_run: bool = True,
        data_types: list[str] | None = None,
        operator_id: int | None = None,
        operator_role: str | None = None,
        purpose: str | None = None,
    ) -> dict[str, Any]:
        self._require(operator_role, "manage_retention")
        if not dry_run:
            self._require(operator_role, "execute_cleanup")
        requested = data_types or list(DEFAULT_RETENTION_DAYS.keys())
        for item in requested:
            if item not in DEFAULT_RETENTION_DAYS:
                raise ValidationFailed(
                    f"不支持的 data_type：{item}，可选 {sorted(DEFAULT_RETENTION_DAYS)}"
                )

        session = self.db.session()
        try:
            self._ensure_retention_defaults(session)
            configs = {
                row.data_type: row
                for row in session.query(ComplianceRetentionConfig).all()
            }
            now = datetime.now()
            items: list[dict[str, Any]] = []
            total_matched = 0
            total_deleted = 0
            for data_type in requested:
                config = configs.get(data_type)
                if config is None:
                    continue
                cutoff = now - timedelta(days=max(int(config.retention_days), 1))
                entry: dict[str, Any] = {
                    "data_type": data_type,
                    "enabled": bool(config.enabled),
                    "retention_days": int(config.retention_days),
                    "cutoff": _iso(cutoff),
                    "supported": data_type in CLEANUP_SUPPORTED,
                    "matched": 0,
                    "deleted": 0,
                    "note": "",
                }
                if not bool(config.enabled):
                    entry["note"] = "已停用，跳过"
                    items.append(entry)
                    continue
                if data_type not in CLEANUP_SUPPORTED:
                    entry["note"] = "业务数据（lead/profile）不自动删除，仅保留配置"
                    items.append(entry)
                    continue
                query = self._cleanup_query(session, data_type, cutoff)
                matched = int(query.count())
                entry["matched"] = matched
                total_matched += matched
                if dry_run:
                    entry["note"] = "dry_run，仅统计未删除"
                    items.append(entry)
                    continue
                deleted = int(query.delete(synchronize_session=False))
                entry["deleted"] = deleted
                if data_type == "write_operation_log":
                    events = (
                        session.query(WriteOperationEvent)
                        .filter(WriteOperationEvent.create_time < cutoff)
                        .delete(synchronize_session=False)
                    )
                    entry["events_deleted"] = int(events)
                total_deleted += deleted
                entry["note"] = "已删除过期数据"
                items.append(entry)

            if not dry_run:
                # 清理动作本身留痕（放在最后，避免被本期清理条件顺带删除）
                self._log_row(
                    session,
                    action="retention_cleanup",
                    operator_id=operator_id,
                    operator_role=operator_role,
                    target_table="compliance_retention_config",
                    target_id=",".join(requested)[:64],
                    fields={
                        "dry_run": False,
                        "data_types": requested,
                        "total_matched": total_matched,
                        "total_deleted": total_deleted,
                    },
                    purpose=purpose or "留存期到期清理",
                )
            else:
                # 演练也留痕，便于审计，但不删除
                self._log_row(
                    session,
                    action="retention_cleanup",
                    operator_id=operator_id,
                    operator_role=operator_role,
                    target_table="compliance_retention_config",
                    target_id=",".join(requested)[:64],
                    fields={
                        "dry_run": True,
                        "data_types": requested,
                        "total_matched": total_matched,
                    },
                    purpose=purpose or "留存期到期清理演练",
                )

            session.commit()
            return {
                "dry_run": bool(dry_run),
                "items": items,
                "total_matched": total_matched,
                "total_deleted": total_deleted,
            }
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 授权登记
    # ------------------------------------------------------------------
    @staticmethod
    def _auth_dict(row: ComplianceAuthorization) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "subject_type": row.subject_type,
            "subject_id": int(row.subject_id) if row.subject_id is not None else None,
            "auth_type": row.auth_type,
            "auth_ref": row.auth_ref,
            "scope": row.scope,
            "granted_by": row.granted_by,
            "granted_at": _iso(row.granted_at),
            "expires_at": _iso(row.expires_at),
            "status": row.status,
            "remark": row.remark,
            "create_time": _iso(row.create_time),
        }

    def create_authorization(
        self,
        *,
        subject_type: str = "lead",
        subject_id: int | None = None,
        auth_type: str = "service_scope",
        auth_ref: str | None = None,
        scope: str | None = None,
        granted_by: str | None = None,
        granted_at: datetime | None = None,
        expires_at: datetime | None = None,
        remark: str | None = None,
        operator_id: int | None = None,
        operator_role: str | None = None,
        purpose: str | None = None,
    ) -> dict[str, Any]:
        self._require(operator_role, "manage_authorization")
        subject_type = (subject_type or "lead").strip()
        if subject_type not in ("lead", "potential", "formal", "source", "all"):
            raise ValidationFailed("subject_type 只能是 lead/potential/formal/source/all")
        session = self.db.session()
        try:
            row = ComplianceAuthorization(
                subject_type=subject_type,
                subject_id=subject_id,
                auth_type=(auth_type or "service_scope").strip(),
                auth_ref=auth_ref,
                scope=(scope or "contact").strip(),
                granted_by=granted_by,
                granted_at=granted_at or datetime.now(),
                expires_at=expires_at,
                status=_AUTH_STATUS_ACTIVE,
                remark=remark,
                create_time=datetime.now(),
            )
            session.add(row)
            session.flush()
            self._log_row(
                session,
                action="authorization_create",
                operator_id=operator_id,
                operator_role=operator_role,
                target_table="compliance_authorization",
                target_id=row.id,
                fields={
                    "subject_type": subject_type,
                    "subject_id": subject_id,
                    "scope": row.scope,
                    "auth_ref": auth_ref,
                },
                purpose=purpose or "登记客户数据使用授权",
            )
            session.commit()
            return self._auth_dict(row)
        finally:
            session.close()

    def list_authorizations(
        self,
        *,
        operator_role: str | None,
        subject_type: str | None = None,
        subject_id: int | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self._require(operator_role, "manage_authorization")
        session = self.db.session()
        try:
            query = session.query(ComplianceAuthorization)
            if subject_type:
                query = query.filter(ComplianceAuthorization.subject_type == subject_type)
            if subject_id is not None:
                query = query.filter(ComplianceAuthorization.subject_id == subject_id)
            if status:
                query = query.filter(ComplianceAuthorization.status == status)
            rows = (
                query.order_by(ComplianceAuthorization.id.desc())
                .limit(max(1, min(int(limit), 500)))
                .all()
            )
            return [self._auth_dict(row) for row in rows]
        finally:
            session.close()

    def revoke_authorization(
        self,
        authorization_id: int,
        *,
        operator_id: int | None = None,
        operator_role: str | None = None,
        purpose: str | None = None,
    ) -> dict[str, Any]:
        self._require(operator_role, "manage_authorization")
        session = self.db.session()
        try:
            row = session.get(ComplianceAuthorization, authorization_id)
            if row is None:
                raise NotFoundError(f"授权记录不存在：{authorization_id}")
            row.status = _AUTH_STATUS_REVOKED
            self._log_row(
                session,
                action="authorization_revoke",
                operator_id=operator_id,
                operator_role=operator_role,
                target_table="compliance_authorization",
                target_id=row.id,
                fields={"status": row.status},
                purpose=purpose or "撤销客户数据使用授权",
            )
            session.commit()
            return self._auth_dict(row)
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 明文揭示（按角色 + 处理目的 + 有效授权）
    # ------------------------------------------------------------------
    @staticmethod
    def _scope_allows(scope: str | None, fields: list[str]) -> bool:
        if not scope or scope.strip() in ("*", "all", "ALL"):
            return True
        text = scope.strip().lower()
        tokens = [t for t in text.replace(";", ",").replace(" ", ",").split(",") if t]
        for field in fields:
            normalized = field.lower().replace("_", "")
            if normalized in tokens or field.lower() in tokens or normalized in text:
                return True
            for token in tokens:
                if token and (token in normalized or normalized in token):
                    return True
        return False

    def _find_valid_authorization(
        self, session, subject_type: str, subject_id: int, fields: list[str]
    ) -> ComplianceAuthorization | None:
        now = datetime.now()
        rows = (
            session.query(ComplianceAuthorization)
            .filter(ComplianceAuthorization.status == _AUTH_STATUS_ACTIVE)
            .order_by(ComplianceAuthorization.id.desc())
            .all()
        )
        for row in rows:
            if row.expires_at is not None and row.expires_at <= now:
                continue
            type_match = row.subject_type in (subject_type, "all")
            if not type_match:
                continue
            if row.subject_id is not None and int(row.subject_id) != int(subject_id):
                continue
            if not self._scope_allows(row.scope, fields):
                continue
            return row
        return None

    def reveal(
        self,
        *,
        target_type: str,
        target_id: int,
        fields: list[str] | None = None,
        purpose: str,
        operator_id: int | None = None,
        operator_role: str | None = None,
    ) -> dict[str, Any]:
        self._require(operator_role, "reveal_contact")
        if not purpose or not str(purpose).strip():
            raise ValidationFailed("查看明文必须填写处理目的 purpose")
        target_type = (target_type or "").strip()
        if target_type not in _TARGET_FIELDS:
            raise ValidationFailed(
                f"不支持的 target_type：{target_type}，可选 {sorted(_TARGET_FIELDS)}"
            )
        available = _TARGET_FIELDS[target_type]
        requested = [f for f in (fields or list(available.keys())) if f]
        unknown = [f for f in requested if f not in available]
        if unknown:
            raise ValidationFailed(
                f"target_type={target_type} 不支持字段 {unknown}，可选 {sorted(available)}"
            )
        session = self.db.session()
        try:
            model = _TARGET_MODELS[target_type]
            row = session.get(model, target_id)
            if row is None:
                raise NotFoundError(f"{target_type} 记录不存在：{target_id}")
            auth = self._find_valid_authorization(session, target_type, target_id, requested)
            if auth is None:
                raise PermissionDenied(
                    "缺少有效授权依据：需先在 compliance_authorization 登记 active 且未过期的授权"
                )
            plain = {field: available[field](row) for field in requested}
            log = self._log_row(
                session,
                action="reveal",
                operator_id=operator_id,
                operator_role=operator_role,
                target_table=target_type,
                target_id=target_id,
                fields={
                    "fields": requested,
                    "authorization_id": int(auth.id),
                    "auth_ref": auth.auth_ref,
                },
                purpose=purpose.strip(),
            )
            session.commit()
            return {
                "target_type": target_type,
                "target_id": int(target_id),
                "fields": plain,
                "authorization": {
                    "id": int(auth.id),
                    "subject_type": auth.subject_type,
                    "subject_id": int(auth.subject_id) if auth.subject_id is not None else None,
                    "auth_type": auth.auth_type,
                    "auth_ref": auth.auth_ref,
                    "scope": auth.scope,
                    "expires_at": _iso(auth.expires_at),
                },
                "access_log_id": int(log.id),
            }
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 访问日志查询
    # ------------------------------------------------------------------
    def list_access_logs(
        self,
        *,
        operator_role: str | None,
        action: str | None = None,
        target_table: str | None = None,
        target_id: str | None = None,
        operator_id: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self._require(operator_role, "view_access_log")
        session = self.db.session()
        try:
            query = session.query(ComplianceAccessLog)
            if action:
                query = query.filter(ComplianceAccessLog.action == action)
            if target_table:
                query = query.filter(ComplianceAccessLog.target_table == target_table)
            if target_id is not None:
                query = query.filter(ComplianceAccessLog.target_id == str(target_id))
            if operator_id is not None:
                query = query.filter(ComplianceAccessLog.operator_id == operator_id)
            rows = (
                query.order_by(ComplianceAccessLog.id.desc())
                .limit(max(1, min(int(limit), 500)))
                .all()
            )
            return [
                {
                    "id": int(row.id),
                    "operator_id": int(row.operator_id) if row.operator_id is not None else None,
                    "operator_role": row.operator_role,
                    "action": row.action,
                    "target_table": row.target_table,
                    "target_id": row.target_id,
                    "fields_json": row.fields_json,
                    "purpose": row.purpose,
                    "create_time": _iso(row.create_time),
                }
                for row in rows
            ]
        finally:
            session.close()
