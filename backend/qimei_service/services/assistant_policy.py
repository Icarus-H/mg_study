"""助手的离线入口、公开问法与地区资源。禁止用目的地推断当前位置。

说明：本白名单仍是普通调用的出网边界；隐私策略批准后，clients.deepseek_chat 的
显式 trusted_context/private_query 受控路径可在 QIMEI_MEMORY_EXTERNAL_ENABLED=true 时
发送二次脱敏、限长的记忆上下文与兜底问题（见 clients.py 与安全说明文档）。
"""
import re
from datetime import date

# 默认只把已知的公共问法发给模型；受控路径需显式参数，且不改变本白名单本身。
PUBLIC_PROMPTS = {
    "如何提高学习效率": "请列出三条通用的学习时间管理建议。",
    "如何背单词": "请列出三条通用的单词记忆方法。",
    "如何做笔记": "请介绍通用的课堂笔记方法。",
    "什么是光合作用": "请简短解释光合作用。",
    "德国申请需要准备什么材料": "请介绍德国留学常见材料的类别，不给出个人结论或具体院校要求。",
}


def public_prompt(text):
    return PUBLIC_PROMPTS.get(str(text).strip(" 。！？?"))


# 仅明确地名可选。有效期是本地复核窗口。
RESOURCES = {
    "德国": ("112", "https://europa.eu/youreurope/citizens/travel/security-and-emergencies/emergency/index_en.htm"),
    "新加坡": ("995", "https://www.scdf.gov.sg/home/about-scdf/emergency-medical-services"),
    "中国大陆": ("120", "https://www.nhc.gov.cn/wjw/c100221/202201/26ea3c97e82d466f9aa2b4a9901ae187/files/cd0981051e7a43c393a64abac3e7fe14.pdf"),
}
REGIONS = {"德国": "德国", "柏林": "德国", "新加坡": "新加坡", "中国大陆": "中国大陆", "北京": "中国大陆", "上海": "中国大陆"}


def emergency(text, *, current=None):
    choices = {region for name, region in REGIONS.items() if name in text}
    region = next(iter(choices)) if len(choices) == 1 else None
    if re.search("计划去|准备去|不在|将去|回国后|目的地|打算去|以前在", text):
        region = None
    until = date(2027, 6, 18)
    if not region or (current or date.today()) > until:
        return {"name": "当地紧急服务", "desc": "如有即时危险，请立即联系当地紧急服务或请身边的人协助。请说明你当前的所在地，以便核对号码。",
                "choices": list(RESOURCES)}
    phone, url = RESOURCES[region]
    return {"name": "医疗急救", "region": region, "phone": phone, "source": url,
            "reviewed": "2026-12-18", "review_by": until.isoformat(),
            "desc": f"如在{region}需要紧急医疗救助，请拨打 {phone}，不要等待在线回复。"}


def no_memory(text):
    """明确的本轮隐私要求，同时约束记忆整理与外部模型。"""
    return bool(re.search(
        r"(?:别|不要|不用|不许|不准|禁止|无需)(?:帮我|给我|再|长期)?(?:记住|记下|记入|记录|保存|存入|记[，。！,\s]|记$)"
        r"|(?:仅限|只在)(?:这次|本次|当前|本轮)(?:对话|会话)"
        r"|\b(?:do not|don't|don’t) (?:save|remember|store)\b|\bnicht (?:speichern|merken)\b"
        r"|覚えないで|保存しないで", text or "", re.I))


def local_only(text):
    """受控业务、危机与健康信息只留在本地。"""
    return restricted_dialogue(text) or bool(re.search(
        r"过敏|诊断|病史|用药|生病|看病|就医|急诊|医疗|医院|求助.*(?:收到|送到|送达)|allerg", text, re.I))


def third_party_record(text):
    return bool(re.search(r"(?:其他同学|同学|室友|朋友|他人|别人|舍友).{0,6}"
                          r"(?:申请进度|文书进度|签证进度|成绩|分数|账单|缴费记录|绩点)", text))


def support_status(text):
    return bool(re.search(r"(求助|转接|转人工|老师|人工请求).{0,15}(送到|送达|收到|接单|接手|有人处理)", text))


def admission_promise(text):
    return bool(re.search(r"(保证|确保|保底|一定|肯定|百分之百|100%).{0,5}(录取|拿到offer|通过签证)"
                          r"|保录取|签证.{0,5}(?:肯定|保证|一定).{0,3}过", text, re.I))


