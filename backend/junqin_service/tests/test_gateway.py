import runpy
import sys
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.core.config import BASE
from main import app as service

sys.path.insert(0, str(BASE.parent))
from gateway import main as gateway

client = TestClient(gateway.app)


def test_gateway_host(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda path: None)
    monkeypatch.delenv("GATEWAY_HOST", raising=False)
    with patch("uvicorn.run") as run:
        runpy.run_path(gateway.__file__, run_name="__main__")
        assert run.call_args.kwargs["host"] == "127.0.0.1"

        monkeypatch.setenv("GATEWAY_HOST", "0.0.0.0")
        runpy.run_path(gateway.__file__, run_name="__main__")
        assert run.call_args.kwargs["host"] == "0.0.0.0"


def test_health_and_routes(monkeypatch):
    assert TestClient(service).get("/health").json() == {
        "code": 0,
        "message": "ok",
        "data": {"service": "junqin_service"},
    }

    async def probe(self, url):
        if url == gateway.UPSTREAMS["junqin"] + "/health":
            return httpx.Response(200, json={"code": 0})
        raise httpx.ConnectTimeout("timeout")

    monkeypatch.setattr(httpx.AsyncClient, "get", probe)
    states = client.get("/health").json()["data"]["upstreams"]
    assert len(states) == 6 and states["junqin"] and sum(states.values()) == 1


def test_web_entries():
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 307
    assert home.headers["location"] == "/portal/"

    portal = client.get("/portal/")
    assert portal.status_code == 200
    assert 'data-entry="portal"' in portal.text
    assert "workbench" not in portal.text.lower()

    workbench = client.get("/workbench/")
    assert workbench.status_code == 200
    assert 'data-entry="workbench"' in workbench.text
    assert 'href="/portal/"' in workbench.text

    arch = client.get("/arch/")
    assert arch.status_code == 200
    assert "系统架构与链路全景" in arch.text

    for path in (
        "/arch/styles.css",
        "/arch/data.js",
        "/arch/app.js",
        "/junqin_web/",
        "/junqin_web/assets/app.js",
        "/wechat_app/",
        "/wechat_app/h5/",
    ):
        assert client.get(path).status_code == 200


def test_proxy(monkeypatch):
    async def upstream(self, method, url, headers, content):
        assert method == "PATCH"
        assert str(url) == gateway.UPSTREAMS["junqin"] + "/api/junqin/test?a=1&a=2"
        assert headers["x-session-token"] == "sample" and content == b"payload"
        return httpx.Response(
            409,
            headers={"set-cookie": "bind=value"},
            json={"code": 4001, "message": "conflict", "data": None},
        )

    monkeypatch.setattr(httpx.AsyncClient, "request", upstream)
    response = client.patch(
        "/api/junqin/test?a=1&a=2",
        headers={"X-Session-Token": "sample", "Origin": "http://localhost:8080"},
        content=b"payload",
    )
    assert response.status_code == 409 and response.json()["code"] == 4001
    assert response.cookies["bind"] == "value"
    assert response.headers["access-control-allow-origin"] == "http://localhost:8080"


def test_unavailable(monkeypatch):
    async def offline(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.AsyncClient, "request", offline)
    response = client.get("/api/lvqing/test")
    assert response.status_code == 502 and response.json()["code"] == 5000
    assert client.get("/api/unknown/test").status_code == 404
