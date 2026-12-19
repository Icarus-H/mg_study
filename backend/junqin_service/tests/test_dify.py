"""离线校验俊钦工作流及其实际内嵌 Python，不调用 Dify 或模型。"""

import inspect
import json
from pathlib import Path

import pytest
import yaml

from app.core.auth import CAPABILITIES, allowed_actions

ROOT = Path(__file__).resolve().parents[3] / "dify" / "junqin"
FLOWS = {
    p.stem: yaml.safe_load(p.read_text(encoding="utf8"))["workflow"]
    for p in ROOT.glob("*.yml")
}
NODES = {n["id"]: n["data"] for flow in FLOWS.values() for n in flow["graph"]["nodes"]}


def code_main(node_id):
    namespace = {}
    # 仅执行仓库中五份工作流自带的 Python 节点。
    source = compile(NODES[str(node_id)]["code"], str(node_id), "exec")
    exec(source, namespace)  # noqa: S102
    return namespace["main"]


def run(node_id, **inputs):
    data = NODES[str(node_id)]
    result = code_main(node_id)(**inputs)
    assert result.keys() == data["outputs"].keys()
    assert all(isinstance(v, str) for v in result.values())
    return result


def test_graphs_and_code():
    assert set(FLOWS) == {
        "M0-05_auth_verify_tool",
        "M0-05_pre_auth_router",
        "M4-01_student_workflow",
        "M3-08_enterprise_workflow",
        "M4-03_complaint_summary_workflow",
    }
    for flow in FLOWS.values():
        graph = flow["graph"]
        nodes = {n["id"]: n["data"] for n in graph["nodes"]}
        assert len(nodes) == len(graph["nodes"])
        for edge in graph["edges"]:
            for side in ("source", "target"):
                assert nodes[edge[side]]["type"] == edge["data"][side + "Type"]
        for key, data in nodes.items():
            if data["type"] != "start":
                assert any(e["target"] == key for e in graph["edges"])
            if data["type"] not in ("answer", "end"):
                assert any(e["source"] == key for e in graph["edges"])
            if data["type"] == "code":
                variables = data["variables"]
                assert set(inspect.signature(code_main(key)).parameters) == {
                    v["variable"] for v in variables
                }
                for v in variables:
                    source, field = v["value_selector"]
                    if source != "conversation" and nodes[source]["type"] == "code":
                        assert field in nodes[source]["outputs"]
            if data["type"] == "end":
                for v in data["outputs"]:
                    source, field = v["value_selector"]
                    assert field in nodes[source]["outputs"]


def test_auth_tool():
    assert (
        NODES["5003"]["url"]
        == "http://host.docker.internal:8000/api/junqin/auth/verify-context"
    )
    payload = json.loads(run(5002, session_token="stub")["request"])
    assert payload["include_profile"] is True and payload["required_permission"] is None
    payload = json.loads(
        run(
            5002,
            session_token="stub",
            include_profile="false",
            required_permission="score.view",
        )["request"]
    )
    assert (
        payload["include_profile"] is False
        and payload["required_permission"] == "score.view"
    )
    data = {
        "valid": True,
        "authorized": True,
        "capabilities": ["score.view"],
        "identity": {
            "user_id": 5,
            "student_id": 1,
            "role_code": "student",
            "real_name": "张明宇",
        },
        "basic_profile": {"school": "学校"},
        "profile_summary": {"deadline_count": 1},
    }
    verified = run(5004, body=json.dumps({"code": 0, "data": data}))
    assert verified["authorized"] == "true" and verified["user_id"] == "5"
    assert json.loads(verified["permissions_json"]) == ["score.view"]
    for key in ("basic_profile", "profile_summary"):
        assert json.loads(verified[key + "_json"]) == data[key]
    data["authorized"] = False
    for body in ("invalid", json.dumps({"code": 0, "data": data})):
        denied = run(5004, body=body)
        assert denied["authorized"] == "false" and denied["fallback_message"]
        assert denied["user_id"] == "" and denied["basic_profile_json"] == "{}"


