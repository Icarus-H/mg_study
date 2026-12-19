"""M0-05 统一登录态、身份覆盖和 CORS 白名单回归测试。"""
from __future__ import annotations

from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import pytest

from backend.zenan_service import auth as auth_module
from backend.zenan_service.auth import Actor, actor_int_id, bind_identity, get_current_actor
from backend.zenan_service.config import Settings
from backend.zenan_service.errors import PermissionDenied
from backend.zenan_service.main import create_app


def _settings(tmp_path, **overrides) -> Settings:
    values = dict(
        mock_base_services=True,
        auth_required=True,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'auth-test.db'}",
        db_fallback_to_sqlite=True,
        data_dir=tmp_path,
    )
    values.update(overrides)
    return Settings(**values)


def _context(user_id="7", role_code="admin") -> dict:
    return {
        "valid": True,
        "authorized": True,
        "identity": {"user_id": user_id, "role_code": role_code, "name": "测试操作人"},
        "visible_modules": ["zenan"],
        "capabilities": ["zenan:*"],
    }


def test_health_is_public_and_business_routes_require_session(monkeypatch, tmp_path):
    app = create_app(_settings(tmp_path))
    called = []

    def forbidden_call(token):
        called.append(token)
        raise AssertionError("无令牌时不应调用共享鉴权服务")

    monkeypatch.setattr(auth_module, "verify_context", forbidden_call)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/api/zenan/leads/meta/fields")
        assert response.status_code == 401
        assert response.json() == {
            "code": 4010,
            "message": "缺少登录态，请先在请求头 X-Session-Token 中携带登录令牌",
            "data": None,
        }
        assert client.post("/api/zenan/audit/evaluate", json={}).status_code == 401
    assert called == []


