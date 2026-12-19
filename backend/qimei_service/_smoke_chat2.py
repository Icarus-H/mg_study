import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from db import SessionLocal
from deps import _load_user
from services import chat_service
from models import StudentChatFlow

db = SessionLocal()
user = _load_user(db, 5)
for f in db.query(StudentChatFlow).filter(StudentChatFlow.student_id == 1, StudentChatFlow.status == "active").all():
    chat_service._close_flow(db, f, "superseded")
db.commit()

def say(text, sid=None):
    r = chat_service.handle_chat(db, user, content=text, session_id=sid)
    print("USER>", text)
    print("BOT>", r["reply"][:280].replace("\n", " | "))
    print("INTENT>", r["intent"], "| risk:", r.get("risk", {}).get("triggered"), r.get("risk", {}).get("business_types"))
    print("-"*60)
    return r

r1 = say("我想咨询德国的考试是否过了")
sid = r1["session_id"]
r2 = say("TestDaF", sid)
r3 = say("确认", sid)
r4 = say("没有了", sid)
r5 = say("德国", sid)
r6 = say("TestDaF", sid)
print("=== emotion followup ===")
r7 = say("我最近心情不好，成绩下降了，好难受", sid)
print("emotion_followup:", r7["data"].get("emotion_followup"))
db.close()
