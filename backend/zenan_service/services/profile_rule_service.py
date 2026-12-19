"""M1-03 规则库读写与同步（profile_rule）。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.zenan_service.db import Database
from backend.zenan_service.models import ProfileRule
from backend.zenan_service.services.profile_engine import (
    validate_rule_content,
    validate_score_model,
)

SERVICE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RULES_DIR = SERVICE_DIR / "rules"


def _content_dict(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return {}
    return raw if isinstance(raw, dict) else {}


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return value


def serialize_rule(row: ProfileRule) -> dict[str, Any]:
    return {
        "id": row.id,
        "product_line": row.product_line,
        "rule_name": row.rule_name,
        "rule_content": _content_dict(row.rule_content),
        "match_prompt": row.match_prompt,
        "priority": row.priority,
        "status": row.status,
        "created_at": _iso(row.create_time),
        "updated_at": _iso(row.update_time),
    }


def validate_rule_payload(
    rule_content: Any,
    *,
    product_line: str | None = None,
    rule_name: str | None = None,
    priority: Any = None,
    require_version: bool = False,
) -> dict[str, Any]:
    """校验一条规则；返回 {valid, errors, rule_version}。"""
    errors: list[str] = []
    if not isinstance(rule_content, dict):
        errors.append("rule_content 必须是 JSON 对象")
        return {"valid": False, "errors": errors, "rule_version": None}
    errors.extend(validate_rule_content(rule_content))
    errors.extend(validate_score_model(rule_content.get("score_model")) if "score_model" in rule_content else [])
    content_line = str(rule_content.get("product_line") or "").strip()
    if product_line and content_line and content_line != product_line:
        errors.append(f"product_line（{product_line}）与 rule_content.product_line（{content_line}）不一致")
    rule_version = rule_content.get("rule_version")
    if require_version and not str(rule_version or "").strip():
        errors.append("rule_content.rule_version 不能为空（同步需要版本号做幂等）")
    if not str(rule_name if rule_name is not None else content_line).strip():
        errors.append("rule_name 不能为空")
    if priority is not None:
        try:
            int(priority)
        except (TypeError, ValueError):
            errors.append("priority 必须是整数")
    return {"valid": not errors, "errors": errors, "rule_version": rule_version}


class ProfileRuleService:
    def __init__(self, db: Database):
        self.db = db

    def list_rules(
        self, *, status: int | None = None, product_line: str | None = None
    ) -> list[dict[str, Any]]:
        session = self.db.session()
        try:
            query = session.query(ProfileRule)
            if status is not None:
                query = query.filter(ProfileRule.status == status)
            if product_line:
                query = query.filter(ProfileRule.product_line == product_line)
            rows = query.order_by(ProfileRule.priority.desc(), ProfileRule.id.asc()).all()
            return [serialize_rule(row) for row in rows]
        finally:
            session.close()

    def get_rule(self, rule_id: int) -> dict[str, Any] | None:
        session = self.db.session()
        try:
            row = session.get(ProfileRule, rule_id)
            return serialize_rule(row) if row is not None else None
        finally:
            session.close()

    def enabled_rules(self) -> list[dict[str, Any]]:
        return self.list_rules(status=1)

    def sync_from_files(self, rules_dir: Path | None = None) -> dict[str, Any]:
        return sync_rules(self.db, rules_dir)


def _load_rule_files(rules_dir: Path) -> list[dict[str, Any]]:
    files = sorted(Path(rules_dir).glob("*.json"))
    if not files:
        raise ValueError(f"规则目录为空：{rules_dir}")
    loaded: list[dict[str, Any]] = []
    errors: list[str] = []
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}: 无法读取或不是合法 JSON（{exc}）")
            continue
        if not isinstance(payload, dict):
            errors.append(f"{path.name}: 顶层必须是 JSON 对象")
            continue
        content = payload.get("rule_content")
        check = validate_rule_payload(
            content,
            product_line=payload.get("product_line"),
            rule_name=payload.get("rule_name"),
            priority=payload.get("priority"),
            require_version=True,
        )
        if not check["valid"]:
            for msg in check["errors"]:
                errors.append(f"{path.name}: {msg}")
            continue
        product_line = payload.get("product_line") or content.get("product_line")
        loaded.append({
            "file": path.name,
            "product_line": product_line,
            "rule_name": payload.get("rule_name") or product_line,
            "rule_content": content,
            "match_prompt": payload.get("match_prompt"),
            "priority": int(payload.get("priority") or 0),
            "rule_version": content.get("rule_version"),
        })
    if errors:
        raise ValueError("规则校验失败：\n" + "\n".join(errors))
    return loaded


def sync_rules(db: Database, rules_dir: Path | None = None) -> dict[str, Any]:
    """把规则 JSON 同步进 profile_rule。

    幂等规则：同一 product_line + 同一 rule_version 视为同一条规则，覆盖内容并保持启用；
    之前启用的其他版本（含旧扁平 seed）统一停用（status=0）。没有对应文件的 product_line 不动。
    """
    directory = Path(rules_dir) if rules_dir is not None else DEFAULT_RULES_DIR
    loaded = _load_rule_files(directory)
    session = db.session()
    summary: dict[str, Any] = {"files": [], "inserted": [], "updated": [], "disabled": []}
    disabled_ids: set[int] = set()

    def _disable(row: ProfileRule) -> None:
        if row.status == 1:
            row.status = 0
        if row.id is not None and row.id not in disabled_ids:
            disabled_ids.add(row.id)
            summary["disabled"].append(
                {
                    "id": row.id,
                    "product_line": row.product_line,
                    "rule_name": row.rule_name,
                }
            )

    try:
        for item in loaded:
            product_line = item["product_line"]
            rule_version = item["rule_version"]
            rows = (
                session.query(ProfileRule)
                .filter(ProfileRule.product_line == product_line)
                .order_by(ProfileRule.id.asc())
                .all()
            )
            target: ProfileRule | None = None
            for row in rows:
                content = _content_dict(row.rule_content)
                if (
                    row.status == 1
                    and isinstance(content, dict)
                    and content.get("rule_version") == rule_version
                    and content.get("schema_version") == item["rule_content"].get("schema_version")
                ):
                    target = row
                    break
            if target is None:
                target = ProfileRule(
                    product_line=product_line,
                    rule_name=item["rule_name"],
                    rule_content=item["rule_content"],
                    match_prompt=item["match_prompt"],
                    priority=item["priority"],
                    status=1,
                )
                session.add(target)
                session.flush()
                summary["inserted"].append(
                    {"id": target.id, "product_line": product_line, "rule_version": rule_version}
                )
            else:
                target.rule_name = item["rule_name"]
                target.rule_content = item["rule_content"]
                target.match_prompt = item["match_prompt"]
                target.priority = item["priority"]
                summary["updated"].append(
                    {"id": target.id, "product_line": product_line, "rule_version": rule_version}
                )
            for row in rows:
                if row is not target and row.status == 1:
                    _disable(row)
            summary["files"].append(item["file"])
        # 停用所有残留的旧扁平启用规则（跨产品线，避免无 tracks 的旧 seed 进入评估）
        for row in session.query(ProfileRule).filter(ProfileRule.status == 1).all():
            content = _content_dict(row.rule_content)
            is_legacy = (
                not isinstance(content, dict)
                or "tracks" not in content
                or "schema_version" not in content
            )
            if is_legacy:
                _disable(row)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return summary
