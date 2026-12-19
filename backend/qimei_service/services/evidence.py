"""仅在范围、版本、来源和有效期一致时展示可核验事实。"""
import re
from datetime import date
from sqlalchemy import select
from models import StudentKnowledgeEvidence as Evidence

TOPICS = {"费用":("学费","费用","价格","收费"), "材料":("材料","清单","成绩单"),
          "政策":("政策","要求","规定"), "项目":("项目","专业","课程")}


def topic_for(text):
    return next((name for name,words in TOPICS.items() if any(w in text for w in words)),None)


def search(db, *, country, topic, school=None, project=None, intake=None, on=None):
    pending={"status":"pending_review","sources":[],"answer":"没有可核实的当期资料，请补充国家、院校、项目和入学季后核对。"}
    # 指南必须由 guide_reviews 核对当前正文，通用接口只查公开申请主题。
    if not country or topic not in TOPICS:
        return pending
    today=on or date.today()
    stmt=select(Evidence).filter_by(country=country,topic=topic).where(
        Evidence.reviewed_on<=today)
    for col,value in [(Evidence.school,school),(Evidence.project,project),(Evidence.intake,intake)]:
        stmt=stmt.where(col==value)
    rows=db.scalars(stmt.order_by(Evidence.version.desc(),Evidence.id.desc())).all()
    return _resolve(rows, pending, today)


def _resolve(rows, pending, today):
    if not rows:
        return pending
    # 只有最新已复核版本能回答。过期不代表旧版重新有效。
    latest = rows[0].version
    rows = [r for r in rows if r.version == latest and r.valid_until and r.valid_until >= today]
    if not rows:
        return pending
    if any(not r.excerpt.strip() or not re.fullmatch(r"https://[^/\s]+/[^\s]*",r.source_url or "") for r in rows):
        return pending
    if len({r.excerpt.strip() for r in rows})>1:
        return {**pending,"status":"conflict","answer":"同一适用范围的有效资料存在冲突，请核实后再使用。"}
    return {"status":"verified","answer":rows[0].excerpt,"sources":[
        {"id":r.id,"country":r.country,"school":r.school,"project":r.project,"intake":r.intake,
         "topic":r.topic,"scope":r.audience,"version":r.version,"url":r.source_url,
         "reviewed_on":str(r.reviewed_on),"valid_until":str(r.valid_until)} for r in rows]}


def from_text(db,text,countries,schools):
    topic=topic_for(text)
    if not topic:
        return None
    regions=set(countries)|{s.country for s in schools}
    country=next(iter(regions)) if len(regions)==1 else None
    school=schools[0].name if len(schools)==1 else None
    project=re.search(r"项目[：:]([^，,。\s]+)",text)
    intake=re.search(r"20\d\d年?[春秋夏冬]季?",text)
    if (len(schools) > 1 or len(set(re.findall(r"20\d\d年?[春秋夏冬]季?", text))) > 1
            or len(re.findall(r"项目[：:]", text)) > 1):
        return search(db, country=None, topic=topic)
    if not country or (not school and re.search("学院|大学|院校",text)) or (
            topic!="项目" and "项目" in text and not project):
        return search(db,country=None,topic=topic)
    return search(db,country=country,school=school,topic=topic,
                  project=project.group(1) if project else None,intake=intake.group() if intake else None)


def guide_reviews(db, guides):
    """按指南编号、国家、有效版本和原文核实来源，不把更新日期当作复核日期。"""
    topics = {f"guide:{g.id}" for g in guides}
    if not topics:
        return {}
    today = date.today()
    grouped = {}
    rows = db.scalars(select(Evidence).where(
        Evidence.topic.in_(topics), Evidence.school.is_(None), Evidence.project.is_(None),
        Evidence.intake.is_(None), Evidence.reviewed_on <= today,
    ).order_by(Evidence.version.desc(), Evidence.id.desc()))
    for row in rows:
        grouped.setdefault((row.topic, row.country), []).append(row)
    reviews = {}
    for guide in guides:
        candidates = grouped.get((f"guide:{guide.id}", guide.country), [])
        result = _resolve(candidates, {"status": "pending_review", "sources": []}, today)
        if result["status"] == "verified" and result["answer"].strip() != guide.content.strip():
            continue
        reviews[guide.id] = result
    return reviews
