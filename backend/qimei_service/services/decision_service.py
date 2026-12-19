"""对学生决定做事务内版本检查，避免两个请求基于同一版本同时生效。"""
from sqlalchemy import update

from exceptions import ApiError
from models import StudentDecision, ApplicationProgress


def check_application(db, student_id, key):
    if key is not None:
        app = db.get(ApplicationProgress, key)
        if not app or app.student_id != student_id:
            raise ApiError("申请不属于当前学生", http_status=403)


def claim(db, row, data, *, required=True):
    revision = (data or {}).get("revision", None if required else row.revision)
    if type(revision) is not int or revision != row.revision:
        raise ApiError("缺少当前 revision 或版本已变化，请刷新后重试", http_status=409)
    cls = type(row)
    result = db.execute(update(cls).where(cls.id == row.id, cls.revision == revision)
                        .values(revision=revision + 1).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.rollback()
        raise ApiError("该版本已处理，请刷新", http_status=409)
    db.refresh(row)


def record(db, row, user, data, snapshot):
    action = data.get("action")
    if action not in ("ack", "agree", "dispute"):
        raise ApiError("action 只支持 ack、agree、dispute", http_status=400)
    claim(db, row, data, required=action != "ack" or row.revision > 1)
    db.add(StudentDecision(student_id=row.student_id, actor_id=user.id,
                           object_type=row.__tablename__, object_id=row.id, revision=snapshot["revision"],
                           action=action, snapshot=snapshot))
    row.decision = action