def test_valid_token_is_verified_and_can_read_business_data(monkeypatch, tmp_path):
    seen = []

    def verify(token):
        seen.append(token)
        return _context()

    monkeypatch.setattr(auth_module, "verify_context", verify)
    app = create_app(_settings(tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(
            "/api/zenan/leads/meta/fields", headers={"X-Session-Token": "  valid-token  "}
        )
    assert response.status_code == 200
    assert response.json()["code"] == 0
    assert seen == ["valid-token"]


@pytest.mark.parametrize(
    ("remote_error", "expected_status", "expected_code"),
    [
        (HTTPException(status_code=401, detail="登录已过期"), 401, 4010),
        (HTTPException(status_code=403, detail="该账号不可用"), 403, 4030),
        (HTTPException(status_code=503, detail="俊钦服务繁忙"), 503, 5030),
        (RuntimeError("network down"), 503, 5030),
    ],
)
def test_shared_auth_failures_map_to_unified_business_errors(
    monkeypatch, tmp_path, remote_error, expected_status, expected_code
):
    def verify(_token):
        raise remote_error

    monkeypatch.setattr(auth_module, "verify_context", verify)
    app = create_app(_settings(tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(
            "/api/zenan/leads/meta/fields", headers={"X-Session-Token": "token"}
        )
    assert response.status_code == expected_status
    assert response.json()["code"] == expected_code
    assert response.json()["message"]
    assert response.json()["data"] is None


@pytest.mark.parametrize("context", [{"valid": False}, {"valid": True, "authorized": False}])
def test_shared_context_invalid_or_unauthorized_is_rejected(monkeypatch, tmp_path, context):
    monkeypatch.setattr(auth_module, "verify_context", lambda _token: context)
    app = create_app(_settings(tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(
            "/api/zenan/leads/meta/fields", headers={"X-Session-Token": "token"}
        )
    expected = 401 if not context.get("valid") or context.get("authorized") is not False else 403
    expected_code = 4010 if expected == 401 else 4030
    assert response.status_code == expected
    assert response.json()["code"] == expected_code


@pytest.mark.parametrize(
    "identity", [None, {}, {"user_id": "", "role_code": "admin"}, {"user_id": "7", "role_code": ""}]
)
def test_shared_context_requires_identity_and_role(monkeypatch, tmp_path, identity):
    monkeypatch.setattr(
        auth_module,
        "verify_context",
        lambda _token: {"valid": True, "authorized": True, "identity": identity},
    )
    app = create_app(_settings(tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(
            "/api/zenan/leads/meta/fields", headers={"X-Session-Token": "token"}
        )
    assert response.status_code == 401
    assert response.json()["code"] == 4010


def test_all_zenan_business_routes_attach_the_actor_dependency(tmp_path):
    app = create_app(_settings(tmp_path))
    paths = []
    included = [route for route in app.routes if type(route).__name__ == "_IncludedRouter"]
    assert len(included) == 14  # 13 个业务 router + extraction 的 1 个兼容 router
    for wrapper in included:
        context = wrapper.include_context
        assert context.prefix == ""
        assert any(dep.dependency is get_current_actor for dep in context.dependencies), (
            f"业务路由缺少登录态依赖: {wrapper.original_router}"
        )
        paths.extend(
            route.path
            for route in wrapper.original_router.routes
            if isinstance(route, APIRoute) and route.path.startswith("/api/zenan/")
        )
    assert len(paths) == 80


def test_authenticated_role_replaces_spoofed_role_in_compliance_route(monkeypatch, tmp_path):
    # 请求自称 employee；可信登录态是 admin。只有使用可信角色才不会被 403 拦截。
    monkeypatch.setattr(auth_module, "verify_context", lambda _token: _context(role_code="admin"))
    app = create_app(_settings(tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = {"X-Session-Token": "token"}
        allowed = client.get(
            "/api/zenan/compliance/access-logs?operator_id=999&operator_role=employee", headers=headers
        )
        overridden_role = client.get(
            "/api/zenan/compliance/access-logs?operator_role=employee", headers=headers
        )
        # 没有有效令牌时，即使伪造 admin query 也仍然 401。
        anonymous = client.get("/api/zenan/compliance/access-logs?operator_role=admin")
    assert allowed.status_code == 200
    assert allowed.json()["code"] == 0
    assert overridden_role.status_code == 200
    assert overridden_role.json()["code"] == 0
    assert overridden_role.json()["data"] == []
    assert anonymous.status_code == 401
    assert anonymous.json()["code"] == 4010


def test_bind_identity_uses_trusted_actor_or_keeps_isolated_demo_compat():
    actor = Actor(user_id="7", role="admin")
    assert bind_identity(actor, 999, "employee") == (7, "admin")
    assert bind_identity(actor, "spoofed", "employee", as_text=True) == ("7", "admin")
    assert bind_identity(None, 999, "employee") == (999, "employee")
    assert bind_identity(None, 999, None, default_role="employee") == (999, "employee")


@pytest.mark.parametrize("raw_id", ["abc", "0", "-2"])
def test_non_positive_or_non_numeric_identity_cannot_do_numeric_writes(raw_id):
    with pytest.raises(PermissionDenied):
        actor_int_id(Actor(user_id=raw_id, role="admin"))


def test_cors_exact_origin_allowlist_and_no_wildcard(tmp_path):
    app = create_app(_settings(tmp_path, cors_origins=("https://app.example.test",)))
    with TestClient(app, raise_server_exceptions=False) as client:
        allowed = client.options(
            "/health",
            headers={
                "Origin": "https://app.example.test",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-Session-Token",
            },
        )
        denied = client.options(
            "/health",
            headers={
                "Origin": "https://evil.example.test",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-Session-Token",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == "https://app.example.test"
        assert "X-Session-Token" in allowed.headers.get("access-control-allow-headers", "")
        assert denied.headers.get("access-control-allow-origin") is None
        assert denied.headers.get("access-control-allow-origin") != "*"
        simple = client.get("/health", headers={"Origin": "https://evil.example.test"})
        assert simple.headers.get("access-control-allow-origin") is None


def test_cors_settings_filter_wildcards_and_fallback_to_localhost(tmp_path, monkeypatch):
    for name in (
        "ZENAN_AUTH_REQUIRED",
        "ZENAN_CORS_ORIGINS",
        "ZENAN_JUNJIE_AUDIT_URL",
        "JUNJIE_AUDIT_URL",
        "MOCK_BASE_SERVICES",
        "DB_DSN",
    ):
        monkeypatch.delenv(name, raising=False)
    # 直接验证构造规则的 Settings 默认值，不依赖开发机 .env 是否覆盖。
    assert Settings().auth_required is True
    assert "*" not in Settings().cors_origins
    app = create_app(_settings(tmp_path, cors_origins=Settings().cors_origins))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.options(
            "/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"
