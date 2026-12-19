import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from wenhao_service.__main__ import Store, configure, create_app, install
from wenhao_service.assistant import knowledge, reception
from wenhao_service.models import Base, Log, Todo, now

P = "/api/wenhao/"
ADMIN = {"X-Session-Token": "mock_admin"}
EMPLOYEE = {"X-Session-Token": "mock_employee"}
STUDENT = {"X-Session-Token": "mock_student"}
GUEST = {"X-Visitor-Token": secrets.token_hex(24)}


@pytest.fixture
def knowledge_files(tmp_path, monkeypatch):
    # Exercise the real index on the owner's workstation and small synthetic inputs in CI.
    if (knowledge.KB / "kb_catalog_v1.csv").is_file():
        yield 36, 5, "粤教服务"
        return
    root = tmp_path / "kb"
    (root / "faq").mkdir(parents=True)
    (root / "rag_md").mkdir()
    (root / "faq/faq_master_v1.csv").write_text(
        "standard_question,answer,category,similar_questions,keywords,status\n"
        "公司简称什么？,测试服务,公司,,,启用\n"
        "新加坡定向培养联合办学项目的报名缴费账号信息是什么？,银行账号,缴费,,,启用\n",
        encoding="utf8",
    )
    (root / "kb_catalog_v1.csv").write_text(
        "file,title,security,status,effective_date,review_date,version\n"
        "05_德国测试.md,德国公立大学,对外公开,启用,2026-01-01,2027-01-01,v1\n"
        "01_新人.md,新人,内部仅员工,启用,2026-01-01,2027-01-01,v1\n",
        encoding="utf8",
    )
    (root / "rag_md/05_德国测试.md").write_text(
        "# 德国公立大学学费政策\n仅供集成测试", encoding="utf8"
    )
    monkeypatch.setattr(knowledge, "KB", root)
    knowledge.documents.cache_clear()
    yield 2, 1, "测试服务"
    knowledge.documents.cache_clear()


@pytest.fixture
def suite(tmp_path, monkeypatch, knowledge_files):
    monkeypatch.setenv("MOCK_BASE_SERVICES", "true")
    monkeypatch.setattr(knowledge, "now", lambda: datetime(2026, 12, 18, 12))
    monkeypatch.setenv("WENHAO_SERVICE_KEY", secrets.token_hex())
    db = configure(Store("sqlite:///" + (tmp_path / "suite.db").as_posix()), True)
    assert install(db) == knowledge_files[0]
    assert install(db) == 0
    with TestClient(create_app(db, False)) as c:
        c.put(
            P + "quality/settings?confirm=true", headers=ADMIN, json={"reviewer": 1}
        ).raise_for_status()
        yield c, db


def test_knowledge_isolation(suite, knowledge_files):
    c, db = suite
    assert len(knowledge.catalog()) == knowledge_files[1]
    assert not any("新人" in key for key in knowledge.catalog())
    assert knowledge.lookup(db, "公司简称什么？")["source"] == "faq"
    assert knowledge.lookup(db, "德国公立大学学费政策")["source"] == "excerpt"
    assert knowledge.lookup(db, "内部新人指南")["source"] == "fallback"
    assert (
        knowledge.lookup(db, "新加坡定向培养联合办学项目的报名缴费账号信息是什么？")[
            "source"
        ]
        == "fallback"
    )
    assert c.get(P + "knowledge", headers=EMPLOYEE).status_code == 403
    assert (
        c.post(
            P + "knowledge/search", headers=ADMIN, json={"question": "abc"}
        ).status_code
        == 401
    )
    row = c.get(P + "knowledge", headers=ADMIN).json()["data"]["faq"][0]
    path = P + "faqs/" + str(row.pop("id"))
    row.pop("hits")
    row["status"] = False
    original = row["question"]
    row["question"] = "修改后的提问"
    assert "preview" in c.put(path, headers=ADMIN, json=row).json()["data"]
    assert knowledge.lookup(db, original)["source"] == "faq"
    c.put(path + "?confirm=true", headers=ADMIN, json=row).raise_for_status()
    assert install(db) == 0
    assert knowledge.lookup(db, original)["source"] != "faq"
    assert c.put(path + "?confirm=true", headers=ADMIN, json=row).status_code == 409
    assert len(c.get(path + "/history", headers=ADMIN).json()["data"]) == 2


