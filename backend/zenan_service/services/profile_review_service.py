"""M1-05 人工复核与交互改判：抽样、复核任务、误判样本集、自然语言规则修改草案。

写库边界：
- 抽样配置 / 抽样任务本身属于任务管理，直接写 review 表并留 created_by；
- 复核结论与规则修改都属于业务数据修改，统一注册为 M3-12 写操作 Action
  （profile.review.decide / profile.rule.update），必须 preview → confirm → 审计 → 执行，
  修改日志由 write_operation_log 保留。
- 自然语言改规则只返回 LLM 草案，不写库；确认无误后由调用方提交写操作网关。
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.zenan_service.config import Settings
from backend.zenan_service.db import Database
from backend.zenan_service.errors import (
    ConflictError,
    NotFoundError,
    PermissionDenied,
    ValidationFailed,
)
from backend.zenan_service.models import (
    ProfileEvalSnapshot,
    ProfileReview,
    ProfileReviewConfig,
    ProfileRule,
)
from backend.zenan_service.services.profile_evidence_service import ProfileEvidenceService
from backend.zenan_service.services.profile_rule_service import (
    validate_rule_payload,
)
from backend.zenan_service.services.rule_edit_client import (
    DifyRuleEditClient,
    MockRuleEditClient,
    RuleEditResult,
)

SUBJECT_TYPES = ("potential", "formal")
SAMPLE_MODES = ("random", "low_confidence", "high_risk", "mixed")
REVIEW_DECISIONS = ("approved", "overridden", "rejected")
DEFAULT_CONFIDENCE_THRESHOLD = 0.6
CONFIG_ID = 1


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return value


def _parse_dt(value: Any, *, end_of_day: bool = False) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            dt = datetime.strptime(text, "%Y-%m-%d")
            if end_of_day:
                dt = dt + timedelta(hours=23, minutes=59, seconds=59)
            return dt
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        raise ValidationFailed(f"时间格式无效：{value}")


def _get_subject_row_or_404(session: Session, subject_type: str, subject_id: int) -> Any:
    from backend.zenan_service.services.profile_evidence_service import _get_subject_row

    row = _get_subject_row(session, subject_type, subject_id)
    if row is None:
        raise NotFoundError(f"{subject_type} 画像不存在：id={subject_id}")
    return row


def _pick_product(
    products: list[dict[str, Any]], product_line: str | None
) -> dict[str, Any] | None:
    if not products:
        return None
    if product_line:
        for product in products:
            if product.get("product_line") == product_line:
                return product
        return None
    from backend.zenan_service.services.profile_evidence_service import _main_product

    return _main_product(products)


def _roll(snapshot_id: int, product_line: str) -> float:
    raw = hashlib.sha256(f"{snapshot_id}:{product_line}".encode("utf-8")).hexdigest()[:8]
    return int(raw, 16) / 0xFFFFFFFF


def _auto_summary(product: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(product, dict):
        return {}
    return {
        "product_line": product.get("product_line"),
        "eligibility": product.get("eligibility"),
        "tier": product.get("tier"),
        "fit_score": product.get("fit_score"),
        "fit_confidence": product.get("fit_confidence"),
        "coverage": product.get("coverage"),
    }


def serialize_review(row: ProfileReview, *, detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row.id,
        "subject_type": row.subject_type,
        "subject_id": row.subject_id,
        "product_line": row.product_line,
        "rule_id": row.rule_id,
        "snapshot_id": row.snapshot_id,
        "review_status": row.review_status,
        "review_decision": row.review_decision,
        "review_note": row.review_note,
        "is_misjudgment": bool(row.is_misjudgment),
        "reviewer_id": row.reviewer_id,
        "reviewer_role": row.reviewer_role,
        "reviewed_at": _iso(row.reviewed_at),
        "created_by": row.created_by,
        "create_time": _iso(row.create_time),
        "update_time": _iso(row.update_time),
        "auto_summary": _auto_summary(row.auto_result_json),
    }
    if detail:
        data["auto_result_json"] = row.auto_result_json
        data["override_result_json"] = row.override_result_json
    return data


def serialize_config(row: ProfileReviewConfig) -> dict[str, Any]:
    return {
        "id": row.id,
        "enabled": bool(row.enabled),
        "sample_rate": row.sample_rate,
        "product_line": row.product_line,
        "sample_mode": row.sample_mode or "random",
        "confidence_threshold": row.confidence_threshold,
        "updated_by": row.updated_by,
        "update_time": _iso(row.update_time),
    }


class ProfileReviewService:
    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        *,
        evidence_service: ProfileEvidenceService | None = None,
        rule_edit_client: Any = None,
    ):
        self.db = db
        self.settings = settings or Settings()
        self.evidence_service = evidence_service or ProfileEvidenceService(db)
        if rule_edit_client is not None:
            self.rule_edit_client = rule_edit_client
        elif self.settings.mock_base_services:
            self.rule_edit_client = MockRuleEditClient(self.settings)
        else:
            self.rule_edit_client = DifyRuleEditClient(self.settings)

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def _get_or_create_config(self, session: Session) -> ProfileReviewConfig:
        row = session.get(ProfileReviewConfig, CONFIG_ID)
        if row is None:
            row = ProfileReviewConfig(
                id=CONFIG_ID,
                enabled=True,
                sample_rate=0.1,
                sample_mode="random",
                confidence_threshold=None,
            )
            session.add(row)
            session.flush()
        return row

    def get_config(self) -> dict[str, Any]:
        session = self.db.session()
        try:
            row = self._get_or_create_config(session)
            session.commit()
            return serialize_config(row)
        finally:
            session.close()

    def update_config(
        self,
        *,
        operator_id: int,
        operator_role: str,
        enabled: bool | None = None,
        sample_rate: float | None = None,
        product_line: str | None | object = ...,
        sample_mode: str | None = None,
        confidence_threshold: float | None | object = ...,
    ) -> dict[str, Any]:
        if operator_role not in ("admin", "manager"):
            raise PermissionDenied(f"权限不足：角色 {operator_role} 不能修改抽样复核配置")
        if not isinstance(operator_id, int) or operator_id <= 0:
            raise ValidationFailed("operator_id 必须是正整数")
        session = self.db.session()
        try:
            row = self._get_or_create_config(session)
            if enabled is not None:
                row.enabled = bool(enabled)
            if sample_rate is not None:
                try:
                    rate = float(sample_rate)
                except (TypeError, ValueError):
                    raise ValidationFailed("sample_rate 必须是 0-1 的小数")
                if not 0.0 <= rate <= 1.0:
                    raise ValidationFailed("sample_rate 必须在 0 到 1 之间")
                row.sample_rate = rate
            if product_line is not ...:
                text = str(product_line or "").strip()
                row.product_line = text or None
            if sample_mode is not None:
                mode = str(sample_mode).strip()
                if mode not in SAMPLE_MODES:
                    raise ValidationFailed(f"sample_mode 必须是 {' / '.join(SAMPLE_MODES)}")
                row.sample_mode = mode
            if confidence_threshold is not ...:
                if confidence_threshold is None:
                    row.confidence_threshold = None
                else:
                    try:
                        threshold = float(confidence_threshold)
                    except (TypeError, ValueError):
                        raise ValidationFailed("confidence_threshold 必须是 0-1 的小数或 null")
                    if not 0.0 <= threshold <= 1.0:
                        raise ValidationFailed("confidence_threshold 必须在 0 到 1 之间")
                    row.confidence_threshold = threshold
            row.updated_by = operator_id
            session.commit()
            session.refresh(row)
            return serialize_config(row)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 抽样
    # ------------------------------------------------------------------
    def _resolve_sampling_params(
        self,
        session: Session,
        *,
        sample_mode: str | None = None,
        sample_rate: float | None = None,
        product_line: str | None | object = ...,
        confidence_threshold: float | None | object = ...,
    ) -> tuple[str, float, str | None, float]:
        config = self._get_or_create_config(session)
        mode = sample_mode or config.sample_mode or "random"
        if mode not in SAMPLE_MODES:
            raise ValidationFailed(f"sample_mode 必须是 {' / '.join(SAMPLE_MODES)}")
        rate = sample_rate if sample_rate is not None else config.sample_rate
        try:
            rate = float(rate)
        except (TypeError, ValueError):
            raise ValidationFailed("sample_rate 必须是 0-1 的小数")
        if not 0.0 <= rate <= 1.0:
            raise ValidationFailed("sample_rate 必须在 0 到 1 之间")
        if product_line is ...:
            line = config.product_line
        else:
            line = str(product_line or "").strip() or None
        if confidence_threshold is ...:
            threshold = config.confidence_threshold
        else:
            threshold = confidence_threshold
        if threshold is None:
            threshold = DEFAULT_CONFIDENCE_THRESHOLD
        else:
            try:
                threshold = float(threshold)
            except (TypeError, ValueError):
                raise ValidationFailed("confidence_threshold 必须是 0-1 的小数或 null")
            if not 0.0 <= threshold <= 1.0:
                raise ValidationFailed("confidence_threshold 必须在 0 到 1 之间")
        return mode, rate, line, threshold

    def _latest_snapshots(
        self, session: Session, product_line: str | None
    ) -> list[ProfileEvalSnapshot]:
        latest = (
            select(func.max(ProfileEvalSnapshot.id))
            .group_by(ProfileEvalSnapshot.subject_type, ProfileEvalSnapshot.subject_id)
            .scalar_subquery()
        )
        stmt = select(ProfileEvalSnapshot).where(ProfileEvalSnapshot.id.in_(latest))
        if product_line:
            stmt = stmt.where(ProfileEvalSnapshot.product_line == product_line)
        return list(session.scalars(stmt.order_by(ProfileEvalSnapshot.id.desc())).all())

    def _evaluate_sampling(
        self,
        session: Session,
        *,
        mode: str,
        rate: float,
        product_line: str | None,
        confidence_threshold: float,
        limit: int,
    ) -> dict[str, Any]:
        snapshots = self._latest_snapshots(session, product_line)
        existing = set(
            session.execute(
                select(ProfileReview.snapshot_id, ProfileReview.product_line)
                .where(ProfileReview.snapshot_id.is_not(None))
            ).all()
        )
        existing_keys = {(int(sid), pl or None) for sid, pl in existing}
        candidates: list[dict[str, Any]] = []
        skipped_existing = 0
        for snap in snapshots:
            result = snap.result_json if isinstance(snap.result_json, dict) else {}
            products = result.get("products") or []
            product = _pick_product(products, product_line)
            if not isinstance(product, dict):
                continue
            pl = product.get("product_line") or snap.product_line or ""
            if not pl:
                continue
            if (int(snap.id), pl) in existing_keys:
                skipped_existing += 1
                continue
            confidence = product.get("fit_confidence")
            try:
                confidence_value = float(confidence) if confidence is not None else None
            except (TypeError, ValueError):
                confidence_value = None
            tier = product.get("tier")
            eligibility = product.get("eligibility")
            low_conf = confidence_value is not None and confidence_value < confidence_threshold
            high_risk = tier in ("review", "insufficient") or eligibility in (
                "needs_info",
                "unknown",
            )
            random_hit = _roll(int(snap.id), str(pl)) < rate
            reasons: list[str] = []
            if mode == "random":
                matched = random_hit
                if random_hit:
                    reasons.append(f"随机抽样命中（比例 {rate}）")
            elif mode == "low_confidence":
                matched = low_conf
                if low_conf:
                    reasons.append(
                        f"拟合置信度 {confidence_value} 低于阈值 {confidence_threshold}"
                    )
            elif mode == "high_risk":
                matched = high_risk
                if high_risk:
                    reasons.append(f"高风险/需复核（tier={tier}, eligibility={eligibility}）")
            else:  # mixed
                matched = random_hit or low_conf or high_risk
                if random_hit:
                    reasons.append(f"随机抽样命中（比例 {rate}）")
                if low_conf:
                    reasons.append(f"拟合置信度 {confidence_value} 低于阈值 {confidence_threshold}")
                if high_risk:
                    reasons.append(f"高风险/需复核（tier={tier}, eligibility={eligibility}）")
            if not matched:
                continue
            candidates.append(
                {
                    "subject_type": snap.subject_type,
                    "subject_id": snap.subject_id,
                    "snapshot_id": snap.id,
                    "product_line": pl,
                    "rule_id": product.get("rule_id") or snap.rule_id,
                    "selection_reason": "；".join(reasons) or f"模式 {mode} 命中",
                    "auto_summary": _auto_summary(product),
                    "auto_result": product,
                }
            )
            if len(candidates) >= limit:
                break
        return {
            "sample_mode": mode,
            "sample_rate": rate,
            "product_line": product_line,
            "confidence_threshold": confidence_threshold,
            "total_snapshots": len(snapshots),
            "candidate_count": len(candidates),
            "skipped_existing": skipped_existing,
            "candidates": candidates,
        }

    def preview_sample(
        self,
        *,
        operator_id: int,
        operator_role: str,
        limit: int = 20,
        sample_mode: str | None = None,
        sample_rate: float | None = None,
        product_line: str | None | object = ...,
        confidence_threshold: float | None | object = ...,
    ) -> dict[str, Any]:
        self._require_task_role(operator_role, "抽样复核")
        self._validate_operator_id(operator_id)
        if not isinstance(limit, int) or limit < 1:
            raise ValidationFailed("limit 必须是正整数")
        limit = min(limit, 200)
        session = self.db.session()
        try:
            mode, rate, line, threshold = self._resolve_sampling_params(
                session,
                sample_mode=sample_mode,
                sample_rate=sample_rate,
                product_line=product_line,
                confidence_threshold=confidence_threshold,
            )
            data = self._evaluate_sampling(
                session,
                mode=mode,
                rate=rate,
                product_line=line,
                confidence_threshold=threshold,
                limit=limit,
            )
            data["preview"] = True
            return data
        finally:
            session.close()

    def apply_sample(
        self,
        *,
        operator_id: int,
        operator_role: str,
        limit: int = 20,
        sample_mode: str | None = None,
        sample_rate: float | None = None,
        product_line: str | None | object = ...,
        confidence_threshold: float | None | object = ...,
    ) -> dict[str, Any]:
        self._require_task_role(operator_role, "抽样复核")
        self._validate_operator_id(operator_id)
        if not isinstance(limit, int) or limit < 1:
            raise ValidationFailed("limit 必须是正整数")
        limit = min(limit, 200)
        session = self.db.session()
        try:
            mode, rate, line, threshold = self._resolve_sampling_params(
                session,
                sample_mode=sample_mode,
                sample_rate=sample_rate,
                product_line=product_line,
                confidence_threshold=confidence_threshold,
            )
            data = self._evaluate_sampling(
                session,
                mode=mode,
                rate=rate,
                product_line=line,
                confidence_threshold=threshold,
                limit=limit,
            )
            created: list[dict[str, Any]] = []
            for candidate in data["candidates"]:
                row = ProfileReview(
                    subject_type=candidate["subject_type"],
                    subject_id=int(candidate["subject_id"]),
                    product_line=candidate["product_line"],
                    rule_id=candidate.get("rule_id"),
                    snapshot_id=candidate["snapshot_id"],
                    auto_result_json=candidate["auto_result"],
                    review_status="pending",
                    is_misjudgment=False,
                    created_by=operator_id,
                )
                session.add(row)
                session.flush()
                created.append({"review_id": row.id, "candidate": candidate})
            session.commit()
            data["preview"] = False
            data["created_count"] = len(created)
            data["created"] = created
            return data
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 复核任务
    # ------------------------------------------------------------------
    def create_manual_review(
        self,
        *,
        subject_type: str,
        subject_id: int,
        operator_id: int,
        operator_role: str,
        product_line: str | None = None,
    ) -> dict[str, Any]:
        self._require_task_role(operator_role, "人工复核")
        self._validate_operator_id(operator_id)
        if subject_type not in SUBJECT_TYPES:
            raise ValidationFailed("subject_type 必须是 potential 或 formal")
        if not isinstance(subject_id, int) or subject_id <= 0:
            raise ValidationFailed("subject_id 必须是正整数")
        line = str(product_line or "").strip() or None
        session = self.db.session()
        try:
            _get_subject_row_or_404(session, subject_type, subject_id)
            duplicate = None
            query = session.query(ProfileReview).filter(
                ProfileReview.subject_type == subject_type,
                ProfileReview.subject_id == subject_id,
                ProfileReview.review_status == "pending",
            )
            if line:
                query = query.filter(ProfileReview.product_line == line)
            duplicate = query.order_by(ProfileReview.id.desc()).first()
            if duplicate is not None:
                raise ConflictError(f"该主体已有待复核任务 #{duplicate.id}，请先处理")
        finally:
            session.close()

        result = self.evidence_service.evaluate_subject(
            subject_type,
            subject_id,
            product_lines=[line] if line else None,
            record_snapshot=True,
        )
        product = _pick_product(result.get("products") or [], line)
        if not isinstance(product, dict):
            raise ValidationFailed(f"该主体在{'产品线 ' + line if line else '当前启用规则中'}没有可复核的评估结果")
        snapshot_id = result.get("snapshot_id")
        actual_line = product.get("product_line") or line or ""

        session = self.db.session()
        try:
            row = ProfileReview(
                subject_type=subject_type,
                subject_id=subject_id,
                product_line=actual_line,
                rule_id=product.get("rule_id"),
                snapshot_id=snapshot_id,
                auto_result_json=product,
                review_status="pending",
                is_misjudgment=False,
                created_by=operator_id,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return serialize_review(row, detail=True)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_reviews(
        self,
        *,
        review_status: str | None = None,
        review_decision: str | None = None,
        product_line: str | None = None,
        rule_id: int | None = None,
        subject_type: str | None = None,
        subject_id: int | None = None,
        is_misjudgment: bool | None = None,
        created_after: str | None = None,
        created_before: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        if not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValidationFailed("limit 必须在 1-200 之间")
        if not isinstance(offset, int) or offset < 0:
            raise ValidationFailed("offset 必须是非负整数")
        if review_status and review_status not in ("pending", "reviewed"):
            raise ValidationFailed("review_status 必须是 pending 或 reviewed")
        if review_decision and review_decision not in REVIEW_DECISIONS:
            raise ValidationFailed("review_decision 必须是 approved / overridden / rejected")
        after = _parse_dt(created_after)
        before = _parse_dt(created_before, end_of_day=True)
        session = self.db.session()
        try:
            query = session.query(ProfileReview)
            if review_status:
                query = query.filter(ProfileReview.review_status == review_status)
            if review_decision:
                query = query.filter(ProfileReview.review_decision == review_decision)
            if product_line:
                query = query.filter(ProfileReview.product_line == product_line)
            if rule_id is not None:
                query = query.filter(ProfileReview.rule_id == rule_id)
            if subject_type:
                query = query.filter(ProfileReview.subject_type == subject_type)
            if subject_id is not None:
                query = query.filter(ProfileReview.subject_id == subject_id)
            if is_misjudgment is not None:
                query = query.filter(ProfileReview.is_misjudgment.is_(bool(is_misjudgment)))
            if after is not None:
                query = query.filter(ProfileReview.create_time >= after)
            if before is not None:
                query = query.filter(ProfileReview.create_time <= before)
            total = query.count()
            rows = (
                query.order_by(ProfileReview.id.desc())
                .offset(offset)
                .limit(limit)
                .all()
            )
            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "items": [serialize_review(row) for row in rows],
            }
        finally:
            session.close()

    def get_review(self, review_id: int) -> dict[str, Any]:
        if not isinstance(review_id, int) or review_id <= 0:
            raise ValidationFailed("review_id 必须是正整数")
        session = self.db.session()
        try:
            row = session.get(ProfileReview, review_id)
            if row is None:
                raise NotFoundError(f"复核任务不存在：review_id={review_id}")
            return serialize_review(row, detail=True)
        finally:
            session.close()

    def list_misjudgments(
        self,
        *,
        product_line: str | None = None,
        rule_id: int | None = None,
        review_decision: str | None = None,
        created_after: str | None = None,
        created_before: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        data = self.list_reviews(
            review_status="reviewed",
            review_decision=review_decision,
            product_line=product_line,
            rule_id=rule_id,
            is_misjudgment=True,
            created_after=created_after,
            created_before=created_before,
            limit=limit,
            offset=offset,
        )
        session = self.db.session()
        try:
            ids = [item["id"] for item in data["items"]]
            rows = (
                session.query(ProfileReview).filter(ProfileReview.id.in_(ids)).all()
                if ids
                else []
            )
            mapping = {row.id: row for row in rows}
            data["items"] = [
                serialize_review(mapping[i], detail=True) for i in ids if i in mapping
            ]
            return data
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 自然语言规则修改草案
    # ------------------------------------------------------------------
    def _load_rule_for_review(
        self, session: Session, review: ProfileReview
    ) -> ProfileRule:
        rule = None
        if review.rule_id:
            rule = session.get(ProfileRule, int(review.rule_id))
        if rule is None and review.product_line:
            rules = (
                session.query(ProfileRule)
                .filter(
                    ProfileRule.product_line == review.product_line,
                    ProfileRule.status == 1,
                )
                .order_by(ProfileRule.priority.desc(), ProfileRule.id.asc())
                .all()
            )
            rule = rules[0] if rules else None
        if rule is None:
            raise NotFoundError(
                f"复核任务 #{review.id} 找不到对应规则（rule_id={review.rule_id}）"
            )
        return rule

    def draft_rule_edit(
        self,
        review_id: int,
        *,
        instruction: str,
        operator_id: int,
        operator_role: str,
        proposed_rule_content: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if operator_role not in ("admin", "manager"):
            raise PermissionDenied(f"权限不足：角色 {operator_role} 不能提出规则修改草案")
        self._validate_operator_id(operator_id)
        text = str(instruction or "").strip()
        if not text:
            raise ValidationFailed("instruction 不能为空")
        if not isinstance(review_id, int) or review_id <= 0:
            raise ValidationFailed("review_id 必须是正整数")
        if proposed_rule_content is not None and not isinstance(proposed_rule_content, dict):
            raise ValidationFailed("proposed_rule_content 必须是 JSON 对象")
        session = self.db.session()
        try:
            review = session.get(ProfileReview, review_id)
            if review is None:
                raise NotFoundError(f"复核任务不存在：review_id={review_id}")
            rule = self._load_rule_for_review(session, review)
            old_content = copy.deepcopy(rule.rule_content if isinstance(rule.rule_content, dict) else {})
            result: RuleEditResult = self.rule_edit_client.draft(
                rule_content=old_content,
                match_prompt=rule.match_prompt,
                instruction=text,
                product_line=rule.product_line,
                operator_id=operator_id,
                proposed_rule_content=proposed_rule_content,
            )
            output: dict[str, Any] = {
                "review_id": review.id,
                "rule_id": rule.id,
                "product_line": rule.product_line,
                "mode": self.rule_edit_client.mode,
                "ok": bool(result.ok),
                "summary": result.summary,
                "proposed_rule_content": result.proposed_rule_content,
                "error": result.error,
                "error_message": result.error_message,
                "model": result.model,
                "latency_ms": result.latency_ms,
                "warnings": list(result.warnings),
                "validation": None,
                "write_ops_preview_payload": None,
            }
            if result.ok and isinstance(result.proposed_rule_content, dict):
                check = validate_rule_payload(
                    result.proposed_rule_content,
                    product_line=rule.product_line,
                    rule_name=rule.rule_name,
                )
                output["validation"] = {"valid": check["valid"], "errors": check["errors"]}
                if check["valid"]:
                    output["write_ops_preview_payload"] = {
                        "action_id": "profile.rule.update",
                        "params": {
                            "rule_id": rule.id,
                            "rule_content": result.proposed_rule_content,
                            "change_summary": text[:500],
                        },
                    }
            return output
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_operator_id(operator_id: Any) -> None:
        if isinstance(operator_id, bool) or not isinstance(operator_id, int) or operator_id <= 0:
            raise ValidationFailed("operator_id 必须是正整数")

    @staticmethod
    def _require_task_role(operator_role: str, action: str) -> None:
        if operator_role not in ("admin", "manager", "team_leader"):
            raise PermissionDenied(f"权限不足：角色 {operator_role} 不能进行{action}任务管理")
