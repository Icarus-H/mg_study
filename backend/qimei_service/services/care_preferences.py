from models import StudentCarePreference
from services.schedule import ZONES, HOME, local
from exceptions import ApiError
from utils import now


def read(db,sid):
    row=db.get(StudentCarePreference,sid)
    if not row:
        return dict(mode="normal",quiet_start=None,quiet_end=None,timezone=HOME,use_scores=False,skip_date=None)
    return dict(mode=row.mode,quiet_start=row.quiet_start,quiet_end=row.quiet_end,timezone=row.timezone,
                use_scores=bool(row.use_scores),skip_date=row.skip_date)


def allowed(db,sid,current,previous=None,recall=False):
    prefs=read(db,sid)
    clock=local(current,prefs["timezone"])
    start,end=prefs["quiet_start"],prefs["quiet_end"]
    if prefs["mode"]=="paused" or prefs["skip_date"]==clock.date():
        return False
    if start is not None and (clock.hour-start)%24 < (end-start)%24:
        return False
    return recall or prefs["mode"]!="weekly" or not previous or (current.date()-previous).days>=7


def save(db,student,data):
    row=db.get(StudentCarePreference,student.id) or StudentCarePreference(student_id=student.id)
    prefs={**read(db,student.id),**data}
    if (set(data)-{"mode","quiet_start","quiet_end","timezone","skip_today","use_scores"}
            or prefs["mode"] not in ("normal","weekly","paused") or prefs["timezone"] not in ZONES.values()
            or type(prefs["use_scores"]) is not bool or type(data.get("skip_today",False)) is not bool):
        raise ApiError("关怀偏好无效，请核对频率、时区及授权",http_status=400)
    # 未指定免打扰时段时，单改频率、跳过今日或成绩授权不应屏蔽早间提醒。
    if prefs["quiet_start"] is None and prefs["quiet_end"] is None:
        prefs["quiet_start"] = prefs["quiet_end"] = 0
    for k,default in (("quiet_start",22),("quiet_end",8)):
        value=prefs[k] if prefs[k] is not None else default
        if type(value) is not int or value not in range(24):
            raise ApiError("请用 0 至 23 指定免打扰时段",http_status=400)
        setattr(row,k,value)
    row.mode,row.timezone,row.use_scores=prefs["mode"],prefs["timezone"],int(prefs["use_scores"])
    if "skip_today" in data:
        row.skip_date=local(now(),row.timezone).date() if data["skip_today"] else None
    db.add(row)
    db.commit()
    return read(db,student.id)