@pytest.mark.parametrize("channel", ["wechat", "mini", "pc", "h5"])
def test_channels_and_handoff(suite, channel, knowledge_files):
    c, db = suite
    cfg = {"agents": [4], "seconds": 10, "repeats": 1, "supervisor": 1}
    c.put(
        P + "reception/settings?confirm=true", headers=ADMIN, json=cfg
    ).raise_for_status()
    sid = c.post(P + "chat-sessions", headers=GUEST, json={"channel": channel}).json()[
        "data"
    ]["id"]
    chat = P + "chat-sessions/" + sid
    api = P + "reception/" + sid

    def send(text, event="visitor_01"):
        c.post(
            chat + "/messages", headers=GUEST, json={"content": text, "event_id": event}
        ).raise_for_status()

    send("公司简称什么？另外德国培训有哪些特点？")
    send("公司简称什么？另外德国培训有哪些特点？")
    msgs = c.get(chat, headers=GUEST).json()["data"]["messages"]
    assert (
        len(msgs) == 2
        and knowledge_files[2] in msgs[1]["content"]
        and "其余" in msgs[1]["content"]
    )
    send("请转人工", "visitor_02")
    send("补充问题", "visitor_03")
    assert c.get(api, headers=STUDENT).status_code == 403
    assert c.get(api, headers={"X-Session-Token": "mock_teacher"}).status_code == 404
    assert c.get(chat, headers=EMPLOYEE).status_code == 404
    with db.session() as session:
        ticket = session.get(reception.Ticket, sid)
        assert ticket.agent == 4
        tid = ticket.todo
    reception.remind(db, now() + timedelta(seconds=15))
    assert c.get(P + "reception", headers=EMPLOYEE).json()["data"][0]["attempts"] == 1
    assert "preview" in c.post(api + "/accept", headers=EMPLOYEE).json()["data"]
    c.post(api + "/accept?confirm=true", headers=EMPLOYEE).raise_for_status()
    assert c.post(api + "/accept?confirm=true", headers=ADMIN).status_code == 409
    c.post(
        api + "/messages",
        headers=EMPLOYEE,
        json={"content": "您好", "event_id": "staff_001"},
    ).raise_for_status()
    assert c.get(chat, headers=GUEST).json()["data"]["messages"][-1]["role"] == "human"
    c.post(api + "/finish?confirm=true", headers=EMPLOYEE).raise_for_status()
    with db.session() as session:
        assert session.get(Todo, tid).status == "done" and not session.get(
            reception.Ticket, sid
        )
        assert len(session.scalars(select(Log)).all()) == 3
    c.post(
        chat + "/ratings?confirm=true",
        headers=GUEST,
        json={"stars": 1, "resolved": "no"},
    ).raise_for_status()
    assert (
        c.get(P + "quality/sessions", headers=ADMIN).json()["data"]["stats"]["low"] == 1
    )


def test_audiences_and_live(suite, monkeypatch):
    c, _ = suite
    token = secrets.token_hex()
    monkeypatch.setenv("WENHAO_SERVICE_KEY", token)
    monkeypatch.setenv("WENHAO_AUDIENCES", '{"group/support":[1,4,4]}')
    payload = {
        "audience": "group/support",
        "title": "提醒",
        "content": "测试",
        "notification_type": "test",
        "idempotency_key": "batch1",
    }
    url = P + "notify/batches"
    assert c.post(url, headers=EMPLOYEE, json=payload).status_code == 401
    result = c.post(url, headers={"X-Service-Key": token}, json=payload).json()["data"]
    assert sorted(result["recipients"]) == ["1", "4"]
    with c.websocket_connect(P + "reception-live") as ws:
        ws.send_text("mock_admin")
        assert ws.receive_json()["data"]["refresh"]


