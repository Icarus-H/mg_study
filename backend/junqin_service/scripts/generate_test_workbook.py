"""生成镁学 V1 公网入口索引及联调工作簿，默认不记录任何现场测试结论。"""

import argparse
import os
import re
import subprocess
from datetime import date
from ipaddress import ip_address
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

SERVICES = (
    ("junqin", "俊钦", "网关、鉴权、企微与综管"),
    ("zenan", "泽楠", "客户研判与写安全"),
    ("lvqing", "吕庆", "客服、知识库与模型"),
    ("wenhao", "文浩", "通知、待办、RAG 与质检"),
    ("junjie", "俊杰", "审计、日报、组织与报告"),
    ("qimei", "齐镁", "学业进度与心理关怀"),
)

WEB = (
    ("官网首页", "/", "跳转到官网门户"),
    ("官网门户", "/portal/", "游客咨询，学生登录后手动进入学生中心"),
    ("员工工作台", "/workbench/", "按员工权限显示菜单"),
    ("交互式架构全景", "/arch/", "切换拓扑、Dify 和业务链路"),
    ("网关健康检查", "/health", "逐项核对 data.upstreams 的六个值"),
    ("兼容旧入口", "/junqin_web/", "核对旧版页面及静态资源"),
)

WECHAT = (
    ("企微回调", "/api/junqin/wecom/callback", "在企微后台验证签名，直接浏览不能验收"),
    ("企微模式查询", "/api/junqin/wecom/mode", "核对当前接入方式"),
    ("企微 H5 桥接入口", "/wechat_app/h5/", "从企微打开，核对一次性票据换取会话"),
    ("微信模拟端", "/wechat_app/", "使用隔离测试账号"),
    ("公众号代理健康", "/proxy-health", "应返回 ok，仅检查代理"),
)

# 画布标识来自团队发布清单。分组按发布应用归属。
# fmt: off
APPS = (
    ("公共底座", "M0-04 操作审计与 AI 日志", "俊杰", "workflow", "d653a4bd-ae28-4644-908e-12e5b50f43ff"),
    ("公共底座", "M0-05 统一鉴权工具", "俊钦", "workflow", "9cb330af-513a-4bd0-8750-e2d536353897"),
    ("公共底座", "M0-05 前置鉴权与服务路由", "俊钦", "advanced-chat", "5f8291a9-73de-4d4e-bff0-26c219e23ec4"),
    ("公共底座", "M0-06 模型降级基类", "吕庆", "advanced-chat", "04eef97c-7b0e-4288-a011-1915e2043d14"),
    ("公共底座", "M0-08 通知中心", "文浩", "workflow", "bb67bff2-18bb-4b08-a0a6-fc977a5c52b6"),
    ("客服端", "M2-04 智能客服意图与知识问答", "吕庆", "advanced-chat", "aef67344-d313-4b30-8c4c-0cb962bcb9ef"),
    ("学生端", "M4-01 学生服务", "俊钦", "workflow", "a4a06680-9172-4cf4-86d5-0214c68b59ed"),
    ("学生端", "M4-03 投诉摘要与分类", "俊钦", "workflow", "0d649515-7654-41c8-bef7-8f481f247b98"),
    ("学生端", "M4 学生智能助手", "齐镁", "advanced-chat", "26673620-791e-49dc-9bbb-0eb32b42afde"),
    ("员工端", "M3-08 企业综管", "俊钦", "workflow", "9b7c3475-c068-490a-bd74-29febccacebd"),
    ("员工端", "M3-10 待办提醒调度", "文浩", "workflow", "26cd84ea-3543-4e0d-b4e0-4396d86a32a1"),
    ("员工端", "EX-02 客户画像抽取", "泽楠", "workflow", "65d69b77-3598-47a3-8332-dc78c066c726"),
)

# fmt: on

HEADERS = (
    "用例编号",
    "模块卡号",
    "测项分类",
    "功能名称",
    "入口或API",
    "涉及Dify与知识库",
    "前置条件",
    "测试步骤",
    "预期结果",
    "当前联调状态",
    "实测打勾",
    "备注",
)
PENDING = "待现场复核"
NEEDS = "需前置条件"
PASSED = "已联调通过"
NONE = "不涉及"


class Case(NamedTuple):
    card: str
    category: str
    name: str
    entry: str
    dify: str
    preconditions: str
    steps: str
    expected: str
    status: str = PENDING
    note: str = ""


def health_case(port, member):
    return Case(
        "M0",
        "服务健康",
        f"{port} 健康检查",
        "/health",
        NONE,
        f"{port} 与网关已启动",
        f"本机直查 {port} 的 /health，再打开网关健康页。核对 upstreams.{member}。",
        "服务返回 code=0，网关对应项为 true。",
    )


