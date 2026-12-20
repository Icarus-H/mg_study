"""齐镁学生智能助手多语言服务。

能力：
1. 按学生留学国家解析语言（可选手动指定，`auto`/缺省时自动）。
2. 输入归一化：非中文输入先翻译成中文（联网翻译失败时用语言库关键词兜底），
   再交给既有意图识别/工具/知识检索逻辑处理。
3. 回复本地化：中文回复翻译为目标语言，直接返回自然回复正文
   （不再拼接 **答** / **依据** / **补充** / **来源** 四段模板标题）。
4. 翻译链路：Google 翻译公开接口 → MyMemory 公开接口（均无需 API Key）；
   `QIMEI_TRANSLATION_ENABLED=false` 或网络失败时回退为本地语言库/原文。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
import urllib.request
from typing import Any, Iterable

from config import settings
from services import language_library as lib

logger = logging.getLogger("qimei.language")

_CACHE: dict[tuple[str, str, str], str] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_LIMIT = 4000

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_URL_RE = re.compile(r"(https?://[^\s<>\"'）)\]】]+|/qimei/[^\s<>\"'）)\]】]+)")

# 拉丁字母语言识别用高频功能词（仅用于判断输入/回复是否已是目标语言，容错优先）
_LATIN_STOPWORDS: dict[str, set[str]] = {
    "en": {
        "the", "is", "are", "am", "my", "me", "you", "your", "to", "of", "and", "for",
        "please", "what", "how", "can", "could", "do", "does", "have", "has", "with",
        "about", "status", "application", "progress", "help", "hello", "hi", "not", "in",
    },
    "de": {
        "ich", "mein", "meine", "meiner", "ist", "sind", "der", "die", "das", "und", "nicht",
        "bitte", "wie", "was", "wo", "zu", "mit", "für", "fur", "bewerbung", "abbrechen",
        "prüfung", "prufung", "stand", "status", "danke", "hilfe", "hallo", "keine", "vorgang",
        "beendet", "bestehende", "einträge", "eintraege", "bleiben", "unverändert", "unveraendert",
        "welche", "unterlagen", "unterlage", "brauche", "fuer", "ein", "deutschland", "visum",
    },
    "fr": {
        "je", "mon", "ma", "mes", "est", "sont", "le", "la", "les", "des", "une", "un", "avec",
        "pour", "comment", "quoi", "où", "ou", "merci", "demande", "statut", "bonjour", "aide",
        "pas", "cette", "votre", "vos", "dans", "et",
    },
    "es": {
        "yo", "mi", "mis", "es", "son", "el", "la", "los", "las", "una", "un", "con", "para",
        "por", "favor", "como", "cómo", "que", "qué", "dónde", "donde", "estado", "solicitud",
        "hola", "ayuda", "no", "esta", "este", "su", "tus", "en",
    },
    "it": {
        "io", "mio", "mia", "è", "sono", "il", "lo", "la", "gli", "le", "un", "una", "con",
        "per", "come", "cosa", "dove", "grazie", "stato", "domanda", "ciao", "aiuto", "non",
        "questa", "questo", "tuo", "tua", "in", "e",
    },
    "pt": {
        "eu", "meu", "minha", "é", "são", "sao", "o", "a", "os", "as", "um", "uma", "com",
        "para", "por", "favor", "como", "que", "onde", "status", "pedido", "olá", "ola",
        "ajuda", "não", "nao", "esta", "este", "seu", "sua", "em", "e",
    },
}

_TRANSLATION_FALLBACKS: dict[str, str] = {
    "en": "I couldn't translate this reply right now. Please try again in a moment.",
    "de": "Ich konnte diese Antwort gerade nicht übersetzen. Bitte versuche es gleich noch einmal.",
    "fr": "Je n'ai pas pu traduire cette réponse pour le moment. Veuillez réessayer dans un instant.",
    "ja": "現在、この返信を翻訳できませんでした。少し後にもう一度お試しください。",
    "ko": "지금 이 답변을 번역하지 못했습니다. 잠시 후 다시 시도해 주세요.",
    "es": "No pude traducir esta respuesta ahora. Inténtalo de nuevo en unos momentos.",
    "it": "Non sono riuscito a tradurre questa risposta. Riprova tra poco.",
    "pt": "Não consegui traduzir esta resposta agora. Tente novamente em instantes.",
    "ru": "Не удалось перевести этот ответ. Пожалуйста, попробуйте ещё раз чуть позже.",
    "zh": "暂时无法翻译这条回复，请稍后再试。",
}


# ============================================================
# 语言/国家解析
# ============================================================
def normalize_code(value: str | None) -> str | None:
    """把语言代码/语言名归一为内部代码；无法识别返回 None。"""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text in lib.LANGUAGES:
        return text
    for code, meta in lib.LANGUAGES.items():
        if text in (str(meta.get("name", "")).lower(), str(meta.get("native", "")).lower()):
            return code
    return None


def _canonical_country(value: str | None) -> str | None:
    """把国家名/别名归一为规范中文国家名；无法识别返回 None。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    lowered = raw.lower()
    for alias, canonical in lib.COUNTRY_ALIASES.items():
        if alias.lower() == lowered:
            return canonical
    if raw in lib.COUNTRY_LANGUAGE:
        return raw
    for name in lib.COUNTRY_LANGUAGE:
        if name.lower() == lowered:
            return name
    if "中国" in raw:
        return raw
    return None


