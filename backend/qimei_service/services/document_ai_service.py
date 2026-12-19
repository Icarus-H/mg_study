"""五大痛点：AI 个性化申请/文书（竞争力分析、项目策略、AI 文书草稿、顾问发布、润色、AI 辅助审核、真实性声明与核对）。

原则：只基于已记录事实生成，不编造；AI 内容永远先以草稿存在，必须经顾问人工审核发布，
学生/监护人确认后才生效；所有 AI 触发的写库先过共享审计服务。
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from clients import audit_write_or_raise, llm_invoke
from deps import AuthUser, require_own_student, require_student_access
from exceptions import ApiError
from models import (
    ApplicationProgress,
    StudentAuthenticityCheck,
    StudentCompetitivenessAnalysis,
    StudentDocument,
    StudentDocumentStrategy,
    StudentInfo,
    StudentMaterial,
    StudentProfileDetail,
)
from services.academic_service import score_rows
from services.workspace_service import (
    _access,
    _extract_json_obj,
    _get_student,
    _notify,
    _notify_staff_team,
    _operation,
    _require_staff_user,
    _resolve_student,
    _student_display_name,
    _student_user_id,
)
from utils import now, to_iso

ANALYSIS_NOTICE = "以上分析由 AI 基于已记录事实辅助生成，不代表录取承诺；不确定内容已标注“待确认”，请顾问人工复核后使用。"
DOC_AI_NOTICE = "AI 生成内容仅作为草稿，必须经顾问人工审核发布，再由学生（及授权监护人）确认后才生效；请核对事实与真实性。"

STRATEGY_STATUS = {"draft": "草稿", "confirmed": "已确认"}
ANALYSIS_STATUS = {"draft": "草稿", "confirmed": "已确认"}
CHECK_STATUS = {"pending": "待核对", "ai_checked": "AI 已辅助核对", "passed": "核对通过", "issue": "存在疑点"}
CONSISTENCY_STATUS = {"pending": "待核对", "ok": "一致", "issue": "存在疑点"}


# ============================================================
# 基础辅助
# ============================================================
def _profile_dict(db: Session, student_id: int) -> dict:
    row = db.scalar(select(StudentProfileDetail).where(StudentProfileDetail.student_id == student_id))
    if row is None:
        return {}
    return {
        "gpa": row.gpa, "language_scores": row.language_scores or {}, "academic_background": row.academic_background,
        "experiences": (row.experiences or []) if row.confirmed_by_student else [],
        "confirmed": bool(row.confirmed_by_student), "career_goal": row.career_goal,
        "target_country": row.target_country, "target_major": row.target_major,
        "strengths": row.strengths, "weaknesses": row.weaknesses,
    }


def _scores_text(db: Session, student_id: int, limit: int = 20) -> list[str]:
    rows = sorted(score_rows(db, student_id), key=lambda r: r["id"], reverse=True)
    return [f"{r['course_name']}:{r['score']}" for r in rows if r["score"] is not None][:limit]


def _materials_text(db: Session, student_id: int, limit: int = 12) -> list[str]:
    rows = db.scalars(
        select(StudentMaterial).where(StudentMaterial.student_id == student_id, StudentMaterial.is_current == 1).order_by(StudentMaterial.id.desc()).limit(limit)
    ).all()
    out = []
    for r in rows:
        piece = f"{r.material_type}《{r.title}》v{r.version_no}"
        if r.content:
            piece += f"：{str(r.content)[:200]}"
        out.append(piece)
    return out


def _basis_for(db: Session, student: StudentInfo, profile: dict) -> list[str]:
    basis = []
    if profile:
        basis.append("已确认/已填写的学生数字档案（GPA、语言成绩、学术背景、经历、目标）")
    if any(r["score"] is not None for r in score_rows(db, student.id)):
        basis.append("学生成绩数据（只读 student_score）")
    if db.scalar(select(StudentMaterial.id).where(StudentMaterial.student_id == student.id, StudentMaterial.is_current == 1).limit(1)):
        basis.append("当前版本申请材料库")
    if db.scalar(select(StudentDocument.id).where(StudentDocument.student_id == student.id, StudentDocument.is_current == 1).limit(1)):
        basis.append("当前生效文书版本")
    return basis or ["学生基础档案（信息有限，多个字段待补充）"]


# ============================================================
# 竞争力分析（痛点三）
# ============================================================
def analysis_to_dict(row: StudentCompetitivenessAnalysis) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "application_id": row.application_id,
        "summary": row.summary,
        "result": row.result or {},
        "basis": row.basis or [],
        "uncertainty": row.uncertainty,
        "model_used": row.model_used,
        "is_fallback": bool(row.is_fallback),
        "status": row.status,
        "status_label": ANALYSIS_STATUS.get(row.status, row.status),
        "confirmed_by": row.confirmed_by,
        "confirmed_at": to_iso(row.confirmed_at),
        "created_by": row.created_by,
        "create_time": to_iso(row.create_time),
        "notice": ANALYSIS_NOTICE,
    }


def _evidence(db, sid):
    from hashlib import sha256
    profile = db.scalar(select(StudentProfileDetail).where(StudentProfileDetail.student_id==sid))
    evidence = [_profile_dict(db,sid), profile.experiences if profile else None,
                [(r["id"], r["score"], r["course_name"], r["semester"], r["publication"])
                 for r in score_rows(db, sid)],
                [tuple(x) for x in db.execute(select(
                    StudentMaterial.id, StudentMaterial.application_id, StudentMaterial.material_type,
                    StudentMaterial.version_no, StudentMaterial.title, StudentMaterial.content,
                    StudentMaterial.file_url, StudentMaterial.verify_status, StudentMaterial.submit_status
                ).where(StudentMaterial.student_id==sid, StudentMaterial.is_current==1)
                 .order_by(StudentMaterial.id))]]
    return sha256(json.dumps(evidence,sort_keys=True,default=str).encode()).hexdigest()


def list_analyses(db: Session, user: AuthUser, student_id: int | None = None, application_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentCompetitivenessAnalysis).where(StudentCompetitivenessAnalysis.student_id == student.id)
    if application_id:
        q = q.where(StudentCompetitivenessAnalysis.application_id == int(application_id))
    rows = db.scalars(q.order_by(StudentCompetitivenessAnalysis.id.desc()).limit(50)).all()
    _access(db, user, student.id, "competitiveness.view", "student_competitiveness_analysis")
    db.commit()
    key=_evidence(db,student.id)
    items=[]
    for r in rows:
        item=analysis_to_dict(r)
        item["needs_review"] = (r.result or {}).get("basis_version") != key
        if item["needs_review"]:
            item.update(status="needs_review", status_label="依据已变化或未记录，待复核")
        items.append(item)
    return {"student_id": student.id, "items":items}


def _heuristic_analysis(profile: dict, scores: list[str], materials: list[str]) -> dict:
    strengths, weaknesses = [], []
    gpa = profile.get("gpa")
    if gpa:
        strengths.append(f"已有 GPA 记录：{gpa}")
    else:
        weaknesses.append("GPA 待补充")
    lang = profile.get("language_scores") or {}
    if lang:
        strengths.append("已提供语言成绩：" + ",".join(f"{k}={v}" for k, v in list(lang.items())[:5]))
    else:
        weaknesses.append("语言成绩待补充")
    if profile.get("experiences"):
        strengths.append("已有经历记录，可作为文书证据线索（需学生确认）")
    else:
        weaknesses.append("实践经历待补充")
    if scores:
        strengths.append(f"已有成绩记录 {len(scores)} 条")
    if materials:
        strengths.append(f"已有申请材料 {len(materials)} 项")
    return {
        "summary": "基于现有档案自动整理的初步分析（未调用真实模型时生成，信息有限）。",
        "academic_base": "、".join([x for x in [profile.get("academic_background"), f"GPA {gpa}" if gpa else ""] if x]) or "待补充",
        "practice": "已记录 " + str(len(profile.get("experiences") or [])) + " 段经历" if profile.get("experiences") else "待补充",
        "major_fit": f"目标国家 {profile.get('target_country') or '待确认'}，目标专业 {profile.get('target_major') or '待确认'}",
        "highlights": strengths[:6],
        "weaknesses": weaknesses[:6],
        "recommendations": ["补齐档案缺失字段后再生成正式分析", "由顾问人工复核并补充院校偏好"],
    }


def run_competitiveness_analysis(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    application_id = data.get("application_id")
    if application_id:
        app = db.get(ApplicationProgress, int(application_id))
        if app is None or app.student_id != student.id:
            raise ApiError("关联的申请项目不存在", code=4001, http_status=400)
        application_id = app.id
    basis_version = _evidence(db,student.id)
    profile = _profile_dict(db, student.id)
    scores = _scores_text(db, student.id)
    materials = _materials_text(db, student.id)
    prompt = (
        "你是留学申请竞争力分析助手。请仅基于以下已记录事实输出严格 JSON："
        '{"summary":"不超过150字","academic_base":"学术基础","practice":"实践成果","major_fit":"专业匹配",'
        '"highlights":["差异化亮点"],"weaknesses":["短板"],"recommendations":["补强建议"],'
        '"basis":["每个结论对应的依据"],"uncertainty":"说明信息不足之处"}。'
        "要求：禁止编造经历、成绩、奖项或承诺录取；不确定的信息明确写“待确认”。\n"
        f"学生档案：{json.dumps(profile, ensure_ascii=False)}\n"
        f"成绩：{scores}\n申请材料：{materials}\n"
        f"申请项目：{app.target_school if application_id else '未指定'} {app.target_major if application_id else ''}"
    )
    fallback = _heuristic_analysis(profile, scores, materials)
    res = llm_invoke("qimei_competitiveness_analysis", prompt, fallback_text=json.dumps(fallback, ensure_ascii=False))
    parsed = _extract_json_obj(str(res.get("reply") or "")) or fallback
    summary = str(parsed.get("summary") or fallback.get("summary") or "")
    basis = parsed.get("basis") if isinstance(parsed.get("basis"), list) else []
    basis = basis or _basis_for(db, student, profile)
    uncertainty = str(parsed.get("uncertainty") or "信息有限，具体结论需顾问核对。")
    audit_write_or_raise(
        operator_id=user.id,
        target_table="student_competitiveness_analysis",
        primary_model="StudentCompetitivenessAnalysis",
        payload={"student_id": student.id, "application_id": application_id, "summary": summary, "result": parsed},
        action_type="ai_competitiveness_analysis",
    )
    parsed["basis_version"] = basis_version
    parsed["basis_coverage"] = {"scores_in_prompt": len(scores), "materials_in_prompt": len(materials),
                                "profile_confirmed": profile["confirmed"] if profile else False,
                                "scope": "仅摘要提供给分析，全部当前材料与成绩用于变更复核"}
    row = StudentCompetitivenessAnalysis(
        student_id=student.id, application_id=application_id, summary=summary, result=parsed,
        basis=basis, uncertainty=uncertainty, model_used=res.get("model_used"),
        is_fallback=1 if res.get("is_fallback") else 0, status="draft", created_by=user.id,
    )
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_competitiveness_analysis", row.id, "create", summary[:200], application_id)
    db.commit()
    db.refresh(row)
    return {"analysis": analysis_to_dict(row), "model_used": res.get("model_used"), "is_fallback": bool(res.get("is_fallback"))}


def confirm_analysis(db: Session, user: AuthUser, analysis_id: int) -> dict:
    _require_staff_user(user)
    row = db.get(StudentCompetitivenessAnalysis, analysis_id)
    if row is None:
        raise ApiError("竞争力分析不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    if (row.result or {}).get("basis_version") != _evidence(db,student.id):
        raise ApiError("分析依据已变化，请重新生成后复核",http_status=409)
    row.status = "confirmed"
    row.confirmed_by = user.id
    row.confirmed_at = now()
    _operation(db, user, student.id, "student_competitiveness_analysis", row.id, "confirm")
    db.commit()
    db.refresh(row)
    return {"analysis": analysis_to_dict(row)}


# ============================================================
# 项目文书策略
# ============================================================
def strategy_to_dict(row: StudentDocumentStrategy) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "application_id": row.application_id,
        "doc_type": row.doc_type,
        "core_theme": row.core_theme,
        "target_abilities": row.target_abilities or [],
        "evidence": row.evidence or [],
        "avoid_duplication": row.avoid_duplication,
        "content": row.content,
        "status": row.status,
        "status_label": STRATEGY_STATUS.get(row.status, row.status),
        "created_by": row.created_by,
        "confirmed_by": row.confirmed_by,
        "confirmed_at": to_iso(row.confirmed_at),
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
        "notice": "文书策略由顾问制定，是 AI 生成文书草稿的事实约束依据。",
    }


def list_strategies(db: Session, user: AuthUser, student_id: int | None = None, application_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentDocumentStrategy).where(StudentDocumentStrategy.student_id == student.id)
    if application_id:
        q = q.where(StudentDocumentStrategy.application_id == int(application_id))
    rows = db.scalars(q.order_by(StudentDocumentStrategy.id.desc()).limit(100)).all()
    _access(db, user, student.id, "document_strategy.view", "student_document_strategy")
    db.commit()
    return {"student_id": student.id, "items": [strategy_to_dict(r) for r in rows]}


def _get_strategy(db: Session, strategy_id: int) -> StudentDocumentStrategy:
    row = db.get(StudentDocumentStrategy, strategy_id)
    if row is None:
        raise ApiError("文书策略不存在", code=4001, http_status=404)
    return row


def create_strategy(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    application_id = data.get("application_id")
    if application_id:
        app = db.get(ApplicationProgress, int(application_id))
        if app is None or app.student_id != student.id:
            raise ApiError("关联的申请项目不存在", code=4001, http_status=400)
        application_id = app.id
    row = StudentDocumentStrategy(
        student_id=student.id, application_id=application_id,
        doc_type=str(data.get("doc_type") or "personal_statement"),
        core_theme=data.get("core_theme"),
        target_abilities=data.get("target_abilities") if isinstance(data.get("target_abilities"), list) else [],
        evidence=data.get("evidence") if isinstance(data.get("evidence"), list) else [],
        avoid_duplication=data.get("avoid_duplication"),
        content=data.get("content"), status="draft", created_by=user.id,
    )
    if not row.core_theme:
        raise ApiError("缺少文书核心主题", code=4001, http_status=400)
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_document_strategy", row.id, "create", row.core_theme, application_id)
    db.commit()
    db.refresh(row)
    return {"strategy": strategy_to_dict(row)}


def update_strategy(db: Session, user: AuthUser, strategy_id: int, data: dict) -> dict:
    _require_staff_user(user)
    row = _get_strategy(db, strategy_id)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    for field in ["application_id", "doc_type", "core_theme", "avoid_duplication", "content"]:
        if field in data:
            setattr(row, field, data[field])
    for field in ["target_abilities", "evidence"]:
        if field in data and isinstance(data[field], list):
            setattr(row, field, data[field])
    row.status = "draft"
    row.confirmed_by = None
    row.confirmed_at = None
    _operation(db, user, student.id, "student_document_strategy", row.id, "update", row.core_theme, row.application_id)
    db.commit()
    db.refresh(row)
    return {"strategy": strategy_to_dict(row)}


def confirm_strategy(db: Session, user: AuthUser, strategy_id: int) -> dict:
    _require_staff_user(user)
    row = _get_strategy(db, strategy_id)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    row.status = "confirmed"
    row.confirmed_by = user.id
    row.confirmed_at = now()
    _operation(db, user, student.id, "student_document_strategy", row.id, "confirm", row.core_theme)
    db.commit()
    db.refresh(row)
    return {"strategy": strategy_to_dict(row)}


# ============================================================
# AI 文书草稿 / 顾问发布 / 润色
# ============================================================
def ai_document_to_dict(db: Session, row: StudentDocument) -> dict:
    from services.progress_service import doc_to_dict

    data = doc_to_dict(db, row)
    data.update({
        "outline": row.outline,
        "ai_generated": bool(row.ai_generated),
        "ai_model": row.ai_model,
        "strategy_id": row.strategy_id,
        "contributors": row.contributors or [],
        "authenticity_confirmed": bool(row.authenticity_confirmed),
        "authenticity_confirmed_by": row.authenticity_confirmed_by,
        "authenticity_confirmed_at": to_iso(row.authenticity_confirmed_at),
        "publication": "draft" if row.status == "ai_draft" else "published",
        "declaration_target": {"target_type": "document", "target_id": row.id, "version_no": row.version_no}
        if row.is_current and row.status in ("pending_student", "pending_guardian", "confirmed") else None,
        "notice": DOC_AI_NOTICE,
    })
    return data


def list_ai_documents(db: Session, user: AuthUser, student_id: int | None = None, include_drafts: bool = True) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentDocument).where(StudentDocument.student_id == student.id)
    if include_drafts and not user.is_student and not user.is_guardian:
        q = q.where(StudentDocument.ai_generated == 1)
    else:
        q = q.where(StudentDocument.ai_generated == 1, StudentDocument.status.in_(["pending_student", "pending_guardian", "confirmed", "rejected"]))
    rows = db.scalars(q.order_by(StudentDocument.id.desc()).limit(100)).all()
    _access(db, user, student.id, "ai_documents.view", "student_document")
    db.commit()
    return {"student_id": student.id, "items": [ai_document_to_dict(db, r) for r in rows]}


def _build_doc_prompt(db: Session, student: StudentInfo, doc_type: str, title: str, strategy: StudentDocumentStrategy | None, outline: str | None, instructions: str | None) -> str:
    profile = _profile_dict(db, student.id)
    context = (
        f"学生姓名：{_student_display_name(db, student)}\n"
        f"数字档案：{json.dumps(profile, ensure_ascii=False)}\n"
        f"成绩：{_scores_text(db, student.id)}\n"
        f"材料：{_materials_text(db, student.id)}\n"
    )
    if strategy is not None:
        context += (
            f"已确认文书策略：主题={strategy.core_theme}；目标能力={strategy.target_abilities or []}；"
            f"真实证据={strategy.evidence or []}；避免重复={strategy.avoid_duplication or ''}；策略内容={strategy.content or ''}\n"
        )
    if outline:
        context += f"顾问提纲：{outline}\n"
    if instructions:
        context += f"写作要求：{instructions}\n"
    return (
        f"你是留学文书写作助手。请基于以上事实，为「{title}」（{doc_type}）生成中文/英文可用的文书草稿。"
        "必须遵守：1) 只使用提供的事实和证据，禁止编造经历、成绩、奖项或承诺；2) 缺少事实时用【待补充：xxx】占位，不得虚构；"
        "3) 不要出现“由AI撰写”等字样，但要保留占位以便人工核对；4) 输出纯文本正文，不要额外解释。\n" + context
    )


def generate_ai_document(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    title = str(data.get("title") or "").strip()
    if not title:
        raise ApiError("缺少文书标题", code=4001, http_status=400)
    doc_type = str(data.get("doc_type") or "personal_statement")
    strategy = None
    if data.get("strategy_id"):
        strategy = _get_strategy(db, int(data["strategy_id"]))
        if strategy.status != "confirmed" or strategy.student_id != student.id:
            raise ApiError("仅可使用本人已确认的文书策略", code=4001, http_status=400)
    prompt = _build_doc_prompt(db, student, doc_type, title, strategy, data.get("outline"), data.get("instructions"))
    fallback = f"【AI 草稿占位】{title}\n\n【待补充：个人背景与动机】\n\n【待补充：与目标专业相关的真实经历与证据】\n\n【待补充：职业规划】"
    res = llm_invoke("qimei_document_draft", prompt, fallback_text=fallback)
    content = str(res.get("reply") or fallback)
    # 同类型同标题：新版本号，但不抢当前生效版本（草稿 is_current=0）
    prev = db.scalar(
        select(StudentDocument).where(
            StudentDocument.student_id == student.id,
            StudentDocument.doc_type == doc_type,
            StudentDocument.title == title,
        ).order_by(StudentDocument.version_no.desc()).limit(1)
    )
    audit_write_or_raise(
        operator_id=user.id,
        target_table="student_document",
        primary_model="StudentDocument",
        payload={"student_id": student.id, "title": title, "doc_type": doc_type, "ai_generated": True},
        action_type="ai_document_generate",
    )
    row = StudentDocument(
        student_id=student.id, doc_type=doc_type, title=title,
        version_no=(prev.version_no + 1) if prev else 1,
        content=content, change_note="AI 生成草稿（待顾问审核发布）",
        previous_id=prev.id if prev else None, is_current=0, status="ai_draft",
        uploaded_by=user.id, outline=data.get("outline"), ai_generated=1,
        ai_model=res.get("model_used"), strategy_id=strategy.id if strategy else None,
        contributors=[{"role": "ai", "name": res.get("model_used") or "AI"}],
    )
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_document", row.id, "ai_generate", title)
    db.commit()
    db.refresh(row)
    return {"document": ai_document_to_dict(db, row), "model_used": res.get("model_used"), "is_fallback": bool(res.get("is_fallback"))}


def publish_ai_document(db: Session, user: AuthUser, doc_id: int, data: dict | None = None) -> dict:
    """顾问人工审核 AI 草稿后发布：发布后进入学生/监护人确认流程。"""
    _require_staff_user(user)
    data = data or {}
    row = db.get(StudentDocument, doc_id)
    if row is None:
        raise ApiError("文书不存在", code=4001, http_status=404)
    if row.status != "ai_draft":
        raise ApiError("仅 AI 草稿可发布", code=4001, http_status=400)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    if "content" in data and data["content"]:
        row.content = data["content"]
        row.contributors = (row.contributors or []) + [{"role": "consultant_publish", "name": user.real_name}]
    if "outline" in data:
        row.outline = data["outline"]
    row.change_note = data.get("change_note") or row.change_note or "顾问审核后发布"
    # 同标题同类型旧当前版本下线
    current = db.scalar(
        select(StudentDocument).where(
            StudentDocument.student_id == student.id,
            StudentDocument.doc_type == row.doc_type,
            StudentDocument.title == row.title,
            StudentDocument.is_current == 1,
            StudentDocument.id != row.id,
        )
    )
    if current is not None:
        if row.version_no <= current.version_no:
            raise ApiError("不能发布过期版本", http_status=409)
        current.is_current = 0
    row.is_current = 1
    row.status = "pending_student"
    row.uploaded_by = user.id
    audit_write_or_raise(
        operator_id=user.id,
        target_table="student_document",
        primary_model="StudentDocument",
        payload={"document_id": row.id, "student_id": student.id, "action": "publish_ai_draft"},
        action_type="ai_document_publish",
    )
    _operation(db, user, student.id, "student_document", row.id, "ai_publish", row.title)
    sid = _student_user_id(db, student.id)
    _notify(db, sid, "document_pending", f"新文书待确认：{row.title}（v{row.version_no}）", "顾问已审核 AI 草稿并发布，请查看内容并确认或退回修改。", target_url="/qimei/?view=progress", related_type="student_document", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"document": ai_document_to_dict(db, row)}


def polish_document(db: Session, user: AuthUser, doc_id: int, data: dict) -> dict:
    """AI 润色：生成新草稿版本，不直接覆盖任何已生效/待确认文书。"""
    _require_staff_user(user)
    row = db.get(StudentDocument, doc_id)
    if row is None:
        raise ApiError("文书不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    instruction = str(data.get("instruction") or "提升逻辑性、学术表达与语言流畅度，不改变事实")
    profile = _profile_dict(db, student.id)
    prompt = (
        "你是留学文书润色助手。请在不改变既有事实的前提下按以下要求修改文书，"
        "禁止新增未提供的经历/成绩；缺少内容使用【待补充：xxx】占位；只输出修改后的正文。\n"
        f"要求：{instruction}\n学生档案事实约束：{json.dumps(profile, ensure_ascii=False)}\n"
        f"原文：\n{row.content or ''}"
    )
    res = llm_invoke("qimei_document_polish", prompt, fallback_text=row.content or "")
    polished = str(res.get("reply") or row.content or "")
    audit_write_or_raise(
        operator_id=user.id,
        target_table="student_document",
        primary_model="StudentDocument",
        payload={"source_document_id": row.id, "student_id": student.id, "title": row.title, "action": "polish"},
        action_type="ai_document_polish",
    )
    new_row = StudentDocument(
        student_id=student.id, doc_type=row.doc_type, title=row.title,
        version_no=row.version_no + 1, content=polished,
        change_note=f"AI 润色草稿（来源 v{row.version_no}）：{instruction[:80]}",
        previous_id=row.id, is_current=0, status="ai_draft", uploaded_by=user.id,
        outline=row.outline, ai_generated=1, ai_model=res.get("model_used"),
        strategy_id=row.strategy_id,
        contributors=(row.contributors or []) + [{"role": "ai_polish", "name": res.get("model_used") or "AI"}],
    )
    db.add(new_row)
    db.flush()
    _operation(db, user, student.id, "student_document", new_row.id, "ai_polish", row.title)
    db.commit()
    db.refresh(new_row)
    return {"document": ai_document_to_dict(db, new_row), "model_used": res.get("model_used"), "is_fallback": bool(res.get("is_fallback"))}


def ai_review_document(db: Session, user: AuthUser, doc_id: int) -> dict:
    """AI 辅助审核：语法、逻辑、事实一致性、模板化检测，给出修改建议（顾问终审负责）。"""
    _require_staff_user(user)
    row = db.get(StudentDocument, doc_id)
    if row is None:
        raise ApiError("文书不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    profile = _profile_dict(db, student.id)
    prompt = (
        "你是留学文书审核助手。请审核下面文书并输出严格 JSON："
        '{"language_issues":["语法/表达问题"],"logic_issues":["逻辑问题"],"fact_conflicts":["与档案事实可能不一致之处"],'
        '"template_risk":"低/中/高及说明","suggestions":["修改建议"],"overall":"一句话结论"}。'
        "要求：只基于给定档案事实判断，无法确认的写“待顾问核对”；不要编造事实。\n"
        f"学生档案：{json.dumps(profile, ensure_ascii=False)}\n文书正文：\n{row.content or ''}"
    )
    fallback = {
        "language_issues": [], "logic_issues": [], "fact_conflicts": [],
        "template_risk": "中：未调用真实模型，仅做占位审核", "suggestions": ["请顾问人工通读并核对事实"], "overall": "AI 审核未启用真实模型，需人工终审",
    }
    res = llm_invoke("qimei_document_review", prompt, fallback_text=json.dumps(fallback, ensure_ascii=False))
    parsed = _extract_json_obj(str(res.get("reply") or "")) or fallback
    return {"document_id": row.id, "review": parsed, "model_used": res.get("model_used"), "is_fallback": bool(res.get("is_fallback")), "notice": DOC_AI_NOTICE}


# ============================================================
# 真实性声明与核对（痛点五）
# ============================================================
def authenticity_to_dict(row: StudentAuthenticityCheck) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "student_declaration": bool(row.student_declaration),
        "declaration_text": row.declaration_text,
        "declaration_at": to_iso(row.declaration_at),
        "consistency_status": row.consistency_status,
        "consistency_status_label": CONSISTENCY_STATUS.get(row.consistency_status, row.consistency_status),
        "issue_detail": row.issue_detail,
        "checked_by": row.checked_by,
        "checked_at": to_iso(row.checked_at),
        "source_evidence": row.source_evidence or [],
        "status": row.status,
        "status_label": CHECK_STATUS.get(row.status, row.status),
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }


def list_authenticity_checks(db: Session, user: AuthUser, student_id: int | None = None, target_type: str | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentAuthenticityCheck).where(StudentAuthenticityCheck.student_id == student.id)
    if target_type:
        q = q.where(StudentAuthenticityCheck.target_type == target_type)
    rows = db.scalars(q.order_by(StudentAuthenticityCheck.id.desc()).limit(100)).all()
    _access(db, user, student.id, "authenticity.view", "student_authenticity_check")
    db.commit()
    return {"student_id": student.id, "items": [authenticity_to_dict(r) for r in rows]}


def _check_target(db: Session, student_id: int, target_type: str, target_id: int):
    if target_type == "document":
        row = db.get(StudentDocument, target_id)
    elif target_type == "material":
        row = db.get(StudentMaterial, target_id)
    else:
        raise ApiError("目标类型仅支持 document/material", code=4001, http_status=400)
    if row is None or row.student_id != student_id:
        raise ApiError("目标文书/材料不存在", code=4001, http_status=404)
    return row


def submit_authenticity_declaration(db: Session, user: AuthUser, data: dict) -> dict:
    """学生真实性声明（可附带目标内容）。"""
    target_type = str(data.get("target_type") or "")
    target_id = data.get("target_id")
    if target_type not in ("document", "material") or not target_id:
        raise ApiError("需指定 target_type 与 target_id", code=4001, http_status=400)
    student = require_own_student(db, user)
    target = _check_target(db, student.id, target_type, int(target_id))
    if (not target.is_current or getattr(target, "verify_status", None) == "issue" or data.get("version_no", target.version_no) != target.version_no
            or (target_type == "document" and target.status not in ("pending_student", "pending_guardian", "confirmed"))):
        raise ApiError("请针对当前有效版本重新声明", http_status=409)
    row = db.scalar(
        select(StudentAuthenticityCheck).where(
            StudentAuthenticityCheck.student_id == student.id,
            StudentAuthenticityCheck.target_type == target_type,
            StudentAuthenticityCheck.target_id == int(target_id),
        )
    )
    if row is None:
        row = StudentAuthenticityCheck(student_id=student.id, target_type=target_type, target_id=int(target_id))
        db.add(row)
    row.student_declaration = 1
    row.declaration_text = data.get("declaration_text") or "本人声明所提交的文书/材料内容真实、准确，无伪造、篡改或代考代写。"
    row.declaration_at = now()
    row.status = row.status if row.status in ("ai_checked", "issue", "passed") else "pending"
    if target_type == "document":
        target.authenticity_confirmed = 1
        target.authenticity_confirmed_by = user.id
        target.authenticity_confirmed_at = now()
    _operation(db, user, student.id, "student_authenticity_check", row.id, "declare", target_type)
    db.commit()
    db.refresh(row)
    return {"check": authenticity_to_dict(row)}


def run_ai_consistency_check(db: Session, user: AuthUser, check_id: int) -> dict:
    """AI 辅助一致性核对（事实冲突/模板化/来源），结果需顾问确认。"""
    _require_staff_user(user)
    row = db.get(StudentAuthenticityCheck, check_id)
    if row is None:
        raise ApiError("真实性核对记录不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    target = _check_target(db, student.id, row.target_type, row.target_id)
    profile = _profile_dict(db, student.id)
    content = (row.target_type == "document" and getattr(target, "content", None)) or getattr(target, "content", None) or ""
    if row.target_type == "document":
        content = target.content or ""
    else:
        content = f"{target.title} {target.content or ''}"
    prompt = (
        "你是留学材料真实性核对助手。请对比学生档案与目标文书/材料内容，输出严格 JSON："
        '{"consistency":"ok或issue","issues":["矛盾或无法印证之处"],"template_risk":"低/中/高",'
        '"source_evidence":["核对依据"],"note":"说明"}。'
        "要求：只做已知事实比对，不编造；无法判断写待顾问核对。\n"
        f"学生档案：{json.dumps(profile, ensure_ascii=False)}\n材料/正文：{content}\n学生声明：{row.declaration_text or ''}"
    )
    fallback = {
        "consistency": "issue" if not row.student_declaration or not content.strip() else "ok",
        "issues": [] if (row.student_declaration and content.strip()) else ["缺少学生真实性声明或目标内容为空"],
        "template_risk": "中", "source_evidence": _basis_for(db, student, profile), "note": "未调用真实模型，仅做基础核对，需顾问人工确认",
    }
    res = llm_invoke("qimei_authenticity_check", prompt, fallback_text=json.dumps(fallback, ensure_ascii=False))
    parsed = _extract_json_obj(str(res.get("reply") or "")) or fallback
    consistency = str(parsed.get("consistency") or "issue")
    issues = parsed.get("issues") if isinstance(parsed.get("issues"), list) else []
    audit_write_or_raise(
        operator_id=user.id,
        target_table="student_authenticity_check",
        primary_model="StudentAuthenticityCheck",
        payload={"check_id": row.id, "student_id": student.id, "consistency": consistency, "issues": issues},
        action_type="ai_authenticity_check",
    )
    row.consistency_status = "ok" if consistency == "ok" and not issues else "issue"
    row.issue_detail = "；".join(str(i) for i in issues) if issues else None
    row.source_evidence = parsed.get("source_evidence") or _basis_for(db, student, profile)
    row.checked_by = user.id
    row.checked_at = now()
    row.status = "ai_checked" if row.consistency_status == "ok" else "issue"
    _operation(db, user, student.id, "student_authenticity_check", row.id, "ai_check", row.consistency_status)
    db.commit()
    db.refresh(row)
    return {"check": authenticity_to_dict(row), "model_used": res.get("model_used"), "is_fallback": bool(res.get("is_fallback"))}


def resolve_authenticity_check(db: Session, user: AuthUser, check_id: int, data: dict | None = None) -> dict:
    """顾问人工终审：passed 通过 / issue 需修正。"""
    _require_staff_user(user)
    data = data or {}
    row = db.get(StudentAuthenticityCheck, check_id)
    if row is None:
        raise ApiError("真实性核对记录不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    target_status = str(data.get("status") or "passed")
    if target_status not in ("passed", "issue"):
        raise ApiError("状态仅支持 passed/issue", code=4001, http_status=400)
    row.status = target_status
    row.consistency_status = "ok" if target_status == "passed" else "issue"
    if "issue_detail" in data:
        row.issue_detail = data.get("issue_detail")
    row.checked_by = user.id
    row.checked_at = now()
    _operation(db, user, student.id, "student_authenticity_check", row.id, "resolve", target_status)
    db.commit()
    db.refresh(row)
    return {"check": authenticity_to_dict(row)}