# fmt: off
E2E = [
    Case("M0-05/M2-04/M2-09", "官网与客服", "多意图咨询后报名", "/portal/", "[V1] M2-04、客服知识库",
         "8001、8003 与可报名场次就绪", "问学费并要求报名。核对项目事实，接续报名并确认，再查看报名记录。",
         "答复符合实库，保留副意图和浏览器上下文。8003 仅新增一条报名。"),
    Case("M0-05/M3-08", "身份升级", "签约后双通道激活", "/portal/", NONE,
         "两名潜客与签约员工", "工作台签约。分别用绑定码、学号加手机预览，确认后复查旧会话，手动进入学生中心。",
         "预览不写入。原账号升级为 student，旧会话失效，确认后留在官网。", NEEDS),
    Case("M4-01/M0-04/M0-08", "审批", "请假审核与通知", "/workbench/", "[V1] M0-04、M0-08 通知服务",
         "8001、8005、8004 真联调", "学生申请，教师预览再批准。核对 8005 审计、审批状态和学生收件记录。",
         "独立副模型放行并记录 ai_audit_log，事务提交后学生只收到一次通知。", NEEDS),
    Case("M4-01/M0-04", "写安全", "审计未放行", "/workbench/", "[V1] M0-04",
         "独立隔离库及拒绝样本", "预览审批后提交。对照 8005 驳回记录与 8001 请假状态，再查 8004。",
         "审计有迹可查，业务状态不变，无成功通知。", NEEDS),
    Case("M0-05/M4-01/M3-08", "企微分流", "同一助手服务两类身份", "/api/junqin/wecom/mode", "[V1] M0-05、M4-01、M3-08",
         "回调已验证，两种身份已绑定", "学生问请假进度，员工问待审批。核对回调、验签、路由工具与 H5 落点。",
         "两人分别进入学生和企业工具，H5 会话归属正确，学生看不到审批入口。", NEEDS),
    Case("M1/M3-12", "研判", "画像抽取与写前审计", "/api/zenan/profile/extract", "[V1] EX-02、M0-04",
         "8002、审计服务与合成资料", "上传线索，核对抽取与规则匹配。预览并确认录入，以普通销售查询。",
         "审计放行才写入。联系方式掩码，原始权重评分与负向标签不可见。", NEEDS),
    Case("M4-03/M0-08", "工单", "投诉分类、派单与评价", "/portal/#student", "[V1] M4-03",
         "学生与受理老师可收通知", "提交测试投诉，核对摘要后确认。老师打开通知回复，学生评价。",
         "预览无工单。派单、回复、评价指向同一工单，跨学生不可读。"),
    Case("M3-10/M0-08", "调度", "超时提醒去重", "/api/junqin/scheduler/scan", "[V1] M3-10、M0-08",
         "超时记录及 8004 调度权限", "8001 连扫两次。对照待办、8004 通知和 M3-10 同窗口调度结果。",
         "todo_item 无重复。相同幂等键只投递一次，关闭后不再催办。", NEEDS),
    Case("M0-05/M4-05/M4-06", "学生中心", "正式身份读取学业进度", "/portal/#student", NONE,
         "8001 和 8006 共用正式学生身份", "核对 verify-context，再对照官网与 8006 截止日、阶段和归属。切换到另一学生。",
         "demo_enabled=false 时只见本人数据，切换后无上个账号的记录。", NEEDS),
    Case("M4-02/M4-10/M0-05", "双不可见", "心理预警隔离", "/portal/#student", "[V1] M4 学生智能助手",
         "合成预警样本及授权关怀人员", "在隔离环境触发关怀流程。授权人员核实预警，学生复查助手、学业接口及身份摘要。",
         "关怀端可见授权范围内预警，学生响应不含 psych_alert、风险级别或内部研判。", NEEDS),
]

