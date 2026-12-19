import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import httpx
from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from starlette.exceptions import HTTPException as StarletteError

from shared.auth_client import require_context

from .models import Delivery, History, Log, Setting, TaskInfo, Todo, now
from .schemas.contracts import (
    Broadcast,
    Change,
    NewTodo,
    Notice,
    Policy,
    Rule,
    Run,
    Template,
)
from .services.notifications import enqueue, mask, read_setting, receipt
from .services.reminders import LABELS, OPEN, change, register, scan
from .store import Store

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
load_dotenv(Path(__file__).with_name(".env"), encoding="utf-8-sig", override=True)
PREFIX = "/api/wenhao"
logger = logging.getLogger(__name__)
user = Depends(require_context(include_profile=False))


def ok(data):
    return {"code": 0, "message": "ok", "data": data}


def error(status, message):
    return JSONResponse(
        {"code": status, "message": message, "data": None}, status_code=status
    )


def trusted(scope):
    def verify(x_service_key: str = Header("")):
        names = ["WENHAO_SERVICE_KEY"]
        if scope:
            names.append("WENHAO_" + scope + "_KEY")
        if not x_service_key or not any(
            secrets.compare_digest(x_service_key.encode(), os.getenv(n, "").encode())
            for n in names
        ):
            raise HTTPException(401, "服务凭证无效")

    return Depends(verify)


def can_manage(identity):
    role = identity["role_code"]
    managers = os.getenv("WENHAO_MANAGER_IDS", "").split(",")
    return role in ("admin", "ops") or (
        role == "manager" and str(identity["user_id"]) in managers
    )


def manager(ctx=user):
    if not can_manage(ctx["identity"]):
        raise HTTPException(403, "无全局管理权限")
    return ctx["identity"]["user_id"]


admin = Depends(manager)
business = trusted(None)
notifier = trusted("NOTIFY")
reminder = trusted("REMINDER")


def dispatch_due(store, t):
    """Call the published M3 workflow outside the write lock so it can call back."""
    key = os.getenv("DIFY_WENHAO_REMINDER_API_KEY")
    if key:
        with store.session() as db:
            if not scan(db, Run(), t)["task_count"]:
                return
        try:
            response = httpx.post(
                os.environ["DIFY_BASE_URL"].rstrip("/") + "/workflows/run",
                headers={"Authorization": "Bearer " + key},
                json={
                    "inputs": {"mode": "dispatch", "todo_type": "all"},
                    "response_mode": "blocking",
                    "user": "wenhao-scheduler",
                },
                timeout=20,
                trust_env=False,
            )
            response.raise_for_status()
            data = response.json()["data"]
            if data["status"] == "succeeded" and data["outputs"]["status"] in (
                "queued",
                "empty",
            ):
                return
        except (KeyError, TypeError, ValueError, httpx.HTTPError):
            pass
        logger.warning("Dify 待办流程未确认执行，重新核验并本地调度")
    with store.write() as db:
        scan(db, Run(dry_run=False), t)


