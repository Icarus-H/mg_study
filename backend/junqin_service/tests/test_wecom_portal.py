"""企微菜单、流程分派与快捷提问配置，使用临时覆盖文件和出站替身。"""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from app.adapters import wecom
from app.core.config import BASE, settings
from app.services import wecom_portal as portal
from scripts.sync_wecom_menu import main

API = "/api/junqin/wecom"
PRESETS = f"{API}/presets"
STUDENT = f"{PRESETS}/student"
TOKEN = "X-Wecom-Portal-Token"
ITEM = {"id": "score", "label": "成绩查询", "query": "我的成绩"}


@pytest.fixture(autouse=True)
def overrides(monkeypatch, tmp_path):
    path = tmp_path / "private/wecom_portal_overrides.json"
    monkeypatch.setattr(
        settings, "wecom_portal_config", str(BASE / "config/wecom_portal.json")
    )
    monkeypatch.setattr(settings, "wecom_portal_overrides_path", str(path))
    monkeypatch.setattr(settings, "wecom_portal_api_token", secrets.token_hex())
    return path


def test_menu_and_sync(monkeypatch, capsys, headers, client):
    menu = portal.get_menu()
    assert set(menu) == {"button"}
    assert [len(group["sub_button"]) for group in menu["button"]] == [4, 3, 3]
    buttons = [b for group in menu["button"] for b in group["sub_button"]]
    assert all(b["type"] == "click" for b in buttons)
    assert {b["key"] for b in buttons} == {
        "jq_menu_" + name
        for name in [
            "home",
            "progress",
            "presets",
            "modules",
            "apply",
            "upload",
            "h5",
            "profile",
            "bind",
            "help",
        ]
    }
    access = Mock(return_value=secrets.token_hex())
    request = Mock(return_value={"errcode": 0})
    monkeypatch.setattr(wecom, "access_token", access)
    monkeypatch.setattr(wecom, "_request", request)
    monkeypatch.setattr(settings, "wecom_agent_id", 1000001)
    main(["--dry-run"])
    assert json.loads(capsys.readouterr().out) == menu
    access.assert_not_called()
    request.assert_not_called()
    main([])
    request.assert_called_once_with(
        "/cgi-bin/menu/create",
        {"agentid": 1000001, "access_token": access.return_value},
        menu,
    )
    request.reset_mock()
    assert (
        client.post(f"{API}/menu/sync", headers=headers("manager")).status_code == 403
    )
    request.assert_not_called()
    assert client.post(f"{API}/menu/sync", headers=headers("admin")).json()["data"] == {
        "synced": True
    }
    request.assert_called_once()


@pytest.mark.parametrize("actor", ["admin", "manager", "external"])
def test_presets_crud(actor, headers, client, overrides):
    auth = (
        {TOKEN: settings.wecom_portal_api_token}
        if actor == "external"
        else headers(actor)
    )
    defaults = client.get(PRESETS, headers=auth).json()["data"]
    assert defaults.keys() == {
        "admin",
        "manager",
        "team_leader",
        "employee",
        "student",
        "prospect",
    }
    body = [ITEM] if actor == "external" else {"items": [ITEM]}
    assert client.put(STUDENT, headers=auth, json=body).status_code == 200
    items = f"{STUDENT}/items"
    added = client.post(
        items, headers=auth, json={"label": "申请", "query": "我要请假"}
    ).json()["data"]
    assert len(added) == 2 and added[1]["id"]
    updated = client.post(items, headers=auth, json={**ITEM, "enabled": False}).json()[
        "data"
    ]
    assert len(updated) == 2 and updated[0]["enabled"] is False
    saved = json.loads(overrides.read_text(encoding="utf-8"))
    assert saved["presets"] == {"student": updated}
    assert client.get(PRESETS, headers=auth).json()["data"] == {
        **defaults,
        "student": updated,
    }
    assert client.delete(f"{items}/score", headers=auth).json()["data"] == added[1:]
    assert client.delete(f"{items}/score", headers=auth).status_code == 404
    assert (
        client.post(f"{STUDENT}/reset", headers=auth).json()["data"]
        == defaults["student"]
    )
    assert "student" not in json.loads(overrides.read_text(encoding="utf-8"))["presets"]