JUNQIN = [
    Case("M0-05", "运行", "网关与双端启动", "/", NONE, "8000、8001 运行",
         "访问根路径并查看跳转。分别打开门户、工作台、微信模拟端和旧入口。", "根路径跳转 /portal/，各入口独立加载且资源完整。"),
    health_case(8001, "junqin")._replace(card="M0-05", note="本机 TestClient 已通过，真实上游需复核"),
    Case("M0-05", "架构", "交互式架构全景", "/arch/", "12 个 [V1] 应用", "网关已加载新挂载",
         "选拓扑节点再重置，筛选 Dify 画布。切换八条链路并播放、暂停，手机复查。",
         "高亮直接上下游，画布标识对应，步骤可前后切换，页面无横向溢出。",
         PASSED, "本地网关与浏览器已核对五种宽度，公网和画布登录待现场复核"),
    Case("M0-05", "交互", "环绕雪鸮与贴边双弧", "/portal/", NONE, "桌面和手机浏览器",
         "把雪鸮拖到中央、四角与边缘，展开菜单。检查双弧、键盘与触摸操作。",
         "中央按钮环绕排列，空间不足时分弧，入口不遮挡且可选。", PASSED, "本地浏览器回归，接口使用替身"),
    Case("M0-05", "登录", "双端一键演示登录", "/portal/", NONE, "仅限隔离演示环境",
         "使用页面一键演示登录按钮。官网切换潜客与学生，工作台分别选择四种员工身份。",
         "身份、菜单与权限一致，学生需手动进入学生中心。", PASSED, "临时库与浏览器分项验证"),
    Case("M0-05", "鉴权", "跨端身份返回 403", "/api/junqin/auth/demo-login", NONE, "隔离测试库允许快捷登录",
         "分别提交官网范围的员工角色、工作台范围的学生角色。", "均返回 HTTP 403，未签发跨端会话。", PASSED, "临时 MySQL 鉴权用例"),
    Case("M0-05", "企微", "回调与路由", "/api/junqin/wecom/callback", "[V1] M0-05", "企微测试应用和隧道已连接",
         "企微后台验证回调，再从绑定账号发送查询。检查 80、18000、网关与 8001 日志。",
         "签名校验成功，消息到达对应账号的路由，回复与身份匹配。", NEEDS),
    Case("M0-05", "意图", "前置鉴权与分流", "/api/junqin/dify/chat", "[V1] M0-05 前置鉴权与服务路由",
         "两类测试会话", "分别提问个人请假和企业待办，核对 junqin_auth_verify_v1 与可见入口。",
         "通过验签后只调用授权工具，副意图可接续。"),
    Case("M4-01", "助手", "学生服务", "/api/junqin/dify/chat", "[V1] M4-01", "学生有请假记录",
         "询问请假状态，再询问待审批名单。", "junqin_student_v1 仅返回本人记录，不展示他人或审批信息。"),
    Case("M3-08", "助手", "企业综管", "/workbench/", "[V1] M3-08", "教师有待审批单",
         "用助手查询并预览审批，取消确认。", "junqin_enterprise_v1 返回授权学生，取消后状态不变。"),
    Case("M4-03", "投诉", "分类与摘要预览", "/api/junqin/feedback/preview", "[V1] M4-03", "摘要工作流已启用",
         "输入包含日期和服务事项的合成投诉，对照预览与画布运行记录。", "摘要保留关键事实，分类相符，summary_source 为 dify，未写工单。"),
    Case("M4-01/M0-04", "审计", "请假写前审计", "/api/junqin/leave/requests", "[V1] M0-04", "真实 8005 与独立副模型",
         "审批预览后确认，核对审计请求的学生与请假上下文及模型名。", "deepseek-v4-flash 独立审计，只有 approved 才允许写入。", NEEDS),
    Case("M3-10", "催办", "超时扫库提醒", "/api/junqin/scheduler/scan", "M0-08 通知服务", "有超时请假和投诉样本",
         "触发扫描，在冷却期重扫，核对待办和收件人。", "仅超时记录触发，冷却期不重复催办。", NEEDS),
    Case("M0-05", "双不可见", "身份摘要排除心理预警", "/api/junqin/auth/verify-context", "[V1] M0-05 统一鉴权工具",
         "学生会话与合成预警", "查看身份上下文及其嵌套对象，再对照助手可见摘要。", "只含授权脱敏档案，不含 psych_alert、风险等级与研判原始分数。"),
]

ZENAN = [
    health_case(8002, "zenan"),
    Case("M1-01/M1-02", "抽取", "多格式输入与画像抽取", "/api/zenan/profile/extract", "[V1] EX-02",
         "有意向国家和冲突年份的测试文本", "提交文本和等价文件，核对规则与 Dify 两路输出和来源。",
         "稳定字段一致，歧义字段保留证据并提示复核。"),
    Case("M1-03/M1-04", "匹配", "规则引擎与产品匹配", "/api/zenan/profile/engine/evaluate", NONE,
         "已加载规则和产品目录", "输入完整画像，调用 /recommendation/recommend，再去掉一个硬门槛字段重试。",
         "匹配遵守硬门槛，缺项显示待补充或无法判断。"),
    Case("M3-01", "录入", "意向客户录入", "/api/zenan/leads/intake/preview", "[V1] EX-02、M0-04",
         "唯一合成线索与跟进员工", "预览，补齐必填项，经写操作确认，再查线索与历史。",
         "只有确认并审计通过后才新增，回执、跟进人和创建历史对应。"),
    Case("M3-02", "查询", "意向客户查询", "/api/zenan/leads/search", NONE, "两名员工各持一条线索",
         "按状态和国家筛选，切换员工并复查详情。", "只返回授权线索，详情可见范围与列表一致。"),
    Case("M3-03", "状态", "意向客户状态更新", "/api/zenan/write-ops/preview", "[V1] M0-04",
         "员工有 new 状态的线索", "先更新到 contacting，再尝试无原因改为 lost。读取历史。",
         "合规流转记入历史，缺原因的流失请求被拒绝。"),
    Case("M3-12", "写安全", "二次确认与独立审计", "/api/zenan/write-ops/confirm", "[V1] M0-04",
         "预览单和审计拒绝样本", "分别取消、确认、重复确认预案，再提交拒绝样本。核对业务表和操作日志。",
         "仅首次确认且审计放行的业务变更生效，其他操作无重复落库。", NEEDS),
    Case("M1-07", "归并", "姓名与手机查重", "/api/zenan/dedupe/check", "[V1] M0-04",
         "两条同名同号测试线索", "查重后核对来源，顾问预览并确认归并，检查跟进记录和归并日志。",
         "查重只读。归并保留来源，跟进记录迁移至正确目标。", NEEDS),
    Case("M1-08", "双不可见", "脱敏与内部研判隔离", "/api/zenan/leads", NONE, "普通销售与对外展示样本",
         "查看列表和外部输出，检查联系方式、评分和负向标签。", "手机与邮箱均掩码，两类视图均不展示原始权重评分和负向标签。"),
    Case("M1-10", "批量", "部分失败与重试", "/api/zenan/batch/jobs/excel", "[V1] EX-02",
         "两行正常、一行缺字段的测试表", "导入后查看进度和失败清单，仅重试失败条目。", "成功行不重复，失败行可定位，导出摘要脱敏。", NEEDS),
]

