"""学生助手基础工具：时间、天气、计算、单位换算。

不依赖第三方库；天气使用 Open-Meteo 免费接口，联网失败时返回提示而不编造数据。
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

from sqlalchemy.orm import Session

from config import settings
from models import StudentInfo
from services import knowledge_service

try:  # 部分 Windows 环境无 tzdata，ZoneInfo 会抛错，统一回退到固定时区
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]


COUNTRY_TZ = {
    "新加坡": ("Asia/Singapore", 8),
    "德国": ("Europe/Berlin", 1),
    "英国": ("Europe/London", 0),
    "美国": ("America/New_York", -5),
    "澳大利亚": ("Australia/Sydney", 10),
    "加拿大": ("America/Toronto", -5),
    "日本": ("Asia/Tokyo", 9),
    "韩国": ("Asia/Seoul", 9),
    "法国": ("Europe/Paris", 1),
    "泰国": ("Asia/Bangkok", 7),
    "中国": ("Asia/Shanghai", 8),
    "中国香港": ("Asia/Hong_Kong", 8),
    "马来西亚": ("Asia/Kuala_Lumpur", 8),
}

COUNTRY_CITY = {
    "新加坡": ("新加坡", "Singapore"),
    "德国": ("柏林", "Berlin"),
    "英国": ("伦敦", "London"),
    "美国": ("纽约", "New York"),
    "澳大利亚": ("悉尼", "Sydney"),
    "加拿大": ("多伦多", "Toronto"),
    "日本": ("东京", "Tokyo"),
    "韩国": ("首尔", "Seoul"),
    "法国": ("巴黎", "Paris"),
    "泰国": ("曼谷", "Bangkok"),
    "中国": ("北京", "北京"),
    "中国香港": ("香港", "香港"),
    "马来西亚": ("吉隆坡", "Kuala Lumpur"),
}

CITY_COORDS: dict[str, tuple[float, float]] = {
    "北京": (39.9042, 116.4074),
    "上海": (31.2304, 121.4737),
    "广州": (23.1291, 113.2644),
    "深圳": (22.5431, 114.0579),
    "香港": (22.3193, 114.1694),
    "新加坡": (1.3521, 103.8198),
    "柏林": (52.52, 13.405),
    "慕尼黑": (48.1351, 11.582),
    "伦敦": (51.5074, -0.1278),
    "曼彻斯特": (53.4808, -2.2426),
    "爱丁堡": (55.9533, -3.1883),
    "纽约": (40.7128, -74.006),
    "洛杉矶": (34.0522, -118.2437),
    "旧金山": (37.7749, -122.4194),
    "多伦多": (43.6532, -79.3832),
    "温哥华": (49.2827, -123.1207),
    "悉尼": (-33.8688, 151.2093),
    "墨尔本": (-37.8136, 144.9631),
    "东京": (35.6762, 139.6503),
    "首尔": (37.5665, 126.978),
    "巴黎": (48.8566, 2.3522),
    "曼谷": (13.7563, 100.5018),
    "吉隆坡": (3.139, 101.6869),
}

WEATHER_CODES = {
    0: "晴", 1: "基本晴朗", 2: "多云", 3: "阴", 45: "雾", 48: "霜雾",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨", 56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒", 80: "小阵雨", 81: "阵雨", 82: "强阵雨",
    85: "小阵雪", 86: "强阵雪", 95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷暴伴冰雹",
}

# 单位换算：基准长度 m / 重量 kg / 温度单独处理
UNITS: dict[str, tuple[str, float]] = {
    "毫米": ("length", 0.001), "mm": ("length", 0.001),
    "厘米": ("length", 0.01), "cm": ("length", 0.01),
    "米": ("length", 1.0), "m": ("length", 1.0),
    "千米": ("length", 1000.0), "公里": ("length", 1000.0), "km": ("length", 1000.0),
    "英里": ("length", 1609.344), "mile": ("length", 1609.344), "miles": ("length", 1609.344),
    "英尺": ("length", 0.3048), "ft": ("length", 0.3048), "foot": ("length", 0.3048),
    "英寸": ("length", 0.0254), "inch": ("length", 0.0254),
    "克": ("weight", 0.001), "g": ("weight", 0.001),
    "千克": ("weight", 1.0), "公斤": ("weight", 1.0), "kg": ("weight", 1.0),
    "斤": ("weight", 0.5),
    "磅": ("weight", 0.45359237), "lb": ("weight", 0.45359237), "lbs": ("weight", 0.45359237),
    "盎司": ("weight", 0.0283495), "oz": ("weight", 0.0283495),
    "摄氏度": ("temp", 1.0), "°c": ("temp", 1.0), "c": ("temp", 1.0),
    "华氏度": ("temp", 1.0), "°f": ("temp", 1.0), "f": ("temp", 1.0),
    "开尔文": ("temp", 1.0), "k": ("temp", 1.0),
}

_FULLWIDTH = str.maketrans({
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4", "５": "5", "６": "6",
    "７": "7", "８": "8", "９": "9", "＋": "+", "－": "-", "×": "*", "÷": "/",
    "（": "(", "）": ")", "％": "%", "．": ".",
})


# ============================================================
# 工具识别
# ============================================================
def detect_tool(content: str) -> str | None:
    text = content or ""
    if continuation(text) or _calc_expr(text):
        return "calc"
    if any(k in text for k in ("天气", "气温", "下雨", "降雨", "冷不冷", "热不热", "带伞", "穿什么",
                               "刮风", "下雪", "降温", "会下雨", "降水", "晴天", "几度", "多云", "雨伞")):
        return "weather"
    if re.search(r"(现在|当前|今天|此刻|目前).{0,8}(几点|几时|时间|日期|几号|星期|周几|多少号)", text) or re.search(r"(几点|几号|星期几|周几)", text):
        return "time"
    if "温度" in text and not any(k in text for k in ("换算", "摄氏度", "华氏度")):
        return "weather"
    if any(k in text for k in ("换算", "等于多少", "多少公里", "多少英里", "多少斤", "多少磅", "多少千克", "多少公斤", "多少厘米", "多少米", "摄氏度", "华氏度")):
        if re.search(r"\d", text):
            return "convert"
    return None


# ============================================================
# 计算工具
# ============================================================
_ALLOWED_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def bare_expression(text: str) -> str | None:
    expr = text.translate(_FULLWIDTH).strip().rstrip("=＝").strip()
    if (not re.fullmatch(r"[\d.+*/()%-][\d.+*/()% \t-]{2,159}", expr)
            or re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", expr)):
        return None
    return _calc_expr(expr)


def continuation(text: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"(?:再|然后|接着)\s*(乘以?|除以|加上?|减去?)\s*([+-]?\d{1,15}(?:\.\d{1,10})?)"
                         r"[。=＝]?", text.translate(_FULLWIDTH).strip())
    if match:
        return {"乘": "*", "除": "/", "加": "+", "减": "-"}[match[1][0]], match[2]
    return None


def continue_calculation(previous: str, op: str, number: str) -> dict[str, Any]:
    # 使用受限计算器重算上一轮的原算式，避免把展示值的舍入误差带进下一轮。
    match = re.fullmatch(r"([0-9.+*/() ×÷-]{1,320}) ≈ -?\d+(?:\.\d+)?（最多保留 4 位小数）", previous)
    if not match:
        return {"reply": "请提供完整算式，例如 45×2。"}
    expr = match[1].replace(" ", "").translate(_FULLWIDTH)
    return _handle_calc(f"({expr}){op}({number})")


def _safe_eval(expr: str) -> float:
    node = ast.parse(expr, mode="eval")

    def _eval(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return _eval(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return float(n.value)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            value = _eval(n.operand)
            return value if isinstance(n.op, ast.UAdd) else -value
        if isinstance(n, ast.BinOp) and type(n.op) in _ALLOWED_BINOPS:
            left, right = _eval(n.left), _eval(n.right)
            if isinstance(n.op, ast.Pow) and abs(right) > 100:
                raise ValueError("指数过大")
            if isinstance(n.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                raise ZeroDivisionError
            return float(_ALLOWED_BINOPS[type(n.op)](left, right))
        raise ValueError("不支持的表达式")

    result = _eval(node)
    if not math.isfinite(result):
        raise ValueError("结果无效")
    return result


_CN_DIGITS = {c: str(i) for i, c in enumerate("零一二三四五六七八九")}
_CN_DIGITS.update({"两": "2", "〇": "0"})


def _spoken_number(match: re.Match) -> str:
    """只解析常用的万以内整数，保留有歧义的简写以拒绝求值。"""
    raw = match.group()
    if all(c in _CN_DIGITS for c in raw):
        return "".join(_CN_DIGITS[c] for c in raw)
    if not re.fullmatch(r"(?:[一二两三四五六七八九]千)?(?:零?[一二两三四五六七八九]百)?"
                        r"(?:零?[一二三四五六七八九]?十)?(?:零?[一二三四五六七八九])?", raw):
        return raw
    if re.search(r"[百千][一二三四五六七八九]$|千[一二三四五六七八九]十", raw):
        return raw
    total = 0
    digit = ""
    for c in raw:
        if c in _CN_DIGITS:
            digit = _CN_DIGITS[c]
        else:
            total += int(digit or "1") * {"十": 10, "百": 100, "千": 1000}[c]
            digit = ""
    return str(total + int(digit or 0))


def _calc_expr(content: str) -> str | None:
    # 必须能解释整个请求，不能从学号、日期或多个问题中截一段算式。
    text = (content or "").translate(_FULLWIDTH).strip()
    if not text or len(text) > 200:
        return None
    text = re.sub(r"^(?:请问|请)?(?:帮我|给我)?(?:计算一下|计算|算一下|算一算|算算|算|求一下|求值)?[：:，,\s]*", "", text)
    text = text.rstrip("？?。！! \t")
    text = re.sub(r"(?:结果是多少|等于多少|是多少|得多少|等于几|是几|多少|等于|[=＝])$", "", text).strip()
    text = re.sub(r"[零〇一二两三四五六七八九十百千]+", _spoken_number, text)
    if re.fullmatch(r"\d{4}\s*[-/]\s*\d{1,2}\s*[-/]\s*\d{1,2}", text):
        return None
    for op, symbol in (("乘以?", "*"), ("除以", "/"), ("加上?", "+"), ("减去?", "-")):
        text = re.sub(op, symbol, text)
    text = re.sub(r"(?<=[\d)])\s*[xXｘ＊]\s*(?=[\d(])", "*", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*的\s*(\d+(?:\.\d+)?)\s*%", r"(\1*\2/100)", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", text)
    if (not re.fullmatch(r"[0-9.+*/() \t-]{3,160}", text)
            or not re.search(r"[\d)]\s*[-+*/]", text)):
        return None
    return text


def _fmt_number(value: float, digits: int = 4) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")


def _handle_calc(content: str) -> dict[str, Any]:
    expr = _calc_expr(content)
    if not expr:
        return {"reply": "请把算式写清楚一些，例如：计算 (120+80)*0.85 或 100 的 20%。"}
    try:
        value = _safe_eval(expr)
    except ZeroDivisionError:
        return {"reply": "这个算式里出现了除以 0，无法计算，请检查一下数字。"}
    except Exception:  # noqa: BLE001
        return {"reply": "这个算式我看不太懂，请用数字和 + - * / ( ) 再写一次，例如：(120+80)*0.85。"}
    pretty = expr.replace("*", " × ").replace("/", " ÷ ").replace("+", " + ").replace("-", " - ")
    pretty = re.sub(r"\s+", " ", pretty).strip()
    return {"reply": f"{pretty} ≈ {_fmt_number(value)}（最多保留 4 位小数）",
            "data":{"expression":expr,"result":round(value,4),"decimal_places":4}}


# ============================================================
# 单位换算
# ============================================================
def _handle_convert(content: str) -> dict[str, Any]:
    text = (content or "").translate(_FULLWIDTH).lower()
    num_match = re.search(r"(-?\d+(?:\.\d+)?)\s*([a-z°]+|摄氏度|华氏度|开尔文|毫米|厘米|千米|公里|英里|英尺|英寸|千克|公斤|斤|磅|盎司|克|米)", text)
    if not num_match:
        return {"reply": "请把要换算的数值带上单位，例如：10 公里等于多少英里、30 摄氏度等于多少华氏度。"}
    value = float(num_match.group(1))
    unit_raw = num_match.group(2)
    unit_norm = unit_raw.replace("°", "")
    source = UNITS.get(unit_norm) or UNITS.get(unit_raw)
    if not source:
        return {"reply": "这个单位我还不会换算，支持长度（米/公里/英里/英尺/英寸）、重量（千克/斤/磅/克/盎司）和温度（摄氏度/华氏度/开尔文）。"}
    rest = text[num_match.end():]
    names=re.findall(r"[a-z°]+|"+"|".join(sorted((k for k in UNITS if not k.isascii() and not k.startswith("°")),key=len,reverse=True)),rest)
    target=None
    if len(names)==1 and names[0] in UNITS and UNITS[names[0]][0]==source[0]:
        target=(names[0].replace("°",""),UNITS[names[0]])
    if target is None:
        examples = {
            "length": "公里/英里/米/英尺",
            "weight": "千克/斤/磅",
            "temp": "摄氏度/华氏度",
        }[source[0]]
        return {"reply": f"想换算成什么单位？例如：{examples}。比如：10 公里等于多少英里。"}
    target_name, target_spec = target

    if source[0] == "temp":
        c = value if unit_norm in ("摄氏度", "c") else (value - 32) * 5 / 9 if unit_norm in ("华氏度", "f") else value - 273.15
        out = c if target_name in ("摄氏度", "c") else (c * 9 / 5 + 32) if target_name in ("华氏度", "f") else c + 273.15
    else:
        out = value * source[1] / target_spec[1]
    if not math.isfinite(out):
        return {"reply":"数值超出可换算范围。"}
    return {"reply": f"{num_match.group(1)} {unit_norm} ≈ {_fmt_number(out)} {target_name}（最多保留 4 位小数）",
            "data":{"value":value,"unit":unit_norm,"target_unit":target_name,"result":round(out,4),"decimal_places":4}}


# ============================================================
# 时间
# ============================================================
CITY_ZONES = {city:COUNTRY_TZ[country][0] for country,(city,_) in COUNTRY_CITY.items() if country in COUNTRY_TZ}
CITY_ZONES.update({"上海":"Asia/Shanghai","广州":"Asia/Shanghai","深圳":"Asia/Shanghai",
                   "爱丁堡":"Europe/London","曼彻斯特":"Europe/London","慕尼黑":"Europe/Berlin",
                   "旧金山":"America/Los_Angeles","洛杉矶":"America/Los_Angeles",
                   "温哥华":"America/Vancouver","墨尔本":"Australia/Melbourne"})


def _city(text):
    names=[name for name in CITY_COORDS if name in text]
    return names[0] if len(names)==1 else None


def _handle_time(db: Session, student: StudentInfo, content: str) -> dict[str, Any]:
    city=_city(content)
    if not city or city not in CITY_ZONES or ZoneInfo is None:
        return {"reply":"请指定一个可核对时区的城市，例如柏林或北京。","data":{"available":False}}
    try:
        current=datetime.now(ZoneInfo(CITY_ZONES[city]))
    except (KeyError,ValueError):
        return {"reply":"当地时区数据暂不可用。","data":{"available":False}}
    return {"reply":f"{city}当地时间 {current:%Y-%m-%d %H:%M}（{CITY_ZONES[city]}）。",
            "data":{"city":city,"timezone":CITY_ZONES[city],"local_time":current.isoformat()}}


# ============================================================
# 天气
# ============================================================
def _http_json(url: str, timeout: int = 8) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "qimei-student-assistant/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 固定 https 接口
        return json.loads(resp.read().decode("utf-8"))


def _handle_weather(db: Session, student: StudentInfo, content: str) -> dict[str, Any]:
    display=_city(content)
    unavailable={"available":False,"city":display}
    if not display:
        return {"reply":"请提供一个明确城市，以便查询当地天气。","data":unavailable}
    if not settings.weather_enabled or (settings.mock_base_services and not settings.demo_weather_enabled):
        return {"reply":f"当前无法获取{display}的实时天气，请查阅当地气象服务。","data":unavailable}
    coords=CITY_COORDS[display]
    lat, lon = coords
    note = "Open-Meteo（https://open-meteo.com/）"
    url = (
        "https://api.open-meteo.com/v1/forecast?latitude="
        f"{lat}&longitude={lon}"
        "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        "&timezone=auto&forecast_days=3"
    )
    try:
        data = _http_json(url)
    except Exception:
        return {"reply":f"{display}天气服务暂时连接不上，请稍后再试。","data":unavailable}
    current = data.get("current") if isinstance(data,dict) else None
    cur = current.get("temperature_2m") if isinstance(current,dict) else None
    def numeric(value):
        return type(value) in (float, int) and -1000 <= value <= 1000 and math.isfinite(value)

    if not numeric(cur) or not isinstance(current.get("time"), str) or not current["time"].strip():
        return {"reply":"没拿到有效的天气数据，请稍后再试。","data":unavailable}
    daily = data.get("daily") if isinstance(data.get("daily"), dict) else {}

    def series(field):
        values = daily.get(field)
        return [v if numeric(v) else None for v in values[:3]] if isinstance(values, list) else []

    feels = current.get("apparent_temperature")
    code = current.get("weather_code")
    desc = WEATHER_CODES.get(code, "天气") if numeric(code) else "天气"
    highs = series("temperature_2m_max")
    lows = series("temperature_2m_min")
    rain = series("precipitation_probability_max")
    codes = series("weather_code")
    lines = [
        f"{display}现在{desc}，气温 {_fmt_number(cur, 1) if cur is not None else '--'}°C"
        + (f"（体感 {_fmt_number(feels, 1)}°C）" if numeric(feels) else "")
    ]
    if highs and lows and None not in (highs[0], lows[0]):
        lines.append(
            f"今天最高 {_fmt_number(highs[0], 1)}°C / 最低 {_fmt_number(lows[0], 0)}°C"
            + (f"，降水概率 {rain[0]}%" if rain and rain[0] is not None and 0 <= rain[0] <= 100 else "")
        )
    for i in range(1, min(3, len(highs), len(lows))):
        if None in (highs[i], lows[i]):
            continue
        day_code = codes[i] if i < len(codes) else None
        day_desc = WEATHER_CODES.get(day_code, "")
        lines.append(
            f"第{i + 1}天：{day_desc}，{_fmt_number(lows[i], 0)}~{_fmt_number(highs[i], 0)}°C"
        )
    pulled=datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines.append(f"{note} 观测时间 {current['time']}，取数时间 {pulled}")
    return {"reply":"\n".join(lines),"data":{"available":True,"city":display,"source":"Open-Meteo",
            "observed_at":current["time"],"retrieved_at":pulled}}


# ============================================================
# 统一入口
# ============================================================
def handle(db: Session, student: StudentInfo, content: str, tool: str | None = None) -> dict[str, Any]:
    tool = tool or detect_tool(content)
    if tool == "time":
        res = _handle_time(db, student, content)
    elif tool == "weather":
        try:
            res = _handle_weather(db, student, content)
        except (TypeError,KeyError,ValueError,AttributeError,OverflowError):
            res = {"reply":"天气数据不完整，请稍后再试。","data":{"available":False,"city":_city(content)}}
    elif tool == "calc":
        res = _handle_calc(content)
    elif tool == "convert":
        res = _handle_convert(content)
    else:
        return {"reply": "这个我还不太会处理，你可以换一种说法问我。", "data": {}}
    res.setdefault("data", {})
    res["data"]["tool"] = tool
    return res
