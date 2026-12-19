import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from db import SessionLocal
from deps import _load_user
from services import chat_service

db = SessionLocal()
user = _load_user(db, 5)  # student user 5 -> student 1
# close leftover active flows
from models import StudentChatFlow
for f in db.query(StudentChatFlow).filter(StudentChatFlow.student_id == 1, StudentChatFlow.status == "active").all():
    chat_service._close_flow(db, f, "superseded")
db.commit()

def say(text, sid=None):
    r = chat_service.handle_chat(db, user, content=text, session_id=sid)
    print("USER>", text)
    print("BOT>", r["reply"][:300].replace("\n", " | "))
    print("INTENT>", r["intent"], "| risk:", r.get("risk", {}).get("triggered"), r.get("risk", {}).get("business_types"))
    print("-"*60)
    return r

r1 = say("我想咨询德国的考试是否过了")
sid = r1["session_id"]
r2 = say("TestDaF", sid)
r3 = say("确认", sid)
r4 = say("没有了", sid)
print("=== exam apply ===")
r5 = say("我想申请德国的TestDaF考试", sid)
r6 = say("2026-06-15", sid)
r7 = say("确认提交", sid)
print("=== custom reminder ===")
r8 = say("明天早上8点提醒我交论文", sid)
print("=== life interest ===")
r9 = say("我想了解留学政策", sid)
r10 = say("不感兴趣", sid)
r11 = say("德国", sid)
print("=== emotion followup ===")
r12 = say("我最近心情不好，成绩下降了，好难受", sid)
print("emotion_followup:", r12["data"].get("emotion_followup"))
db.close()