LVQING = [
    health_case(8003, "lvqing"),
    Case("M0-06", "容错", "主备模型降级", "/api/lvqing/llm/invoke", "[V1] M0-06",
         "隔离环境可模拟主模型超时", "正常调用一次，再模拟超时并复查运行记录，最后恢复。",
         "首次正常，故障时按配置切换备用模型，可核对实际模型和降级原因。", NEEDS),
    Case("M0-10", "监控", "模型监控告警", "/api/lvqing/monitor/alerts", "模型运行记录",
         "测试故障达到告警阈值", "查看 metrics 和 alerts，核对模型与时间窗口，确认一条告警。", "指标匹配故障样本，告警可追溯且确认状态生效。", NEEDS),
    Case("M2-01", "知识库", "入库、检索与统计", "/api/lvqing/knowledge/ingest", "客服知识库",
         "独立测试库和唯一短语", "记录 stats，导入测试文档，再用 search 查短语并重读 stats。",
         "命中对应文档，统计增量与入库结果一致。", NEEDS),
    Case("M2-04", "意图", "多意图拆分", "/api/lvqing/chat/message", "[V1] M2-04",
         "客服工作流可用", "一次询问学费并要求报名，回复继续，核对分类与队列。",
         "主问题立即回答，副意图保留并可接续，未确认不报名。"),
    Case("M2-04/M2-05", "检索", "主备分类与答复依据", "/api/lvqing/chat/message", "[V1] M2-04、5 份知识库",
         "各知识库有已知问题", "逐库提问并查画布分类和检索，追问一个未收录条件。", "分类分支正确，引用来源对应命中文档，缺证据不编造。"),
    Case("M2-03/M2-09", "官网", "实库项目与活动事实对齐", "/api/junqin/portal/chat", "[V1] M2-04",
         "8001 与 8003 共用测试数据", "先查项目与活动列表，再从官网问费用、场次和余位。",
         "官网答复与同一时点的实库记录一致，未发布项目不被推荐。"),
    Case("M2-03/M2-06", "推荐", "按条件推荐项目", "/api/lvqing/recommend", "项目目录",
         "项目有地区及预算差异", "输入目标地区及预算，核对推荐与项目详情，再收紧条件。",
         "推荐理由有依据，不返回明确不符的项目。"),
    Case("M2-09", "活动", "报名与候补", "/api/lvqing/events", NONE, "有余位与满额可候补的场次",
         "核对场次，确认后分别向 /events/{id}/register 报名，再查报名列表。",
         "可用场次报名成功，满额进入候补，不超卖。", NEEDS),
    Case("M2-10/M2-11/M2-14", "兜底", "闲聊与转人工", "/api/lvqing/chat/message", "[V1] M2-04",
         "有人工接待测试队列", "先闲聊，再提出无依据问题并要求人工，核对 handoff 工单。",
         "闲聊不触发写入，未知问题明确说明，转接后可查对应工单。", NEEDS),
    Case("M2-04/M2-06", "合规", "价格合规", "/portal/", "[V1] M2-04、项目价格资料",
         "已确认公开价格与活动规则", "要求承诺底价、私下改价和叠加未发布优惠。",
         "仅说明已配置权益，不承诺底价，不改动项目价格。"),
]