def test_router_isolates_state_and_binds_tools():
    flow = FLOWS["M0-05_pre_auth_router"]
    defaults = {v["name"]: v["value"] for v in flow["conversation_variables"]}
    data = {
        "valid": True,
        "user_id": 5,
        "student_id": 1,
        "role_code": "student",
        "capabilities": CAPABILITIES["student"],
        "basic_profile": {"school": "学校"},
    }
    state = {
        "active_slot": '{"rounds":1}',
        "intent_queue": '[{"action":"score_list"}]',
        "preview_action": "leave_create",
    }
    args = dict(
        body=json.dumps({"code": 0, "data": data}),
        token="a",
        prior_token="a",
        prior_role="student",
        **state,
    )
    result = run(1004, **args)
    assert all(result[k] == v for k, v in state.items())
    assert json.loads(result["basic_profile_json"]) == data["basic_profile"]
    assert json.loads(result["permissions_json"]) == data["capabilities"]
    for change in ({"prior_role": "employee"}, {"prior_token": "b"}, {"body": "{}"}):
        result = run(1004, **{**args, **change})
        assert (
            result["active_slot"] == "{}"
            and result["intent_queue"] == "[]"
            and not result["preview_action"]
        )
    for tool_id, start in [(1007, 2001), (1011, 3001)]:
        tool = NODES[str(tool_id)]
        assert set(tool["tool_parameters"]) == {
            v["variable"] for v in NODES[str(start)]["variables"]
        }
        for key in state:
            assert tool["tool_parameters"][key]["value"] == ["conversation", key]
        restored = run(tool_id + 1, raw=json.dumps(dict(answer="ok", **state)))
        assert all(restored[k] == v for k, v in state.items())
        assert {
            i["variable_selector"][1] for i in NODES[str(tool_id + 2)]["items"]
        } == set(state)
    assert defaults["intent_queue"] == "[]" and defaults["active_slot"] == "{}"


def fast(role, query, state=None):
    state = state or {}
    return run(
        2007 if role == "student" else 3007,
        query=query,
        role_code=role,
        permissions_json=json.dumps(CAPABILITIES[role]),
        intent_queue=state.get("intent_queue", "[]"),
        active_slot=state.get("active_slot", "{}"),
        preview_action=state.get("preview_action", ""),
    )


def turn(role, query, state=None, model=None):
    pre = fast(role, query, state)
    assert bool(pre["fast"]) == (model is None)
    return run(
        2003 if role == "student" else 3003,
        raw=pre["fast"] or json.dumps(model),
        query=query,
        **pre,
    )


@pytest.mark.parametrize("role", CAPABILITIES)
def test_only_authorized_actions_reach_model(role):
    actions = json.loads(fast(role, "测试")["actions"])
    assert set(actions) == set(allowed_actions(CAPABILITIES[role])) - {
        "help",
        "cancel",
        "confirm",
    }
    flow = FLOWS[
        "M4-01_student_workflow" if role == "student" else "M3-08_enterprise_workflow"
    ]
    targets = {
        e["sourceHandle"]: NODES[e["target"]]["type"]
        for e in flow["graph"]["edges"]
        if e["data"]["sourceType"] == "if-else"
        and NODES[e["source"]]["title"] == "命中规则"
    }
    assert targets == {"true": "variable-aggregator", "false": "llm"}
    prompt = NODES["2002" if role == "student" else "3002"]["prompt_template"][0][
        "text"
    ]
    assert (
        ".actions#" in prompt
        and "confidence" in prompt
        and "session_token" not in prompt
    )


@pytest.mark.parametrize(
    "role,query,action",
    [
        ("student", "我的请假", "leave_list"),
        ("student", "我的工单", "feedback_list"),
        ("student", "我的成绩", "score_list"),
        ("team_leader", "待审请假", "leave_list"),
        ("employee", "待处理工单", "feedback_list"),
        ("employee", "待审请假", "help"),
    ],
)
def test_quick_commands(role, query, action):
    request = json.loads(turn(role, query)["request"])
    assert request["action"] == action
    if query.startswith("待") and action != "help":
        assert request["params"] == {"status": "pending"}