def language_for_country(country: str | None) -> str:
    """按留学国家返回默认语言；无国家=中文，未知外国国家回退英语。"""
    raw = str(country or "").strip()
    if not raw:
        return lib.DEFAULT_LANGUAGE
    canonical = _canonical_country(raw) or raw
    code = lib.COUNTRY_LANGUAGE.get(canonical)
    if code:
        return code
    if "中国" in canonical:
        return "zh"
    return "en"


def resolve_language(student: Any = None, requested: str | None = None) -> str:
    """解析学生本次对话使用的语言：优先使用主动选择，缺省使用中文。"""
    raw = str(requested or "").strip()
    if raw and raw.lower() != lib.AUTO_LANGUAGE and raw.lower() != "default":
        code = normalize_code(raw)
        if code:
            return code
        country = _canonical_country(raw)
        if country:
            return language_for_country(country)
    return "zh"


def is_auto_language(requested: str | None) -> bool:
    """是否要求自动判断本次会话语言。"""
    raw = str(requested or "").strip().lower()
    return raw in ("", lib.AUTO_LANGUAGE, "default")


def detect_language(text: str | None) -> str | None:
    """根据文本本身猜测语言；无法判断时返回 None。

    只用于 auto 场景和回复译前判断，不替代显式选择。日语假名、韩文、西里尔字母
    优先按字符判断；拉丁字母再按高频功能词打分，避免把短英文误判成其他拉丁语言。
    """
    raw = str(text or "")
    if not raw.strip():
        return None
    if re.search(r"[\u3040-\u30ff]", raw):
        return "ja"
    if re.search(r"[\uac00-\ud7af\u1100-\u11ff]", raw):
        return "ko"
    if re.search(r"[\u0400-\u04ff]", raw):
        return "ru"

    han = len(_CJK_RE.findall(raw))
    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+", raw.lower())
    latin_chars = sum(len(word) for word in words)
    if han and (not words or han * 2 >= latin_chars or han >= 2):
        return "zh"
    if not words:
        return None

    lowered = raw.lower()
    # 德语特有字符、西葡语鼻音/倒问号等强特征优先
    if re.search(r"[ßäöü]", lowered):
        return "de"
    if re.search(r"[ñ¿¡]", lowered):
        return "es"
    if re.search(r"[ãõ]", lowered):
        return "pt"

    scores = {
        code: sum(1 for word in words if word in markers)
        for code, markers in _LATIN_STOPWORDS.items()
    }
    best = max(scores, key=lambda code: scores[code])
    if scores[best] > 0:
        return best
    return "en"


def language_options() -> list[dict[str, str]]:
    return [
        {
            "code": code,
            "name": str(meta.get("name", code)),
            "native": str(meta.get("native", code)),
        }
        for code, meta in lib.LANGUAGES.items()
    ]


def ui_text(language: str | None) -> dict[str, Any]:
    code = normalize_code(language) or "en"
    base = lib.UI_TEXT.get(code) or lib.UI_TEXT.get("en") or lib.UI_TEXT["zh"]
    return {
        "welcome": str(base.get("welcome", "")),
        "placeholder": str(base.get("placeholder", "")),
        "language_label": str(base.get("language_label", "Language")),
        "auto_language": str(base.get("auto_language", "Auto")),
        "notice": str(base.get("notice", "")),
        "suggestions": [str(s) for s in (base.get("suggestions") or [])],
    }


