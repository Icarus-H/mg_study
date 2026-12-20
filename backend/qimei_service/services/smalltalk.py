"""短句闲聊。只匹配完整表达，不把问候后的业务、危机或否定句截断。"""
from datetime import timedelta
import re

from sqlalchemy import select

from models import StudentChatMessage


_PATTERNS = (
    ("hello", r"(?:你好+|您好|嗨+|哈[啰喽罗]|在吗|在不在|有人吗|早安|早上好|早|上午好|中午好|下午好|晚上好|hello|hi|hey)[呀啊哦嘛吗呢哈~～]*(?:[，, ]*最近忙吗)?"),
    ("thanks", r"(?:好[的哒]?[，, ]*)?(?:谢谢+|多谢|感谢|太感谢|辛苦了|谢啦|thanks?)(?:你|您)?[啦呀啊哈了哦哟呢]*(?:[，, ]*帮了我大忙)?"),
    ("night", r"晚安[啦呀哦啊~～]*"),
    ("bye", r"(?:改天聊|回头聊|好的|谢谢|好)[，, ]*(?:拜拜|再见)|(?:拜拜|再见|回头聊|下次聊|先走了|bye)[啦呀哦啊~～]*"),
    ("bored", r"(?:我|我今天|今天|现在|我现在)?(?:好|很|太|有点|真|特别)?无聊[了啊呀哦呢~～]*"),
    ("chat", r"(?:我想|想|可以|能不能|能)?(?:找人|和你|跟你|陪我|跟我)?(?:聊聊天|聊聊|聊天|说说话|随便聊聊)[吗吧呀啊呢]*"),
    ("joke", r"(?:能不能|可以|想听|我想听)?(?:给我|帮我|陪我)?(?:讲|来|说)?(?:一?个|一?则)?(?:冷)?笑话[吧吗呀啊]*"),
    ("laugh", r"哈{2,}|笑死我了|太好笑了|[😂🤣😄]+"),
    ("happy", r"(?:我|今天|我今天|今天我|我现在|现在|我这会儿)?(?:的?心情)?(?:真|太|很|好|特别|超级|非常|超|还|挺|有点|真是)?(?:开心|快乐|高兴|激动|兴奋|愉快|幸福|不错|太棒了|真好|太好了|好耶|有个好消息|有好消息|好消息)[了啦呀啊哦呢哇耶~～]*[😊🥳😁😄]*|[😊🥳😁]+"),
    ("offer", r"(?:因为)?我(?:今天|终于|刚刚|刚)?(?:收到|拿到)了?(?:学校的|大学的)?\s*(?:offer|录取通知书|录取通知)\s*[了啦啊呀]*"),
    ("passed", r"(?:因为)?(?:我|我的)?(?:今天|这次|终于)?考试(?:通过|过)了[啦啊呀]*"),
    ("okay", r"(?:我|今天|我今天)?(?:过得|感觉)?(?:还好|还行|还可以|一般般|挺好的|挺好|蛮好的|就那样)[吧啊呀啦]*"),
    ("you", r"你呢|那你呢|你怎么样"),
    ("guess", r"(?:你|那你)?猜(?:一?猜|猜看)?(?:为啥|为什么|怎么回事|发生了什么|是什么)?[呀啊吧呢]*"),
    ("agree", r"确实(?:是|如此)?|猜对了|答对了|是的|对呀|对啊|是呀|是啊|没错|嗯+|好的|好哒|好呀|好啊|可以呀|没问题"),
    ("next", r"然后呢|那然后呢|后来呢|那后来呢|接着呢|再来一个|再讲一个|继续讲|接着说|还有呢"),
    ("wrong", r"不是[呀哦啊]?|猜错了|没猜对|不对[呀哦啊]?"),
    ("about", r"你是谁[呀啊]?|你(?:都)?(?:能|可以|会)(?:做|干|帮我做|帮我干)?什么[呀啊]?|有什么功能"),
    ("how", r"你(?:今天|最近)?(?:好吗|怎么样|还好吗|在干嘛|忙吗|在做什么)[呀啊呢]*"),
    ("share", r"(?:今天|我今天|我刚刚|刚才)?(?:碰到|遇到|发生)了?一件(?:特别|很)?(?:有意思|有趣|好玩)的事[儿啊呀]?|我有(?:话|件事|个事)想(?:跟|和)你说"),
    ("hesitate", r"(?:唔|嗯)?[，, ]*怎么说呢"),
)
_RULES = [(name, re.compile(pattern, re.I)) for name, pattern in _PATTERNS]
_GREETING_PREFIX = re.compile(r"^(?:你好|嗨|哈喽|早上好|晚上好)[呀啊]*[，,！! ]+")
_SCORE = re.compile(r"我(?:这次|今天|终于)?雅思(?:考了|考到|拿了)([0-9](?:\.[05])?)分[了啦呀啊]*")


