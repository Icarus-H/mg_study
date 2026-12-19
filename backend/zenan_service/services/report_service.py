"""M1-06 结果输出：单客户研判报告、批量 Excel 导出。

报告只展示规则级依据（命中通道/命中规则/原文证据/推荐理由/待补充信息），
不暴露内部维度、权重、置信度、覆盖度等算法口径（内部口径只在引擎/内部接口使用）。
合格客户回写 CRM 见 ``CrmLeadUpsertFromReportAction``（走 M3-12 写操作网关）。
"""
from __future__ import annotations

import io
import json
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select

from backend.zenan_service.errors import NotFoundError, ValidationFailed
from backend.zenan_service.models import (
    CustomerProfile,
    CustomerReport,
    PotentialCustomerProfile,
    ProfileEvidence,
)
from backend.zenan_service.services.pii_mask import mask_output
from backend.zenan_service.services.product_catalog import (
    CATALOG_VERSION,
    PRODUCTS,
    get_product,
)
from backend.zenan_service.services.profile_fields import FIELD_LABELS
from backend.zenan_service.services.recommendation_service import RecommendationService
from backend.zenan_service.services.report_polish_client import (
    DifyReportPolishClient,
    MockReportPolishClient,
    sanitize_reasons,
)
from backend.zenan_service.services.report_generate_client import (
    DifyReportGenerateClient,
    MockReportGenerateClient,
)

REPORT_VERSION = "1.0.0"
DISCLAIMER = "报告基于当前画像与已启用规则自动生成，供顾问参考；最终录取/签约以院校或企业审核为准。"

_FIELD_LABEL = {key: (labels[0] if labels else key) for key, labels in FIELD_LABELS.items()}
_SUBJECT_TYPE_LABELS = {"formal": "正式客户", "potential": "潜在客户"}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return str(value)


def _value_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _subject_model(subject_type: str):
    if subject_type == "formal":
        return CustomerProfile
    if subject_type == "potential":
        return PotentialCustomerProfile
    raise ValidationFailed("subject_type 只能是 formal 或 potential")


def _subject_name(row: Any) -> str:
    name = getattr(row, "customer_name", None)
    if not name:
        background = getattr(row, "background_info", None)
        if isinstance(background, dict):
            name = background.get("name")
    return str(name).strip() if name else "未命名客户"


def _subject_contact(row: Any) -> str:
    contact = getattr(row, "contact_info", None)
    if not contact:
        background = getattr(row, "background_info", None)
        if isinstance(background, dict):
            contact = (
                background.get("phone")
                or background.get("email")
                or background.get("wechat")
            )
    return str(contact).strip() if contact else ""