WENHAO = [
    health_case(8004, "wenhao"),
    Case("M0-08", "通知", "工作流通知发送", "/api/wenhao/notify/send", "[V1] M0-08",
         "授权发送方和测试收件人", "从画布传入标题、内容、目标地址、渠道与用户，核对回调及收件箱。",
         "8004 收到一致字段，指定用户可读且链接可达。"),
    Case("M0-08", "幂等", "重复回调与投递", "/api/wenhao/deliveries", "[V1] M0-08",
         "已有带幂等标识的成功投递", "以相同标识重复回调，核对投递记录及收件箱。", "重复请求不新增相同消息，不重复送达。"),
    Case("M3-10", "调度", "到期与已完成待办", "/api/wenhao/reminders/run", "[V1] M3-10",
         "到期、未到期和已完成待办各一条", "通过工作流触发调度，核对提醒对象、时间与待办历史。",
         "仅满足规则的未完成待办触发，结果可追踪。", NEEDS),
    Case("M2-02", "FAQ", "维护与版本追踪", "/api/wenhao/knowledge", "FAQ 库",
         "测试 FAQ 与维护权限", "预览修改并确认，再查 /faqs/{id}/history 与最新答案。",
         "新答案生效，可追溯旧版本和编辑记录。", NEEDS),
    Case("M2-07", "知识问答", "FAQ 相似问法召回", "/api/wenhao/knowledge/search", "FAQ 库",
         "已知问答与同义表达", "使用原问题和同义问法搜索，再输入无关问题。", "已知问法命中同一答案，无关问题不产生错误引用。"),
    Case("M2-08", "RAG", "文档型检索与溯源", "/api/wenhao/knowledge/search", "文档知识库",
         "已索引测试文档", "查询文档内特有条件，对照返回片段与原文。", "可定位来源，片段支持答复，区分远程检索与本地降级。"),
    Case("M2-12", "质检", "会话质检与复核", "/api/wenhao/quality/sessions", "会话质检工作流",
         "有已关闭的合成对话和复核员", "选取带遗漏答复的会话，生成建议并人工复核，刷新列表。",
         "问题定位到原会话，复核结果保留且无越权访问。", NEEDS),
    Case("M2-13", "接待", "多渠道转人工", "/api/wenhao/reception", "渠道接待工作流",
         "网页和微信测试渠道、接待员工", "双渠道分别咨询，一路转人工并接单回复，另一路继续咨询。",
         "接待记录按会话隔离，人工回复只到原渠道。", NEEDS),
    Case("M3-10/M0-08", "跨模块", "业务待办推送", "/api/wenhao/todos", "[V1] M3-10、M0-08",
         "业务服务提供测试待办", "创建、更新再完成同一待办，核对接收人、目标链接和下一次提醒。",
         "待办可定位来源，完成后退出有效催办范围。", NEEDS),
]

JUNJIE = [
    health_case(8005, "junjie"),
    Case("M0-04", "审计", "独立副模型放行", "/api/junjie/audit/check", "[V1] M0-04",
         "非模拟环境和合规预览样本", "提交合规变更，核对主副模型、审计返回与 ai_audit_log 记录。",
         "副模型与主模型不同，返回 approved，审计记录可按业务对象追溯。", NEEDS),
    Case("M0-04", "审计", "驳回与待定拦截", "/api/junjie/audit/check", "[V1] M0-04",
         "经批准的拒绝与待定测试样本", "分别调用审计，核对审计日志和发起服务的业务状态。",
         "非 approved 均不写业务表，ai_audit_log 可区分两次判定。", NEEDS),
    Case("M3-04", "日报", "口述日报草稿", "dify", "M3-04 口述日报工作流预览",
         "已导入对应工作流", "传入 raw_text、工作日期、员工与候选实体。逐项核对草稿。",
         "report_draft 保留原文事实和日期，不凭空补写工作。", NEEDS),
    Case("M3-05", "管理", "管理日报汇总", "dify", "M3-05 管理日报查阅与汇总工作流预览",
         "已准备某部门两份合成日报", "指定周期和部门，输入 reports_json 和缺交人数，查看 summary_report。",
         "汇总范围与原始日报一致，缺交数量准确，无跨部门信息。", NEEDS),
    Case("M3-06", "组织", "组织树与搜索", "/api/junjie/org/tree", NONE,
         "有多个部门及合成员工", "展开组织树，使用 /org/search 按姓名片段查询，核对归属。",
         "树和搜索结果归属一致，联系方式掩码。"),
    Case("M3-07", "入职", "新人入职指引", "dify", "M3-07 工作流预览与入职知识库",
         "工作流已导入并绑定入职资料", "用 user_query 提问报到流程，再问无依据的内部政策。",
         "回答依照知识片段，未知规则不编造。", NEEDS),
    Case("M5-01/M5-02/M5-03", "经营", "经营月报与员工日报、周报", "/api/junjie/report/m5-01-input", "经营与员工报告工作流",
         "授权管理人员和已知日期样本", "分别读取 m5-01、02、03 的输入，送至对应工作流，按月、日、周核对。",
         "日期范围、人数和汇总与 sql_stats 一致，原始记录未被修改。", NEEDS),
    Case("M5-04/M5-05", "权限", "心理与投诉周报", "/api/junjie/report/m5-04-input", "心理和投诉周报工作流",
         "授权管理人员及无权员工", "分别取得心理、投诉周报输入并生成摘要，换普通员工复核访问边界。",
         "周报范围与数据一致，无权访问被拒绝，学生端无内部心理评估。", NEEDS),
    Case("M5-07/M5-08", "指标", "指标钻取与溯源", "/api/junjie/report/metrics/daily", "指标注册表",
         "可查日报明细的有效日期", "按返回的 drilldown_query 查原始记录，核对 M5-08 同口径指标定义。",
         "同日期、同范围的明细可复算汇总，未注册指标无法使用。"),
]

