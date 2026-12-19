import sys
from typing import Annotated
from unittest.mock import Mock

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.config import BASE

sys.path.insert(0, str(BASE.parent))
from shared.auth_client import require_context, verify_context


@pytest.mark.parametrize("name", ["student", "teacher", "employee", "manager", "admin"])
def test_mock_matches_service(client, headers, monkeypatch, caplog, name):
    monkeypatch.setenv("MOCK_BASE_SERVICES", "true")
    role = "team_leader" if name == "teacher" else name
    expected = client.post(
        "/api/junqin/auth/verify-context",
        headers=headers(role),
        json={"include_profile": False},
    ).json()["data"]
    post = Mock(side_effect=AssertionError("unexpected request"))
    monkeypatch.setattr(httpx, "post", post)
    assert verify_context(f"mock_{name}", include_profile=False) == expected
    assert "[MOCK]" in caplog.text


def test_dependency(monkeypatch):
    monkeypatch.setenv("MOCK_BASE_SERVICES", "true")
    app = FastAPI()

    @app.get("/")
    def route(context: Annotated[dict, Depends(require_context("leave.approve"))]):
        return context["identity"]

    client = TestClient(app)
    assert client.get("/").status_code == 401
    assert (
        client.get("/", headers={"X-Session-Token": "mock_student"}).status_code == 403
    )
    assert (
        client.get("/", headers={"X-Session-Token": "mock_teacher"}).json()["user_id"]
        == 3
    )


@pytest.mark.parametrize("mock", ["true", "false"])
def test_remote_verification(client, headers, monkeypatch, mock, caplog):
    monkeypatch.setenv("JUNQIN_PORT", "8123")
    monkeypatch.setenv("MOCK_BASE_SERVICES", mock)

    def upstream(url, *, json, **kwargs):
        assert url == "http://127.0.0.1:8123/api/junqin/auth/verify-context"
        return client.post("/api/junqin/auth/verify-context", json=json)

    monkeypatch.setattr(httpx, "post", upstream)
    token = headers("student")["X-Session-Token"]
    result = verify_context(token, "score.view")
    assert result["identity"]["student_id"] == 1
    assert "application_stage" in result["profile_summary"]
    assert verify_context(token, include_profile=False)["profile_summary"] == {}
    with pytest.raises(HTTPException) as invalid:
        verify_context("invalid" if mock == "true" else "mock_teacher")
    assert invalid.value.status_code == 401
    with pytest.raises(HTTPException) as denied:
        verify_context(token, "leave.approve")
    assert denied.value.status_code == 403
    assert "[MOCK]" not in caplog.text


def test_offline_fallback(monkeypatch, caplog):
    monkeypatch.setattr(httpx, "post", Mock(side_effect=httpx.ConnectError("offline")))
    monkeypatch.setenv("MOCK_BASE_SERVICES", "false")
    with pytest.raises(HTTPException) as unavailable:
        verify_context("mock_admin")
    assert unavailable.value.status_code == 503
    monkeypatch.setenv("MOCK_BASE_SERVICES", "true")
    result = verify_context("offline-token")
    assert result["identity"]["role_code"] == "student"
    assert "[MOCK]" in caplog.text and "offline-token" not in caplog.text