def project_request(text):
    return bool(re.search(r"(?:硕士|博士|本科|升学|学历).{0,16}项目|项目.{0,10}(?:博士|硕士|升学)", text))


def restricted_dialogue(text):
    return bool(no_memory(text) or urgent(text) or re.search(
        r"自杀|轻生|自伤|自残|想死|不想活|伤害自己|抑郁|焦虑|心理咨询|"
        r"账单|付款|缴费|退费|退款|支付|合同|授权|验证码|银行卡|密码|护照|身份证|"
        r"申请进度|我的成绩|成绩单|录取结果|我的申请|报考登记|确认提交|确认设置|投诉|"
        r"refund|payment|invoice|suicid|self.harm|password|passport|"
        r"\b(?:my (?:grades?|marks?|scores?|bills?|tuition|application|offer|contract|fees?)|"
        r"application status|exam registration|account balance|verification code)\b|"
        r"\b(?:meine? (?:noten?|bewerbung|rechnung|gebühren|prüfung)|bewerbungsstatus|"
        r"zahlungsstatus|passwort|prüfungsanmeldung|rückerstattung)\b|"
        r"成績|出願状況|申請状況|合否|支払い|請求書|返金|受験申込|パスワード|認証コード", text, re.I))


def peer_emergency(text: str) -> bool:
    """转述同伴危机需要求助指引，不应直接推定为提问者本人遇险。"""
    return bool(re.search(
        r"(?:朋友|室友|同学|舍友|同事|家人|他|她)(?:说|告诉我|发消息说|表示|想|要|在)"
        r"[^。！？\n]{0,32}(?:自杀|轻生|伤害自己|自残|不想活|想死)", text
    ))


def declines_handover(text: str) -> bool:
    return bool(re.search(
        r"(?:不想|不需要|不必|不用|不要|无需|别|不打算|拒绝|不)"
        r"(?:再|请|帮我|给我|替我|麻烦|去|让|找|转接|接通){0,3}"
        r"(?:转人工|人工服务|人工客服|找人工|(?:找|通知|联系)(?:老师|班主任|顾问))", text
    ))


def refuses_promotions(clauses: set[str]) -> bool:
    # 仅接受明确拒收的指令，咨询办理方式、转述和询问条件不能修改授权。
    return any(re.fullmatch(
        r"(?:我|请)?(?:不想|不愿|不要|不需要|不用|别|拒绝)(?:再)?"
        r"(?:收到|接收|给我发|给我推送|向我推送)?(?:任何|这些|此类|相关)?"
        r"(?:课程推荐|升学推荐|课程推广|升学推广|营销信息|营销消息|营销联系)(?:了|啦)?", c
    ) for c in clauses)


def urgent(text):
    return bool(re.search(r"急救|紧急求助|紧急电话|救护车|生命危险|遇到危险|救命|emergency|ambulance", text, re.I))


def personal_clauses(text):
    for clause in re.split(r"[。！？，,；;!?]|但是|不过|可我|但我", text):
        if re.search(r"(同学|朋友|舍友|室友|同事|家人|他|她)(说|问|想|要|在|让我|打算|告诉我|发消息说|表示)|有人说|转述|假如|假设", clause):
            continue
        yield clause


def business_request(text, keywords):
    for clause in personal_clauses(text):
        if not any(word in clause for word in keywords):
            continue
        if re.search(r"流程|如何|政策|多久|条件|咨询|了解|规则|怎么|会不会|可以吗|能否|可否|如果|假如|是否|是什么意思|能.*吗", clause):
            continue
        if re.search(r"不想(?:要)?退|不要退|不退|不申请|不是|不需要|没有|不用|没打算|取消退|先不要|不打算|并未|不会退|不考虑", clause):
            continue
        if re.search(r"我要|我想|我决定|确定|申请|办理|打算|请帮|想退|要求|不想学了|不读了|不学了|交不起|家里|破产|家庭变故|负债|还不上|断了收入", clause):
            return True
    return False


def risk_text(text):
    return "，".join(re.sub(r"(没有|不会|不打算|不想|并未|没想过|不是想)(自杀|自残|伤害自己|轻生)", "", item)
                     for item in personal_clauses(text))