def topic(content: str) -> str | None:
    if len(content) > 64:
        return None
    text = content.strip(" \t\n。，,！!~～")
    # 先去掉独立称呼，余下的内容仍须整句匹配。
    text = _GREETING_PREFIX.sub("", text)
    if text.rstrip("？?") == "最近忙吗":
        return "hello"
    if re.fullmatch(r"(?:我|我今天|今天|今天我)?(?:心情|过得)(?:不错|真好|很好|好极了|特别好|好棒|很开心|好开心)[啊呀啦]*", text):
        return "happy"
    if text.rstrip("？?") in ("聊点什么", "聊点什么好呢", "不知道聊什么", "想找你聊天", "陪我聊一会儿"):
        return "chat"
    if text.endswith(("?", "？")) and re.search(r"offer|录取|考试", text, re.I):
        return None
    if not text.endswith(("?", "？")):
        score = _SCORE.fullmatch(text)
        if score and float(score[1]) <= 9:
            return "ielts"
    text = text.rstrip("？?")
    for name, pattern in _RULES:
        if pattern.fullmatch(text):
            return name
    return None


def _history(db, session, message):
    # 只看当前学生本会话内紧邻的三轮。业务切换、记忆撤回和过期均切断接续。
    rows = db.execute(select(
        StudentChatMessage.role, StudentChatMessage.intent_code,
        StudentChatMessage.memory_excluded, StudentChatMessage.content,
    ).where(
        StudentChatMessage.student_id == session.student_id,
        StudentChatMessage.session_id == session.id,
        StudentChatMessage.id < message.id,
        StudentChatMessage.id > (session.memory_after_id or 0),
        # 两端均使用数据库时间，避免应用和数据库时区不同导致刚发的消息过期。
        StudentChatMessage.create_time >= message.create_time - timedelta(minutes=30),
    ).order_by(StudentChatMessage.id.desc()).limit(6)).all()
    topics = []
    for i in range(0, len(rows) - 1, 2):
        answer, question = rows[i:i + 2]
        if answer.role != "assistant" or question.role != "user" or any(
            row.memory_excluded or row.intent_code != "smalltalk" for row in (answer, question)
        ):
            break
        if answer.content in _CHOICE_REPLIES:
            topics.append(_CHOICE_REPLIES[answer.content])
            break
        previous = topic(question.content)
        if not previous:
            break
        if answer.content in _JOKES:
            # 仅根据上一次实际讲过的笑话轮换，不能把任意“然后呢”算成一轮。
            topics.append("joke")
            return topics, (_JOKES.index(answer.content) + 1) % len(_JOKES)
        topics.append(previous)
    return topics, 0


_GAME = "那就玩个小选择吧，假如明天放假，你想去海边还是山里？"
_SEA = "去海边吹吹风，听听海浪。你想看日出还是日落？"
_HILL = "去山里走走也不错。你喜欢林间小路，还是登顶看风景？"
_CHOICE_REPLIES = {_GAME: "game", _SEA: "sea", _HILL: "hill"}
_JOKES = (
    "数学书为什么总皱着眉头？因为它有太多问题了。",
    "单词书为什么不肯睡觉？它怕一觉醒来，又被我从第一页背起。",
    "为什么图书馆里的钟走得特别轻？因为它怕打扰大家自习。",
)
_REPLIES = {
    "thanks": "不客气呀，能帮上忙就好！",
    "night": "晚安，今晚好好休息，做个好梦。",
    "bye": "拜拜，下次见！",
    "bored": "有点无聊呀。想随便聊聊，还是听个冷笑话？",
    "chat": "好呀，我在听。今天有什么小事让你印象特别深吗？",
    "laugh": "哈哈，什么事这么好笑？也讲给我听听吧。",
    "happy": "听起来你很开心呀！发生了什么好事？",
    "offer": "恭喜你收到录取通知！看到那封信的时候，你最想先告诉谁？",
    "passed": "考试通过了，恭喜你！这下可以松口气了。打算怎么庆祝一下？",
    "okay": "嗯，平平常常的一天也挺好。想说说今天的小事，还是听个笑话？",
    "you": "我在这儿陪你聊天呀。你想听个笑话，还是接着聊刚才的事？",
    "about": "我是学生智能助手。可以陪你聊聊、查申请进度、看考试安排，也能帮你设置提醒。",
    "how": "我在这儿，正好有空陪你聊聊。你今天过得怎么样？",
    "share": "我在听，发生什么事啦？",
    "hesitate": "不急，慢慢说。可以先从你最想讲的那部分开始。",
    "agree": "嗯嗯，我在听。你想接着聊点什么？",
    "wrong": "那我可能理解偏了，你愿意再说说吗？",
    "guess": "给我一点提示吧，和学习有关，还是生活里的事？",
    "next": "你想接着聊哪件事？给我一个关键词就好。",
}