def create_app(store=None, schedule=True):
    store = store or Store(os.environ["DB_DSN"])
    demo = getattr(store, "demo", False)
    scheduler = BackgroundScheduler(timezone="Asia/Shanghai")

    def tick():
        try:
            dispatch_due(store, now())
        finally:
            store.drain(now())

    @asynccontextmanager
    async def lifespan(app):
        if schedule:
            scheduler.add_job(
                tick, "interval", minutes=1, coalesce=True, max_instances=1
            )
            scheduler.start()
        yield
        if schedule:
            scheduler.shutdown()
        store.engine.dispose()

    app = FastAPI(title="文浩 · 通知与待办", lifespan=lifespan)
    app.mount(
        PREFIX + "/web",
        StaticFiles(directory=ROOT / "frontend" / "wenhao_web", html=True),
    )

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse(PREFIX + "/web/")

    @app.exception_handler(StarletteError)
    async def http_error(request, exc):
        return error(exc.status_code, exc.detail)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return error(
            422, "参数不符合要求，请检查 " + ".".join(map(str, exc.errors()[0]["loc"]))
        )

    @app.exception_handler(Exception)
    async def internal(request, exc):
        logger.error("服务异常 %s", type(exc).__name__)
        return error(500, "服务异常，请检查数据库与服务配置")

    @app.get("/health")
    def health():
        with store.session() as db:
            if not db.get(Setting, "mutex"):
                raise HTTPException(503, "请先初始化模块")
        return ok({"service": "wenhao"})

    @app.get(PREFIX + "/me")
    def me(ctx=user):
        i = ctx["identity"]
        return ok(
            {
                "name": mask(i["real_name"]),
                "admin": can_manage(i),
                "uid": i["user_id"],
                "visible_modules": ctx.get("visible_modules", []),
                "capabilities": ctx.get("capabilities", []),
                "suite": getattr(store, "suite", False),
                "demo": demo,
                "mock": os.getenv("MOCK_BASE_SERVICES", "").lower() == "true",
                "labels": LABELS,
            }
        )

    @app.post(PREFIX + "/notify/send")
    def send(req: Notice, _=notifier):
        t = now()
        with store.write() as db:
            ids = enqueue(db, req, t)
        store.drain(t, ids)
        with store.session() as db:
            return ok(receipt(db, ids))

    @app.get(PREFIX + "/messages")
    def inbox(ctx=user, offset: int = 0):
        with store.session() as db:
            rows = db.execute(
                select(Log, Delivery)
                .join(Delivery, Log.id == Delivery.log_id)
                .where(
                    Log.user_id == ctx["identity"]["user_id"],
                    Log.channel == "system",
                    Log.status == "sent",
                )
                .order_by(Log.id.desc())
                .offset(max(0, offset))
                .limit(100)
            )
            return ok(
                [
                    {
                        "id": l.id,
                        "title": mask(l.title),
                        "content": mask(l.content),
                        "sent": l.send_time,
                        "target_url": l.target_url,
                        "read_time": d.read_time,
                    }
                    for l, d in rows
                ]
            )

    @app.post(PREFIX + "/notify/batches")
    def broadcast(req: Broadcast, _=business):
        users = req.user_ids
        if req.audience:
            try:
                users = json.loads(os.getenv("WENHAO_AUDIENCES", "{}"))[req.audience]
            except (ValueError, TypeError, KeyError) as exc:
                raise HTTPException(422, "未配置接收范围") from exc
        if (
            not isinstance(users, list)
            or not 1 <= len(users) <= 100
            or any(type(u) is not int or u < 1 for u in users)
        ):
            raise HTTPException(422, "接收组配置无效")
        t = now()
        values = req.model_dump(exclude={"audience", "user_ids"})
        with store.write() as db:
            batches = {
                u: enqueue(db, Notice(user_id=u, **values), t)
                for u in dict.fromkeys(users)
            }
        return ok({"status": "queued", "recipients": batches})

    @app.post(PREFIX + "/messages/{id}/read")
    def read(id: int, ctx=user):
        with store.write() as db:
            l = db.get(Log, id)
            d = db.get(Delivery, id)
            if (
                not l
                or not d
                or l.user_id != ctx["identity"]["user_id"]
                or l.channel != "system"
                or l.status != "sent"
            ):
                raise HTTPException(404, "消息不存在")
            d.read_time = d.read_time or now()
            return ok({"read_time": d.read_time})

    @app.post(PREFIX + "/todos")
    def add(req: NewTodo, _=business):
        with store.write() as db:
            task = register(db, req, now())
            return ok({"id": task.id, "status": task.status})

    @app.patch(PREFIX + "/todos/{id}")
    def update(id: int, req: Change, _=business):
        with store.write() as db:
            task = db.get(Todo, id)
            if not task or not db.get(TaskInfo, id):
                raise HTTPException(404, "待办不存在")
            if not req.confirmed:
                return ok(
                    {
                        "preview": True,
                        "previous": task.status,
                        "requested": req.status,
                        "assignee_id": req.assignee_id or task.assignee_id,
                    }
                )
            change(db, id, req, now())
            return ok({"id": id, "status": task.status})

    @app.get(PREFIX + "/todos/summary")
    def summary(ctx=user):
        with store.session() as db:
            uid = ctx["identity"]["user_id"]
            q = (
                select(func.count())
                .select_from(Todo)
                .where(Todo.assignee_id == uid, Todo.status.in_(OPEN))
            )
            unread = db.scalar(
                select(func.count())
                .select_from(Log)
                .join(Delivery, Log.id == Delivery.log_id)
                .where(
                    Log.user_id == uid,
                    Log.channel == "system",
                    Log.status == "sent",
                    Delivery.read_time.is_(None),
                )
            )
            return ok(
                {
                    "open": db.scalar(q),
                    "overdue": db.scalar(q.where(Todo.due_time < now())),
                    "unread": unread,
                }
            )

    @app.get(PREFIX + "/todos")
    def todos(ctx=user, closed: bool = False, overdue: bool = False, offset: int = 0):
        with store.session() as db:
            q = (
                select(Todo, TaskInfo)
                .outerjoin(TaskInfo, Todo.id == TaskInfo.todo_id)
                .where(
                    Todo.assignee_id == ctx["identity"]["user_id"],
                    Todo.status.in_(("done", "cancelled") if closed else OPEN),
                )
            )
            if overdue:
                q = q.where(Todo.due_time < now())
            rows = db.execute(
                q.order_by(Todo.due_time.is_(None), Todo.due_time, Todo.id.desc())
                .offset(max(0, offset))
                .limit(100)
            )
            return ok(
                [
                    {
                        "id": x.id,
                        "title": mask(x.title),
                        "description": mask(x.description),
                        "todo_type": i.kind if i else x.todo_type,
                        "demo_task": demo and x.related_type == "demo",
                        "status": x.status,
                        "due_time": x.due_time,
                        "overdue": bool(
                            not closed and x.due_time and x.due_time < now()
                        ),
                        "priority": x.priority,
                        "target_url": i.target_url if i else None,
                        "last_reminder": i.last_reminder if i else None,
                    }
                    for x, i in rows
                ]
            )

    @app.get(PREFIX + "/todos/{id}/history")
    def history(id: int, ctx=user):
        with store.session() as db:
            task = db.get(Todo, id)
            if not task or task.assignee_id != ctx["identity"]["user_id"]:
                raise HTTPException(404, "待办不存在")
            return ok(
                [
                    {"action": h.action, "time": h.event_time}
                    for h in db.scalars(
                        select(History)
                        .where(History.todo_id == id)
                        .order_by(History.id.desc())
                    )
                ]
            )

    @app.post(PREFIX + "/reminders/run")
    def run(req: Run, _=reminder):
        with store.write() as db:
            result = scan(db, req, now())
        # The scheduler drains queued reminders. HTTP callers never wait on a large batch.
        return ok(result)

    @app.post(PREFIX + "/rules/run")
    def run_from_admin(req: Run, uid=admin):
        with store.write() as db:
            result = scan(db, req, now())
        return ok(result)

    if demo:

        @app.post(PREFIX + "/demo/{id}/finish")
        def demo_finish(id: int, confirm: bool = False, uid=admin):
            with store.write() as db:
                task = db.get(Todo, id)
                if not task or task.assignee_id != uid or task.related_type != "demo":
                    raise HTTPException(404, "演示待办不存在")
                if not confirm:
                    return ok({"preview": task.title})
                change(db, id, Change(status="done", confirmed=True), now())
                return ok({"status": "done"})

    @app.get(PREFIX + "/settings")
    def settings(uid=admin):
        with store.session() as db:
            return ok(
                {
                    "policy": read_setting(db, "policy", Policy().model_dump()),
                    "rules": [
                        x.value
                        for x in db.scalars(
                            select(Setting).where(Setting.name.like("rule:%"))
                        )
                    ],
                    "templates": [
                        x.value
                        for x in db.scalars(
                            select(Setting).where(Setting.name.like("template:%"))
                        )
                    ],
                }
            )

    def save(key, req, uid, confirm):
        value = req.model_dump()
        if not confirm:
            return ok({"preview": value})
        with store.write() as db:
            db.merge(Setting(name=key, value=value, updated_by=uid))
        return ok(value)

    @app.put(PREFIX + "/rules")
    def rule(req: Rule, confirm: bool = False, uid=admin):
        if req.todo_type == "reception":
            raise HTTPException(422, "请在接待台设置秒级提醒")
        return save("rule:" + req.todo_type, req, uid, confirm)

    @app.put(PREFIX + "/policy")
    def policy(req: Policy, confirm: bool = False, uid=admin):
        return save("policy", req, uid, confirm)

    @app.put(PREFIX + "/templates")
    def template(req: Template, confirm: bool = False, uid=admin):
        req.title = mask(req.title)
        req.content = mask(req.content)
        return save("template:" + req.code, req, uid, confirm)

    @app.get(PREFIX + "/deliveries")
    def logs(uid=admin, offset: int = 0):
        with store.session() as db:
            rows = db.execute(
                select(Log, Delivery)
                .join(Delivery, Log.id == Delivery.log_id)
                .order_by(Log.id.desc())
                .offset(max(0, offset))
                .limit(100)
            )
            return ok(
                [
                    {
                        "id": l.id,
                        "user_id": l.user_id,
                        "title": mask(l.title),
                        "created": l.create_time,
                        "channel": l.channel,
                        "status": l.status,
                        "retries": l.retry_count,
                        "error": l.error_message,
                        "last_attempt": d.last_attempt,
                        "next_retry": l.next_retry_time,
                        "mock": bool(d.simulated),
                    }
                    for l, d in rows
                ]
            )

    @app.post(PREFIX + "/deliveries/{id}/retry")
    def retry(id: int, confirm: bool = False, uid=admin):
        with store.write() as db:
            log = db.get(Log, id)
            d = db.get(Delivery, id)
            if (
                not d
                or log.status != "failed"
                or (log.error_message or "").startswith("已停止")
            ):
                raise HTTPException(409, "此记录不可补发")
            if not confirm:
                return ok({"preview": mask(log.title)})
            log.status = "pending"
            log.retry_count = 0
            log.next_retry_time = d.last_attempt = log.error_message = None
        store.drain(now(), [id])
        with store.session() as db:
            return ok(receipt(db, [id]))

    return app