def test_presets_permissions(client, headers, monkeypatch, overrides):
    student = headers("student")
    assert client.get(PRESETS, headers=student).json()["data"] == portal.get_presets(
        "student"
    )
    assert client.get(f"{PRESETS}?role_code=admin", headers=student).status_code == 403
    for auth in (
        student,
        headers("employee"),
        headers("team_leader"),
        {TOKEN: "wrong"},
        {TOKEN: ""},
        {},
    ):
        assert client.put(STUDENT, headers=auth, json=[]).status_code == 403
        assert (
            client.post(f"{STUDENT}/items", headers=auth, json=ITEM).status_code == 403
        )
        assert client.delete(f"{STUDENT}/items/leave", headers=auth).status_code == 403
        assert client.post(f"{STUDENT}/reset", headers=auth).status_code == 403
    monkeypatch.setattr(settings, "wecom_portal_api_token", "")
    assert client.get(PRESETS, headers={TOKEN: ""}).status_code == 403
    assert client.put(STUDENT, headers={TOKEN: ""}, json=[]).status_code == 403
    assert not overrides.exists()


def test_preset_limits(client):
    auth = {TOKEN: settings.wecom_portal_api_token}
    assert client.put(f"{PRESETS}/unknown", json=[], headers=auth).status_code == 422
    for changes in (
        {"label": " "},
        {"label": "问" * 41},
        {"query": ""},
        {"query": "问" * 201},
        {"module": "m1_customer_eval"},
        {"module": "unknown"},
    ):
        response = client.post(
            f"{STUDENT}/items", json={**ITEM, **changes}, headers=auth
        )
        assert response.status_code == 422 and response.json()["code"] == 4001
    full = [{"id": str(n), "label": "问" * 40, "query": "问" * 200} for n in range(20)]
    assert client.put(STUDENT, json=[ITEM, ITEM], headers=auth).status_code == 422
    assert client.put(STUDENT, json=full + [ITEM], headers=auth).status_code == 422
    assert client.put(STUDENT, json=full, headers=auth).status_code == 200
    assert client.post(f"{STUDENT}/items", json=ITEM, headers=auth).status_code == 422
    assert len(portal.get_presets("student")) == 20


def test_concurrent_updates_and_failed_replace(monkeypatch, overrides):
    portal.replace_presets("student", [], "operator")

    def add(n):
        item = portal.Preset(**{**ITEM, "id": str(n)})
        portal.upsert_preset("student", item, "operator")

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(add, range(10)))
    saved = portal.get_presets("student")
    assert {item["id"] for item in saved} == {str(n) for n in range(10)}
    monkeypatch.setattr(portal.os, "replace", Mock(side_effect=OSError))
    with pytest.raises(OSError):
        portal.reset_presets("student")
    assert portal.get_presets("student") == saved
    assert list(overrides.parent.iterdir()) == [overrides]


def test_flow_overrides_survive_preset_edits(overrides):
    defaults = portal.get_portal()["flows"]
    assert defaults["m1_customer_eval"]["input_field"] == "text"
    assert defaults["m1_customer_eval"]["enabled"] is False
    patch = {
        "m2_customer_service": {"enabled": True, "kind": "invalid"},
        "m1_customer_eval": {
            "enabled": True,
            "kind": "dify_workflow",
            "input_field": "content",
            "placeholder_reply": "稍后开放",
            "allowed_roles": ["student"],
            "name": "改名",
        },
        "unknown": {"enabled": True},
    }
    overrides.parent.mkdir()
    overrides.write_text(json.dumps({"flows": patch}), encoding="utf-8")
    flows = portal.get_portal()["flows"]
    assert "unknown" not in flows
    assert flows["m2_customer_service"] == {
        **defaults["m2_customer_service"],
        "enabled": True,
    }
    assert flows["m1_customer_eval"] == {
        **defaults["m1_customer_eval"],
        "enabled": True,
        "kind": "dify_workflow",
        "input_field": "content",
        "placeholder_reply": "稍后开放",
    }
    portal.replace_presets("student", [ITEM], "operator")
    assert json.loads(overrides.read_text(encoding="utf-8"))["flows"] == patch
    assert portal.get_portal()["flows"] == flows


def test_routing_priority_and_role_filter(tmp_path, monkeypatch):
    config = portal.get_portal()
    config["routing"]["by_user_id"]["42"] = "m1_customer_eval"
    config["routing"]["by_wecom_userid"]["member"] = "m3_daily_report"
    path = tmp_path / "portal.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(settings, "wecom_portal_config", str(path))
    assert portal.resolve_flow("manager", 1, "other")["flow_id"] == "junqin_main"
    assert portal.resolve_flow("manager", 42, "other")["flow_id"] == "m1_customer_eval"
    assert portal.resolve_flow("manager", 42, "member")["flow_id"] == "m3_daily_report"
    assert (
        portal.resolve_flow("manager", 42, "member", "m5_smart_report")["flow_id"]
        == "m5_smart_report"
    )
    assert portal.resolve_flow("student", 42, "member")["flow_id"] == "junqin_main"
    assert (
        portal.resolve_flow("prospect", None, "member")["flow_id"]
        == "m2_customer_service"
    )