def game_choice(db, session, message, content):
    choice = re.fullmatch(r"我?(?:想去|选|去|想看|看|喜欢)?(海边|山里|日出|日落|林间小路|登顶)[呀啊吧！。]*", content)
    if not choice or session.last_intent != "smalltalk":
        return None
    topics, _ = _history(db, session, message)
    if not topics:
        return None
    return {
        ("game", "海边"): _SEA, ("game", "山里"): _HILL,
        ("sea", "日落"): "看日落好呀，想象太阳慢慢落进海里，连浪花都变成金色了。",
        ("sea", "日出"): "清晨去看日出，沙滩上还没有脚印，应该很安静。",
        ("hill", "林间小路"): "走林间小路，可以慢慢听脚下的落叶沙沙响。",
        ("hill", "登顶"): "登顶的那一刻，从山顶回头看走过的路，应该很有成就感。",
    }.get((topics[0], choice[1]))


def reply(db, session, message, content, kind, *, use_history):
    if kind == "ielts":
        score = _SCORE.search(content.strip(" \t\n。，,！!~～"))[1]
        return f"雅思考了 {score} 分！这次达到你自己的目标了吗？如果想记入档案，可以告诉我“帮我更新档案，雅思 {score} 分”。"
    history, next_joke = _history(db, session, message) if use_history else ([], 0)
    last = history[0] if history else None
    subject = next((t for t in history if t not in ("guess", "next", "agree", "wrong", "laugh")), None)
    if kind == "hello":
        if last == "hello":
            return "我在呀，想聊什么？"
        for greeting in ("早上好", "早安", "早", "上午好", "中午好", "下午好", "晚上好"):
            if content.startswith(greeting):
                return greeting + ("！现在有空，想聊聊吗？" if "忙吗" in content else "呀！今天有什么想聊的？")
        return "你好呀，我在！今天过得怎么样？"
    if kind == "joke" or (subject == "joke" and (kind == "next" or (kind == "agree" and last == "laugh"))):
        return _JOKES[next_joke]
    if kind == "laugh" and subject == "joke":
        return "哈哈，看来这个笑话还行。要再来一个吗？"
    if kind == "thanks" and last == "thanks":
        return "不用客气，随时来找我聊。"
    if kind == "okay" and "还行" in content:
        return "听你说还行，今天有什么想吐槽的，或者值得高兴的小事吗？"
    if kind == "happy" and last == "happy":
        return "这份开心隔着屏幕都能感觉到！最让你高兴的是哪一刻？"
    if kind == "guess" and subject == "happy":
        if last == "guess":
            return "这次给我个小提示吧，是期待很久的事终于有结果了？"
        return "我猜，让你这么开心的，是不是最近努力的事有了好结果？"
    if last == "guess" and kind in ("agree", "wrong"):
        return ("那我猜对啦！最想和我分享哪个细节？" if kind == "agree"
                else "看来我猜偏了。快揭晓答案吧！")
    if kind in ("next", "agree"):
        if subject == "ielts":
            return ("达到雅思目标了，恭喜！接下来想看看申请进度，还是聊聊备考心得？"
                    if content.strip(" 。！!") in ("是的", "没错", "对呀", "对啊") and last == "ielts"
                    else "说到雅思，接下来可以先核对目标院校的总分和单项要求。你最关心哪一项？")
        if subject == "passed":
            return "考试结束了，给自己留点放松的时间吧。也可以趁记忆还新鲜，记下这次最管用的复习方法。"
        if subject == "offer":
            return "拿到录取通知后，可以先核对接受截止日期和附加条件。要从哪项聊起？"
        if subject == "happy":
            return "接着聊刚才的开心事吧，你当时是什么反应？"
        if subject == "bored":
            return _GAME
    return _REPLIES[kind]