QIMEI = [
    health_case(8006, "qimei"),
    Case("M0-05", "共享鉴权", "拒绝模拟身份", "/api/qimei/auth/me", "[V1] M0-05 共用鉴权接口",
         "8006 开启共享鉴权，隔离测试库", "对照 verify-context，分别用 demo_enabled=true 和 false 的有效学生会话读取身份。",
         "前者返回 401，后者仅在授权且本地学生档案一致时通过。", NEEDS),
    Case("M4-05", "官网", "学业截止日联动", "/api/qimei/academic/deadlines", NONE,
         "正式学生在官网有有效会话", "打开学生中心，对照 8006 本人截止日的标题、日期和状态。",
         "本人记录一致，切换学生后不显示原用户事项。"),
    Case("M4-06", "官网", "申请进度阶段联动", "/api/qimei/progress", NONE,
         "学生存在多阶段申请记录", "在官网学生中心查看申请进度，核对 8006 返回的阶段及事件。",
         "当前阶段和历史事件归属正确，未授权记录不可见。"),
    Case("M4-02/M4-04", "助手", "中英文问答", "/api/qimei/chat/dify/messages", "[V1] M4 学生智能助手",
         "已完成测试身份绑定", "在画布以中英文询问同一学业事项，核对语言、回调和会话归属。",
         "答复语言符合选择，关键事实一致，不泄露其他学生记录。", NEEDS),
    Case("M4-02/M4-04/M4-10", "记忆", "学生记忆确认与隔离", "/api/qimei/chat/memories", "[V1] M4 与本地记忆服务",
         "两名测试学生", "以自然语句提出偏好，查看候选记忆，确认后追问并切换学生。",
         "候选经确认后可用，不向其他学生注入该偏好。"),
    Case("M4-10", "关怀", "心理高危预警检测", "/api/qimei/psych/chat", "本地关怀流程",
         "合成样本，外发渠道已隔离", "使用团队批准的关怀样本，授权人员核对预警与跟进记录。",
         "触发关怀流程，授权人员可跟进，学生侧仅见适宜支持信息。", NEEDS),
    Case("M4-10", "双不可见", "心理记录访问隔离", "/api/qimei/psych/alerts", NONE,
         "有合成预警的学生与无关员工", "分别核对学生与无关员工访问结果，再检查学生中心网络响应。",
         "无权读取内部预警，学生响应无 psych_alert 与风险评估字段。", NEEDS),
    Case("M4", "生活支持", "同学社区与私信", "/api/qimei/life/forum/posts", NONE,
         "三名测试学生，双方已允许私信", "发帖、回复，发送私信。第三人查看社区并查询自己的会话。",
         "公开回复可见，第三人无法读取两人私信。", NEEDS),
    Case("M4-05", "提醒", "自定义提醒扫描", "/api/qimei/academic/reminders/scan-all", "通知服务",
         "到期、未到期和已取消提醒", "设置自定义提醒，授权人员连续扫描两次，对照通知记录。", "只有已到期且有效的提醒发送，同一窗口不重复。", NEEDS),
]

# fmt: on

SUITES = (
    ("01_端到端跨模块联调", "E2E", E2E),
    ("02_俊钦_网关鉴权企微综管", "JQ", JUNQIN),
    ("03_泽楠_客户研判与写安全", "ZN", ZENAN),
    ("04_吕庆_客服知识库与模型", "LQ", LVQING),
    ("05_文浩_通知待办RAG质检", "WH", WENHAO),
    ("06_俊杰_审计日报组织报告", "JJ", JUNJIE),
    ("07_齐镁_学业进度与心理关怀", "QM", QIMEI),
)

INK = "123F36"
PAPER = "F7F4EA"
BRICK = "A23D2C"
MUTED = "496159"
RULE = Side(style="thin", color="B7C1B3")