class ReportService:
    def __init__(
        self,
        db,
        settings,
        evidence_service,
        polish_client=None,
        recommendation_service=None,
        generate_client=None,
    ):
        self.db = db
        self.settings = settings
        self.evidence_service = evidence_service
        if recommendation_service is None:
            from backend.zenan_service.services.profile_rule_service import ProfileRuleService

            recommendation_service = RecommendationService(
                db, evidence_service, ProfileRuleService(db)
            )
        # 唯一的「推荐/匹配」入口：排序、条目结构都复用 M1-04 RecommendationService
        self.recommendation_service = recommendation_service
        if polish_client is None:
            if settings.mock_base_services:
                polish_client = MockReportPolishClient(settings)
            else:
                polish_client = DifyReportPolishClient(settings)
        self.polish_client = polish_client
        if generate_client is None:
            if settings.mock_base_services:
                generate_client = MockReportGenerateClient(settings)
            else:
                generate_client = DifyReportGenerateClient(settings)
        self.generate_client = generate_client

    # ------------------------------------------------------------------
    # 读取辅助
    # ------------------------------------------------------------------
    def _load_subject(self, session, subject_type: str, subject_id: int):
        model = _subject_model(subject_type)
        row = session.execute(
            select(model).where(model.id == int(subject_id))
        ).scalars().first()
        if row is None:
            raise NotFoundError(f"{subject_type} 画像不存在：id={subject_id}")
        return row

    def _load_evidence(self, session, subject_type: str, subject_id: int) -> list[dict[str, Any]]:
        rows = session.execute(
            select(ProfileEvidence)
            .where(
                ProfileEvidence.subject_type == subject_type,
                ProfileEvidence.subject_id == int(subject_id),
                ProfileEvidence.status == "active",
            )
            .order_by(ProfileEvidence.field_key.asc(), ProfileEvidence.id.asc())
        ).scalars().all()
        items: list[dict[str, Any]] = []
        for row in rows:
            value_text = _value_text(row.value_json)
            raw_text = (row.raw_value or value_text or "").strip()
            if len(raw_text) > 500:
                raw_text = raw_text[:500] + "…"
            items.append(
                {
                    "field": row.field_key,
                    "field_label": _FIELD_LABEL.get(row.field_key, row.field_key),
                    "value": row.value_json,
                    "raw_text": raw_text,
                    "source_type": row.source_type,
                    "source_ref": row.source_ref,
                    "observed_at": _iso(row.observed_at),
                }
            )
        return items

    @staticmethod
    def _public_product(product: dict[str, Any], product_line: str) -> dict[str, Any]:
        catalog = get_product(product_line) or {}
        return {
            "country": catalog.get("country"),
            "short_name": catalog.get("short_name"),
            "overview": catalog.get("overview"),
            "target_students": catalog.get("target_students"),
        }

    @staticmethod
    def _matched_tracks(item: dict[str, Any]) -> list[dict[str, Any]]:
        """把 M1-04 推荐条目里已命中的通道映射成报告展示结构（不重算条件）。"""
        tracks: list[dict[str, Any]] = []
        for track in item.get("recommended_tracks") or []:
            if track.get("status") != "matched":
                continue
            subs = [
                {"name": sub.get("name"), "duration": sub.get("duration")}
                for sub in (track.get("sub_projects") or [])
            ]
            tracks.append(
                {
                    "track_id": track.get("track_id"),
                    "track_name": track.get("track_name"),
                    "duration": track.get("duration"),
                    "sub_projects": subs,
                    "reasons": list(track.get("passed_conditions") or []),
                }
            )
        return tracks

    @staticmethod
    def _base_reasons(
        item: dict[str, Any], matched_tracks: list[dict[str, Any]]
    ) -> list[str]:
        reasons: list[str] = []
        for track in matched_tracks:
            text = f"符合「{track.get('track_name')}」的硬性条件"
            passed = track.get("reasons") or []
            if passed:
                text += "（" + "，".join(passed) + "）"
            if text not in reasons:
                reasons.append(text)
        if not reasons:
            reasons = sanitize_reasons(item.get("reasons"))
        return reasons

    @staticmethod
    def _template_narrative(
        *,
        product_line: str,
        item: dict[str, Any],
        matched_tracks: list[dict[str, Any]],
        reasons: list[str],
        next_questions: list[str],
    ) -> dict[str, Any]:
        """规则级模板叙述（不调用 LLM，EX-06 失败时的回退结果）。"""
        eligibility_label = item.get("eligibility_label") or item.get("eligibility") or "未知"
        summary = (
            f"该客户当前对「{product_line}」的研判结论为「{eligibility_label}」。"
        )
        sections: list[dict[str, str]] = []
        if matched_tracks:
            names = "、".join(
                str(t.get("track_name") or "") for t in matched_tracks if t.get("track_name")
            )
            if names:
                sections.append({"title": "命中培养通道", "content": names})
        if reasons:
            sections.append(
                {"title": "推荐依据", "content": "；".join(str(r) for r in reasons if r)[:800]}
            )
        if next_questions:
            sections.append(
                {"title": "下一步建议", "content": "；".join(str(q) for q in next_questions if q)[:800]}
            )
        if not sections:
            sections.append({"title": "说明", "content": "暂无更多可展示信息，建议补充画像后再生成。"})
        return {"summary": summary, "sections": sections}

    def _report_body(
        self,
        *,
        subject_type: str,
        subject_id: int,
        row: Any,
        item: dict[str, Any],
        product_line: str,
        evidence: list[dict[str, Any]],
        polish: bool,
        operator_id: int | None,
    ) -> tuple[dict[str, Any], str]:
        matched_tracks = self._matched_tracks(item)
        base_reasons = self._base_reasons(item, matched_tracks)
        next_questions = [str(q) for q in (item.get("next_questions") or []) if q]
        missing_info = [
            _FIELD_LABEL.get(str(key), str(key))
            for key in (item.get("missing_fields") or [])
            if key
        ]

        mode = "template"
        reasons = list(base_reasons)
        llm_meta: dict[str, Any] = {"mode": "template", "ok": False, "model": "", "error": None}
        if polish:
            result = self.polish_client.polish(
                product_line=product_line,
                eligibility=str(item.get("eligibility") or ""),
                eligibility_label=str(item.get("eligibility_label") or ""),
                match_label=str(item.get("match_label") or ""),
                match_score=item.get("match_degree"),
                base_reasons=base_reasons,
                matched_tracks=matched_tracks,
                next_questions=next_questions,
                operator_id=operator_id,
            )
            polished = sanitize_reasons(result.reasons)
            if result.ok and polished:
                reasons = polished
                mode = result.mode
            llm_meta = {
                "mode": mode,
                "ok": bool(result.ok and polished),
                "model": result.model,
                "error": result.error,
                "error_message": result.error_message,
            }

        # M1-06 叙述生成（EX-06）：只基于规则结论简报，不改结论；失败回退模板叙述。
        narrative_meta: dict[str, Any] = {
            "mode": "template",
            "ok": False,
            "model": "",
            "error": None,
            "error_message": None,
        }
        narrative = self._template_narrative(
            product_line=product_line,
            item=item,
            matched_tracks=matched_tracks,
            reasons=reasons,
            next_questions=next_questions,
        )
        if polish:
            brief = {
                "product_line": product_line,
                "eligibility": item.get("eligibility"),
                "eligibility_label": item.get("eligibility_label"),
                "match_label": item.get("match_label"),
                "match_score": item.get("match_degree"),
                "base_reasons": list(reasons),
                "matched_tracks": [
                    {
                        "track_name": track.get("track_name"),
                        "sub_projects": [
                            sub.get("name") for sub in (track.get("sub_projects") or [])
                        ],
                        "reasons": list(track.get("reasons") or []),
                    }
                    for track in matched_tracks
                ],
                "next_questions": next_questions,
                "missing_info": missing_info,
            }
            gen = self.generate_client.generate(brief=brief, operator_id=operator_id)
            if gen.ok and gen.summary and gen.sections:
                narrative = {"summary": gen.summary, "sections": gen.sections}
                narrative_meta = {
                    "mode": gen.mode,
                    "ok": True,
                    "model": gen.model,
                    "error": None,
                    "error_message": None,
                }
            else:
                narrative_meta = {
                    "mode": "template",
                    "ok": False,
                    "model": getattr(gen, "model", "") or "",
                    "error": gen.error,
                    "error_message": gen.error_message,
                }

        report = {
            "report_version": REPORT_VERSION,
            "catalog_version": CATALOG_VERSION,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "subject": {
                "subject_type": subject_type,
                "subject_type_label": _SUBJECT_TYPE_LABELS.get(subject_type, subject_type),
                "subject_id": int(subject_id),
                "customer_name": _subject_name(row),
                "contact_info": _subject_contact(row),
            },
            "product_line": product_line,
            "product": self._public_product(item, product_line),
            "result": {
                "eligibility": item.get("eligibility"),
                "eligibility_label": item.get("eligibility_label"),
                "match_score": item.get("match_degree"),
                "match_label": item.get("match_label"),
                "rule": {
                    "rule_id": item.get("rule_id"),
                    "rule_name": item.get("rule_name"),
                    "rule_version": item.get("rule_version"),
                },
                "matched_tracks": matched_tracks,
                "recommended_programs": [
                    {
                        "track_id": track.get("track_id"),
                        "track_name": track.get("track_name"),
                        "sub_projects": [sub.get("name") for sub in track.get("sub_projects") or []],
                    }
                    for track in matched_tracks
                ],
                "reasons": reasons,
                "base_reasons": base_reasons,
                "missing_info": missing_info,
                "next_questions": next_questions,
            },
            "evidence": evidence,
            "llm": llm_meta,
            "narrative": narrative,
            "narrative_llm": narrative_meta,
            "disclaimer": DISCLAIMER,
        }
        return report, mode

    # ------------------------------------------------------------------
    # 单客户报告
    # ------------------------------------------------------------------
    def generate_report(
        self,
        *,
        subject_type: str,
        subject_id: int,
        product_line: str | None = None,
        polish: bool = True,
        record_snapshot: bool = False,
        operator_id: int | None = None,
    ) -> dict[str, Any]:
        if product_line and product_line not in PRODUCTS:
            raise ValidationFailed(f"未知产品线：{product_line}")
        items = self.recommendation_service.rank_products(
            subject_type=subject_type,
            subject_id=subject_id,
            product_lines=[product_line] if product_line else None,
            record_snapshot=record_snapshot,
        )
        item = self._pick_product(items, product_line)
        chosen_line = str(item.get("product_line") or product_line or "")

        session = self.db.session()
        try:
            row = self._load_subject(session, subject_type, subject_id)
            evidence = self._load_evidence(session, subject_type, subject_id)
            report, mode = self._report_body(
                subject_type=subject_type,
                subject_id=subject_id,
                row=row,
                item=item,
                product_line=chosen_line,
                evidence=evidence,
                polish=polish,
                operator_id=operator_id,
            )
            record = CustomerReport(
                subject_type=subject_type,
                subject_id=int(subject_id),
                product_line=chosen_line,
                rule_id=item.get("rule_id"),
                report_json=report,
                llm_mode=mode,
                generated_by=operator_id,
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            return self._view(record)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _pick_product(items: list[dict[str, Any]], product_line: str | None) -> dict[str, Any]:
        if product_line:
            for item in items:
                if item.get("product_line") == product_line:
                    return item
            raise NotFoundError(f"未找到产品线「{product_line}」的评估结果")
        if not items:
            raise ValidationFailed("当前没有可用的产品规则，无法生成报告")
        # rank_products 已按推荐排序，直接取第一
        return items[0]

    @staticmethod
    def _view(row: CustomerReport) -> dict[str, Any]:
        return {
            "report_id": int(row.id),
            "subject_type": row.subject_type,
            "subject_id": int(row.subject_id),
            "product_line": row.product_line,
            "rule_id": row.rule_id,
            "llm_mode": row.llm_mode,
            "generated_by": row.generated_by,
            "create_time": _iso(row.create_time),
            "report": row.report_json,
        }

    def get_report(self, report_id: int) -> dict[str, Any]:
        session = self.db.session()
        try:
            row = session.execute(
                select(CustomerReport).where(CustomerReport.id == int(report_id))
            ).scalars().first()
            if row is None:
                raise NotFoundError(f"研判报告不存在：report_id={report_id}")
            return self._view(row)
        finally:
            session.close()

    def list_reports(
        self,
        *,
        subject_type: str | None = None,
        subject_id: int | None = None,
        product_line: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        session = self.db.session()
        try:
            stmt = select(CustomerReport)
            if subject_type:
                stmt = stmt.where(CustomerReport.subject_type == subject_type)
            if subject_id is not None:
                stmt = stmt.where(CustomerReport.subject_id == int(subject_id))
            if product_line:
                stmt = stmt.where(CustomerReport.product_line == product_line)
            total = len(session.execute(stmt).scalars().all())
            rows = session.execute(
                stmt.order_by(CustomerReport.id.desc()).offset(offset).limit(limit)
            ).scalars().all()
            return {"total": total, "limit": limit, "offset": offset, "items": [self._view(r) for r in rows]}
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 批量导出 Excel
    # ------------------------------------------------------------------
    def export_excel(
        self,
        *,
        subject_type: str | None = None,
        subject_ids: list[int] | None = None,
        product_line: str | None = None,
        polish: bool = False,
        operator_id: int | None = None,
    ) -> tuple[bytes, str, int]:
        if product_line and product_line not in PRODUCTS:
            raise ValidationFailed(f"未知产品线：{product_line}")
        if subject_type and subject_type not in ("formal", "potential"):
            raise ValidationFailed("subject_type 只能是 formal 或 potential")
        types = [subject_type] if subject_type else ["formal", "potential"]

        session = self.db.session()
        try:
            pairs: list[tuple[str, int]] = []
            if subject_ids:
                wanted = sorted({int(i) for i in subject_ids if int(i) > 0})
                for sid in wanted:
                    found: tuple[str, int] | None = None
                    for stype in types:
                        model = _subject_model(stype)
                        row = session.execute(
                            select(model.id).where(model.id == sid)
                        ).scalars().first()
                        if row is not None:
                            found = (stype, sid)
                            break
                    if found is None:
                        raise NotFoundError(f"客户不存在或类型不匹配：subject_id={sid}")
                    pairs.append(found)
            else:
                for stype in types:
                    model = _subject_model(stype)
                    ids = session.execute(select(model.id).order_by(model.id.asc())).scalars().all()
                    pairs.extend((stype, int(sid)) for sid in ids)
        finally:
            session.close()

        rows: list[dict[str, Any]] = []
        for stype, sid in pairs:
            items = self.recommendation_service.rank_products(
                subject_type=stype,
                subject_id=sid,
                product_lines=[product_line] if product_line else None,
                record_snapshot=False,
            )
            if product_line:
                items = [i for i in items if i.get("product_line") == product_line]
            session = self.db.session()
            try:
                row = self._load_subject(session, stype, sid)
                evidence = self._load_evidence(session, stype, sid)
                subject_payload = {
                    "name": _subject_name(row),
                    "contact": _subject_contact(row),
                }
            finally:
                session.close()
            for item in items:
                chosen_line = str(item.get("product_line") or "")
                report, _mode = self._report_body(
                    subject_type=stype,
                    subject_id=sid,
                    row=type("Row", (), {
                        "customer_name": subject_payload["name"],
                        "contact_info": subject_payload["contact"],
                        "background_info": None,
                    })(),
                    item=item,
                    product_line=chosen_line,
                    evidence=evidence,
                    polish=polish,
                    operator_id=operator_id,
                )
                rows.append(self._export_row(report))

        content = self._build_workbook(rows)
        filename = f"zenan_customer_reports_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        return content, filename, len(rows)

    @staticmethod
    def _export_row(report: dict[str, Any]) -> dict[str, Any]:
        result = report.get("result") or {}
        subject = report.get("subject") or {}
        rule = result.get("rule") or {}
        matched_tracks = result.get("matched_tracks") or []
        evidence = report.get("evidence") or []
        matched_text = "、".join(
            str(t.get("track_name")) for t in matched_tracks if t.get("track_name")
        )
        program_parts: list[str] = []
        for track in matched_tracks:
            names = [
                str(sub.get("name"))
                for sub in track.get("sub_projects") or []
                if sub.get("name")
            ]
            if names:
                program_parts.append(f"{track.get('track_name')}：{'、'.join(names)}")
            else:
                program_parts.append(str(track.get("track_name") or ""))
        evidence_parts: list[str] = []
        for item in evidence[:30]:
            raw = str(item.get("raw_text") or item.get("value") or "").strip()
            if len(raw) > 200:
                raw = raw[:200] + "…"
            if raw:
                evidence_parts.append(f"{item.get('field_label') or item.get('field')}：{raw}")
        return mask_output({
            "subject_type_label": subject.get("subject_type_label"),
            "subject_id": subject.get("subject_id"),
            "customer_name": subject.get("customer_name"),
            "contact_info": subject.get("contact_info"),
            "product_line": report.get("product_line"),
            "eligibility_label": result.get("eligibility_label"),
            "match_score": result.get("match_score"),
            "match_label": result.get("match_label"),
            "rule_name": rule.get("rule_name"),
            "rule_version": rule.get("rule_version"),
            "matched_tracks_text": matched_text,
            "recommended_programs_text": "；".join(p for p in program_parts if p),
            "reasons_text": "；".join(str(r) for r in (result.get("reasons") or []) if r),
            "evidence_text": "；".join(evidence_parts),
            "missing_info_text": "、".join(
                str(m) for m in (result.get("missing_info") or []) if m
            ),
            "generated_at": report.get("generated_at"),
        })

    @staticmethod
    def _build_workbook(rows: list[dict[str, Any]]) -> bytes:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "客户研判结果"
        sheet.append([label for label, _key in EXPORT_COLUMNS])
        header_fill = PatternFill("solid", fgColor="DDEBF7")
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for row in rows:
            sheet.append([
                row.get(key) if row.get(key) is not None else ""
                for _label, key in EXPORT_COLUMNS
            ])
        widths = {
            "客户类型": 10, "客户ID": 8, "客户姓名": 14, "联系方式": 18, "产品线": 22,
            "匹配结论": 10, "适配度": 8, "适配等级": 12, "命中规则": 26, "规则版本": 10,
            "命中通道": 26, "推荐项目": 30, "推荐理由": 44, "原文依据": 44,
            "待补充信息": 24, "生成时间": 20,
        }
        for idx, (label, _key) in enumerate(EXPORT_COLUMNS, start=1):
            letter = sheet.cell(row=1, column=idx).column_letter
            sheet.column_dimensions[letter].width = widths.get(label, 16)
        for row_cells in sheet.iter_rows(min_row=2):
            for cell in row_cells:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.freeze_panes = "A2"
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()


EXPORT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("客户类型", "subject_type_label"),
    ("客户ID", "subject_id"),
    ("客户姓名", "customer_name"),
    ("联系方式", "contact_info"),
    ("产品线", "product_line"),
    ("匹配结论", "eligibility_label"),
    ("适配度", "match_score"),
    ("适配等级", "match_label"),
    ("命中规则", "rule_name"),
    ("规则版本", "rule_version"),
    ("命中通道", "matched_tracks_text"),
    ("推荐项目", "recommended_programs_text"),
    ("推荐理由", "reasons_text"),
    ("原文依据", "evidence_text"),
    ("待补充信息", "missing_info_text"),
    ("生成时间", "generated_at"),
)
