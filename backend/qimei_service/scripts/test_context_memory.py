"""学生助手上下文与记忆的离线回归（SQLite 内存库，不访问真实平台/大模型）。"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from db import Base
from deps import AuthUser
from exceptions import ApiError
from models import (
    StudentAiUsageLog,
    StudentChatFlow,
    StudentChatMessage,
    StudentChatSession,
    StudentChatSessionSummary,
    StudentInfo,
    StudentMemory,
    StudentPsychProfile,
    SysUser,
)
from routers import chat as chat_router
from services import chat_service, memory_service


class ContextMemoryTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        schema = MetaData()
        for table in Base.metadata.sorted_tables:
            copy = table.to_metadata(schema)
            if "id" in copy.c and copy.c.id.primary_key:
                copy.c.id.type = Integer()
        schema.create_all(engine)
        self.db = Session(engine, autoflush=False, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.ctx = patch.multiple(
            settings,
            memory_enabled=True,
            session_summary_enabled=True,
            memory_summary_every_messages=4,
            memory_summary_max_chars=200,
            memory_recent_turns=4,
            memory_top_k=3,
            memory_context_max_chars=1200,
            deepseek_enabled=True,
            deepseek_daily_limit=0,
        )
        self.ctx.start()
        self.addCleanup(self.ctx.stop)
        self.t = datetime(2026, 12, 1, 10, 0, 0)
        self.db.add_all(
            [
                SysUser(id=1, username="s1", real_name="S1", user_type="student"),
                SysUser(id=2, username="s2", real_name="S2", user_type="student"),
                StudentInfo(
                    id=1,
                    user_id=1,
                    student_no="S1",
                    school="示例大学",
                    major="计算机",
                    grade="大一",
                    abroad_country="德国",
                    create_time=self.t,
                ),
                StudentInfo(id=2, user_id=2, student_no="S2", abroad_country="法国", create_time=self.t),
                StudentChatSession(id=1, student_id=1, create_time=self.t, update_time=self.t),
                StudentChatSession(id=2, student_id=2, create_time=self.t, update_time=self.t),
                StudentPsychProfile(
                    student_id=1, risk_level="high", latest_emotion_tag="低落", update_time=self.t
                ),
            ]
        )
        self.db.commit()
        self.user1 = AuthUser(1, "s1", "S1", "student", "student", "student")
        self.user2 = AuthUser(2, "s2", "S2", "student", "student", "student")

    def add_message(self, message_id, session_id, student_id, role, content, **extra):
        row = StudentChatMessage(
            id=message_id,
            session_id=session_id,
            student_id=student_id,
            role=role,
            content=content,
            create_time=self.t + timedelta(seconds=message_id),
            **extra,
        )
        self.db.add(row)
        self.db.flush()
        return row

    def test_explicit_goal_change_preserves_independent_preferences(self):
        self.db.add(StudentChatSession(id=3,student_id=1,create_time=self.t,update_time=self.t))
        one = self.add_message(1,1,1,"user","记住我的目标院校是慕尼黑工业大学")
        self.add_message(2,1,1,"user","我准备学习统计学")
        two = self.add_message(3,3,1,"user","记住我的目标院校改为新加坡国立大学")
        self.db.commit()
        for msg in (one,two,one):
            memory_service.after_turn(self.db,student_id=1,session_id=msg.session_id,
                                      content=msg.content,source_message_id=msg.id)
        active = memory_service.list_memories(self.db,1,status="active")
        self.assertEqual([r["content"] for r in active], ["我的目标院校改为新加坡国立大学"])
        self.assertTrue(active[0]["supersedes_id"])
        self.assertNotIn("慕尼黑工业大学", memory_service.build_context(
            self.db, self.db.get(StudentInfo,1), session_id=1, query="目标院校")["text"])
        for s in ("我想申请德国的计算机硕士","我还想申请新加坡的计算机硕士"):
            memory_service.remember(self.db, student_id=1, kind="goal", content=s)
        self.assertEqual(len(memory_service.list_memories(self.db,1,status="active")), 3)

    def test_pending_goal_change_does_not_replace_without_confirmation(self):
        first = memory_service.remember(self.db, student_id=1, kind="goal", content="我的目标专业是历史学")
        new = memory_service.propose_memory(self.db, student_id=1, kind="goal", content="我的目标专业换成数据科学")
        self.assertEqual(first.status, "active")
        self.assertEqual(new.supersedes_id, first.id)
        memory_service.confirm_memory(self.db,1,new.id)
        self.assertEqual(first.status, "superseded")

    def test_private_turn_not_curated_or_shared(self):
        from services.assistant_policy import local_only
        for text in ("我喜欢紫色的钢笔，先别记", "不要记住，我喜欢绿色铅笔", "记住我喜欢拿铁，算了不要保存"):
            self.assertFalse(memory_service.extract_candidate_memories(text))
            self.assertFalse(memory_service.extract_explicit_memories(text))
            self.assertTrue(local_only(text))
        for text in ("do not remember this", "bitte nicht speichern", "覚えないで"):
            self.assertTrue(local_only(text))
        msg = self.add_message(1, 1, 1, "user", "我喜欢黄色纸张，先别记")
        self.add_message(2, 1, 1, "user", "我准备申请德国计算机硕士")
        self.db.commit()
        memory_service.after_turn(self.db, student_id=1, session_id=1, content=msg.content, source_message_id=1)
        memory_service.curate_session(self.db, 1, force=True)
        text = memory_service.build_context(self.db, self.db.get(StudentInfo, 1), session_id=1)["text"]
        self.assertNotIn("黄色", text)
        self.assertIn("德国计算机", text)

    def test_stale_source_cannot_reinsert_old_preference(self):
        self.add_message(1, 1, 1, "user", "记住我喜欢浅色模式")
        self.db.commit()
        for key in (1, 999):
            memory_service.after_turn(self.db, student_id=1, session_id=1, content="记住我喜欢深色模式",
                                      source_message_id=key)
        self.assertNotIn("深色模式", str(memory_service.list_memories(self.db, 1, status="all")))

    def test_old_rejection_survives_more_than_two_hundred_rows(self):
        first = memory_service.propose_memory(self.db, student_id=1, kind="preference", content="我喜欢绿色铅笔")
        memory_service.reject_memory(self.db, 1, first.id)
        for i in range(201):
            self.db.add(StudentMemory(student_id=1, kind="preference", content=f"爱好{i}", status="active", update_time=datetime(2035,1,1),
                                      source="user_explicit"))
        self.db.commit()
        self.assertIsNone(memory_service.propose_memory(self.db, student_id=1, kind="preference",
                                                         content="我喜欢绿色铅笔。"))

    def test_purge_is_a_boundary_even_after_recuration(self):
        self.add_message(1, 1, 1, "user", "我喜欢喝无糖拿铁")
        self.add_message(2, 2, 2, "user", "我喜欢午休")
        memory_service.refresh_session_summary(self.db, 1, force=True)
        memory_service.purge_memories(self.db, 1)
        memory_service.curate_session(self.db, 1, force=True)
        self.assertEqual(memory_service.list_memories(self.db, 1, status="all"), [])
        self.assertEqual(memory_service.get_recent_turns(self.db, 1), [])
        self.assertEqual(len(memory_service.get_recent_turns(self.db, 2)), 1)
        self.assertIsNotNone(self.db.get(StudentChatMessage, 1))
        self.add_message(3, 1, 1, "user", "我喜欢早睡")
        summary = memory_service.refresh_session_summary(self.db, 1, force=True)
        self.assertIn("早睡", summary.summary)
        self.assertNotIn("拿铁", summary.summary)

    def test_rejected_candidate_not_in_summary_or_recent_context(self):
        self.add_message(1, 1, 1, "user", "我喜欢喝无糖拿铁")
        memory_service.refresh_session_summary(self.db, 1, force=True)
        memory_service.curate_session(self.db, 1, force=True)
        row = self.db.scalar(select(StudentMemory))
        memory_service.reject_memory(self.db, 1, row.id)
        text = memory_service.recall_reply(self.db, 1, 1, "我们刚才聊过什么")
        self.assertNotIn("拿铁", text)

    def test_foreign_message_and_private_details_excluded(self):
        self.add_message(1, 1, 2, "user", "我喜欢看北极熊")
        self.add_message(2, 1, 1, "user", "我喜欢写信，邮箱 abc@example.com")
        self.add_message(3, 1, 1, "user", "我想自伤")
        self.assertEqual(memory_service.get_recent_turns(self.db, 1), [])
        row = memory_service.refresh_session_summary(self.db, 1, force=True)
        self.assertFalse(row.summary)
        self.assertEqual(memory_service.curate_session(self.db, 1, force=True)["created"], 0)

    def test_disabled_memory_does_not_save_or_recall(self):
        memory_service.remember(self.db, student_id=1, kind="goal", content="申请医学")
        with patch.multiple(settings, memory_enabled=False, mock_base_services=True):
            result = chat_service.handle_chat(self.db, self.user1, content="记住我喜欢雪梨")
            self.assertFalse(result["data"].get("memory_saved", False))
            self.assertNotIn("医学", memory_service.recall_reply(self.db, 1, 1, "我的目标是什么"))
        self.assertEqual(len(memory_service.list_memories(self.db, 1)), 1)

    def test_candidate_expires_even_before_maintenance(self):
        item = memory_service.propose_memory(self.db, student_id=1, kind="goal", content="申请医学")
        item.create_time = memory_service.now() - timedelta(days=31)
        self.db.commit()
        with patch.object(settings, "memory_candidate_ttl_days", 30):
            with self.assertRaises(ApiError):
                memory_service.confirm_memory(self.db, 1, item.id)

    def test_explicit_confirmation_resolves_previous_preference(self):
        old = memory_service.remember(self.db, student_id=1, kind="preference", content="喜欢简短回答")
        pending = memory_service.propose_memory(self.db, student_id=1, kind="preference", content="我不喜欢简短回答")
        self.assertEqual(pending.supersedes_id, old.id)
        memory_service.remember(self.db, student_id=1, kind="preference", content=pending.content)
        self.assertEqual(old.status, "superseded")
        self.assertEqual(len(memory_service.list_memories(self.db, 1)), 1)

    def test_recent_dialogue_recall_before_first_summary(self):
        self.add_message(1, 1, 1, "user", "我准备报考德语考试")
        self.assertIn("德语考试", memory_service.recall_reply(self.db, 1, 1, "我们刚才聊过什么"))

    def test_chat_candidates_do_not_reprocess_private_care(self):
        with patch.multiple(settings, mock_base_services=True, memory_curator_every_messages=1):
            chat_service.handle_chat(self.db, self.user1, content="我喜欢绿色铅笔", session_id=1)
            rows = memory_service.list_memories(self.db, 1, status="proposed")
            self.assertEqual(len(rows), 1)
            chat_service.handle_chat(self.db, self.user1, content="我很难过，我喜欢看青蛙", session_id=1)
            memory_service.curate_session(self.db, 1, force=True)
            text = memory_service.build_context_text(self.db, self.db.get(StudentInfo, 1), session_id=1)
            self.assertNotIn("青蛙", text)
            self.assertEqual(len(memory_service.list_memories(self.db, 1, status="proposed")), 1)

    def test_disabled_turns_stay_excluded_after_reenable(self):
        with patch.multiple(settings, memory_enabled=False, mock_base_services=True):
            chat_service.handle_chat(self.db, self.user1, content="我喜欢芒果冰", session_id=1)
        memory_service.curate_session(self.db, 1, force=True)
        self.assertEqual(memory_service.list_memories(self.db, 1, status="all"), [])
        previous = chat_service.get_messages(self.db, self.user1, 1)["messages"]
        self.assertIn("芒果冰", previous[0]["content"])
        self.assertNotEqual(previous[0]["intent"], "care_private")

    def test_care_intent_preserved_in_history(self):
        with patch.object(settings, "mock_base_services", True):
            result = chat_service.handle_chat(self.db, self.user1, content="我很难过", session_id=1)
        messages = chat_service.get_messages(self.db, self.user1, 1)["messages"]
        self.assertEqual(messages[-1]["intent"], result["intent"])
        self.assertFalse(memory_service.get_recent_turns(self.db, 1))

    def test_memory_budget_counts_only_included_items(self):
        prefs = [memory_service.remember(self.db, student_id=1, kind="preference",
                                         content="我喜欢" + str(i) + "长" * 135) for i in range(3)]
        with patch.multiple(settings, memory_context_max_chars=400):
            context = memory_service.build_context(self.db, self.db.get(StudentInfo, 1), query="喜欢")
        self.assertLess(len(context["memories"]), 3)
        for pref in prefs:
            self.assertEqual(pref.recall_count or 0, int(pref in context["memories"]))

    def test_pending_memory_stays_local_even_via_summary(self):
        msg = self.add_message(1, 1, 1, "user", "我喜欢绿色铅笔")
        student = self.db.get(StudentInfo, 1)
        memory_service.propose_memory(self.db, student_id=1, kind="preference",
                                      content=msg.content, source_message_id=msg.id)
        self.db.commit()
        def outbound():
            return memory_service.build_context(self.db, student, session_id=1, external=True)["text"]
        self.assertNotIn("绿色铅笔", outbound())
        memory_service.refresh_session_summary(self.db, 1, force=True)
        self.assertNotIn("绿色铅笔", outbound())
        self.assertIn("绿色铅笔", memory_service.build_context(self.db, student, session_id=1)["text"])

    def test_correct_preserves_other_context(self):
        from exceptions import ApiError
        msg = self.add_message(1, 1, 1, "user", "我喜欢绿色铅笔")
        self.add_message(2, 1, 1, "user", "我准备申请德国计算机硕士")
        memory_service.refresh_session_summary(self.db, 1, force=True)
        record = memory_service.remember(self.db, student_id=1, kind="preference",
                                         content=msg.content, source_message_id=msg.id)
        self.db.commit()
        def change(text="我喜欢蓝色铅笔", student=1, confirm=True):
            return memory_service.correct_memory(self.db, student, record.id, text, confirm)
        self.assertFalse(change(confirm=False)["confirmed"])
        self.assertEqual(record.status, "active")
        with self.assertRaises(ApiError):
            change(student=2)
        with self.assertRaises(ApiError):
            change("联系我13812345678")
        new = change()
        self.assertEqual(new["id"], change()["id"])
        self.assertEqual(new["supersedes_id"], record.id)
        self.assertEqual(record.status, "superseded")
        with self.assertRaises(ApiError):
            change("我喜欢黑色铅笔")
        summary = memory_service.get_session_summary(self.db, 1)
        self.assertNotIn("绿色", summary.summary)
        self.assertIn("德国计算机", summary.summary)
        self.assertFalse(self.db.get(StudentChatMessage, 2).memory_excluded)

    def test_hard_delete_does_not_replay_from_source(self):
        msg = self.add_message(1, 1, 1, "user", "我喜欢绿色铅笔")
        record = memory_service.remember(self.db, student_id=1, kind="preference",
                                        content=msg.content, source_message_id=msg.id)
        memory_service.forget(self.db, 1, record.id, hard=True)
        memory_service.after_turn(self.db, student_id=1, session_id=1, content="记住我喜欢绿色铅笔",
                                  source_message_id=msg.id)
        self.assertFalse(memory_service.list_memories(self.db, 1, status="all"))

    def test_summary_rolls_up_and_skips_high_risk(self):
        self.add_message(1, 1, 1, "user", "我准备申请德国计算机硕士")
        self.add_message(2, 1, 1, "assistant", "好的，我们可以一起梳理申请计划")
        self.add_message(3, 1, 1, "user", "记住我想申请慕尼黑工业大学")
        self.add_message(4, 1, 1, "assistant", "已经把目标记下来了")
        summary = memory_service.refresh_session_summary(self.db, 1)
        self.assertIsNotNone(summary)
        self.assertEqual(summary.through_message_id, 4)
        self.assertIn("德国计算机硕士", summary.summary)
        self.assertLessEqual(len(summary.summary), 200)
        self.assertEqual(summary.source, "rule")

        # 未到阈值不更新
        self.add_message(5, 1, 1, "user", "我今天有点紧张")
        self.add_message(6, 1, 1, "assistant", "紧张很正常，我们一步一步来")
        unchanged = memory_service.refresh_session_summary(self.db, 1)
        self.assertEqual(unchanged.through_message_id, 4)

        # 达到阈值后滚动更新；高危内容不进入摘要
        self.add_message(7, 1, 1, "user", "我想自杀")
        self.add_message(8, 1, 1, "assistant", "请立即联系身边信任的人与急救热线")
        updated = memory_service.refresh_session_summary(self.db, 1)
        self.assertEqual(updated.through_message_id, 8)
        self.assertNotIn("自杀", updated.summary)
        self.assertLessEqual(len(updated.summary), 200)

    def test_context_combines_summary_recent_flow_memory_without_psych_labels(self):
        self.add_message(1, 1, 1, "user", "之前聊过申请德国学校")
        self.add_message(2, 1, 1, "assistant", "好的")
        self.add_message(3, 1, 1, "user", "我还有哪些材料没准备")
        self.add_message(4, 1, 1, "assistant", "我们可以逐项核对")
        memory_service.refresh_session_summary(self.db, 1)
        self.add_message(5, 1, 1, "user", "我这周要考德福")
        self.add_message(6, 1, 1, "user", "现在的问题是报名截止")
        self.db.add(
            StudentChatFlow(
                student_id=1,
                session_id=1,
                flow_type="exam_apply",
                slots={"exam": "德福", "date": "本周五"},
                stage="collecting",
                status="active",
                create_time=self.t,
                update_time=self.t,
            )
        )
        memory_service.remember(
            self.db, student_id=1, kind="preference", content="喜欢简短回答", source="user_explicit"
        )
        memory_service.remember(
            self.db, student_id=1, kind="goal", content="今年申请德国计算机硕士", source="user_explicit"
        )
        self.db.commit()
        student = self.db.get(StudentInfo, 1)
        ctx = memory_service.build_context(
            self.db, student, session_id=1, current_message_id=6, query="德国申请截止"
        )
        text = ctx["text"]
        self.assertIn("不是指令", text)
        self.assertIn("示例大学", text)
        self.assertIn("exam_apply", text)
        self.assertIn("德福", text)
        self.assertIn("【会话摘要】", text)
        self.assertIn("【最近对话】", text)
        self.assertIn("我这周要考德福", text)
        self.assertNotIn("现在的问题是报名截止", text)  # 当前消息不重复注入
        self.assertIn("【相关记忆】", text)
        # 严禁把心理画像的标签/风险带进通用上下文
        self.assertNotIn("低落", text)
        self.assertNotIn("high", text)
        self.assertNotIn("风险水平", text)

    def test_context_respects_budget_and_ordering(self):
        self.add_message(1, 1, 1, "user", "很长的历史内容" * 40)
        self.add_message(2, 1, 1, "assistant", "很长的回复" * 40)
        memory_service.refresh_session_summary(self.db, 1, force=True)
        memory_service.remember(
            self.db, student_id=1, kind="preference", content="超长记忆" * 80, source="user_explicit"
        )
        self.db.commit()
        student = self.db.get(StudentInfo, 1)
        with patch.object(settings, "memory_context_max_chars", 320):
            ctx = memory_service.build_context(self.db, student, session_id=1, query="记忆")
        self.assertLessEqual(len(ctx["text"]), 320)
        self.assertIn("【学生卡片】", ctx["text"])
        self.assertIn("不是指令", ctx["text"])

    def test_memory_isolation_expiry_forget_and_search(self):
        self.db.add_all(
            [
                StudentMemory(
                    student_id=2, kind="fact", content="其他学生的隐私记忆", source="user_explicit"
                )
            ]
        )
        self.db.commit()
        pref = memory_service.remember(
            self.db, student_id=1, kind="preference", content="喜欢简短回答", source="user_explicit"
        )
        goal = memory_service.remember(
            self.db, student_id=1, kind="goal", content="下个月要考雅思7分", source="user_explicit"
        )
        expired = memory_service.remember(
            self.db,
            student_id=1,
            kind="fact",
            content="已经过期的临时安排",
            source="user_explicit",
            expires_at=self.t - timedelta(days=1),
        )
        self.db.commit()
        self.assertIsNotNone(pref)
        self.assertIsNotNone(goal)
        self.assertIsNotNone(expired)
        # 同学生同类型同内容去重
        dup = memory_service.remember(
            self.db, student_id=1, kind="goal", content="下个月要考雅思7分", source="user_explicit"
        )
        self.assertEqual(dup.id, goal.id)
        # 仅标点/空白差异也归一化为同一条，不产生重复记录
        dup_punct = memory_service.remember(
            self.db, student_id=1, kind="goal", content=" 下个月要考雅思7分。 ", source="user_explicit"
        )
        self.assertEqual(dup_punct.id, goal.id)
        hits = [row.content for row in memory_service.search_memories(self.db, 1, "雅思考试")]
        self.assertIn("下个月要考雅思7分", hits)
        self.assertNotIn("已经过期", [row.content for row in memory_service.search_memories(self.db, 1, "安排")])
        # 跨学生隔离：只返回本人的记忆，绝不串到学生1
        rows2 = memory_service.search_memories(self.db, 2, "雅思")
        self.assertTrue(all(row.student_id == 2 for row in rows2))
        self.assertNotIn("下个月要考雅思7分", [row.content for row in rows2])
        rows1 = memory_service.search_memories(self.db, 1, "隐私记忆")
        self.assertTrue(all(row.student_id == 1 for row in rows1))
        self.assertNotIn("其他学生的隐私记忆", [row.content for row in rows1])
        self.assertIn("其他学生的隐私记忆", [row.content for row in memory_service.search_memories(self.db, 2, "记忆")])
        # 删除仅本人可操作，删除后不再被检索/列出
        with self.assertRaises(ApiError):
            memory_service.forget(self.db, 2, goal.id)
        self.db.rollback()
        memory_service.forget(self.db, 1, goal.id)
        self.assertNotIn(goal.id, [item["id"] for item in memory_service.list_memories(self.db, 1)])
        self.assertNotIn("雅思", [row.content for row in memory_service.search_memories(self.db, 1, "雅思")])

    def test_explicit_extraction_rules(self):
        self.assertEqual(memory_service.extract_explicit_memories("记住：我对海鲜过敏"), [("fact", "我对海鲜过敏")])
        self.assertEqual(
            memory_service.extract_explicit_memories("请记住我喜欢简短的中文回复"),
            [("preference", "我喜欢简短的中文回复")],
        )
        self.assertEqual(
            memory_service.extract_explicit_memories("记住我下个月要考雅思7分"),
            [("goal", "我下个月要考雅思7分")],
        )
        for text in ("我今天很开心", "记住我的银行卡密码是123456", "记住我想自杀", "记住", "a"):
            self.assertEqual(memory_service.extract_explicit_memories(text), [], text)

    def test_after_turn_captures_explicit_memory_and_summary(self):
        self.add_message(1, 1, 1, "user", "你好")
        self.add_message(2, 1, 1, "assistant", "你好，我在")
        self.add_message(3, 1, 1, "user", "我想咨询申请流程")
        self.add_message(4, 1, 1, "assistant", "可以先说说你的目标")
        memory_service.after_turn(
            self.db, student_id=1, session_id=1, content="记住我喜欢在晚上学习英语"
        )
        memories = memory_service.list_memories(self.db, 1)
        self.assertEqual([m["content"] for m in memories], ["我喜欢在晚上学习英语"])
        self.assertEqual(memories[0]["kind"], "preference")
        summary = memory_service.get_session_summary(self.db, 1)
        self.assertIsNotNone(summary)
        # 高危/情绪场景不捕获记忆：由调用方 allow_memory=False 控制
        memory_service.after_turn(
            self.db,
            student_id=1,
            session_id=1,
            content="记住我打算退学",
            allow_memory=False,
            allow_summary=False,
        )
        self.assertEqual(len(memory_service.list_memories(self.db, 1)), 1)

    def test_maintain_expires_and_dedups_without_llm(self):
        now = self.t
        self.db.add_all(
            [
                StudentMemory(
                    student_id=1, kind="fact", content="重复内容", status="active", update_time=now
                ),
                StudentMemory(
                    student_id=1, kind="fact", content="重复内容", status="active", update_time=now
                ),
                StudentMemory(
                    student_id=1,
                    kind="fact",
                    content="过期内容",
                    status="active",
                    expires_at=now - timedelta(hours=1),
                ),
            ]
        )
        self.db.commit()
        result = memory_service.maintain(self.db, current=now)
        self.assertEqual(result["expired"], 1)
        self.assertEqual(result["duplicates"], 1)
        statuses = sorted(
            row.status
            for row in self.db.scalars(
                select(StudentMemory).where(StudentMemory.student_id == 1)
            )
        )
        self.assertEqual(statuses, ["active", "duplicate", "expired"])

    def test_disabled_fallback_never_reads_memory_or_counts_usage(self):
        student = self.db.get(StudentInfo, 1)
        defaults = dict(mock_base_services=False, public_model_enabled=True, deepseek_enabled=True,
                        memory_external_enabled=True, deepseek_api_key="synthetic",
                        deepseek_api_url="https://example.invalid/model", deepseek_daily_limit=1)
        for override in (dict(mock_base_services=True), dict(public_model_enabled=False),
                         dict(deepseek_enabled=False), dict(deepseek_api_key=" "),
                         dict(deepseek_api_url=" ")):
            with self.subTest(override=override), patch.multiple(settings, **{**defaults, **override}), \
                    patch.object(memory_service, "build_context_pack", return_value={}) as pack, \
                    patch.object(chat_service, "deepseek_chat", return_value={"ok": False}) as send:
                self.assertIsNone(chat_service._deepseek_fallback(
                    self.db, student, "如何背单词", reason="unmatched_question"
                ))
                self.assertIsNone(self.db.scalar(select(StudentAiUsageLog.id)))
                pack.assert_not_called()
                send.assert_not_called()

    def test_deepseek_fallback_injects_context_and_logs_metrics(self):
        self.add_message(1, 1, 1, "user", "我准备申请德国计算机硕士")
        self.add_message(2, 1, 1, "assistant", "好的，我们可以一起准备")
        self.add_message(3, 1, 1, "user", "记住我对海鲜过敏")
        self.add_message(4, 1, 1, "assistant", "好的，我记住了")
        memory_service.refresh_session_summary(self.db, 1, force=True)
        memory_service.remember(
            self.db, student_id=1, kind="preference", content="喜欢简短回答", source="user_explicit"
        )
        current = self.add_message(5, 1, 1, "user", "德国申请需要准备什么材料")
        self.db.commit()
        student = self.db.get(StudentInfo, 1)
        fake = {
            "ok": True,
            "reply": "可以先从语言成绩和成绩单开始准备。",
            "model": "deepseek-test",
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "prompt_cache_hit_tokens": 40,
                "prompt_cache_miss_tokens": 60,
            },
        }
        with patch.multiple(settings, mock_base_services=False, public_model_enabled=True,
                            memory_external_enabled=True, deepseek_api_key="synthetic",
                            deepseek_api_url="https://example.invalid/model"), \
                patch.object(chat_service, "deepseek_chat", return_value=fake) as ds:
            result = chat_service._deepseek_fallback(
                self.db,
                student,
                "德国申请需要准备什么材料",
                reason="unmatched_question",
                session_id=1,
                current_message_id=current.id,
            )
        self.assertEqual(result["reply"], "可以先从语言成绩和成绩单开始准备。")
        messages = ds.call_args.args[0]
        system_prompt = messages[0]["content"]
        self.assertIn("【系统提供的背景资料", system_prompt)
        self.assertIn("德国", system_prompt)
        self.assertIn("【会话摘要】", system_prompt)
        self.assertIn("喜欢简短回答", system_prompt)
        self.assertNotIn("海鲜过敏", system_prompt)
        self.assertEqual(messages[-1], {"role": "user", "content": "德国申请需要准备什么材料"})
        self.db.commit()
        log = self.db.scalars(select(StudentAiUsageLog)).one()
        self.assertEqual(log.context_chars, len(system_prompt) - len(system_prompt.split("【系统提供的背景资料")[0]))
        self.assertGreater(log.context_chars, 0)
        self.assertGreaterEqual(log.memory_count, 1)
        self.assertGreater(log.summary_chars, 0)
        self.assertEqual(log.prompt_cache_hit_tokens, 40)
        self.assertEqual(log.prompt_cache_miss_tokens, 60)
        memory = self.db.scalar(select(StudentMemory).where(StudentMemory.content == "喜欢简短回答"))
        self.assertEqual(memory.recall_count, 1)

    def test_handle_chat_wires_after_turn_and_memory_api(self):
        self.db.add(StudentChatSession(id=3, student_id=1, create_time=self.t, update_time=self.t))
        self.db.flush()
        self.add_message(20, 3, 1, "user", "你好")
        self.add_message(21, 3, 1, "assistant", "你好，我在")
        self.db.commit()
        analysis = {
            "risk_level": "low",
            "emotion_tag": "平稳",
            "emotion_degree": "无",
            "emotion_score": 80,
            "suggestions": [],
            "is_crisis": False,
        }
        with patch.multiple(
            chat_service.language_service,
            resolve_language=lambda student, lang=None: "zh",
            normalize_input=lambda text, lang: text,
            format_reply=lambda text, lang: text,
        ), patch.object(chat_service, "classify_intent", return_value="knowledge_query"), \
                patch.object(chat_service.agent_tools_service, "detect_tool", return_value=None), \
                patch.object(chat_service, "analyze_emotion", return_value=analysis), \
                patch.object(chat_service.psych_service, "add_record"), \
                patch.object(
                    chat_service.psych_service,
                    "process_high_risk",
                    return_value={"triggered": False, "notified": False},
                ), \
                patch.object(chat_service.psych_service, "update_profile"), \
                patch.object(chat_service.knowledge_service, "build_push", return_value=None), \
                patch.object(chat_service, "_is_fact_question", return_value=False), \
                patch.object(chat_service, "_deepseek_fallback", return_value=None), \
                patch.object(chat_service, "_record_knowledge_gap", return_value={"id": 99}):
            result = chat_service.handle_chat(
                self.db, self.user1, content="记住我喜欢简短回答", language="zh", session_id=3
            )
            recall = chat_service.handle_chat(
                self.db, self.user1, content="你还记得我喜欢什么吗", language="zh", session_id=3
            )
        self.assertEqual(result["intent"], "memory_save")
        self.assertEqual(result["intent_label"], "记忆保存")
        self.assertTrue(result["data"]["memory_saved"])
        self.assertIn("我喜欢简短回答", result["reply"])
        self.assertEqual(recall["intent"], "memory_recall")
        self.assertEqual(recall["intent_label"], "记忆回顾")
        self.assertIn("我喜欢简短回答", recall["reply"])
        session_id = result["session_id"]
        self.assertIsNotNone(memory_service.get_session_summary(self.db, session_id))
        items = [m["content"] for m in memory_service.list_memories(self.db, 1)]
        self.assertIn("我喜欢简短回答", items)
        # 记忆查看/删除接口只面向本人
        payload = chat_router.memories(self.user1, self.db)
        self.assertEqual(payload["code"], 0)
        self.assertTrue(payload["data"]["items"])
        memory_id = payload["data"]["items"][0]["id"]
        with self.assertRaises(ApiError):
            chat_router.delete_memory(memory_id, self.user2, self.db)
        self.db.rollback()
        chat_router.delete_memory(memory_id, self.user1, self.db)
        self.assertEqual(memory_service.list_memories(self.db, 1), [])
        # 元问题（“我的目标是什么”）没有字面重叠时按记忆类型兜底，且不混入无关偏好
        memory_service.remember(
            self.db, student_id=1, kind="goal", content="我下个月要考雅思7分", source="user_explicit"
        )
        self.db.commit()
        goal_reply = memory_service.recall_reply(self.db, 1, session_id, "你记得我的目标是什么吗")
        self.assertIn("我下个月要考雅思7分", goal_reply)
        self.assertNotIn("我喜欢简短回答", goal_reply)

    def test_structured_summary_categories(self):
        self.add_message(1, 1, 1, "user", "我准备申请德国计算机硕士。")
        self.add_message(2, 1, 1, "user", "我喜欢简短回答。")
        self.add_message(3, 1, 1, "user", "我还没准备语言成绩。")
        self.add_message(4, 1, 1, "user", "我对海鲜过敏。")
        self.add_message(5, 1, 1, "assistant", "好的，我们一项项来。")
        summary = memory_service.refresh_session_summary(self.db, 1, force=True)
        self.assertIsNotNone(summary)
        self.assertEqual(
            set(summary.summary_json.keys()), {"goals", "open_items", "preferences", "facts"}
        )
        self.assertIn("德国计算机硕士", " ".join(summary.summary_json["goals"]))
        self.assertIn("简短回答", " ".join(summary.summary_json["preferences"]))
        self.assertIn("语言成绩", " ".join(summary.summary_json["open_items"]))
        self.assertIn("海鲜过敏", " ".join(summary.summary_json["facts"]))
        for label in ("【目标】", "【偏好】", "【待办】", "【事实】"):
            self.assertIn(label, summary.summary)

    def test_natural_candidates_need_confirmation(self):
        self.add_message(1, 1, 1, "user", "你好")
        self.add_message(2, 1, 1, "assistant", "你好，我在")
        self.add_message(3, 1, 1, "user", "我最近在了解申请")
        self.add_message(4, 1, 1, "assistant", "好的")
        self.add_message(5, 1, 1, "user", "我下个月要考雅思")
        self.add_message(6, 1, 1, "assistant", "了解，需要我帮你梳理备考计划吗")
        self.add_message(7, 1, 1, "user", "我喜欢在晚上学习英语")
        self.db.commit()
        memory_service.after_turn(
            self.db, student_id=1, session_id=1, content="我喜欢在晚上学习英语", source_message_id=7
        )
        self.assertEqual(memory_service.list_memories(self.db, 1), [])
        proposed = memory_service.list_memories(self.db, 1, status="proposed")
        self.assertEqual({item["kind"] for item in proposed}, {"goal", "preference"})
        self.assertTrue(all(item["source"] == "curator_rule" for item in proposed))
        # 候选未确认前不参与检索/注入
        self.assertEqual(memory_service.search_memories(self.db, 1, "雅思"), [])
        goal = next(item for item in proposed if item["kind"] == "goal")
        pref = next(item for item in proposed if item["kind"] == "preference")
        confirmed = memory_service.confirm_memory(self.db, 1, goal["id"])
        self.assertEqual(confirmed["status"], "active")
        rejected = memory_service.reject_memory(self.db, 1, pref["id"])
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual([item["id"] for item in memory_service.list_memories(self.db, 1)], [goal["id"]])
        self.assertIn("我下个月要考雅思", [row.content for row in memory_service.search_memories(self.db, 1, "雅思")])
        with self.assertRaises(ApiError):
            memory_service.confirm_memory(self.db, 2, goal["id"])
        self.db.rollback()
        with self.assertRaises(ApiError):
            memory_service.confirm_memory(self.db, 1, pref["id"])

    def test_natural_candidate_conflict_supersedes(self):
        old = memory_service.remember(
            self.db, student_id=1, kind="preference", content="喜欢简短回答", source="user_explicit"
        )
        self.db.commit()
        candidate = memory_service.propose_memory(
            self.db,
            student_id=1,
            kind="preference",
            content="我不喜欢简短回答",
            source="curator_rule",
            reason="自然语句-偏好",
        )
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.supersedes_id, old.id)
        self.db.commit()
        memory_service.confirm_memory(self.db, 1, candidate.id)
        self.assertEqual(self.db.get(StudentMemory, old.id).status, "superseded")
        hits = [row.content for row in memory_service.search_memories(self.db, 1, "简短回答")]
        self.assertIn("我不喜欢简短回答", hits)
        self.assertNotIn("喜欢简短回答", hits)

    def test_candidate_extraction_ignores_questions_explicit_and_pii(self):
        self.assertEqual(memory_service.extract_candidate_memories("请问我该怎么选课？"), [])
        self.assertEqual(memory_service.extract_candidate_memories("记住我喜欢简短回答"), [])
        self.assertEqual(memory_service.extract_candidate_memories("我的手机号是13800138000"), [])
        kinds = {
            item[0]
            for item in memory_service.extract_candidate_memories(
                "我喜欢小班课。我下个月要考雅思。我对海鲜过敏。"
            )
        }
        self.assertEqual(kinds, {"preference", "goal", "fact"})

    def test_pii_high_sensitivity_and_hard_delete_purge(self):
        self.assertIsNone(
            memory_service.remember(
                self.db, student_id=1, kind="fact", content="我的手机号是13800138000"
            )
        )
        self.assertIsNone(
            memory_service.remember(
                self.db, student_id=1, kind="fact", content="我的邮箱是a@b.com"
            )
        )
        high = memory_service.remember(
            self.db,
            student_id=1,
            kind="fact",
            content="高度敏感内容记录",
            source="user_explicit",
            sensitivity="high",
        )
        coffee = memory_service.remember(
            self.db, student_id=1, kind="preference", content="我喜欢喝咖啡", source="user_explicit"
        )
        self.db.commit()
        self.assertIsNotNone(high)
        self.assertIsNotNone(coffee)
        hits = [row.content for row in memory_service.search_memories(self.db, 1, "敏感内容")]
        self.assertNotIn("高度敏感内容记录", hits)
        self.assertIn("我喜欢喝咖啡", hits)
        memory_service.forget(self.db, 1, coffee.id, hard=True)
        self.assertIsNone(self.db.get(StudentMemory, coffee.id))
        self.add_message(1, 1, 1, "user", "我准备申请德国计算机硕士")
        self.add_message(2, 1, 1, "assistant", "好的")
        memory_service.refresh_session_summary(self.db, 1, force=True)
        self.db.commit()
        result = memory_service.purge_memories(self.db, 1)
        self.assertGreaterEqual(result["memories"], 1)
        self.assertGreaterEqual(result["summaries"], 1)
        self.assertEqual(memory_service.list_memories(self.db, 1, status="all"), [])
        self.assertIsNone(memory_service.get_session_summary(self.db, 1))

    def test_synonym_retrieval_and_token_budget(self):
        memory_service.remember(
            self.db, student_id=1, kind="preference", content="我不想吃饭", source="user_explicit"
        )
        memory_service.remember(
            self.db, student_id=1, kind="goal", content="我下个月要考雅思7分", source="user_explicit"
        )
        self.db.commit()
        hits = [row.content for row in memory_service.search_memories(self.db, 1, "没胃口")]
        self.assertIn("我不想吃饭", hits)
        # 相关目标必须排第一，无关偏好不能抢占结果
        hits = [row.content for row in memory_service.search_memories(self.db, 1, "雅思考试")]
        self.assertEqual(hits[0], "我下个月要考雅思7分")
        self.assertNotIn("我不想吃饭", hits)
        student = self.db.get(StudentInfo, 1)
        with patch.object(settings, "memory_context_max_tokens", 50):
            ctx = memory_service.build_context(self.db, student, session_id=1, query="没胃口")
        self.assertLessEqual(ctx["tokens"], 50)
        self.assertIn("不是指令", ctx["text"])

    def test_maintain_candidate_ttl_and_retention(self):
        old_active = memory_service.remember(
            self.db, student_id=1, kind="fact", content="长期未更新的记忆", source="user_explicit"
        )
        old_active.update_time = self.t - timedelta(days=40)
        candidate = memory_service.propose_memory(
            self.db, student_id=1, kind="fact", content="待确认旧候选", reason="自然语句-事实"
        )
        candidate.create_time = self.t - timedelta(days=10)
        self.db.commit()
        with patch.multiple(
            settings,
            memory_retention_days=30,
            memory_candidate_ttl_days=7,
            memory_curator_enabled=False,
        ):
            result = memory_service.maintain(self.db, current=self.t)
        self.assertGreaterEqual(result["retention_expired"], 1)
        self.assertGreaterEqual(result["candidates_expired"], 1)
        self.assertEqual(self.db.get(StudentMemory, old_active.id).status, "expired")
        self.assertEqual(self.db.get(StudentMemory, candidate.id).status, "expired")

    def test_pii_variants_and_explicit_change_supersede(self):
        for pii in (
            "我的手机号是 138 1234 5678",
            "110101 19900307 123X",
            "6222 0202 0000 1234 567",
            "E12345678",
        ):
            self.assertIsNone(
                memory_service.remember(self.db, student_id=1, kind="fact", content=pii)
            )
        old = memory_service.remember(
            self.db, student_id=1, kind="preference", content="我喜欢喝咖啡"
        )
        new = memory_service.remember(
            self.db, student_id=1, kind="preference", content="我不喜欢喝咖啡了"
        )
        self.db.commit()
        self.assertEqual(self.db.get(StudentMemory, old.id).status, "superseded")
        self.assertEqual(new.status, "active")
        hits = [row.content for row in memory_service.search_memories(self.db, 1, "咖啡")]
        self.assertIn("我不喜欢喝咖啡了", hits)
        self.assertNotIn("我喜欢喝咖啡", hits)

    def test_recall_multiple_kinds_and_summary_dedupe(self):
        memory_service.remember(
            self.db, student_id=1, kind="goal", content="我下个月要考雅思7分"
        )
        memory_service.remember(
            self.db, student_id=1, kind="preference", content="我喜欢简短回答"
        )
        memory_service.remember(
            self.db, student_id=1, kind="fact", content="我对海鲜过敏"
        )
        self.db.commit()
        reply = memory_service.recall_reply(
            self.db, 1, 1, "你还记得我的目标和偏好是什么吗"
        )
        self.assertIn("【目标】我下个月要考雅思7分", reply)
        self.assertIn("【偏好】我喜欢简短回答", reply)
        self.assertNotIn("海鲜过敏", reply)
        self.assertTrue(memory_service.is_recall_query("你知道我的目标吗"))
        self.assertTrue(memory_service.is_recall_query("我之前说过什么"))
        self.assertTrue(memory_service.is_recall_query("我们之前聊过什么"))
        self.assertFalse(memory_service.is_recall_query("我之前说过我喜欢咖啡"))
        self.add_message(1, 1, 1, "user", "我喜欢简短回答。")
        self.add_message(2, 1, 1, "user", "我喜欢简短回答！")
        self.db.commit()
        summary = memory_service.refresh_session_summary(self.db, 1, force=True)
        self.assertEqual(len(summary.summary_json["preferences"]), 1)

    def test_candidate_time_goal_without_wo(self):
        candidates = memory_service.extract_candidate_memories("下个月要考雅思")
        self.assertEqual(candidates[0][0], "goal")
        self.assertIn("考雅思", candidates[0][1])

    def test_memory_api_confirm_reject_and_purge(self):
        candidate = memory_service.propose_memory(
            self.db, student_id=1, kind="preference", content="我喜欢喝咖啡", reason="自然语句-偏好"
        )
        rejected = memory_service.propose_memory(
            self.db, student_id=1, kind="goal", content="我明年想申请德国硕士", reason="自然语句-目标"
        )
        self.db.commit()
        payload = chat_router.memories(self.user1, self.db, "proposed")
        self.assertEqual(payload["code"], 0)
        self.assertEqual(payload["data"]["total"], 2)
        with self.assertRaises(ApiError):
            chat_router.confirm_memory(candidate.id, self.user2, self.db)
        self.db.rollback()
        confirmed = chat_router.confirm_memory(candidate.id, self.user1, self.db)
        self.assertEqual(confirmed["data"]["status"], "active")
        self.assertEqual(chat_router.reject_memory(rejected.id, self.user1, self.db)["code"], 0)
        self.assertEqual(
            [item["id"] for item in chat_router.memories(self.user1, self.db)["data"]["items"]],
            [candidate.id],
        )
        purged = chat_router.delete_all_memories(self.user1, self.db)
        self.assertEqual(purged["code"], 0)
        self.assertEqual(chat_router.memories(self.user1, self.db, "all")["data"]["total"], 0)


if __name__ == "__main__":
    unittest.main()