def language_payload(student: Any = None, requested: str | None = None) -> dict[str, Any]:
    """前端 `/chat/language` 接口数据（含欢迎语、快捷问题、语言选项）。"""
    code = resolve_language(student, requested)
    meta = lib.LANGUAGES.get(code, lib.LANGUAGES[lib.DEFAULT_LANGUAGE])
    auto = not requested or str(requested).strip().lower() in ("", lib.AUTO_LANGUAGE, "default")
    return {
        "language": code,
        "reply_language": "zh", "offline_intent_languages": ["zh","en","de","ja"],
        "language_name": meta.get("name", code),
        "language_native": meta.get("native", code),
        "country": getattr(student, "abroad_country", None) if student is not None else None,
        "auto": auto,
        "requested": lib.AUTO_LANGUAGE if auto else code,
        "options": language_options(),
        "ui": ui_text(code),
    }


# ============================================================
# 翻译
# ============================================================
def _provider_code(code: str, provider: str) -> str:
    meta = lib.LANGUAGES.get(code) or lib.LANGUAGES[lib.DEFAULT_LANGUAGE]
    return str(meta.get(provider) or code)


def _protect_urls(text: str) -> tuple[str, list[str]]:
    urls: list[str] = []

    def repl(match: re.Match[str]) -> str:
        urls.append(match.group(0))
        return f"{{{{QMURL{len(urls) - 1}}}}}"

    return _URL_RE.sub(repl, text), urls


def _restore_urls(text: str, urls: list[str]) -> str:
    for idx, url in enumerate(urls):
        text = text.replace(f"{{{{QMURL{idx}}}}}", url)
    return text


def _http_get_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; qimei-assistant/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 固定 https 翻译接口
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _google_translate(text: str, source: str, target: str) -> str | None:
    params = urllib.parse.urlencode(
        {"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": text}
    )
    url = "https://translate.googleapis.com/translate_a/single?" + params
    try:
        data = _http_get_json(url, settings.translation_timeout)
        segments = data[0] if isinstance(data, list) and data else None
        if not isinstance(segments, list):
            return None
        out = "".join(
            seg[0]
            for seg in segments
            if isinstance(seg, list) and seg and isinstance(seg[0], str)
        )
        return out or None
    except Exception as exc:  # noqa: BLE001
        logger.debug("google translate failed: %s", exc)
        return None


def _mymemory_translate(text: str, source: str, target: str) -> str | None:
    if len(text) > 450:
        return None
    params = urllib.parse.urlencode({"q": text, "langpair": f"{source}|{target}"})
    url = "https://api.mymemory.translated.net/get?" + params
    try:
        data = _http_get_json(url, settings.translation_timeout)
        value = (data.get("responseData") or {}).get("translatedText") if isinstance(data, dict) else None
        if not isinstance(value, str) or not value.strip():
            return None
        if value.upper().startswith("MYMEMORY WARNING"):
            return None
        return value
    except Exception as exc:  # noqa: BLE001
        logger.debug("mymemory translate failed: %s", exc)
        return None


def _split_text(text: str, limit: int = 1000) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    rest = text
    while rest:
        if len(rest) <= limit:
            parts.append(rest)
            break
        cut = rest.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = max(rest.rfind(ch, 0, limit) for ch in "。！？，；、.!?,;")
        if cut < limit // 2:
            cut = limit - 1
        parts.append(rest[: cut + 1])
        rest = rest[cut + 1 :]
    return parts