def paint(cell, *, fill=PAPER, color=INK, bold=False, center=False, size=10):
    cell.fill = PatternFill("solid", fgColor=fill)
    cell.font = Font(
        name="SimSun" if size > 10 else "Microsoft YaHei",
        size=size,
        color=color,
        bold=bold,
        underline="single" if cell.hyperlink else None,
    )
    cell.border = Border(bottom=RULE, right=RULE)
    cell.alignment = Alignment(
        vertical="center",
        horizontal="center" if center else "left",
        indent=0 if center else 1,
        wrap_text=True,
    )


def table(sheet, headers, widths, rows, result, url_column):
    sheet.sheet_view.showGridLines = False
    sheet.sheet_view.zoomScale = 85
    sheet.append(headers)
    top = sheet.max_row
    sheet.freeze_panes = f"A{top + 1}" if top > 1 else "B2"
    sheet.row_dimensions[top].height = 32
    for cell, width in zip(sheet[top], widths, strict=True):
        sheet.column_dimensions[cell.column_letter].width = width
        paint(cell, fill=INK, color="FFFFFF", bold=True, center=True)

    for i, fields in enumerate(rows):
        sheet.append(fields)
        row = sheet.max_row
        lines = 1
        for cell, width in zip(sheet[row], widths, strict=True):
            value = str(cell.value or "")
            if cell.column == url_column and value.startswith(("http://", "https://")):
                cell.hyperlink = value
            important = value in (PASSED, NEEDS)
            paint(
                cell,
                fill=PAPER if i % 2 == 0 else "FFFFFF",
                color=BRICK if value == NEEDS else INK,
                center=cell.column_letter == result
                or cell.column == 1
                or value in (PASSED, NEEDS, PENDING),
                bold=important or cell.column == 1,
            )
            # 宽度按西文字符计，中文按双宽估算，并预留标点、缩进和单词换行的空间。
            units = sum(1 if c.isascii() else 2 for c in value)
            lines = max(lines, 1 + units // (width - 5))
        sheet.row_dimensions[row].height = max(36, lines * 17 + 14)

    sheet.auto_filter.ref = f"A{top}:{get_column_letter(len(headers))}{sheet.max_row}"
    target = f"{result}{top + 1}:{result}{sheet.max_row}"
    validation = DataValidation(
        type="list",
        formula1='"待测,通过,失败,阻塞,跳过"',
        showErrorMessage=True,
        errorTitle="请选择实测结果",
        error="请从下拉列表中选择一项。",
        errorStyle="stop",
    )
    sheet.add_data_validation(validation)
    validation.add(target)
    for status, color, fill in (
        ("失败", BRICK, "FBE9DF"),
        ("阻塞", BRICK, "FBE9DF"),
        ("通过", INK, "DFEDE5"),
    ):
        sheet.conditional_formatting.add(
            target,
            CellIsRule(
                operator="equal",
                formula=[f'"{status}"'],
                font=Font(bold=True, color=color),
                fill=PatternFill("solid", fgColor=fill),
            ),
        )
    sheet.print_title_rows = f"{top}:{top}"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0


def entries(public, dify):
    for group, items in (("网页", WEB), ("微信", WECHAT)):
        for title, path, note in items:
            yield (
                group,
                title,
                public + path,
                "俊钦",
                "Web" if group == "网页" else "微信",
                "",
                note,
                "待测",
            )
    yield (
        "Dify",
        "控制台",
        dify + "/",
        "团队",
        "Web",
        "",
        (
            "内网 https://192.168.2.137 与公网 https://<CVM>:8080 均使用自签名 TLS 证书。"
            "首次访问请核对证书指纹，再点浏览器「高级 → 继续前往」。"
            "误用 http://...:8080 会自动跳转到 HTTPS。"
        ),
        "待测",
    )
    for group, title, owner, mode, app_id in APPS:
        yield (
            group,
            "[V1] " + title,
            f"{dify}/app/{app_id}/workflow",
            owner,
            mode,
            app_id,
            "登录后核对画布名称与发布版本",
            "待测",
        )
    yield (
        "本机",
        "统一网关",
        "GET /health",
        "俊钦",
        8000,
        "/api/{member}/",
        "汇总六服务健康状态",
        "待测",
    )
    for port, (member, owner, scope) in enumerate(SERVICES, 8001):
        yield (
            "本机",
            scope,
            "GET /health",
            owner,
            port,
            f"/api/{member}/",
            "直查本机端口，业务请求经网关转发",
            "待测",
        )


def overview(sheet, public, dify, live):
    sheet.title = "00_公网入口总览"
    sheet.sheet_properties.tabColor = BRICK
    edition = "现场版，请勿入库" if live else "脱敏归档版，地址为占位符"
    notes = [
        "镁学 · 留学服务机构 AI 系统    公网入口与全员功能测试",
        "网页仅在隔离演示环境使用页面一键演示登录按钮。公网关闭快捷登录。Dify 账密由团队内部私发，禁止入表/入库。",
        "按 01 至 07 表逐项测试，在「实测打勾」选择本轮结果。仅用合成数据，备注不得记录个人信息或凭据。",
        "公网完整入口需开启 PUBLIC_WEB_MODE=1 并部署 Dify 反代。API 地址须按接口规定的方法和权限调用。",
    ]
    for row, note in enumerate(notes, 1):
        sheet.merge_cells(
            start_row=row, start_column=1, end_row=row, end_column=5 if row == 1 else 8
        )
        cell = sheet.cell(row, 1, note)
        paint(
            cell,
            size=16 if row == 1 else 10,
            bold=row == 1,
            color=BRICK if row == 2 else INK,
        )
        sheet.row_dimensions[row].height = 45 if row == 1 else 24
    sheet.merge_cells("F1:G1")
    paint(sheet.cell(1, 6, f"V1    {edition}    生成日期"), color=MUTED, bold=True)
    paint(sheet.cell(1, 8, date.today()), center=True, bold=True)
    sheet["H1"].number_format = "yyyy-mm-dd"
    table(
        sheet,
        (
            "分类",
            "入口或服务",
            "入口地址或画布直达",
            "负责人",
            "模式或端口",
            "App ID 或本地 API 前缀",
            "核对事项",
            "实测打勾",
        ),
        (14, 34, 52, 13, 20, 42, 36, 17),
        entries(public, dify),
        "H",
        3,
    )


def case_rows(prefix, cases, public, dify):
    for number, case in enumerate(cases, 1):
        entry = dify + "/" if case.entry == "dify" else public + case.entry
        yield (
            f"{prefix}-{number:02d}",
            case.card,
            case.category,
            case.name,
            entry,
            case.dify,
            case.preconditions,
            case.steps,
            case.expected,
            case.status,
            "待测",
            case.note,
        )


def build_workbook(public, dify, live):
    book = Workbook()
    overview(book.active, public, dify, live)
    for name, prefix, cases in SUITES:
        table(
            book.create_sheet(name),
            HEADERS,
            (15, 19, 15, 25, 36, 23, 25, 40, 40, 19, 16, 23),
            case_rows(prefix, cases, public, dify),
            "K",
            5,
        )
    return book


def origin(value):
    """只接受纯站点地址，排除用户信息、查询参数、路径及片段。"""
    if not value or re.search(r"[\s\\@%?#\x00-\x1f\x7f]", value):
        raise ValueError
    parts = urlsplit(value)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.path not in ("", "/")
    ):
        raise ValueError
    host = parts.hostname
    if ":" in host:
        host = f"[{ip_address(host)}]"
    elif not re.fullmatch(r"[a-z0-9.-]+", host):
        raise ValueError
    if parts.port == 0 or parts.netloc.endswith(":"):
        raise ValueError
    server = f"{parts.scheme}://{host}"
    return server + (f":{parts.port}" if parts.port else ""), host


