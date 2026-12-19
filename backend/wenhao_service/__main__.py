"""Single entry for M0-08, M2-02/07/08/12/13 and M3-10."""

import argparse
import os
from pathlib import Path

import uvicorn
from sqlalchemy import inspect

from .assistant.knowledge import import_master
from .assistant.reception import request
from .main import Store, seed_todos
from .models import now
from .quality_codex.app import create_app, seed
from .quality_codex.models import Case, Chat
from .quality_codex.schemas import Send
from .quality_codex.service import record, settings


def configure(store, demo=False):
    store.suite = True
    store.demo = demo
    if demo:
        os.environ["MOCK_BASE_SERVICES"] = "true"
        os.environ.pop("DIFY_WENHAO_REMINDER_API_KEY", None)
    return store


def install(store):
    if store.engine.dialect.name == "mysql":
        for name in ("faq_item", "chat_session", "chat_message"):
            if not inspect(store.engine).has_table(name):
                raise RuntimeError("请先初始化团队表 " + name)
    store.install()
    with store.write() as db:
        return import_master(db)


def examples(store):
    seed_todos(store)
    seed(store)
    with store.write() as db:
        from .models import Setting

        if db.get(Setting, "desk_seed"):
            return
        db.add(Setting(name="desk_seed", value={}, updated_by=1))
        for sid, name, channel, text in [
            (
                "demo_singapore",
                "林同学",
                "mini",
                "我想了解新加坡国际本科，能转人工聊聊申请材料吗？",
            ),
            (
                "demo_germany",
                "陈女士",
                "wechat",
                "德国双元制报名需要哪些德语成绩？请帮我联系顾问。",
            ),
        ]:
            chat = Chat(session_id=sid, visitor_name=name)
            case = Case(session_id=sid, channel=channel)
            db.add_all([chat, case])
            db.flush()
            record(
                db,
                chat,
                case,
                Send(content=text, event_id="question"),
                settings(db),
                now(),
            )
            request(db, chat, now())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--demo", action="store_true", help="仅使用隔离演示库和模拟身份"
    )
    parser.add_argument(
        "--install", action="store_true", help="检查扩展表并导入缺失 FAQ"
    )
    args = parser.parse_args()
    if args.demo:
        path = Path(__file__).parent / "tmp"
        path.mkdir(exist_ok=True)
        db = configure(Store("sqlite:///" + (path / "suite.db").as_posix()), True)
        install(db)
        examples(db)
    else:
        db = configure(Store(os.environ["DB_DSN"]))
    if args.install:
        print("新增 FAQ", install(db))
    else:
        uvicorn.run(
            create_app(db), host="127.0.0.1", port=int(os.getenv("WENHAO_PORT", "8004"))
        )
