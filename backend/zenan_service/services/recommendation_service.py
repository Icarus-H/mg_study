"""M1-04 产品匹配与细分专业推荐：复用 M1-03 引擎动态计算，不新增静态结果表。

推荐结果 = 规则引擎（硬门槛 + 软条件适配分 + 置信度/覆盖） × 产品目录（专业详情）。
前端默认 external 视角：不返回内部维度权重/缺失字段等原始画像信息（双不可见红线）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.zenan_service.errors import ValidationFailed
from backend.zenan_service.services.product_catalog import (
    CATALOG_VERSION,
    PRODUCTS,
    get_product,
    list_catalog,
    track_detail,
)
from backend.zenan_service.services.profile_engine import evaluate_profile
from backend.zenan_service.services.profile_fields import FIELD_LABELS

_ELIGIBILITY_ORDER = {"matched": 0, "needs_info": 1, "unknown": 2, "not_matched": 3}
_TIER_ORDER = {"high": 0, "medium": 1, "low": 2, "review": 3, "insufficient": 4}
_FIELD_LABEL = {key: (labels[0] if labels else key) for key, labels in FIELD_LABELS.items()}

_DISCLAIMER = "推荐结果基于当前画像与规则自动计算，供顾问参考；最终录取/签约以院校或企业审核为准。"


def _condition_summary(cond: dict[str, Any]) -> str:
    label = _FIELD_LABEL.get(cond.get("field"), cond.get("field") or "")
    op = cond.get("op")
    value = cond.get("value")
    if op == "between" and isinstance(value, (list, tuple)) and len(value) == 2:
        return f"{label}在 {value[0]}-{value[1]} 之间"
    if op == "in" and isinstance(value, (list, tuple)):
        return f"{label}属于允许范围"
    if op == "gte":
        return f"{label}不低于 {value}"
    if op == "lte":
        return f"{label}不高于 {value}"
    if op == "eq":
        return f"{label}为 {value}"
    return f"{label}满足条件"


class RecommendationService:
    def __init__(self, db, evidence_service, rule_service):
        self.db = db
        self.evidence_service = evidence_service
        self.rule_service = rule_service

    # ------------------------------------------------------------------
    def _evaluate(
        self,
        *,
        subject_type: str | None,
        subject_id: int | None,
        fields: dict[str, Any] | None,
        evidence: list[Any] | None,
        llm_dimensions: dict[str, Any] | None,
        source_type: str,
        stage: str | None,
        product_lines: list[str] | None,
        record_snapshot: bool,
    ) -> dict[str, Any]:
        """按主体或纯字段得到一份 M1-03 引擎评估结果（不做排序/截断）。"""
        if product_lines:
            unknown = [line for line in product_lines if line not in PRODUCTS]
            if unknown:
                raise ValidationFailed(f"未知产品线：{'、'.join(unknown)}")
        if subject_type is not None or subject_id is not None:
            if not subject_type or subject_id is None:
                raise ValidationFailed("subject_type 与 subject_id 必须成对提供")
            result = self.evidence_service.evaluate_subject(
                subject_type,
                subject_id,
                stage=stage,
                product_lines=product_lines,
                llm_dimensions=llm_dimensions,
                extra_fields=fields or None,
                extra_evidence=evidence or None,
                record_snapshot=record_snapshot,
            )
            return result["evaluation"] if isinstance(result.get("evaluation"), dict) else result
        rules = self.rule_service.enabled_rules()
        return evaluate_profile(
            fields=fields,
            evidence=evidence,
            llm_dimensions=llm_dimensions,
            source_type=source_type,
            stage=stage or "potential",
            rules=rules,
            product_lines=product_lines,
        )

    @staticmethod
    def _sort_products(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            products,
            key=lambda item: (
                _ELIGIBILITY_ORDER.get(item.get("eligibility"), 9),
                _TIER_ORDER.get(item.get("tier"), 9),
                -(item.get("fit_score") if item.get("fit_score") is not None else -1.0),
                -(item.get("fit_confidence") or 0.0),
                str(item.get("product_line") or ""),
            ),
        )

    def rank_products(
        self,
        *,
        subject_type: str | None = None,
        subject_id: int | None = None,
        fields: dict[str, Any] | None = None,
        evidence: list[Any] | None = None,
        llm_dimensions: dict[str, Any] | None = None,
        source_type: str = "agent_chat",
        stage: str | None = None,
        product_lines: list[str] | None = None,
        include_not_matched: bool = True,
        view: str = "internal",
        include_details: bool = False,
        record_snapshot: bool = False,
    ) -> list[dict[str, Any]]:
        """完整排序后的产品条目（不截断 Top-N），供 M1-06 报告等内部模块复用。"""
        if view not in ("external", "internal"):
            raise ValidationFailed("view 只能是 external 或 internal")
        evaluation = self._evaluate(
            subject_type=subject_type,
            subject_id=subject_id,
            fields=fields,
            evidence=evidence,
            llm_dimensions=llm_dimensions,
            source_type=source_type,
            stage=stage,
            product_lines=product_lines,
            record_snapshot=record_snapshot,
        )
        ranked = self._sort_products(list(evaluation.get("products") or []))
        if not include_not_matched:
            ranked = [item for item in ranked if item.get("eligibility") != "not_matched"]
        return [
            self._build_item(product, view=view, include_details=include_details)
            for product in ranked
        ]

    # ------------------------------------------------------------------
    def catalog(self, product_line: str | None = None) -> dict[str, Any]:
        if product_line:
            product = get_product(product_line)
            if product is None:
                raise ValidationFailed(f"未知产品线：{product_line}")
            return product
        return list_catalog()

    # ------------------------------------------------------------------
    def recommend(
        self,
        *,
        subject_type: str | None = None,
        subject_id: int | None = None,
        fields: dict[str, Any] | None = None,
        evidence: list[Any] | None = None,
        llm_dimensions: dict[str, Any] | None = None,
        source_type: str = "agent_chat",
        stage: str | None = None,
        product_lines: list[str] | None = None,
        top_n: int = 3,
        view: str = "external",
        include_not_matched: bool = False,
        include_details: bool = True,
        record_snapshot: bool = False,
    ) -> dict[str, Any]:
        if view not in ("external", "internal"):
            raise ValidationFailed("view 只能是 external 或 internal")
        top_n = max(1, min(int(top_n), 10))
        evaluation = self._evaluate(
            subject_type=subject_type,
            subject_id=subject_id,
            fields=fields,
            evidence=evidence,
            llm_dimensions=llm_dimensions,
            source_type=source_type,
            stage=stage,
            product_lines=product_lines,
            record_snapshot=record_snapshot,
        )

        products = list(evaluation.get("products") or [])
        ranked = self._sort_products(products)
        if not include_not_matched:
            filtered = [item for item in ranked if item.get("eligibility") != "not_matched"]
        else:
            filtered = ranked
        top = filtered[:top_n]
        rest = filtered[top_n:]

        recommendations = [
            self._build_item(product, view=view, include_details=include_details)
            for product in top
        ]
        other_products = [
            self._summary_item(product) for product in rest
        ] + [
            self._summary_item(product) for product in ranked if product not in filtered
        ]

        next_questions: list[str] = []
        for item in recommendations:
            for question in item.get("next_questions") or []:
                if question not in next_questions:
                    next_questions.append(question)
            if len(next_questions) >= 5:
                break

        data: dict[str, Any] = {
            "catalog_version": CATALOG_VERSION,
            "view": view,
            "stage": evaluation.get("stage"),
            "generated_at": evaluation.get("evaluated_at") or datetime.now().isoformat(timespec="seconds"),
            "portrait_confidence": evaluation.get("portrait_confidence"),
            "products_total": len(products),
            "top_n": top_n,
            "recommendations": recommendations,
            "other_products": other_products,
            "next_questions": next_questions,
            "disclaimer": _DISCLAIMER,
        }
        if view == "internal":
            data["warnings"] = evaluation.get("warnings") or []
            data["catalog_version_engine"] = evaluation.get("catalog_version")
        if subject_type is not None:
            data["subject"] = {"subject_type": subject_type, "subject_id": subject_id}
        return data

    # ------------------------------------------------------------------
    def _summary_item(self, product: dict[str, Any]) -> dict[str, Any]:
        return {
            "product_line": product.get("product_line"),
            "eligibility": product.get("eligibility"),
            "eligibility_label": product.get("eligibility_label"),
            "match_degree": product.get("fit_score"),
            "match_label": product.get("tier_label"),
            "confidence": product.get("fit_confidence"),
            "coverage": product.get("coverage"),
        }

    def _build_item(
        self,
        product: dict[str, Any],
        *,
        view: str,
        include_details: bool,
    ) -> dict[str, Any]:
        product_line = product.get("product_line") or ""
        catalog = get_product(product_line) or {}
        tracks = product.get("tracks") or []
        ordered_tracks = (
            [track for track in tracks if track.get("status") == "matched"]
            + [track for track in tracks if track.get("status") == "pending"]
            + [track for track in tracks if track.get("status") == "failed"]
        )
        recommended_tracks: list[dict[str, Any]] = []
        recommended_programs: list[dict[str, Any]] = []
        reasons: list[str] = []
        for track in ordered_tracks:
            if track.get("status") == "failed":
                continue
            detail = track_detail(product_line, str(track.get("id"))) or {}
            track_reason = (
                "硬条件符合，可进入该通道评估"
                if track.get("status") == "matched"
                else "部分条件待补充，补充后可确认"
            )
            subs: list[dict[str, Any]] = []
            sub_map = detail.get("sub_projects") or {}
            for sub_name in track.get("sub_projects") or []:
                sub_info = sub_map.get(sub_name)
                if isinstance(sub_info, dict):
                    subs.append(
                        {
                            "name": sub_name,
                            "duration": sub_info.get("duration") or detail.get("duration"),
                            "summary": sub_info.get("summary") or "",
                            "skills": sub_info.get("skills") or [],
                            "employers": sub_info.get("employers") or [],
                        }
                    )
                else:
                    subs.append({"name": sub_name})
                recommended_programs.append(
                    {
                        "track_id": track.get("id"),
                        "track_name": track.get("name"),
                        "sub_project": sub_name,
                        "duration": (sub_info or {}).get("duration") or detail.get("duration"),
                    }
                )
            passed = [
                _condition_summary(cond)
                for cond in (track.get("conditions") or [])
                if cond.get("status") == "pass"
            ]
            entry: dict[str, Any] = {
                "track_id": track.get("id"),
                "track_name": track.get("name"),
                "status": track.get("status"),
                "sub_projects": subs,
                "passed_conditions": passed,
                "reasons": passed + [track_reason],
            }
            if detail:
                entry["duration"] = detail.get("duration")
                entry["tuition"] = detail.get("tuition")
                entry["features"] = detail.get("features") or []
            if view == "internal":
                entry["conditions"] = track.get("conditions") or []
                entry["missing_fields"] = track.get("missing_fields") or []
            recommended_tracks.append(entry)
            if track.get("status") == "matched":
                label = f"符合「{track.get('name')}」硬条件"
                if passed:
                    label += "（" + "，".join(passed) + "）"
                reasons.append(label)
        if not reasons:
            reasons.extend((product.get("reasons") or [])[:2])

        item: dict[str, Any] = {
            "product_line": product_line,
            "country": catalog.get("country"),
            "overview": catalog.get("overview"),
            "eligibility": product.get("eligibility"),
            "eligibility_label": product.get("eligibility_label"),
            "match_degree": product.get("fit_score"),
            "match_label": product.get("tier_label"),
            "confidence": product.get("fit_confidence"),
            "coverage": product.get("coverage"),
            "recommended_tracks": recommended_tracks,
            "recommended_programs": recommended_programs,
            "reasons": reasons,
            "next_questions": product.get("next_questions") or [],
        }
        if include_details:
            item["product_detail"] = {
                "target_students": catalog.get("target_students"),
                "service_features": catalog.get("service_features") or [],
                "service_process": catalog.get("service_process"),
                "notes": catalog.get("notes"),
                "tracks": [
                    {
                        "track_id": tid,
                        "name": track.get("name"),
                        "duration": track.get("duration"),
                        "tuition": track.get("tuition"),
                        "features": track.get("features") or [],
                        "sub_projects": [
                            {"name": sub_name, **(sub_info if isinstance(sub_info, dict) else {})}
                            for sub_name, sub_info in (track.get("sub_projects") or {}).items()
                        ],
                    }
                    for tid, track in (catalog.get("tracks") or {}).items()
                ],
            }
        if view == "internal":
            for key in ("rule_id", "rule_name", "rule_version", "fit_score", "tier", "tier_label", "dimensions", "missing_dimensions", "missing_fields", "rule_errors", "score_model_source"):
                if key in product and key not in item:
                    item[key] = product.get(key)
        return item
