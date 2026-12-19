"""已决定 Offer 的本人改选请求，单独复核并保留原决定。"""
from sqlalchemy import select

from clients import audit_write_or_raise
from deps import require_own_student
from exceptions import ApiError
from models import StudentOffer, StudentOfferChange
from services import lifecycle_service as lifecycle
from services.decision_service import claim
from utils import now, today, to_iso


def _view(item):
    return {"id":item.id, "offer_id":item.offer_id, "original":item.original,
            "requested":item.requested, "status":item.status, "revision":item.revision,
            "created_at":to_iso(item.create_time), "updated_at":to_iso(item.update_time)}


def history(db, user):
    stmt = select(StudentOfferChange)
    if user.is_manager:
        stmt = stmt.filter_by(status="pending").order_by(StudentOfferChange.id)
    else:
        stmt = stmt.filter_by(student_id=require_own_student(db, user).id).order_by(StudentOfferChange.id.desc())
    return [_view(item) for item in db.scalars(stmt.limit(100))]


def _check(offer):
    if (offer.result_type not in ("offer", "conditional") or offer.status not in ("accepted", "declined")
            or (offer.acceptance_deadline and offer.acceptance_deadline < today())):
        raise ApiError("当前录取记录不可改选，请联系顾问核对。", http_status=409)


def request(db, user, offer_id, data):
    student = require_own_student(db, user)
    offer = db.get(StudentOffer, offer_id, with_for_update=True, populate_existing=True)
    if not offer or offer.student_id != student.id:
        raise ApiError("录取记录不可用", http_status=404)
    _check(offer)
    requested = {"accept":"accepted", "decline":"declined"}.get(str(data.get("decision")))
    if not requested or requested == offer.status:
        raise ApiError("请选择与原决定不同的动作", http_status=400)
    if type(data.get("revision")) is not int or data["revision"] != offer.revision:
        raise ApiError("请刷新录取版本", http_status=409)
    if data.get("confirmed") is not True:
        return {"preview":True, "original":offer.status, "requested":requested, "revision":offer.revision,
                "notice":"复核通过后同步行前待办，院校结果以正式回执为准。"}
    pending = db.scalar(select(StudentOfferChange).filter_by(offer_id=offer.id,status="pending").with_for_update())
    if pending:
        return _view(pending)
    audit_write_or_raise(user.id, "student_offer_change", "StudentOfferChange",
                         {"offer_id":offer.id,"action":requested, "revision":offer.revision})
    item = StudentOfferChange(offer_id=offer.id,student_id=student.id,original=offer.status,
                              requested=requested,revision=offer.revision)
    db.add(item)
    db.commit()
    return _view(item)


def finish(db, user, key, action, body):
    offer_id = db.scalar(select(StudentOfferChange.offer_id).where(StudentOfferChange.id==key))
    if not offer_id:
        raise ApiError("申请不可用", http_status=404)
    offer = db.get(StudentOffer, offer_id, with_for_update=True, populate_existing=True)
    item = db.get(StudentOfferChange, key, with_for_update=True, populate_existing=True)
    if not item or not offer or offer.student_id != item.student_id:
        raise ApiError("申请不可用", http_status=404)
    if action == "withdraw":
        if not user.is_student or require_own_student(db,user).id != item.student_id:
            raise ApiError("仅申请人可撤回", http_status=403)
    elif not user.is_manager or action not in ("approve","reject"):
        raise ApiError("需要负责人复核", http_status=403)
    reference = body.get("reference")
    if action != "withdraw" and (not isinstance(reference,str) or not 1 <= len(reference.strip()) <= 120):
        raise ApiError("请提供核实记录编号", http_status=400)
    if item.status != "pending":
        raise ApiError("本次申请已结束", http_status=409)
    if action == "approve":
        _check(offer)
        if offer.status != item.original or offer.revision != item.revision:
            raise ApiError("原决定已变化", http_status=409)
    audit_write_or_raise(user.id,"student_offer_change","StudentOfferChange",{"id":key, "action":action})
    if action == "approve":
        claim(db, offer, {"revision":item.revision}, required=True)
        offer.status, offer.decided_at = item.requested, now()
        lifecycle.sync_offer_tasks(db,offer)
    item.status = {"approve":"approved","reject":"rejected","withdraw":"withdrawn"}[action]
    if action != "withdraw":
        item.reference, item.reviewed_by = reference.strip(), user.id
    db.commit()
    return _view(item)
