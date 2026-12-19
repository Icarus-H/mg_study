import secrets
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.db import connect, transaction
from app.main import app
from app.repositories.accounts import find_account
from app.services.auth import issue
from init_db import initialize


@pytest.fixture(scope="module", autouse=True)
def database():
    name = "jq_test_" + uuid4().hex
    with connect(database=False) as conn, conn.cursor() as db:
        db.execute(
            f"CREATE DATABASE `{name}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
    try:
        with pytest.MonkeyPatch.context() as patch:
            for key, value in {
                "db_name": name,
                "demo_enabled": True,
                "demo_password": secrets.token_urlsafe(12),
                "sms_test_code": str(secrets.randbelow(1000000)).zfill(6),
                "dify_chat_api_key": "",
                "dify_summary_api_key": "",
                "mock_base_services": True,
                "audit_mock_use_dify": False,
                "wechat_mode": "LOCAL_MOCK",
                "wecom_enabled": False,
            }.items():
                patch.setattr(settings, key, value)
            assert initialize() > 0
            assert initialize() == 0
            with transaction() as db:
                for login, role in (
                    ("other", "student"),
                    ("teacher2", "team_leader"),
                ):
                    db.execute(
                        """INSERT INTO sys_user (username,role_id,password_hash,real_name,user_type,department)
                       SELECT %s,id,'!',%s,%s,'其他部门' FROM sys_role WHERE role_code=%s""",
                        (
                            login,
                            login,
                            "student" if role == "student" else "employee",
                            role,
                        ),
                    )
                db.execute("""INSERT INTO student_info (user_id,class_teacher_id)
                   SELECT s.id,t.id FROM sys_user s,sys_user t WHERE s.username='other' AND t.username='teacher2'""")
            yield
    finally:
        # 只移除本次成功创建的随机测试库。
        with connect(database=False) as conn, conn.cursor() as db:
            db.execute(f"DROP DATABASE `{name}`")


@pytest.fixture
def client():
    # 不进入 lifespan，测试按需手动运行 worker，精确检查中间状态。
    return TestClient(app)


@pytest.fixture
def headers(client):
    def identity(role):
        if role in ("student", "team_leader", "manager", "admin"):
            res = client.post("/api/junqin/demo/switch-role", json={"role_code": role})
            assert res.status_code == 200
            token = res.json()["data"]["session_token"]
        else:
            with transaction() as db:
                token = issue(
                    db,
                    find_account(
                        db, username="sales_chen" if role == "employee" else role
                    ),
                    "web",
                )["session_token"]
        return {"X-Session-Token": token}

    return identity
