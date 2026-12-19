"""Run from backend with python -m wenhao_service.dify_test_codex.check_gateway.

Only start isolated loopback servers. Never target an existing service or Dify.
"""

import os
import secrets
import socket
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx
import uvicorn

from gateway import main as gateway
from wenhao_service.__main__ import configure, create_app
from wenhao_service.assistant.chatflow import signature
from wenhao_service.models import Setting, now
from wenhao_service.quality_codex.models import Case, Chat
from wenhao_service.quality_codex.schemas import Send, Settings
from wenhao_service.quality_codex.service import record
from wenhao_service.schemas.contracts import NewTodo, Policy, Rule
from wenhao_service.services.reminders import register
from wenhao_service.store import Store


@contextmanager
def serve(app, sock):
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )
    thread.start()
    try:
        until = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive() or time.monotonic() > until:
                raise RuntimeError("测试服务启动失败")
            time.sleep(0.05)
        yield
    finally:
        server.should_exit = True
        thread.join(8)


def main():
    if not __debug__:
        raise RuntimeError("请启用 Python 断言")
    if gateway.UPSTREAMS["wenhao"] != "http://127.0.0.1:8004":
        raise RuntimeError("当前网关的文浩上游不是本机 8004，已停止")
    with ExitStack() as stack:
        sockets = {}
        for port in (8000, 8004):
            sock = stack.enter_context(socket.socket())
            try:
                sock.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError(f"{port} 已占用，未向现有服务发送请求") from exc
            sockets[port] = sock
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        store = configure(
            Store("sqlite:///" + (Path(tmp) / "check.db").as_posix()), True
        )
        stack.callback(store.engine.dispose)
        store.install()
        keys = {
            name: secrets.token_hex(32)
            for name in ("NOTIFY", "REMINDER", "CHATFLOW", "SERVICE")
        }
        for scope, key in keys.items():
            os.environ[f"WENHAO_{scope}_KEY"] = key
        os.environ["WENHAO_TURN_SECRET"] = secrets.token_hex(32)
        with store.write() as db:
            cfg = Settings(reviewer=1)
            rule = Rule(
                todo_type="custom",
                mode="interval",
                first_minutes=0,
                quiet_start="00:00",
                quiet_end="00:00",
            )
            policy = Policy(quiet_start="00:00", quiet_end="00:00")
            for name, value in [
                ("quality", cfg),
                ("rule:custom", rule),
                ("policy", policy),
            ]:
                db.add(Setting(name=name, value=value.model_dump(), updated_by=1))
            register(
                db,
                NewTodo(
                    assignee_id=1,
                    todo_type="custom",
                    related_type="probe",
                    related_id=1,
                    title="测试任务",
                ),
                now(),
            )
            chat = Chat(session_id="probe")
            case = Case(session_id="probe", channel="pc")
            db.add_all([chat, case])
            db.flush()
            mid = record(
                db,
                chat,
                case,
                Send(content="希望转人工", event_id="testturn"),
                cfg,
                now(),
            ).message_id
        stack.enter_context(serve(create_app(store, schedule=False), sockets[8004]))
        stack.enter_context(serve(gateway.app, sockets[8000]))
        client = stack.enter_context(httpx.Client(trust_env=False, timeout=10))

        def call(path, body, scope, port=8000, expect=200):
            headers = {"X-Service-Key": keys[scope]} if scope else {}
            response = client.post(
                f"http://127.0.0.1:{port}/api/wenhao/{path}", json=body, headers=headers
            )
            assert response.status_code == expect, (path, response.status_code)
            value = response.json()
            assert (value["code"] == 0) == (expect == 200)
            return value["data"]

        notice = {
            "user_id": 1,
            "notification_type": "probe",
            "channels": ["system"],
            "title": "联调验证",
            "content": "仅限临时库",
            "idempotency_key": "probe-001",
        }
        call("notify/send", notice, None, expect=401)
        call("notify/send", notice, "REMINDER", expect=401)
        result = call("notify/send", notice, "NOTIFY")
        direct = call("notify/send", notice, "NOTIFY", port=8004)
        assert result == direct and result["send_status"] == "sent"
        print(
            "M0-08 OK | 8000 -> 8004 | sent | log_id",
            result["log_id"],
            "| replay OK | no/wrong key 401",
        )
        preview = call("reminders/run", {"dry_run": True}, "REMINDER")
        assert preview["task_count"] == 1 and not preview["log_ids"]
        queued = call("reminders/run", {"dry_run": False}, "REMINDER")
        assert len(queued["log_ids"]) == 1
        assert call("reminders/run", {"dry_run": True}, "REMINDER")["task_count"] == 0
        print("M3-10 OK | preview 1 -> queued 1 -> preview 0")
        turn = {"channel": "pc", "ticket": signature(mid, int(time.time()) + 90)}
        answer = call("chatflow/turns", turn, "CHATFLOW")
        assert answer["answer"] and call("chatflow/turns", turn, "CHATFLOW") == answer
        print("M2-13 OK | signed callback | replay OK")


if __name__ == "__main__":
    main()
