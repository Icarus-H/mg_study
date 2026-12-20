"""按会话草稿收集办理字段，统一 Dify 和本地追问。参数仍须经过业务模型校验。"""

import re
from datetime import datetime

TYPES = {"病假": "sick", "事假": "personal", "紧急": "emergency"}
TIME = re.compile(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d)?")
LABELS = {
    "id": "编号",
    "leave_type": "请假类型",
    "start_time": "开始时间",
    "end_time": "结束时间",
    "reason": "事由",
    "cancel_reason": "撤销原因",
    "status": "处理结果",
    "approval_comment": "审批意见",
    "ticket_type": "反馈类型",
    "content": "内容",
    "title": "标题",
    "solution": "方案",
    "satisfaction": "满意度",
    "course_name": "课程",
    "semester": "学期",
    "score": "分数",
    "remark": "备注",
    "attachment_url": "附件",
    "attachment_urls": "附件",
    "student_id": "学生编号",
}


def intent(text):
    if "请假" in text and re.search("通过|同意|批准|驳回|拒绝", text):
        return "leave_preview"
    if re.search("撤销请假|撤回请假|取消请假|请假.*撤销", text):
        return "leave_cancel"
    if "销假" in text:
        return "leave_return"
    if re.search("工单|投诉", text) and re.search(
        "接单|受理工单|处理工单 #|解决|回填|结案|跟进工单", text
    ):
        return "feedback_update"
    if re.search("补充工单|补充投诉", text):
        return "feedback_supplement"
    if "评价工单" in text:
        return "feedback_rate"
    if re.search("查询|查看|记录|状态|进展|我的|进度|待审|怎么|如何|流程", text):
        return None
    if re.search("病假|事假|紧急请假|请假|请.{1,5}天假", text) and not re.search(
        "工单|成绩|投诉", text
    ):
        return "leave_create"
    if re.search("反馈|投诉|提交建议", text) and not re.search("工单|成绩|请假", text):
        return "feedback_create"


def collect(action, p, text):
    if action == "leave_create":
        for label, value in TYPES.items():
            if label in text:
                p["leave_type"] = value
        times = TIME.findall(text)
        if len(times) > 1:
            p.pop("start_time", None)
        for value in times[:2]:
            try:
                stamp = datetime.fromisoformat(value)
            except ValueError:
                return "请检查日期，格式如 2027-03-01 09:00。"
            p["end_time" if "start_time" in p else "start_time"] = stamp.isoformat()
        reason = re.search(r"(?:事由|原因|因为)[是为：:\s]*(.+)", text)
        if reason:
            p["reason"] = reason[1]
        elif times:
            tail = text.split(times[-1])[-1].strip("，, 。")
            if tail and not re.search("请假|病假|事假|紧急|到|至", tail):
                p["reason"] = tail
        elif p and not re.search("请假|病假|事假|紧急|时间", text):
            p["reason"] = text
        if "leave_type" not in p:
            return "请问要请病假、事假还是紧急请假？"
        for key, label in (("start_time", "开始"), ("end_time", "结束")):
            if key not in p:
                return f"请提供{label}时间，例如 2027-03-01 09:00。也可一次发送起止时间和事由。"
        if p["end_time"] <= p["start_time"]:
            del p["end_time"]
            return "结束时间须晚于开始时间，请重新填写结束时间。"
        if not p.get("reason"):
            return "请简要说明请假事由。"
        return
    if action == "feedback_create":
        if "ticket_type" not in p:
            p["ticket_type"] = "suggestion" if "建议" in text else "complaint"
            text = re.sub(
                r"^(?:我想|我要|我想要|我)?(?:提交|发起)?(?:反馈与投诉|反馈|投诉|建议)(?:一下)?[：:,，\s]*",
                "",
                text,
            )
        if not text:
            return "请描述需要反馈的问题或建议。"
        p["content"] = text
        return
    if action == "leave_preview":
        p.setdefault(
            "status", "rejected" if re.search("拒绝|驳回", text) else "approved"
        )
    if action == "feedback_update":
        if "结案" in text:
            p["status"] = "closed"
        elif re.search("解决|回填", text):
            p["status"] = "resolved"
        else:
            p.setdefault("status", "processing")
    if not p.get("id"):
        match = re.search(r"(?:#|编号为?)?\s*(\d{1,18})", text)
        if not match or not int(match[1]):
            return "请提供要办理的单号，例如 #6。"
        p["id"] = int(match[1])
        text = text[match.end() :].strip(" ：:，,")
        if text in ("的请假", "请假", "工单"):
            text = ""
    if action == "leave_preview" and p["status"] == "rejected":
        if not text:
            return "请填写驳回意见。"
        p["approval_comment"] = text
    if action == "feedback_update" and p["status"] == "resolved":
        if not text:
            return "请提供处理方案。"
        p["solution"] = text
    if action == "feedback_supplement":
        if not text:
            return "请填写补充内容。"
        p["content"] = text
    if action == "feedback_rate":
        if not re.fullmatch("[1-5]星?", text):
            return "请给出 1 到 5 星的评价。"
        p["satisfaction"] = int(text[0])