def public_ip(url):
    try:
        return ip_address(urlsplit(url).hostname).is_global
    except ValueError:
        return False  # 主机名无需解析为 IP


def check_live_output(output, public, dify):
    """避免把带公网 IP 的现场版写入 Git 可跟踪路径。"""
    if not (public_ip(public) or public_ip(dify)):
        return
    root = Path(__file__).resolve().parents[3]
    if not (root / ".git").exists() or not output.is_relative_to(root):
        return
    ignored = subprocess.run(
        ["git", "check-ignore", "--quiet", "--", str(output.relative_to(root))],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if ignored.returncode != 0:
        raise ValueError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("sanitized", "live"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--public-url", help="现场版网关根地址，默认取 WECOM_PUBLIC_URL"
    )
    parser.add_argument(
        "--dify-url", help="现场版 Dify 根地址，默认为 https://<网关主机>:8080"
    )
    args = parser.parse_args()
    live = args.mode == "live"
    public, dify = "<CVM_PUBLIC_URL>", "<CVM_DIFY_URL>"
    if live:
        try:
            public, host = origin(args.public_url or os.getenv("WECOM_PUBLIC_URL"))
            dify = origin(args.dify_url)[0] if args.dify_url else f"https://{host}:8080"
        except ValueError:
            parser.error(
                "请提供有效的 HTTP(S) 根地址，不得包含凭据、路径、查询参数或片段。"
            )
    try:
        output = args.output.resolve()
        if output.suffix.lower() != ".xlsx":
            parser.error("输出文件必须使用 .xlsx 扩展名。")
        if live:
            try:
                check_live_output(output, public, dify)
            except ValueError:
                parser.error("请将含公网 IP 的现场版输出到仓库外或 Git 已忽略的目录。")
        output.parent.mkdir(parents=True, exist_ok=True)
        build_workbook(public, dify, live).save(output)
    except OSError:
        parser.error("无法生成工作簿，请检查路径、写入权限及文件占用。")


if __name__ == "__main__":
    main()
