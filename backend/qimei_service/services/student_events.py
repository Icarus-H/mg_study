"""学生消息目标。链接不携带权限，打开时重新判定身份、可见性和当前版本。"""
from hashlib import sha256

from sqlalchemy import select
import models as m
from deps import require_own_student, guardian_state, get_guardian_scopes
from exceptions import ApiError
from utils import to_iso

TARGETS = {
    "academic_deadline": (m.AcademicDeadline,"title","deadline"),
    "student_exam_application": (m.StudentExamApplication,"exam_name","exam_date"),
    "task": (m.StudentApplicationTask,"title","due_at"),
    "material": (m.StudentMaterial,"title","version_no"),
    "student_document": (m.StudentDocument,"title","version_no"),
    "offer": (m.StudentOffer,"school","revision"),
    "student_charge_item": (m.StudentChargeItem,"item_name","terms_version"),
    "student_guardian_authorization": (m.StudentGuardianAuthorization,None,"update_time"),
    "email": (m.StudentApplicationEmail,None,"revision"),
}
ALIASES = {"material_issue":"material", "material_verified":"material", "email_auth_request":"email",
           "offer_received":"offer", "charge_item":"student_charge_item"}


PATHS = {"academic_deadline":"academic/deadlines", "student_exam_application":"academic/exam-applications",
         "task":"workspace/tasks", "material":"workspace/materials", "student_document":"progress/documents",
         "offer":"lifecycle/offers", "student_charge_item":"fees/charges",
         "student_guardian_authorization":"workspace/guardians", "email":"workspace/email-auths"}


def version(kind,row):
    fields = (TARGETS[kind][2], "status", "authorization_status", "verify_status", "submit_status",
              "is_current", "revision", "student_ack", "decision", "owner_id")
    state = (kind, row.id, *(getattr(row, field, None) for field in fields))
    return sha256(str(state).encode()).hexdigest()[:16]


def link(db,url,kind,notification,key):
    kind = kind or ALIASES.get(notification)
    if not key or kind not in TARGETS:
        return url
    row = db.get(TARGETS[kind][0],key)
    if not row:
        return url
    url = url or "/qimei/?view=workspace"
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}target={kind}&object_id={key}&version={version(kind,row)}"


def visible(db,user,student,row,kind):
    if not row:
        return False
    if user.is_guardian:
        if kind == "student_guardian_authorization":
            return row.guardian_user_id == user.id and guardian_state(row) == "active"
        return (kind == "student_document" and "documents" in get_guardian_scopes(db,user.id,row.student_id)
                and row.status != "ai_draft")
    if row.student_id != student.id and not (kind == "academic_deadline" and row.student_id is None):
        return False
    if kind == "task":
        from services.workspace_service import _public_task
        return _public_task(row)
    return kind != "student_document" or row.status != "ai_draft"


def describe(kind,row,expected=None):
    name=TARGETS[kind][1]
    status = getattr(row,"status",None) or getattr(row,"verify_status",None) or getattr(row,"authorization_status",None)
    current=version(kind,row)
    stale = (expected is not None and expected != current) or not getattr(row,"is_current",True)
    status = status or getattr(row, "verify_status", None)
    completed = status in ("done", "accepted", "declined", "confirmed", "verified", "paid", "cancelled",
                           "authorized", "revoked", "closed", "rejected")
    return {"target":kind, "object_id":row.id, "version":current, "status":status,
            "completed":completed, "destination":{"path":"/api/qimei/"+PATHS[kind], "object_id":row.id},
            "title":getattr(row,name) if name else "授权状态",
            "changed":stale, "next_step":"请从列表查看最新记录" if stale else "查看当前状态",
            "time":to_iso(getattr(row,"update_time",None) or row.create_time)}


def resolve(db,user,target,object_id,expected):
    student = None if user.is_guardian else require_own_student(db,user)
    row = db.get(TARGETS[target][0],object_id) if target in TARGETS else None
    if not visible(db,user,student,row,target):
        raise ApiError("记录不可用，请从本人列表重新查看",http_status=404)
    result = describe(target,row,expected)
    if user.is_guardian:
        result["destination"]["path"] = f"/api/qimei/guardian/children/{row.student_id}/overview"
    if result["completed"] and not result["changed"]:
        result["next_step"] = "已处理，请查看结果"
    return result


def history(db,user,student_id=None,limit=50):
    student=require_own_student(db,user)
    if student_id is not None and student_id != student.id:
        raise ApiError("仅可查看本人服务事件", http_status=403)
    items=[]
    for kind,(model,_,_) in TARGETS.items():
        query=select(model).where(model.student_id==student.id)
        if kind=="task":
            from services.workspace_service import _task_query
            query=_task_query(user,student.id)
        if kind=="student_document":
            query=query.where(model.status!="ai_draft")
        rows=db.scalars(query.order_by(model.update_time.desc(),model.id.desc()).limit(limit))
        items.extend(describe(kind,row) for row in rows if visible(db,user,student,row,kind))
    return {"items":sorted(items,key=lambda r:r["time"] or "",reverse=True)[:limit]}