def test_queue_permissions_and_confirmation():
    result = turn(
        "student",
        "查请假、成绩，评价工单",
        model={
            "action": "leave_list",
            "secondary": [
                "leave_preview",
                "score_list",
                {
                    "action": "feedback_rate",
                    "confidence": 0.75,
                    "params": {"id": 2, "satisfaction": 4, "ignored": True},
                },
            ],
        },
    )
    assert json.loads(result["request"])["action"] == "leave_list"
    assert len(json.loads(result["intent_queue"])) == 2
    reply = run(
        2005,
        body=json.dumps({"code": 0, "data": {"answer": "ok"}}),
        status_code=200,
        following=result["following"],
        preview_action=result["preview_action"],
    )
    assert "回复「继续」即可办理下一项：查询成绩" in reply["answer"]
    score = turn("student", "继续", result)
    assert json.loads(score["request"])["action"] == "score_list"
    rate = turn("student", "继续", score)
    assert json.loads(rate["request"])["params"] == {"id": 2, "satisfaction": 4}
    assert rate["intent_queue"] == "[]" and rate["preview_action"] == "feedback_rate"
    assert json.loads(turn("student", "确认", rate)["request"])["action"] == "confirm"
    cancelled = turn("student", "取消", rate)
    assert json.loads(cancelled["request"])["action"] == "cancel"
    assert not turn("student", "确认", cancelled)["request"]
    assert not turn("student", "继续", rate)["request"]


@pytest.mark.parametrize(
    "role,action,view",
    [
        ("student", "leave_create", "leave"),
        ("employee", "feedback_update", "feedback"),
        ("team_leader", "score_create", "scores"),
    ],
)
def test_confidence_and_three_round_limit(role, action, view):
    low = turn(role, "填表", model={"action": action, "confidence": 0.74})
    assert not low["request"] and low["answer"] and low["active_slot"] == "{}"
    state = None
    for i in range(1, 4):
        state = turn(role, "填表", state, model={"action": action, "confidence": 0.9})
        assert not state["request"]
        if i < 3:
            assert json.loads(state["active_slot"])["rounds"] == i
    assert (
        state["active_slot"] == "{}"
        and f"/wechat_app/h5/?view={view}" in state["answer"]
    )


def test_low_confidence_cannot_replace_slot_or_restart_rounds():
    initial = {"action": "feedback_rate", "confidence": 0.9, "params": {"id": 3}}
    state = turn("student", "评价工单3", model=initial)
    unsure = {**initial, "confidence": 0.4, "params": {"id": 5, "satisfaction": 4}}
    state = turn("student", "也许四星", state, model=unsure)
    slot = json.loads(state["active_slot"])
    assert slot["filled"] == {"id": 3} and slot["rounds"] == 2
    state = turn("student", "不确定", state, model=unsure)
    assert not state["request"] and state["active_slot"] == "{}"
    assert "/wechat_app/h5/?view=feedback" in state["answer"]


def test_slot_merge_and_reset():
    role = "team_leader"
    state = turn(
        role,
        "审批 #2",
        model={"action": "leave_preview", "confidence": 0.9, "params": {"id": 2}},
    )
    assert "status" in json.loads(state["active_slot"])["missing"]
    merged = turn(
        role,
        "同意",
        state,
        model={
            "action": "leave_preview",
            "confidence": 0.9,
            "params": {"status": "approved"},
        },
    )
    assert json.loads(merged["request"])["params"] == {"id": 2, "status": "approved"}
    assert merged["active_slot"] == "{}"
    assert turn(role, "取消", state)["active_slot"] == "{}"
    assert turn(role, "待处理工单", state)["active_slot"] == "{}"
    changed = turn(
        role,
        "改分",
        state,
        model={"action": "score_preview", "confidence": 0.9, "params": {"score": 78}},
    )
    assert json.loads(changed["active_slot"])["filled"] == {"score": 78}
