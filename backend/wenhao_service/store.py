from contextlib import contextmanager
from threading import RLock

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from .models import Base, Delivery, Log, Setting
from .services.notifications import attempt


class Store:
    def __init__(self, url):
        self.engine = create_engine(url, pool_pre_ping=True)
        self.session = sessionmaker(self.engine, expire_on_commit=False)
        self.lock = RLock()

    def install(self):
        if self.engine.dialect.name == "sqlite":
            Base.metadata.create_all(self.engine)
        else:
            for name in ("todo_item", "notification_log"):
                if not inspect(self.engine).has_table(name):
                    raise RuntimeError("缺少团队基础表 " + name)
            # The team's SQL is authoritative. ORM logical keys are unique columns
            # while every MySQL extension table has its own auto-increment id.
            inspector = inspect(self.engine)
            for name in Base.metadata.tables:
                if name.startswith("wh_") and (
                    not inspector.has_table(name)
                    or "id" not in {col["name"] for col in inspector.get_columns(name)}
                ):
                    raise RuntimeError(
                        "请先核对并执行 sql/wenhao_ddl.sql，缺少规范表 " + name
                    )
        with self.session.begin() as db:
            if not db.get(Setting, "mutex"):
                db.add(Setting(name="mutex", value={}, updated_by=0))

    @contextmanager
    def write(self):
        # Lock the same row across MySQL workers. Release between provider calls.
        with self.lock, self.session.begin() as db:
            db.scalars(
                select(Setting).where(Setting.name == "mutex").with_for_update()
            ).one()
            yield db

    def drain(self, t, ids=None):
        with self.session() as db:
            q = (
                select(Log.id)
                .join(Delivery, Delivery.log_id == Log.id)
                .where(
                    Log.status == "pending",
                    Log.next_retry_time.is_(None) | (Log.next_retry_time <= t),
                )
                .order_by(Delivery.urgent.desc(), Log.id)
            )
            if ids is not None:
                q = q.where(Log.id.in_(ids))
            batch = db.scalars(q.limit(50)).all()
        for i in batch:
            with self.write() as db:
                attempt(db, db.get(Log, i), db.get(Delivery, i), t)
