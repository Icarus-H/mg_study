"""模块元信息：前端下拉项、标签与演示账号（只读）。"""
from __future__ import annotations

from fastapi import APIRouter

from config import settings
from exceptions import ok
from services import (
    academic_service,
    life_service,
    progress_service,
    psych_service,
    risk_service,
    upsell_service,
)

router = APIRouter(prefix="/meta", tags=["meta"])


@router.get("")
def meta():
    return ok(
        {
            "service": "qimei_service",
            "api_prefix": "/api/qimei",
            "modules": [
                {"key": "psych", "name": "心理关怀"},
                {"key": "academic", "name": "学业考务"},
                {"key": "progress", "name": "进度追踪"},
                {"key": "life", "name": "生活支持"},
                {"key": "upsell", "name": "增值转化"},
                {"key": "risk", "name": "高危预警"},
            ],
            "labels": {
                "psych_risk": psych_service.RISK_LABELS,
                "business_risk_type": risk_service.BUSINESS_RISK_TYPE_LABELS,
                "deadline_type": academic_service.DEADLINE_TYPE_LABELS,
                "deadline_status": academic_service.DEADLINE_STATUS_LABELS,
                "progress_stage": progress_service.STAGE_LABELS,
                "doc_type": progress_service.DOC_TYPE_LABELS,
                "doc_status": progress_service.DOC_STATUS_LABELS,
                "handover_status": progress_service.HANDOVER_STATUS_LABELS,
                "sla": progress_service.SLA_LABELS,
                "life_category": life_service.CATEGORY_LABELS,
                "lead_status": upsell_service.LEAD_STATUS_LABELS,
                "referral_status": upsell_service.REFERRAL_STATUS_LABELS,
            },
            "referral_program": upsell_service.referral_program(),
            "mock_base_services": settings.mock_base_services,
            "dev_login_enabled": settings.dev_login_enabled,
            "demo_users": (
                [
                    {"username": "stu_zhangmingyu", "label": "学生·张明宇（留学申请中）"},
                    {"username": "stu_lixinyi", "label": "学生·李欣怡（国内考研）"},
                    {"username": "stu_wanghaoyu", "label": "学生·王浩宇（留学申请中）"},
                    {"username": "teacher_lin", "label": "教师/班主任·林老师"},
                    {"username": "sales_chen", "label": "顾问·陈顾问"},
                    {"username": "manager_zhang", "label": "部门经理·张经理"},
                    {"username": "admin", "label": "管理员"},
                ]
                if settings.dev_login_enabled
                else []
            ),
        }
    )