def _translate(text: str, target: str, source: str = "zh", *, allow_reply: bool = False) -> str | None:
    """翻译文本；失败返回 None（调用方决定回退策略）。

    allow_reply=False 时保留旧的白名单/mock 门禁，只翻译公开固定控件文本；
    最终学生回复会单独走 allow_reply=True（仅受 translation_enabled 控制）。
    """
    if text is None:
        return None
    if not str(text).strip():
        return str(text)
    target_code = normalize_code(target) or target
    source_code = source if source == "auto" else (normalize_code(source) or source)
    if target_code not in lib.LANGUAGES:
        return None
    if source_code != "auto" and source_code == target_code:
        return str(text)
    if not settings.translation_enabled:
        return None
    if not allow_reply:
        # 仅可翻译公开的固定控件文本。不外发用户提问、数据回复或记忆。
        if (settings.mock_base_services
                or text not in {"打开对应页面", "查看申请进度", "查看考试安排", "查看详情"}):
            return None
    key = (source_code, target_code, str(text))
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
    if cached is not None:
        return cached

    g_source = "auto" if source_code == "auto" else _provider_code(source_code, "google")
    g_target = _provider_code(target_code, "google")
    m_source = _provider_code("zh" if source_code == "auto" and _CJK_RE.search(str(text)) else source_code, "mymemory") if source_code != "auto" else (
        "zh-CN" if _CJK_RE.search(str(text)) else "en-GB"
    )
    m_target = _provider_code(target_code, "mymemory")

    protected, urls = _protect_urls(str(text))
    out_lines: list[str] = []
    for line in protected.split("\n"):
        if not line.strip():
            out_lines.append(line)
            continue
        pieces: list[str] = []
        for piece in _split_text(line):
            translated = _google_translate(piece, g_source, g_target)
            if translated is None:
                translated = _mymemory_translate(piece, m_source, m_target)
            if translated is None:
                return None
            pieces.append(translated)
        out_lines.append("".join(pieces))
    result = _restore_urls("\n".join(out_lines), urls)
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_LIMIT:
            _CACHE.pop(next(iter(_CACHE)), None)
        _CACHE[key] = result
    return result


def translate_text(text: str, target: str, source: str = "zh") -> str:
    """翻译公开固定文本；失败时回退原文，保证对话不中断。"""
    result = _translate(text, target, source)
    return result if result is not None else text


def translate_final_reply(text: str, target: str, source: str = "auto") -> str:
    """翻译最终展示给学生的回复正文，保证输出与所选语言一致。

    - 目标为中文、文本为空或翻译开关关闭：原样返回。
    - 文本已由本地结果/模型生成为目标语言：不重复调用翻译。
    - 翻译失败：返回目标语言的简短兜底提示，避免出现中英/多语言混排。
    """
    raw = str(text or "")
    target_code = normalize_code(target) or target
    if not raw.strip() or target_code == "zh" or target_code not in lib.LANGUAGES:
        return raw
    if not settings.translation_enabled:
        return raw
    if source in ("auto", None) and detect_language(raw) == target_code:
        return raw
    result = _translate(raw, target_code, source or "auto", allow_reply=True)
    if result is not None:
        return result
    logger.warning("final reply translation failed; returning localized fallback")
    return _TRANSLATION_FALLBACKS.get(target_code, raw)


def localize_label(text: str, language: str) -> str:
    """把助手的界面标签/建议等中文文案本地化（失败回退中文）。"""
    code = normalize_code(language)
    if not code or code == "zh" or not text:
        return text
    result = _translate(text, code, "zh")
    return result if result is not None else text


def _apply_lexicon(text: str, language: str) -> str:
    """离线归一：把各语言常见意图词/地名替换为中文关键词。"""
    aliases: dict[str, str] = {}
    aliases.update(lib.CITY_ALIASES)
    for alias, canonical in lib.COUNTRY_ALIASES.items():
        aliases.setdefault(alias, canonical)
    aliases.update(lib.KEYWORD_ALIASES.get(language, {}))
    result = text
    for alias in sorted(aliases, key=len, reverse=True):
        replacement = aliases[alias]
        if not alias:
            continue
        if _CJK_RE.search(alias):
            result = result.replace(alias, replacement)
        else:
            pattern = r"(?<![A-Za-zÀ-ÖØ-öø-ÿ])" + re.escape(alias) + r"(?![A-Za-zÀ-ÖØ-öø-ÿ])"
            result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
    return result


def normalize_input(text: str, language: str | None) -> str:
    """输入只在本地归一，混合文本也保留已知关键词。"""
    original = str(text or "")
    code = normalize_code(language) or "zh"
    for command, forms in {
        "继续下一项": ("continue next", "next item", "weiter", "次へ"),
        "放弃全部": ("cancel all", "alles abbrechen", "すべてキャンセル"),
        "确认设置": ("confirm reminder", "erinnerung bestätigen", "リマインダーを確定"),
    }.items():
        if original.strip().casefold() in forms:
            return command
    aliases = {
        "转人工": ("human agent", "talk to a human", "human support", "mit einem menschen", "mitarbeiter", "有人対応", "担当者"),
        "取消操作": ("cancel", "abbrechen", "キャンセル"),
        "退订": ("unsubscribe", "abbestellen", "配信停止"),
        "紧急求助": ("emergency", "notfall", "緊急", "救急"),
        "考试时间": ("exam time", "exam schedule", "prüfungstermin", "試験はいつ", "試験日"),
        "申请进度": ("application status", "bewerbungsstatus", "stand meiner bewerbung",
                   "status meiner bewerbung", "申請状況"),
    }
    for canonical, terms in aliases.items():
        for term in terms:
            original = re.sub(r"(?<![A-Za-z])" + re.escape(term) + r"(?![A-Za-z])", canonical, original, flags=re.I)
    return _apply_lexicon(original, code if code != "zh" else "en")


