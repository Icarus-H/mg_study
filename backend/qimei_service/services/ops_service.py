"""后台管理中心：情绪知识库、推送内容库、转接记录、家长授权等运营能力。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from clients import audit_write_or_raise, notify_send
from deps import AuthUser, can_confirm_documents, guardian_scopes, guardian_state, is_guardian_account
from exceptions import ApiError
from models import (
    EmotionKnowledge,
    OverseasPromoVideo,
    OverseasSchoolKnowledge,
    OverseasStudyPolicy,
    StudentGuardianAuthorization,
    StudentHumanHandover,
    StudentInfo,
    StudentLifeInterest,
    StudentNotifyOutbox,
    SysUser,
    WellbeingContent,
)
from services import life_service, psych_service
from utils import now

WELLBEING_TYPES = ("greeting", "meme", "video", "encouragement")
WELLBEING_TYPE_LABELS = {
    "greeting": "问候语",
    "meme": "网络热梗",
    "video": "国家宣传视频",
    "encouragement": "鼓励语",
}


# ============================================================
# 默认种子数据
# ============================================================
DEFAULT_WELLBEING_CONTENT: list[dict[str, Any]] = [
    {
        "content_type": "greeting",
        "title": "元气早安",
        "content": "早上好呀～新的一天也要元气满满，记得吃早餐，路上注意安全。",
        "tags": ["morning"],
    },
    {
        "content_type": "greeting",
        "title": "工作日问候",
        "content": "今天是元气满满的一天，愿你学习顺利、心情在线，有需要随时来找我聊～",
        "tags": ["weekday"],
    },
    {
        "content_type": "meme",
        "title": "尊嘟假嘟",
        "content": "尊嘟假嘟？尊嘟希望你今天顺顺利利、开开心心～",
        "tags": ["网络热梗"],
    },
    {
        "content_type": "meme",
        "title": "情绪稳定+1",
        "content": "你是懂自我调节的，情绪稳定值 +1。慢慢来，一切都会好起来的。",
        "tags": ["网络热梗", "安慰"],
    },
    {
        "content_type": "meme",
        "title": "小场面",
        "content": "小场面，稳住，我们能赢！先把今天最重要的一件事做好就够了。",
        "tags": ["网络热梗", "鼓励"],
    },
    {
        "content_type": "encouragement",
        "title": "你本来就很好",
        "content": "生活不易，但你已经很棒了，别忘记给自己一点肯定。",
        "tags": ["鼓励"],
    },
    {
        "content_type": "video",
        "country": "新加坡",
        "title": "新加坡留学宣传短片",
        "content": "花园城市、多元文化与优质教育，一起看看新加坡的留学生活。",
        "media_url": "https://www.youtube.com/results?search_query=study+in+singapore+international+student",
        "tags": ["新加坡", "宣传视频"],
    },
    {
        "content_type": "video",
        "country": "德国",
        "title": "德国留学宣传短片",
        "content": "工业强国、公立大学与严谨学术，一起了解德国留学的魅力。",
        "media_url": "https://www.youtube.com/results?search_query=study+in+germany+international+student",
        "tags": ["德国", "宣传视频"],
    },
    {
        "content_type": "video",
        "country": "英国",
        "title": "英国留学宣传短片",
        "content": "历史底蕴与顶尖高校，感受英国留学的独特氛围。",
        "media_url": "https://www.youtube.com/results?search_query=study+in+uk+international+student",
        "tags": ["英国", "宣传视频"],
    },
    {
        "content_type": "video",
        "country": "美国",
        "title": "美国留学宣传短片",
        "content": "多元院校与丰富科研资源，一起看看美国留学生活。",
        "media_url": "https://www.youtube.com/results?search_query=study+in+usa+international+student",
        "tags": ["美国", "宣传视频"],
    },
    {
        "content_type": "video",
        "country": "澳大利亚",
        "title": "澳大利亚留学宣传短片",
        "content": "阳光海岸与优质教育，了解澳大利亚留学体验。",
        "media_url": "https://www.youtube.com/results?search_query=study+in+australia+international+student",
        "tags": ["澳大利亚", "宣传视频"],
    },
]

DEFAULT_POLICIES: list[dict[str, Any]] = [
    {
        "country": "新加坡",
        "title": "新加坡留学升学政策（2+2 / 0.5+2+1 / 工签路径）",
        "summary": "适合高中毕业/本科在读/专科生的多路径升学方案，毕业可申请工作准证并衔接永久居民路径。",
        "content": (
            "1. 升学路径：高中毕业可通过私立院校 2+2 本科，本科在读可考虑 0.5+2+1 硕博连读，专科可走 6+6 专升本/升硕路径；\n"
            "2. 学生准证（STP）：需学校录取信与资金证明，入境后按 ICA 要求办理；\n"
            "3. 毕业生工作路径：完成学业后可申请 EP/S Pass 工作准证，满足居住与纳税条件后可进一步申请永久居民（PR）；\n"
            "4. 申请节点：建议开学前 3-6 个月准备语言成绩与材料，具体以院校官网为准。"
        ),
        "target_audience": "高中毕业、本科在读、专科生、计划升硕/申研学生",
        "discount_policy": life_service.DEFAULT_DISCOUNT_POLICY,
    },
    {
        "country": "德国",
        "title": "德国留学升学与签证政策",
        "summary": "公立大学免学费、APS 审核、DSH/TestDaF 语言路径与毕业后找工作签证。",
        "content": (
            "1. 学历审核：中国学生通常需先通过 APS 审核并参加审核面谈；\n"
            "2. 语言要求：德语授课需 DSH-2/TestDaF 4×4，英语授课需雅思/托福达标；\n"
            "3. 申请路径：预科/本科/硕士，公立大学免学费，仅收学期注册费；\n"
            "4. 毕业后：可申请 18 个月找工作签证，找到工作后可转工作居留。"
        ),
        "target_audience": "本科生、计划读研/读博、理工科学生、计划移民德国学生",
        "discount_policy": life_service.DEFAULT_DISCOUNT_POLICY,
    },
    {
        "country": "英国",
        "title": "英国留学升学与 PSW 政策",
        "summary": "一年制硕士、预科衔接与毕业生签证（PSW），院校与专业选择丰富。",
        "content": (
            "1. 学制：本科通常 3 年、硕士 1 年，预科可衔接本科/硕士；\n"
            "2. 申请：重视学术成绩、语言成绩与文书，部分专业需作品集/面试；\n"
            "3. 毕业生签证：完成学位可申请 PSW（Graduate Route）留英工作；\n"
            "4. 签证资金：需准备学费+生活费资金证明并满足存款时长要求。"
        ),
        "target_audience": "本科生、专科生、计划一年制硕士学生",
        "discount_policy": life_service.DEFAULT_DISCOUNT_POLICY,
    },
    {
        "country": "美国",
        "title": "美国留学升学与 OPT 政策",
        "summary": "四年制本科与硕士项目、OPT 实习工作许可、丰富的科研与奖学金机会。",
        "content": (
            "1. 院校类型：社区学院、四年制本科、硕士/博士，转学路径灵活；\n"
            "2. 申请要素：GPA、语言、GRE/GMAT（部分项目）、文书与推荐信；\n"
            "3. 工作路径：STEM 专业可申请 OPT 延长，毕业前可参加 CPT 实习；\n"
            "4. 签证：需 I-20 与资金证明，面签准备学习计划与资金来源说明。"
        ),
        "target_audience": "高中生、本科生、计划申研/转学学生",
        "discount_policy": life_service.DEFAULT_DISCOUNT_POLICY,
    },
    {
        "country": "澳大利亚",
        "title": "澳大利亚留学升学与工签政策",
        "summary": "QS 排名院校、预科/文凭衔接、毕业后工作签证与移民打分路径。",
        "content": (
            "1. 升学路径：预科/文凭课程衔接本科，硕士接受跨专业申请；\n"
            "2. 申请：看重均分与语言成绩，部分专业需背景或作品集；\n"
            "3. 毕业后：可申请临时毕业生签证（485）留澳工作；\n"
            "4. 移民：技术移民按职业清单与打分制评估，留学专业选择需提前规划。"
        ),
        "target_audience": "高中生、本科生、有移民/工签规划学生",
        "discount_policy": life_service.DEFAULT_DISCOUNT_POLICY,
    },
]

DEFAULT_VIDEOS: list[dict[str, Any]] = [
    {
        "country": "新加坡",
        "title": "新加坡留学宣传短片",
        "video_url": "https://www.youtube.com/results?search_query=study+in+singapore+international+student",
        "description": "花园城市、多元文化与优质教育，一起看看新加坡的留学生活。",
    },
    {
        "country": "德国",
        "title": "德国留学宣传短片",
        "video_url": "https://www.youtube.com/results?search_query=study+in+germany+international+student",
        "description": "工业强国、公立大学与严谨学术，一起了解德国留学的魅力。",
    },
    {
        "country": "英国",
        "title": "英国留学宣传短片",
        "video_url": "https://www.youtube.com/results?search_query=study+in+uk+international+student",
        "description": "历史底蕴与顶尖高校，感受英国留学的独特氛围。",
    },
    {
        "country": "美国",
        "title": "美国留学宣传短片",
        "video_url": "https://www.youtube.com/results?search_query=study+in+usa+international+student",
        "description": "多元院校与丰富科研资源，一起看看美国留学生活。",
    },
    {
        "country": "澳大利亚",
        "title": "澳大利亚留学宣传短片",
        "video_url": "https://www.youtube.com/results?search_query=study+in+australia+international+student",
        "description": "阳光海岸与优质教育，了解澳大利亚留学体验。",
    },
]


DEFAULT_SCHOOLS: list[dict[str, Any]] = [
    {
        "name": "新加坡国立大学",
        "country": "新加坡",
        "city": "新加坡",
        "keywords": "NUS,National University of Singapore,新国大,国大",
        "summary": "新加坡顶尖公立研究型大学，工程、商科、计算机等学科位居世界前列。",
        "content": "新加坡国立大学（NUS）是新加坡历史最悠久的公立大学之一，提供本科、硕士和博士项目。申请本科通常参考高考/国际课程成绩与语言成绩，硕士看重院校背景、均分与语言成绩；热门项目竞争激烈，建议尽早准备并关注各学院官网截止日期。",
    },
    {
        "name": "南洋理工大学",
        "country": "新加坡",
        "city": "新加坡",
        "keywords": "NTU,Nanyang Technological University,南大",
        "summary": "新加坡公立研究型大学，工科、传媒、商科与材料科学优势明显。",
        "content": "南洋理工大学（NTU）是新加坡知名的公立研究型大学，校园设施完善。本科与硕士项目均有较多英文授课方向，申请需关注语言要求和专业先修课程；部分专业有面试或作品集要求。",
    },
    {
        "name": "新加坡管理大学",
        "country": "新加坡",
        "city": "新加坡",
        "keywords": "SMU,Singapore Management University,新大",
        "summary": "新加坡商科与社科见长的公立大学，小班研讨式教学特色突出。",
        "content": "新加坡管理大学（SMU）采用美式研讨教学，商科、会计、经济、信息系统等方向较强。申请时重视语言成绩与个人陈述，部分项目需要面试或 GMAT/GRE。",
    },
    {
        "name": "慕尼黑工业大学",
        "country": "德国",
        "city": "慕尼黑",
        "keywords": "TUM,Technical University of Munich,慕尼黑工大",
        "summary": "德国理工科顶尖高校，机械、电气、计算机、材料等专业实力雄厚。",
        "content": "慕尼黑工业大学（TUM）是德国TU9联盟成员，本科与硕士课程以德语和英语授课为主。申请需注意 APS 审核、语言要求与专业匹配度；部分英语授课硕士要求 GRE。",
    },
    {
        "name": "慕尼黑大学",
        "country": "德国",
        "city": "慕尼黑",
        "keywords": "LMU,Ludwig Maximilian University of Munich,LMU Munich,慕尼黑大学",
        "summary": "德国历史悠久的综合性大学，人文社科、医学与自然科学见长。",
        "content": "慕尼黑大学（LMU）开设覆盖文理工医的广泛学科，部分专业对德语要求较高。国际学生申请通常需 APS 审核、语言成绩及学历材料公证。",
    },
    {
        "name": "亚琛工业大学",
        "country": "德国",
        "city": "亚琛",
        "keywords": "RWTH,RWTH Aachen,亚琛工大",
        "summary": "德国TU9理工强校，机械、电子、能源与计算机类专业名气大。",
        "content": "亚琛工业大学（RWTH Aachen）以工程与自然科学见长，硕士项目竞争较激烈。申请需关注课程匹配、语言成绩以及 APS 审核安排。",
    },
    {
        "name": "曼彻斯特大学",
        "country": "英国",
        "city": "曼彻斯特",
        "keywords": "曼大,University of Manchester,UoM",
        "summary": "英国罗素集团成员，商科、工程、材料与社会科学办学规模大。",
        "content": "曼彻斯特大学是英国著名的综合性研究型大学，拥有丰富的本硕项目。申请通常关注院校名单、均分与雅思/托福成绩，热门专业建议提前一年准备。",
    },
    {
        "name": "伦敦大学学院",
        "country": "英国",
        "city": "伦敦",
        "keywords": "UCL,University College London,伦敦大学学院",
        "summary": "英国G5名校之一，建筑、教育、医学、计算机等学科位居世界前列。",
        "content": "伦敦大学学院（UCL）位于伦敦市中心，学科覆盖全面。申请需注意院校背景要求、均分与语言成绩，部分专业要求作品集或额外考试。",
    },
    {
        "name": "爱丁堡大学",
        "country": "英国",
        "city": "爱丁堡",
        "keywords": "爱大,University of Edinburgh",
        "summary": "英国老牌研究型大学，人文社科、信息学、兽医学与医学优势突出。",
        "content": "爱丁堡大学（University of Edinburgh）是罗素集团成员，提供多种本硕课程。申请一般需要学历证明、语言成绩与个人陈述，部分专业竞争非常激烈。",
    },
    {
        "name": "哥伦比亚大学",
        "country": "美国",
        "city": "纽约",
        "keywords": "Columbia,Columbia University,哥大",
        "summary": "美国常春藤盟校，新闻、商科、法学、工程与国际关系实力强。",
        "content": "哥伦比亚大学（Columbia University）位于纽约，研究生项目较多。申请需准备成绩单、语言成绩、GRE/GMAT（视项目而定）、推荐信与文书；不同学院要求差异较大。",
    },
    {
        "name": "纽约大学",
        "country": "美国",
        "city": "纽约",
        "keywords": "NYU,New York University,纽大",
        "summary": "美国大型私立研究型大学，商科、艺术、计算机与传媒专业知名。",
        "content": "纽约大学（NYU）校区分布在纽约及海外，专业选择广泛。申请需根据学院准备相应文书、作品集或标化成绩，部分项目有面试环节。",
    },
    {
        "name": "加州大学伯克利分校",
        "country": "美国",
        "city": "伯克利",
        "keywords": "UC Berkeley,Berkeley,伯克利,加州伯克利",
        "summary": "美国顶尖公立研究型大学，计算机、工程、理科与经济学科实力极强。",
        "content": "加州大学伯克利分校（UC Berkeley）以科研和学术声誉闻名。国际学生申请本科与研究生项目要求较高，需关注标化、语言、先修课程与截止日期。",
    },
    {
        "name": "墨尔本大学",
        "country": "澳大利亚",
        "city": "墨尔本",
        "keywords": "墨大,University of Melbourne,UniMelb",
        "summary": "澳大利亚顶尖研究型大学，商科、医学、法学与工程专业口碑好。",
        "content": "墨尔本大学（University of Melbourne）采用墨尔本模式，本科与研究生培养衔接灵活。申请需关注院校背景、均分与语言成绩，部分硕士专业有专业背景要求。",
    },
    {
        "name": "悉尼大学",
        "country": "澳大利亚",
        "city": "悉尼",
        "keywords": "悉大,University of Sydney,USYD",
        "summary": "澳大利亚历史悠久的公立大学，商科、法学、医学与工程方向知名。",
        "content": "悉尼大学（University of Sydney）是澳大利亚Group of Eight成员，提供广泛的本科与授课型硕士项目。申请需准备成绩单、语言成绩及专业所需材料。",
    },
    {
        "name": "新南威尔士大学",
        "country": "澳大利亚",
        "city": "悉尼",
        "keywords": "UNSW,新大,University of New South Wales",
        "summary": "澳大利亚高校，工程、商科、太阳能与计算机等专业实力突出。",
        "content": "新南威尔士大学（UNSW Sydney）以工程和商科见长，课程设置注重实践。申请需关注院校名单、均分与语言要求，部分专业有先修课要求。",
    },
    {
        "name": "多伦多大学",
        "country": "加拿大",
        "city": "多伦多",
        "keywords": "多大,UofT,University of Toronto",
        "summary": "加拿大顶尖研究型大学，医学、计算机、商科与工程学科实力强。",
        "content": "多伦多大学（University of Toronto）拥有三个校区，科研实力雄厚。国际学生申请需准备成绩单、语言成绩及文书，热门专业截止较早。",
    },
    {
        "name": "英属哥伦比亚大学",
        "country": "加拿大",
        "city": "温哥华",
        "keywords": "UBC,University of British Columbia,哥伦比亚大学",
        "summary": "加拿大西海岸知名研究型大学，商科、工程、林业与健康科学优势明显。",
        "content": "英属哥伦比亚大学（UBC）位于温哥华，校园环境优越。申请需注意高中/本科成绩、语言要求与个人陈述，部分专业有作品集或面试。",
    },
]


def seed_defaults(db: Session) -> dict[str, Any]:
    created: dict[str, int] = {}
    created["emotion_kb"] = psych_service.seed_emotion_knowledge(db)

    if (db.scalar(select(func.count()).select_from(WellbeingContent)) or 0) == 0:
        for item in DEFAULT_WELLBEING_CONTENT:
            db.add(
                WellbeingContent(
                    content_type=item["content_type"],
                    country=item.get("country"),
                    title=item["title"],
                    content=item.get("content"),
                    media_url=item.get("media_url"),
                    tags=item.get("tags"),
                    source="builtin",
                    status=1,
                )
            )
        created["wellbeing_content"] = len(DEFAULT_WELLBEING_CONTENT)

    if (db.scalar(select(func.count()).select_from(OverseasStudyPolicy)) or 0) == 0:
        for item in DEFAULT_POLICIES:
            db.add(
                OverseasStudyPolicy(
                    country=item["country"],
                    title=item["title"],
                    summary=item.get("summary"),
                    content=item["content"],
                    target_audience=item.get("target_audience"),
                    discount_policy=item.get("discount_policy"),
                    status=1,
                )
            )
        created["policies"] = len(DEFAULT_POLICIES)

    if (db.scalar(select(func.count()).select_from(OverseasPromoVideo)) or 0) == 0:
        for item in DEFAULT_VIDEOS:
            db.add(
                OverseasPromoVideo(
                    country=item["country"],
                    title=item["title"],
                    video_url=item["video_url"],
                    description=item.get("description"),
                    status=1,
                )
            )
        created["promo_videos"] = len(DEFAULT_VIDEOS)

    if (db.scalar(select(func.count()).select_from(OverseasSchoolKnowledge)) or 0) == 0:
        for item in DEFAULT_SCHOOLS:
            db.add(
                OverseasSchoolKnowledge(
                    name=item["name"],
                    country=item["country"],
                    city=item.get("city"),
                    summary=item.get("summary"),
                    content=item["content"],
                    keywords=item.get("keywords"),
                    status=1,
                )
            )
        created["schools"] = len(DEFAULT_SCHOOLS)

    if created and any(v for k, v in created.items() if k != "emotion_kb"):
        db.commit()
    return created


# ============================================================
# 情绪知识库后台管理
# ============================================================
def kb_to_dict(row: EmotionKnowledge) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "emotion_tag": row.emotion_tag,
        "category": row.category,
        "degree": row.degree,
        "severity": row.severity,
        "keywords": row.keywords or [],
        "description": row.description,
        "suggested_response": row.suggested_response,
        "source": row.source,
        "source_url": row.source_url,
        "is_crisis": bool(row.is_crisis),
        "status": bool(row.status),
    }


def list_kb(db: Session) -> list[dict[str, Any]]:
    rows = db.scalars(select(EmotionKnowledge).order_by(EmotionKnowledge.id)).all()
    return [kb_to_dict(r) for r in rows]


def create_kb(db: Session, user: AuthUser, data: dict[str, Any]) -> dict[str, Any]:
    code = str(data.get("code") or "").strip()
    tag = str(data.get("emotion_tag") or "").strip()
    if not code or not tag:
        raise ApiError("code 与 emotion_tag 不能为空", code=4001, http_status=400)
    if db.scalar(select(EmotionKnowledge).where(EmotionKnowledge.code == code)):
        raise ApiError("code 已存在", code=4001, http_status=400)
    audit_write_or_raise(user.id, "emotion_knowledge", "EmotionKnowledge", {"code": code, "emotion_tag": tag})
    row = EmotionKnowledge(
        code=code,
        emotion_tag=tag,
        category=data.get("category"),
        degree=data.get("degree") or psych_service._degree_from_severity(int(data.get("severity") or 1)),
        severity=int(data.get("severity") or 1),
        keywords=data.get("keywords") or [],
        description=data.get("description"),
        suggested_response=data.get("suggested_response"),
        source=data.get("source"),
        source_url=data.get("source_url"),
        is_crisis=1 if data.get("is_crisis") else 0,
        status=1 if data.get("status", 1) else 0,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return kb_to_dict(row)


def update_kb(db: Session, user: AuthUser, kb_id: int, data: dict[str, Any]) -> dict[str, Any]:
    row = db.get(EmotionKnowledge, kb_id)
    if row is None:
        raise ApiError("知识条目不存在", code=4001, http_status=404)
    audit_write_or_raise(user.id, "emotion_knowledge", "EmotionKnowledge", {"kb_id": kb_id, "changes": list(data.keys())})
    for field in (
        "code", "emotion_tag", "category", "degree", "severity", "keywords",
        "description", "suggested_response", "source", "source_url",
    ):
        if data.get(field) is not None:
            setattr(row, field, data[field])
    if data.get("is_crisis") is not None:
        row.is_crisis = 1 if data["is_crisis"] else 0
    if data.get("status") is not None:
        row.status = 1 if data["status"] else 0
    db.add(row)
    db.commit()
    db.refresh(row)
    return kb_to_dict(row)


def delete_kb(db: Session, user: AuthUser, kb_id: int) -> dict[str, Any]:
    row = db.get(EmotionKnowledge, kb_id)
    if row is None:
        raise ApiError("知识条目不存在", code=4001, http_status=404)
    audit_write_or_raise(user.id, "emotion_knowledge", "EmotionKnowledge", {"kb_id": kb_id, "action": "disable"})
    row.status = 0
    db.add(row)
    db.commit()
    return {"id": row.id, "status": False}


# ============================================================
# 推送内容库（问候/热梗/视频/鼓励）
# ============================================================
def content_to_dict(row: WellbeingContent) -> dict[str, Any]:
    return {
        "id": row.id,
        "content_type": row.content_type,
        "content_type_label": WELLBEING_TYPE_LABELS.get(row.content_type, row.content_type),
        "country": row.country,
        "title": row.title,
        "content": row.content,
        "media_url": row.media_url,
        "tags": row.tags or [],
        "source": row.source,
        "status": bool(row.status),
    }


def list_content(db: Session, *, content_type: str | None = None) -> list[dict[str, Any]]:
    stmt = select(WellbeingContent).order_by(WellbeingContent.id.desc())
    if content_type:
        stmt = stmt.where(WellbeingContent.content_type == content_type)
    return [content_to_dict(r) for r in db.scalars(stmt).all()]


def create_content(db: Session, user: AuthUser, data: dict[str, Any]) -> dict[str, Any]:
    content_type = data.get("content_type")
    title = str(data.get("title") or "").strip()
    if content_type not in WELLBEING_TYPES or not title:
        raise ApiError("content_type 不合法或 title 为空", code=4001, http_status=400)
    audit_write_or_raise(user.id, "wellbeing_content", "WellbeingContent", {"title": title, "type": content_type})
    row = WellbeingContent(
        content_type=content_type,
        country=data.get("country"),
        title=title,
        content=data.get("content"),
        media_url=data.get("media_url"),
        tags=data.get("tags") or [],
        source=data.get("source") or "ops",
        status=1 if data.get("status", 1) else 0,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return content_to_dict(row)


def update_content(db: Session, user: AuthUser, content_id: int, data: dict[str, Any]) -> dict[str, Any]:
    row = db.get(WellbeingContent, content_id)
    if row is None:
        raise ApiError("内容不存在", code=4001, http_status=404)
    audit_write_or_raise(user.id, "wellbeing_content", "WellbeingContent", {"content_id": content_id, "changes": list(data.keys())})
    for field in ("content_type", "country", "title", "content", "media_url", "tags", "source"):
        if data.get(field) is not None:
            setattr(row, field, data[field])
    if data.get("status") is not None:
        row.status = 1 if data["status"] else 0
    db.add(row)
    db.commit()
    db.refresh(row)
    return content_to_dict(row)


def delete_content(db: Session, user: AuthUser, content_id: int) -> dict[str, Any]:
    row = db.get(WellbeingContent, content_id)
    if row is None:
        raise ApiError("内容不存在", code=4001, http_status=404)
    audit_write_or_raise(user.id, "wellbeing_content", "WellbeingContent", {"content_id": content_id, "action": "disable"})
    row.status = 0
    db.add(row)
    db.commit()
    return {"id": row.id, "status": False}


# ============================================================
# 家长/监护人授权（默认无权限，逐人授权）
# ============================================================
def guardian_to_dict(db: Session, row: StudentGuardianAuthorization) -> dict[str, Any]:
    student = db.get(StudentInfo, row.student_id)
    s_user = db.get(SysUser, student.user_id) if student else None
    guardian = db.get(SysUser, row.guardian_user_id)
    authorizer = db.get(SysUser, row.authorized_by) if row.authorized_by else None
    return {
        "id": row.id,
        "student_id": row.student_id,
        "student_name": s_user.real_name if s_user else "",
        "guardian_user_id": row.guardian_user_id,
        "guardian_username": guardian.username if guardian else "",
        "guardian_name": guardian.real_name if guardian else "",
        "relation": row.relation,
        "scope": row.scope,
        "visible_scopes": guardian_scopes(row),
        "can_confirm_documents": can_confirm_documents(row),
        "state": guardian_state(row),
        "status": row.status,
        "authorized_by": row.authorized_by,
        "authorized_by_name": authorizer.real_name if authorizer else None,
        "authorized_at": row.authorized_at.isoformat(sep=" ") if row.authorized_at else None,
        "expires_at": row.expires_at.isoformat(sep=" ") if row.expires_at else None,
        "create_time": row.create_time.isoformat(sep=" ") if row.create_time else None,
    }


def list_guardians(db: Session, *, student_id: int | None = None) -> list[dict[str, Any]]:
    stmt = select(StudentGuardianAuthorization).order_by(StudentGuardianAuthorization.id.desc())
    if student_id is not None:
        stmt = stmt.where(StudentGuardianAuthorization.student_id == student_id)
    return [guardian_to_dict(db, r) for r in db.scalars(stmt).all()]


def create_guardian(
    db: Session, user: AuthUser, data: dict[str, Any]
) -> dict[str, Any]:
    student_id = data.get("student_id")
    guardian_user_id = data.get("guardian_user_id")
    if not student_id or not guardian_user_id:
        raise ApiError("student_id 与 guardian_user_id 不能为空", code=4001, http_status=400)
    student = db.get(StudentInfo, int(student_id))
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    guardian = db.get(SysUser, int(guardian_user_id))
    if guardian is None:
        raise ApiError("监护人账号不存在", code=4001, http_status=404)
    if not is_guardian_account(db, guardian.id):
        raise ApiError("请先核对监护人账号", code=4001, http_status=400)
    exists = db.scalar(select(StudentGuardianAuthorization).where(
        StudentGuardianAuthorization.student_id == student.id,
        StudentGuardianAuthorization.guardian_user_id == guardian.id,
    ).order_by(StudentGuardianAuthorization.id.desc()).limit(1).with_for_update())
    if exists is not None and guardian_state(exists) not in ("expired", "revoked"):
        raise ApiError("该监护人已有生效授权", code=4001, http_status=400)
    expires_at = None
    if data.get("expires_at"):
        try:
            expires_at = datetime.fromisoformat(str(data["expires_at"]).replace("/", "-"))
        except ValueError:
            raise ApiError("授权到期时间格式有误", code=4001, http_status=400)
        if expires_at.tzinfo is not None or expires_at <= now():
            raise ApiError("请使用将来的本地到期时间", code=4001, http_status=400)
    audit_write_or_raise(
        user.id,
        "student_guardian_authorization",
        "StudentGuardianAuthorization",
        {"student_id": student.id, "guardian_user_id": guardian.id, "scope": "read"},
    )
    row = StudentGuardianAuthorization(
        student_id=student.id,
        guardian_user_id=guardian.id,
        relation=data.get("relation"),
        scope="read",
        status="active",
        authorized_by=user.id,
        authorized_at=now(),
        expires_at=expires_at,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    # 关联账号不会自动开放学生信息。
    notify_send(
        db,
        user_id=guardian.id,
        notification_type="guardian_authorized",
        title="监护关系已登记",
        content="请等待学生设置可查看的范围，文书会签需要单独授权。",
        target_url="/qimei/?view=guardian",
        channels=["system"],
        related_type="student_guardian_authorization",
        related_id=row.id,
    )
    db.commit()
    return guardian_to_dict(db, row)


def revoke_guardian(db: Session, user: AuthUser, auth_id: int) -> dict[str, Any]:
    row = db.get(StudentGuardianAuthorization, auth_id)
    if row is None:
        raise ApiError("授权记录不存在", code=4001, http_status=404)
    audit_write_or_raise(
        user.id,
        "student_guardian_authorization",
        "StudentGuardianAuthorization",
        {"auth_id": auth_id, "action": "revoke"},
    )
    from services.progress_service import reconcile_guardian_pending

    row.status = "revoked"
    row.scope = "read"
    db.flush()
    reconcile_guardian_pending(db, row.student_id)
    db.commit()
    db.refresh(row)
    return guardian_to_dict(db, row)


# ============================================================
# 后台总览
# ============================================================
def ops_overview(db: Session) -> dict[str, Any]:
    def _count(model):
        return int(db.scalar(select(func.count()).select_from(model)) or 0)

    return {
        "emotion_kb": _count(EmotionKnowledge),
        "wellbeing_content": _count(WellbeingContent),
        "policies": _count(OverseasStudyPolicy),
        "promo_videos": _count(OverseasPromoVideo),
        "handovers": _count(StudentHumanHandover),
        "pending_handovers": int(
            db.scalar(
                select(func.count()).select_from(StudentHumanHandover).where(
                    StudentHumanHandover.status == "pending"
                )
            )
            or 0
        ),
        "life_interests": _count(StudentLifeInterest),
        "guardian_auths": _count(StudentGuardianAuthorization),
        "outbox": _count(StudentNotifyOutbox),
    }