def test_follow_up_is_scoped_and_no_accidental_handoff(suite):
    c, db = suite

    def start():
        return c.post(
            P + "chat-sessions", headers=GUEST, json={"channel": "pc"}
        ).json()["data"]["id"]

    sid = start()
    for i, question in enumerate(
        ["我想了解德国公立大学", "如何转人工？", "暂时不要转人工"]
    ):
        c.post(
            P + "chat-sessions/" + sid + "/messages",
            headers=GUEST,
            json={"content": question, "event_id": f"visitor_0{i}"},
        ).raise_for_status()
    assert not c.get(P + "reception", headers=ADMIN).json()["data"]
    assert reception.follow_up(db, sid, 100, "那学费呢") == "德国学费呢"
    assert reception.follow_up(db, start(), 100, "那学费呢") == "那学费呢"
    assert reception.follow_up(db, sid, 100, "新加坡学费呢") == "新加坡学费呢"


def test_chatflow_bound_turn(suite, monkeypatch):
    import time

    import httpx
    import yaml

    from wenhao_service.assistant import chatflow

    c, store = suite
    app = yaml.safe_load(
        (
            Path(__file__).resolve().parents[3]
            / "dify/wenhao/M2-13_channel_reception.yml"
        ).read_text("utf8")
    )
    assert app["app"]["mode"] == "advanced-chat"
    graph = app["workflow"]["graph"]
    nodes = {n["id"]: n["data"] for n in graph["nodes"]}
    assert all(e["source"] in nodes and e["target"] in nodes for e in graph["edges"])
    assert nodes["21306"]["type"] == "answer"
    ns = {}
    exec(nodes["21304"]["code"], ns)  # noqa: S102
    assert "刷新" in ns["main"]("invalid")["reply"]
    sid = c.post(P + "chat-sessions", headers=GUEST, json={"channel": "mini"}).json()[
        "data"
    ]["id"]
    chat = P + "chat-sessions/" + sid
    secret = secrets.token_hex(32)
    monkeypatch.setenv("WENHAO_CHATFLOW_KEY", secret)
    monkeypatch.setenv("WENHAO_TURN_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DIFY_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("DIFY_WENHAO_CHAT_API_KEY", secrets.token_hex())
    monkeypatch.setenv("MOCK_BASE_SERVICES", "false")
    store.demo = False
    calls = []

    def invoke(url, **kwargs):
        assert url.endswith("/v1/chat-messages")
        inputs = kwargs["json"]["inputs"]
        calls.append(inputs)
        assert inputs["channel"] == "mini"

        def callback(data):
            return c.post(
                P + "chatflow/turns", headers={"X-Service-Key": secret}, json=data
            )

        assert callback(inputs | {"channel": "pc"}).status_code == 409
        assert (
            callback(
                inputs | {"ticket": chatflow.signature(1, int(time.time()) - 1)}
            ).status_code
            == 403
        )
        assert (
            callback(
                inputs
                | {"ticket": inputs["ticket"].split(".")[0] + ".9999999999." + "0" * 64}
            ).status_code
            == 403
        )
        result = callback(inputs)
        assert result.status_code == 200 and callback(inputs).json() == result.json()
        assert "已登记人工" in ns["main"](result.text)["reply"]
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(chatflow.httpx, "post", invoke)
    for event in ("turn0001", "turn0001", "turn0002"):
        c.post(
            chat + "/messages",
            headers=GUEST,
            json={"content": "请转人工", "event_id": event},
        ).raise_for_status()
    assert len(calls) == 1
    assert len(c.get(chat, headers=GUEST).json()["data"]["messages"]) == 3


def test_incremental_sql():
    folder = Path(__file__).resolve().parents[3] / "sql"
    ddl = (folder / "wenhao_ddl.sql").read_text("utf8")
    seed = (folder / "wenhao_seed.sql").read_text("utf8")
    tables = [t for name, t in Base.metadata.tables.items() if name.startswith("wh_")]
    assert len(tables) == ddl.count("CREATE TABLE IF NOT EXISTS") == 9
    assert not re.search(
        r"(?im)^\s*(drop|alter|truncate|delete|update)\b|foreign key", ddl + seed
    )
    for table in tables:
        sql = ddl.split("CREATE TABLE IF NOT EXISTS `" + table.name + "`")[1].split(
            ";"
        )[0]
        for field in table.columns:
            assert "`" + field.name + "`" in sql
        assert "PRIMARY KEY (`id`)" in sql
        assert "INSERT IGNORE INTO " + table.name + " " in seed