def format_reply(
    body: str,
    language: str | None,
    *,
    basis: str | Iterable[str] | None = None,
    extra: str | Iterable[str] | None = None,
    sources: Iterable[Any] | None = None,
) -> str:
    """返回自然语言回复正文（不再输出 **答**/**依据**/**补充**/**来源** 模板标题）。

    basis/extra/sources 参数保留用于兼容旧调用方，但不再拼接到回复中。
    """
    code = normalize_code(language) or "zh"
    text = str(body or "").strip()
    if code == "zh" or not text:
        return text
    return translate_text(text, code, "zh")


# 只对确定的结果本地化，查询明细、风险处置和未知结果保留原文。
_LOCAL_RESULTS = {
    "idle": ("There is no action in progress.", "Es läuft kein Vorgang.", "進行中の操作はありません。"),
    "cancel": ("Action stopped. Existing records are unchanged.",
               "Vorgang beendet. Bestehende Einträge bleiben unverändert.",
               "操作を中止しました。登録済みの内容に変更はありません。"),
    "unsubscribe": ("Marketing messages about further study have been stopped.",
                    "Werbenachrichten zum weiteren Studium wurden abbestellt.",
                    "進学に関する広告の配信を停止しました。"),
    "sent": ("The person responsible has been notified. A response is pending.",
             "Die zuständige Person wurde benachrichtigt. Die Antwort steht noch aus.",
             "担当者に通知しました。返答をお待ちください。"),
    "pending": ("Delivery is unconfirmed. Please contact your advisor directly.",
                "Zustellung unbestätigt. Bitte kontaktieren Sie Ihre Beratung direkt.",
                "通知の到達は未確認です。担当者に直接ご連絡ください。"),
    "location": ("In immediate danger, contact local emergency services now. Where are you currently?",
                 "Bei akuter Gefahr sofort den örtlichen Notdienst rufen. Wo sind Sie gerade?",
                 "危険が迫っている場合は、直ちに現地の緊急窓口に連絡してください。今どこにいますか？"),
    "exam": ("Which country and exam should I check? Please give the full exam name.",
             "Für welches Land und welche Prüfung? Bitte nennen Sie den vollständigen Prüfungsnamen.",
             "どの国の試験ですか？試験の正式名称も教えてください。"),
}


def local_result(intent: str, language: str, data: dict, text: str) -> tuple[str, str]:
    codes = ("en", "de", "ja")
    if language not in codes:
        return text, "zh"
    key = None
    if intent == "progress_query" and "progress" in data:
        if not data["progress"]:
            return (
                "No application records found. Ask your advisor to check whether your records are up to date.",
                "Keine Bewerbung gefunden. Bitte fragen Sie Ihre Studienberatung, ob die Daten aktuell sind.",
                "出願記録が見つかりません。担当者にデータの更新状況をご確認ください。",
            )[codes.index(language)], language
        # 申请明细中的学校/经办人/联系方式由最终回复统一按所选语言翻译；
        # 这里直接返回中文原文并标记 reply_language="zh"，由 chat_service 完成输出前翻译。
        return text, "zh"
    if intent == "cancel":
        key = "cancel" if data.get("had_requests") else "idle"
    elif intent == "unsubscribe":
        key = "unsubscribe"
    elif intent == "human_handover" and data.get("handover"):
        if data["handover"].get("duplicate"):
            return ("Your request is still pending. No duplicate was sent.",
                    "Ihre Anfrage ist noch offen. Sie wurde nicht erneut gesendet.",
                    "担当者の対応待ちです。重複送信はしていません。")[codes.index(language)], language
        key = "sent" if data["handover"].get("notified") else "pending"
    elif intent == "emergency" and not data.get("peer_help") and data.get("resources") and not data["resources"][0].get("phone"):
        key = "location"
    elif intent == "academic_query" and "具体是哪一门考试" in text:
        key = "exam"
    if key:
        return _LOCAL_RESULTS[key][codes.index(language)], language
    return text, "zh"
