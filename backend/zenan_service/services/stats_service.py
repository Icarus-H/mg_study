"""M1-09 效果统计与规则迭代（只读统计 + 规则回测，不改库）。

三类能力：
1. overview：处理量 / 符合率 / 字段缺失率 / 人工改判率 / 各规则触发分布。
2. badcases_weekly：按 ISO 周输出误判 badcase。
3. backtest：把候选规则回放到历史评估快照，对比旧规则结果。

统计口径：产品级符合率基于「时间范围内每个主体最新一条评估快照」；
字段缺失率基于标准字段目录 FIELD_ORDER（22 个字段）；人工改判率基于
时间范围内 review_status=reviewed 的复核任务（改判=overridden）。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta
from typing import Any

from sqlalchemy import func, select

from backend.zenan_service.db import Database
from backend.zenan_service.errors import NotFoundError, ValidationFailed
from backend.zenan_service.models import (
    CustomerReport,
    CustomerSource,
    ProfileEvalSnapshot,
    ProfileReview,
    ProfileRule,
)
from backend.zenan_service.services.profile_engine import evaluate_product
from backend.zenan_service.services.profile_fields import FIELD_ORDER
from backend.zenan_service.services.profile_rule_service import validate_rule_payload

ELIGIBILITY_KEYS = ("matched", "needs_info", "not_matched", "unknown")
DECISION_KEYS = ("approved", "overridden", "rejected")
TRACK_STATUS_KEYS = ("matched", "pending", "failed")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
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


def _in_range(value: datetime | None, start: datetime | None, end: datetime | None) -> bool:
    if value is None:
        return start is None and end is None
    if start is not None and value < start:
        return False
    if end is not None and value > end:
        return False
    return True


def _rate(numerator: float, denominator: float, digits: int = 4) -> float:
    if not denominator:
        return 0.0
    return round(numerator / denominator, digits)


def _auto_summary(product: Any) -> dict[str, Any]:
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


def _latest_by_subject(rows: list[ProfileEvalSnapshot]) -> list[ProfileEvalSnapshot]:
    latest: dict[tuple[str, int], ProfileEvalSnapshot] = {}
    for row in rows:
        latest[(row.subject_type, int(row.subject_id))] = row
    return list(latest.values())


class StatsService:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------------
    # 内部查询
    # ------------------------------------------------------------------
    def _load_snapshots(
        self,
        session,
        *,
        start: datetime | None,
        end: datetime | None,
        product_line: str | None,
    ) -> list[ProfileEvalSnapshot]:
        stmt = select(ProfileEvalSnapshot).order_by(
            ProfileEvalSnapshot.create_time.asc(), ProfileEvalSnapshot.id.asc()
        )
        if start is not None:
            stmt = stmt.where(ProfileEvalSnapshot.create_time >= start)
        if end is not None:
            stmt = stmt.where(ProfileEvalSnapshot.create_time <= end)
        rows = list(session.scalars(stmt).all())
        if product_line:
            rows = [
                row
                for row in rows
                if any(
                    (product or {}).get("product_line") == product_line
                    for product in ((row.result_json or {}).get("products") or [])
                )
            ]
        return rows

    def _count_in_range(
        self,
        session,
        model,
        *,
        start: datetime | None,
        end: datetime | None,
        product_line: str | None = None,
        filters: list | None = None,
    ) -> int:
        stmt = select(func.count()).select_from(model)
        if start is not None:
            stmt = stmt.where(model.create_time >= start)
        if end is not None:
            stmt = stmt.where(model.create_time <= end)
        if product_line and hasattr(model, "product_line"):
            stmt = stmt.where(model.product_line == product_line)
        for condition in filters or []:
            stmt = stmt.where(condition)
        return int(session.execute(stmt).scalar_one() or 0)

    # ------------------------------------------------------------------
    # 1. 总览
    # ------------------------------------------------------------------
    def overview(
        self,
        *,
        start_date: Any = None,
        end_date: Any = None,
        product_line: str | None = None,
    ) -> dict[str, Any]:
        start = _parse_dt(start_date, end_of_day=False)
        end = _parse_dt(end_date, end_of_day=True)
        if start is not None and end is not None and start > end:
            raise ValidationFailed("start_date 不能晚于 end_date")
        line = (product_line or "").strip() or None

        session = self.db.session()
        try:
            snapshots = self._load_snapshots(
                session, start=start, end=end, product_line=line
            )
            latest = _latest_by_subject(snapshots)

            processing = {
                "sources": self._count_in_range(
                    session, CustomerSource, start=start, end=end
                ),
                "evaluations": len(snapshots),
                "subjects": len(latest),
                "reports": self._count_in_range(
                    session,
                    CustomerReport,
                    start=start,
                    end=end,
                    product_line=line,
                ),
                "reviews": self._count_in_range(
                    session,
                    ProfileReview,
                    start=start,
                    end=end,
                    product_line=line,
                ),
                "rules_enabled": int(
                    session.execute(
                        select(func.count())
                        .select_from(ProfileRule)
                        .where(ProfileRule.status == 1)
                    ).scalar_one()
                    or 0
                ),
            }

            # 符合率：基于范围内每个主体的最新快照
            eligibility = {key: 0 for key in ELIGIBILITY_KEYS}
            by_line: dict[str, dict[str, Any]] = {}
            for snap in latest:
                for product in (snap.result_json or {}).get("products") or []:
                    if not isinstance(product, dict):
                        continue
                    pline = product.get("product_line") or ""
                    if line and pline != line:
                        continue
                    elig = product.get("eligibility")
                    if elig not in eligibility:
                        elig = "unknown"
                    eligibility[elig] += 1
                    bucket = by_line.setdefault(
                        pline,
                        {"product_line": pline, "evaluations": 0, **{k: 0 for k in ELIGIBILITY_KEYS}},
                    )
                    bucket["evaluations"] += 1
                    bucket[elig] += 1
            total_products = sum(eligibility.values())
            match = {
                "basis": "latest_snapshot_per_subject",
                "total_products": total_products,
                "matched": eligibility["matched"],
                "match_rate": _rate(eligibility["matched"], total_products),
                "eligibility": eligibility,
                "by_product_line": [
                    {
                        **bucket,
                        "match_rate": _rate(bucket["matched"], bucket["evaluations"]),
                    }
                    for bucket in sorted(by_line.values(), key=lambda item: item["product_line"])
                ],
            }

            # 字段缺失率：标准字段目录 22 项
            missing_counts = {field: 0 for field in FIELD_ORDER}
            for snap in latest:
                fields = (snap.result_json or {}).get("fields") or {}
                for field in FIELD_ORDER:
                    state = fields.get(field)
                    if not isinstance(state, dict) or state.get("value") is None:
                        missing_counts[field] += 1
            slot_count = len(latest) * len(FIELD_ORDER)
            missing_slots = sum(missing_counts.values())
            field_missing = {
                "basis": "latest_snapshot_per_subject",
                "subjects": len(latest),
                "fields_considered": len(FIELD_ORDER),
                "slots": slot_count,
                "missing_slots": missing_slots,
                "missing_rate": _rate(missing_slots, slot_count),
                "by_field": [
                    {
                        "field": field,
                        "missing": missing_counts[field],
                        "missing_rate": _rate(missing_counts[field], len(latest)),
                    }
                    for field in FIELD_ORDER
                ],
            }

            # 人工改判率：范围内已复核任务
            review_rows = session.scalars(
                select(ProfileReview)
                .where(ProfileReview.review_status == "reviewed")
                .order_by(ProfileReview.id.asc())
            ).all()
            if line:
                review_rows = [row for row in review_rows if row.product_line == line]
            reviewed = [
                row
                for row in review_rows
                if _in_range(
                    row.reviewed_at or row.update_time or row.create_time, start, end
                )
            ]
            decisions = {key: 0 for key in DECISION_KEYS}
            misjudgment_count = 0
            for row in reviewed:
                decision = row.review_decision
                if decision in decisions:
                    decisions[decision] += 1
                if row.is_misjudgment:
                    misjudgment_count += 1
            reviewed_count = len(reviewed)
            manual_override = {
                "reviewed": reviewed_count,
                "decisions": decisions,
                "override_rate": _rate(decisions["overridden"], reviewed_count),
                "misjudgment_count": misjudgment_count,
                "misjudgment_rate": _rate(misjudgment_count, reviewed_count),
                "pending": self._count_in_range(
                    session,
                    ProfileReview,
                    start=start,
                    end=end,
                    product_line=line,
                    filters=[ProfileReview.review_status == "pending"],
                ),
            }

            # 各规则触发分布
            rule_agg: dict[tuple[str, Any, Any], dict[str, Any]] = {}
            for snap in latest:
                for product in (snap.result_json or {}).get("products") or []:
                    if not isinstance(product, dict):
                        continue
                    pline = product.get("product_line") or ""
                    if line and pline != line:
                        continue
                    key = (pline, product.get("rule_id"), product.get("rule_version"))
                    agg = rule_agg.get(key)
                    if agg is None:
                        agg = {
                            "product_line": pline,
                            "rule_id": product.get("rule_id"),
                            "rule_version": product.get("rule_version"),
                            "evaluations": 0,
                            **{k: 0 for k in ELIGIBILITY_KEYS},
                            "tracks": {},
                        }
                        rule_agg[key] = agg
                    agg["evaluations"] += 1
                    elig = product.get("eligibility")
                    agg[elig if elig in ELIGIBILITY_KEYS else "unknown"] += 1
                    for track in product.get("tracks") or []:
                        if not isinstance(track, dict):
                            continue
                        tid = track.get("id")
                        track_agg = agg["tracks"].setdefault(
                            tid,
                            {
                                "id": tid,
                                "name": track.get("name"),
                                "matched": 0,
                                "pending": 0,
                                "failed": 0,
                            },
                        )
                        status = track.get("status")
                        if status in TRACK_STATUS_KEYS:
                            track_agg[status] += 1
            rule_triggers = []
            for agg in sorted(
                rule_agg.values(),
                key=lambda item: (str(item["product_line"]), item["rule_version"] or ""),
            ):
                tracks = sorted(
                    agg["tracks"].values(), key=lambda t: str(t.get("id") or "")
                )
                rule_triggers.append(
                    {
                        **{k: agg[k] for k in ("product_line", "rule_id", "rule_version")},
                        "evaluations": agg["evaluations"],
                        "eligibility": {k: agg[k] for k in ELIGIBILITY_KEYS},
                        "matched_tracks": [
                            {"id": t["id"], "name": t["name"], "matched": t["matched"]}
                            for t in tracks
                            if t["matched"] > 0
                        ],
                        "tracks": tracks,
                    }
                )

            return {
                "period": {"start_date": _iso(start), "end_date": _iso(end)},
                "product_line": line,
                "generated_at": _iso(datetime.now()),
                "processing": processing,
                "match": match,
                "field_missing": field_missing,
                "manual_override": manual_override,
                "rule_triggers": rule_triggers,
            }
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 2. 按周 badcase
    # ------------------------------------------------------------------
    def badcases_weekly(
        self,
        *,
        weeks: int = 8,
        end_date: Any = None,
        product_line: str | None = None,
        max_items_per_week: int = 50,
    ) -> dict[str, Any]:
        try:
            weeks = int(weeks)
        except (TypeError, ValueError):
            raise ValidationFailed("weeks 必须是整数")
        if weeks < 1 or weeks > 52:
            raise ValidationFailed("weeks 必须在 1-52 之间")
        line = (product_line or "").strip() or None

        parsed_end = _parse_dt(end_date, end_of_day=False)
        end_day = parsed_end.date() if parsed_end is not None else datetime.now().date()
        end_dt = datetime.combine(end_day, dtime(23, 59, 59))
        current_monday = end_day - timedelta(days=end_day.weekday())
        first_monday = current_monday - timedelta(weeks=weeks - 1)
        start_dt = datetime.combine(first_monday, dtime.min)

        session = self.db.session()
        try:
            stmt = select(ProfileReview).where(
                ProfileReview.is_misjudgment.is_(True)
            )
            if line:
                stmt = stmt.where(ProfileReview.product_line == line)
            rows = session.scalars(stmt.order_by(ProfileReview.id.asc())).all()

            buckets: dict[date, list[ProfileReview]] = defaultdict(list)
            for row in rows:
                moment = row.reviewed_at or row.update_time or row.create_time
                if moment is None or moment < start_dt or moment > end_dt:
                    continue
                day = moment.date()
                monday = day - timedelta(days=day.weekday())
                buckets[monday].append(row)

            weekly = []
            total = 0
            for index in range(weeks):
                monday = first_monday + timedelta(weeks=index)
                monday_date = monday
                sunday = monday_date + timedelta(days=6)
                iso = monday_date.isocalendar()
                items_rows = sorted(
                    buckets.get(monday_date, []),
                    key=lambda row: (
                        row.reviewed_at or row.update_time or row.create_time or datetime.min
                    ),
                    reverse=True,
                )
                count = len(items_rows)
                total += count
                items = [
                    {
                        "review_id": row.id,
                        "subject_type": row.subject_type,
                        "subject_id": row.subject_id,
                        "product_line": row.product_line,
                        "rule_id": row.rule_id,
                        "snapshot_id": row.snapshot_id,
                        "review_decision": row.review_decision,
                        "review_note": row.review_note,
                        "is_misjudgment": bool(row.is_misjudgment),
                        "reviewer_id": row.reviewer_id,
                        "reviewer_role": row.reviewer_role,
                        "reviewed_at": _iso(row.reviewed_at),
                        "auto_summary": _auto_summary(row.auto_result_json),
                        "override_result_json": row.override_result_json,
                    }
                    for row in items_rows[:max_items_per_week]
                ]
                weekly.append(
                    {
                        "week": f"{iso.year}-W{iso.week:02d}",
                        "week_start": monday_date.isoformat(),
                        "week_end": sunday.isoformat(),
                        "count": count,
                        "items_truncated": count > len(items),
                        "items": items,
                    }
                )

            return {
                "weeks": weeks,
                "product_line": line,
                "window": {
                    "start_date": first_monday.isoformat(),
                    "end_date": end_day.isoformat(),
                },
                "total": total,
                "weekly": weekly,
            }
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 3. 规则回测
    # ------------------------------------------------------------------
    def backtest(
        self,
        *,
        rule_id: int | None = None,
        rule_content: dict[str, Any] | None = None,
        product_line: str | None = None,
        start_date: Any = None,
        end_date: Any = None,
        latest_only: bool = True,
        sample_limit: int = 20,
    ) -> dict[str, Any]:
        if rule_id is None and not rule_content:
            raise ValidationFailed("rule_id 与 rule_content 至少提供一个")
        try:
            sample_limit = int(sample_limit)
        except (TypeError, ValueError):
            raise ValidationFailed("sample_limit 必须是整数")
        if sample_limit < 1 or sample_limit > 200:
            raise ValidationFailed("sample_limit 必须在 1-200 之间")
        start = _parse_dt(start_date, end_of_day=False)
        end = _parse_dt(end_date, end_of_day=True)
        if start is not None and end is not None and start > end:
            raise ValidationFailed("start_date 不能晚于 end_date")

        session = self.db.session()
        try:
            existing_rule = None
            if rule_content is None:
                try:
                    rid = int(rule_id)
                except (TypeError, ValueError):
                    raise ValidationFailed("rule_id 必须是整数")
                existing_rule = session.get(ProfileRule, rid)
                if existing_rule is None:
                    raise NotFoundError(f"规则不存在：rule_id={rid}")
                content = existing_rule.rule_content
                if not isinstance(content, dict):
                    raise ValidationFailed(f"规则 #{rid} 的 rule_content 不是 JSON 对象")
            else:
                content = rule_content
                if not isinstance(content, dict):
                    raise ValidationFailed("rule_content 必须是 JSON 对象")

            rule_line = (
                (product_line or content.get("product_line") or "")
                .strip()
            )
            if not rule_line:
                raise ValidationFailed("product_line 不能为空")
            rule_name = content.get("rule_name") or rule_line
            validation = validate_rule_payload(
                content,
                product_line=rule_line,
                rule_name=rule_name,
            )
            if not validation["valid"]:
                raise ValidationFailed(
                    "规则校验失败：" + "；".join(validation["errors"])
                )

            rule = {
                "id": rule_id if rule_id is not None else (
                    existing_rule.id if existing_rule is not None else None
                ),
                "product_line": rule_line,
                "rule_name": rule_name,
                "rule_version": content.get("rule_version"),
                "rule_content": content,
            }
            if existing_rule is not None:
                rule["id"] = existing_rule.id

            snapshots = self._load_snapshots(
                session, start=start, end=end, product_line=rule_line
            )
            if latest_only:
                snapshots = _latest_by_subject(snapshots)

            evaluations = 0
            skipped = 0
            matched_before = 0
            matched_after = 0
            fit_before: list[float] = []
            fit_after: list[float] = []
            eligibility_transitions: dict[str, int] = defaultdict(int)
            tier_transitions: dict[str, int] = defaultdict(int)
            changed_count = 0
            samples: list[dict[str, Any]] = []

            for snap in snapshots:
                result = snap.result_json or {}
                products = result.get("products") or []
                old = next(
                    (
                        product
                        for product in products
                        if isinstance(product, dict)
                        and product.get("product_line") == rule_line
                    ),
                    None,
                )
                if old is None:
                    skipped += 1
                    continue
                field_state = result.get("fields") or {}
                dimensions: dict[str, dict[str, Any]] = {}
                for dim in result.get("dimensions") or []:
                    if isinstance(dim, dict) and dim.get("key"):
                        dimensions[dim["key"]] = dim
                try:
                    new = evaluate_product(
                        rule,
                        field_state,
                        dimensions,
                        stage=result.get("stage") or "potential",
                    )
                except Exception:
                    skipped += 1
                    continue
                evaluations += 1
                elig_old = old.get("eligibility")
                elig_new = new.get("eligibility")
                tier_old = old.get("tier")
                tier_new = new.get("tier")
                score_old = old.get("fit_score")
                score_new = new.get("fit_score")
                if elig_old == "matched":
                    matched_before += 1
                if elig_new == "matched":
                    matched_after += 1
                if isinstance(score_old, (int, float)):
                    fit_before.append(float(score_old))
                if isinstance(score_new, (int, float)):
                    fit_after.append(float(score_new))
                eligibility_transitions[f"{elig_old}->{elig_new}"] += 1
                tier_transitions[f"{tier_old}->{tier_new}"] += 1
                if elig_old != elig_new or tier_old != tier_new or score_old != score_new:
                    changed_count += 1
                    if len(samples) < sample_limit:
                        samples.append(
                            {
                                "subject_type": snap.subject_type,
                                "subject_id": snap.subject_id,
                                "snapshot_id": snap.id,
                                "before": {
                                    "eligibility": elig_old,
                                    "tier": tier_old,
                                    "fit_score": score_old,
                                },
                                "after": {
                                    "eligibility": elig_new,
                                    "tier": tier_new,
                                    "fit_score": score_new,
                                    "matched_tracks": [
                                        t.get("id")
                                        for t in (new.get("tracks") or [])
                                        if isinstance(t, dict)
                                        and t.get("status") == "matched"
                                    ],
                                },
                            }
                        )

            return {
                "rule": {
                    "rule_id": rule.get("id"),
                    "product_line": rule_line,
                    "rule_name": rule_name,
                    "rule_version": content.get("rule_version"),
                },
                "period": {"start_date": _iso(start), "end_date": _iso(end)},
                "latest_only": bool(latest_only),
                "snapshots": len(snapshots),
                "evaluated": evaluations,
                "skipped": skipped,
                "changed": changed_count,
                "matched_before": matched_before,
                "matched_after": matched_after,
                "matched_rate_before": _rate(matched_before, evaluations),
                "matched_rate_after": _rate(matched_after, evaluations),
                "avg_fit_score_before": round(sum(fit_before) / len(fit_before), 2)
                if fit_before
                else None,
                "avg_fit_score_after": round(sum(fit_after) / len(fit_after), 2)
                if fit_after
                else None,
                "eligibility_transitions": dict(sorted(eligibility_transitions.items())),
                "tier_transitions": dict(sorted(tier_transitions.items())),
                "samples": samples,
                "samples_truncated": changed_count > len(samples),
            }
        finally:
            session.close()
