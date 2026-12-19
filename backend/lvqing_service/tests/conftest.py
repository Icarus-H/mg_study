"""pytest fixtures：每个用例独立 SQLite + 临时 data_dir。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from backend.lvqing_service.config import Settings  # noqa: E402
from backend.lvqing_service.main import create_app  # noqa: E402
from backend.lvqing_service.models import CourseProject, EventLecture  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    db_path = tmp_path / "test.db"
    return Settings(
        database_url=f"sqlite+pysqlite:///{db_path.as_posix()}",
        db_fallback_to_sqlite=False,
        mock_base_services=True,
        mock_llm=True,
        data_dir=tmp_path,
        repo_root=REPO_ROOT,
        auto_ingest=False,
        auto_seed=True,
    )


@pytest.fixture
def app(settings):
    app = create_app(settings)
    # Tests must stay deterministic even when a developer has real Dify keys
    # in a local .env file. Live Dify calls are covered by manual integration.
    app.state.chat.customer_dify = None
    return app


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def seed_business_data(app):
    """插入推荐/报名测试所需的最小业务数据。"""
    db = app.state.database.session()
    try:
        now = datetime.now()
        db.add(
            CourseProject(
                project_name="新加坡国际本科直通车计划",
                category="国际本科",
                description="面向高中毕业生，衔接新加坡合作院校本科课程。",
                target_audience="高中",
                price=Decimal("88000"),
                duration="3-4年",
                tags=["新加坡", "本科", "高中"],
                status=1,
            )
        )
        db.add(
            CourseProject(
                project_name="中德精英人才共建计划（硕士）",
                category="硕士申请",
                description="德国硕士申请规划与背景提升。",
                target_audience="本科",
                price=Decimal("32000"),
                duration="6-12个月",
                tags=["德国", "硕士", "本科"],
                status=1,
            )
        )
        db.add(
            EventLecture(
                event_name="新加坡留学政策线上说明会",
                event_type="online",
                description="解读新加坡本科/硕士申请要求与签证。",
                start_time=now + timedelta(days=7),
                end_time=now + timedelta(days=7, hours=1),
                location="线上直播",
                max_participants=50,
                current_participants=0,
                status="upcoming",
            )
        )
        db.commit()
    finally:
        db.close()