def demo_store():
    # Separate local sandbox. No real providers or application database.
    os.environ["MOCK_BASE_SERVICES"] = "true"
    os.environ.pop("DIFY_WENHAO_REMINDER_API_KEY", None)
    tmp = Path(__file__).parent / "tmp"
    tmp.mkdir(exist_ok=True)
    store = Store("sqlite:///" + (tmp / "demo.db").as_posix())
    store.demo = True
    store.install()
    return seed_todos(store)


def seed_todos(store):
    with store.write() as db:
        if not db.get(Setting, "demo"):
            t = now()
            db.add(Setting(name="demo", value={}, updated_by=1))
            for n, (kind, title, hours) in enumerate(
                [
                    ("leave_approval", "本科预科班 · 请假申请", -2),
                    ("complaint_follow", "课程调整反馈待回访", 3),
                    ("confirmation", "秋季入学材料清单待确认", 8),
                    ("leave_approval", "语言班 · 外出申请", 22),
                    ("report_remind", "提交本周学生服务简报", 36),
                ],
                1,
            ):
                register(
                    db,
                    NewTodo(
                        assignee_id=1,
                        todo_type=kind,
                        title=title,
                        due_time=t + timedelta(hours=hours),
                        related_type="demo",
                        related_id=n,
                        description="演示事项，实际办理请进入对应业务系统。",
                    ),
                    t - timedelta(hours=3),
                )
                db.merge(
                    Setting(
                        name="rule:" + kind,
                        value=Rule(todo_type=kind, mode="interval").model_dump(),
                        updated_by=1,
                    )
                )
            enqueue(
                db,
                Notice(
                    user_id=1,
                    title="欢迎使用消息与待办",
                    content="可以在提醒策略中调整待办的推送时间。",
                    notification_type="welcome",
                    channel="system",
                ),
                t,
            )
    store.drain(now())
    return store


if __name__ == "__main__":
    import sys

    import uvicorn

    if "--install" in sys.argv:
        Store(os.environ["DB_DSN"]).install()
    else:
        demo = "--demo" in sys.argv
        uvicorn.run(
            create_app(demo_store() if demo else None),
            host="127.0.0.1",
            port=int(os.getenv("WENHAO_PORT", "8004")),
        )
