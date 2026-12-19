import secrets
from contextlib import asynccontextmanager
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi.responses import RedirectResponse

from .. import main
from ..assistant import knowledge, reception
from ..models import Setting, now
from ..schemas.contracts import Rule
from .models import Case, Chat
from .router import router
from .schemas import Rating, Reply, Send, Settings
from .service import PAGE, audit, maintain, rate, record


def seed(store):
    with store.write() as db:
        if db.get(Setting, "quality"):
            return
        cfg = Settings(reviewer=1)
        db.add(Setting(name="quality", value=cfg.model_dump(), updated_by=1))
        db.add(
            Setting(
                name="rule:custom",
                value=Rule(
                    todo_type="custom", mode="deadline", before_minutes=0
                ).model_dump(),
                updated_by=1,
            )
        )
        for i, (name, channel, question, answer, source, stars) in enumerate(
            [
                (
                    "林同学",
                    "h5",
                    "我在准备英国硕士申请，签约以后能保证录取吗？",
                    "放心，签约后保证你能被录取。",
                    "model",
                    2,
                ),
                (
                    "陈女士",
                    "pc",
                    "申请取消了，想了解退款流程。",
                    "请提供服务项目名称，我会帮您核对适用的退费条款。",
                    "faq",
                    4,
                ),
                (
                    "周同学",
                    "mini",
                    "上周预约了讲座还没收到确认，想投诉。",
                    "已为您登记，请留意站内的讲座确认消息。",
                    "human",
                    3,
                ),
                (
                    "小满",
                    "pc",
                    "英国签证材料有哪些？",
                    "材料要求与签证类型有关，请问是学生签证吗？",
                    "rag",
                    5,
                ),
                (
                    "徐先生",
                    "wechat",
                    "可以帮我查询申请进度吗？",
                    "我暂时无法查询，可以为您转人工。",
                    "fallback",
                    1,
                ),
                (
                    "顾同学",
                    "h5",
                    "新加坡本科的申请时间？",
                    "不同学校的截止时间不同，方便告诉我意向院校吗？",
                    "rag",
                    5,
                ),
                (
                    "邹女士",
                    "pc",
                    "我想预约线下咨询。",
                    "请问您希望在哪个校区咨询？",
                    "faq",
                    4,
                ),
                (
                    "齐同学",
                    "wechat",
                    "今年有哪些语言培训课？",
                    "您准备参加雅思还是托福考试？",
                    "human",
                    5,
                ),
            ]
        ):
            t = now() - timedelta(minutes=8 + i * 26)
            sid = secrets.token_hex(16)
            chat = Chat(
                session_id=sid,
                visitor_name=name,
                create_time=t,
                user_id=5 if i == 3 else None,
            )
            c = Case(session_id=sid, channel=channel)
            db.add_all([chat, c])
            db.flush()
            record(db, chat, c, Send(content=question, event_id="question"), cfg, t)
            reply = Reply(
                source=source,
                operator_id=4,
                content=answer,
                event_id="response",
                latency=240 + i * 73,
                primary_model="demo" if source in ("rag", "model") else None,
                citation=[
                    "",
                    "退费说明 v2",
                    "",
                    "签证材料 v3",
                    "",
                    "申请指南 v2",
                    "服务校区 v1",
                    "",
                ][i],
            )
            record(db, chat, c, reply, cfg, t + timedelta(seconds=1), audit(reply, sid))
            chat.status = "closed"
            chat.close_time = t + timedelta(minutes=1)
            rate(
                db,
                c,
                cfg,
                Rating(stars=stars, resolved="yes" if stars >= 4 else "no"),
                chat.close_time,
            )
    store.drain(now())


def create_app(store, schedule=True):
    app = main.create_app(store, schedule)
    app.include_router(router(store))
    if getattr(store, "suite", False):
        from ..assistant import chatflow

        app.include_router(chatflow.router(store))
        app.include_router(knowledge.router(store))
        app.include_router(reception.router(store))
    app.title = "文浩 · 会话质检与消息待办"
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with original(app):
            if schedule:
                jobs = BackgroundScheduler(timezone="Asia/Shanghai")
                jobs.add_job(
                    lambda: maintain(store, now()),
                    "interval",
                    minutes=1,
                    coalesce=True,
                    max_instances=1,
                )
                if getattr(store, "suite", False):
                    jobs.add_job(
                        lambda: reception.remind(store, now()),
                        "interval",
                        seconds=5,
                        coalesce=True,
                        max_instances=1,
                    )
                jobs.start()
            try:
                yield
            finally:
                if schedule:
                    jobs.shutdown()

    app.router.lifespan_context = lifespan

    @app.get("/quality", include_in_schema=False)
    def entry():
        return RedirectResponse(PAGE)

    return app
