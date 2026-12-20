"""数据库遵循项目的北京时间约定，重复提醒按当地墙上时间推进。"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HOME = "Asia/Shanghai"
ZONES = {"北京": HOME, "上海": HOME, "中国": HOME, "新加坡": "Asia/Singapore", "柏林": "Europe/Berlin",
         "德国": "Europe/Berlin", "伦敦": "Europe/London", "东京": "Asia/Tokyo", "纽约": "America/New_York"}
FREQUENCY = {"once": "一次", "daily": "每天", "weekdays": "周一至周五，不含调休规则"}
DIGIT = dict(zip("零一二三四五六七八九", range(10)), 两=2, 〇=0)
CLOCK = re.compile(r"(?<!\d)(凌晨|早上|早晨|上午|中午|下午|傍晚|晚上)?\s*(\d{1,2})\s*([点:：])\s*(半|\d{1,2})?(?!\d)分?")
DURATION = re.compile(r"(?<!\d)(\d{1,5})\s*(分钟|小时)后")


def normalize(text):
    def convert(match):
        word = match.group()
        if "十" in word:
            a, b = word.split("十", 1)
            return str(10 * DIGIT.get(a, 1) + DIGIT.get(b, 0))
        return "".join(str(DIGIT[c]) for c in word)
    return re.sub(r"[零〇一二两三四五六七八九十]{1,3}(?=点|分|小时)", convert,
                  text.replace("今晚", "今天晚上").replace("明早", "明天早上").replace("半小时后", "30分钟后"))


def zone_for(text):
    choices = {v for k,v in ZONES.items() if k in text}
    if (len(choices) > 1 or re.search(r"UTC|GMT|法国|巴黎|澳洲|澳大利亚|加拿大|加州|洛杉矶|悉尼|多伦多", text)
            or (not choices and re.search(r"当地|本地|时区|[^\d]时间|美国", text))):
        return None
    return next(iter(choices), HOME)


def local(dt, zone):
    return dt.replace(tzinfo=ZoneInfo(HOME)).astimezone(ZoneInfo(zone)).replace(tzinfo=None)


def storage(dt, zone):
    z = ZoneInfo(zone)
    a, b = dt.replace(tzinfo=z, fold=0), dt.replace(tzinfo=z, fold=1)
    if a.utcoffset() != b.utcoffset():
        return None
    return a.astimezone(ZoneInfo(HOME)).replace(tzinfo=None)


def next_at(previous, zone, rule, current):
    first = local(previous, zone)
    day = max(first.date() + timedelta(days=1), local(current, zone).date())
    for _ in range(8):
        if rule != "weekdays" or day.weekday() < 5:
            result = storage(datetime.combine(day, first.time()), zone)
            if result and result > current:
                return result
        day += timedelta(days=1)
    return None


PAST_RELATIVE = re.compile(r"昨天|昨日|昨晚|昨早|前天|前晚|上周|上星期")


def parse(text, current, parse_date):
    text = normalize(text)
    # 相对过去的日期不能套用“只指定时刻，顺延至下一次”的规则。
    if PAST_RELATIVE.search(text):
        return None
    zone = zone_for(text)
    if not zone or re.search("每周|每月|隔天|每隔|左右|大概|一刻|三刻|点多|点钟后|个小时后", text):
        return None
    repeat = "weekdays" if "工作日" in text else "daily" if re.search("每天|每日|天天", text) else "once"
    try:
        base = local(current, zone)
        matches = CLOCK.findall(text)
        delay = DURATION.findall(text)
        if len(delay) == 1 and not matches and repeat == "once" and not parse_date(text, base.date()):
            n, unit = delay[0]
            result = current + timedelta(minutes=int(n)*(60 if unit == "小时" else 1))
        else:
            if delay or len(matches) != 1 or len(re.findall("今天|明天|后天",text)) > 1:
                return None
            period,h,sep,m = matches[0]
            if sep != "点" and not m:
                return None
            h, m = int(h), 30 if m == "半" else int(m or 0)
            if period and h > 12 or period == "中午" and 4 <= h < 11:
                return None
            if h < 12 and (period in ("下午","傍晚","晚上") or period == "中午" and h <= 3):
                h += 12
            if h == 12 and period in ("晚上","早上","早晨","上午"):
                return None
            if h == 12 and period == "凌晨":
                h = 0
            day = parse_date(text, base.date())
            if not day and re.search(r"\d[-/年月]|周|星期|礼拜|号|大后天", text):
                return None
            when = datetime.combine(day or base.date(), datetime.min.time()).replace(hour=h,minute=m)
            if not day and when <= base:
                when += timedelta(days=1)
            while repeat == "weekdays" and when.weekday() >= 5:
                when += timedelta(days=1)
            result = storage(when, zone)
        if not result or result <= current:
            return None
        return dict(remind_at=result.isoformat(sep=" "), timezone=zone, repeat_rule=repeat,
                    local_time=local(result,zone).isoformat(sep=" ",timespec="seconds"))
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        return None
