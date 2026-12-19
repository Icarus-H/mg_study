"""齐镁学生智能助手多语言语言库（自有静态资源，不依赖外部包）。

说明：
- 语言元数据、国家→语言映射、界面文案、快捷问题都集中在这里。
- 输入/回复的语言切换由 language_service 完成：国家映射决定默认语言，
  学生也可以在界面上手动选择语言；中文以外的输入会先归一化为中文再交给
  现有意图识别/工具/知识检索逻辑处理，回复再翻译为目标语言。
- 新增语言时只需在本文件的 LANGUAGES / UI_TEXT 等表里
  追加对应语言条目即可。
"""
from __future__ import annotations

# ============================================================
# 语言元数据
# ============================================================
LANGUAGES: dict[str, dict[str, str]] = {
    "zh": {"name": "中文", "native": "中文", "google": "zh-CN", "mymemory": "zh-CN"},
    "en": {"name": "英语", "native": "English", "google": "en", "mymemory": "en-GB"},
    "de": {"name": "德语", "native": "Deutsch", "google": "de", "mymemory": "de-DE"},
    "fr": {"name": "法语", "native": "Français", "google": "fr", "mymemory": "fr-FR"},
    "ja": {"name": "日语", "native": "日本語", "google": "ja", "mymemory": "ja-JP"},
    "ko": {"name": "韩语", "native": "한국어", "google": "ko", "mymemory": "ko-KR"},
    "es": {"name": "西班牙语", "native": "Español", "google": "es", "mymemory": "es-ES"},
    "it": {"name": "意大利语", "native": "Italiano", "google": "it", "mymemory": "it-IT"},
    "pt": {"name": "葡萄牙语", "native": "Português", "google": "pt", "mymemory": "pt-PT"},
    "ru": {"name": "俄语", "native": "Русский", "google": "ru", "mymemory": "ru-RU"},
}
DEFAULT_LANGUAGE = "zh"
AUTO_LANGUAGE = "auto"

# ============================================================
# 国家/地区 → 语言（键为国家规范中文名；别名在 language_service 中归一）
# ============================================================
COUNTRY_LANGUAGE: dict[str, str] = {
    # 中文地区
    "中国": "zh", "中国香港": "zh", "中国澳门": "zh", "中国台湾": "zh",
    "新加坡": "zh", "马来西亚": "zh",
    # 英语国家
    "英国": "en", "美国": "en", "澳大利亚": "en", "新西兰": "en", "加拿大": "en",
    "爱尔兰": "en", "印度": "en", "菲律宾": "en", "南非": "en",
    "荷兰": "en", "瑞典": "en", "挪威": "en", "丹麦": "en", "芬兰": "en",
    "波兰": "en", "捷克": "en", "匈牙利": "en", "希腊": "en",
    "泰国": "en", "越南": "en", "印度尼西亚": "en", "阿联酋": "en", "迪拜": "en", "卡塔尔": "en",
    # 德语国家
    "德国": "de", "奥地利": "de", "瑞士": "de",
    # 法语国家
    "法国": "fr", "比利时": "fr", "摩纳哥": "fr",
    # 日语 / 韩语
    "日本": "ja", "韩国": "ko",
    # 西班牙语国家
    "西班牙": "es", "墨西哥": "es", "阿根廷": "es", "哥伦比亚": "es", "智利": "es", "秘鲁": "es",
    # 意大利语 / 葡萄牙语 / 俄语
    "意大利": "it", "葡萄牙": "pt", "巴西": "pt",
    "俄罗斯": "ru", "白俄罗斯": "ru", "哈萨克斯坦": "ru", "乌克兰": "ru",
}

# 常见国家别名（中/英文及常见写法）→ 规范国家名
COUNTRY_ALIASES: dict[str, str] = {
    "澳洲": "澳大利亚", "大马": "马来西亚", "坡县": "新加坡", "香港": "中国香港",
    "Germany": "德国", "Deutschland": "德国", "Austria": "奥地利", "Switzerland": "瑞士",
    "UK": "英国", "United Kingdom": "英国", "Britain": "英国", "England": "英国",
    "USA": "美国", "United States": "美国", "America": "美国", "Canada": "加拿大",
    "Australia": "澳大利亚", "New Zealand": "新西兰", "Ireland": "爱尔兰",
    "France": "法国", "Belgium": "比利时", "Monaco": "摩纳哥",
    "Japan": "日本", "Korea": "韩国", "South Korea": "韩国",
    "Singapore": "新加坡", "Malaysia": "马来西亚", "Thailand": "泰国", "Vietnam": "越南",
    "Spain": "西班牙", "Mexico": "墨西哥", "Argentina": "阿根廷", "Chile": "智利", "Peru": "秘鲁",
    "Italy": "意大利", "Portugal": "葡萄牙", "Brazil": "巴西",
    "Russia": "俄罗斯", "Netherlands": "荷兰", "Sweden": "瑞典", "Norway": "挪威",
    "Denmark": "丹麦", "Finland": "芬兰", "Poland": "波兰",
}

# 城市/地点别名（供离线关键词归一化使用；联网翻译时中文名会由翻译结果给出）
CITY_ALIASES: dict[str, str] = {
    "Beijing": "北京", "Shanghai": "上海", "Hong Kong": "香港", "Singapore": "新加坡",
    "Berlin": "柏林", "Munich": "慕尼黑", "London": "伦敦", "Manchester": "曼彻斯特",
    "New York": "纽约", "Los Angeles": "洛杉矶", "San Francisco": "旧金山",
    "Toronto": "多伦多", "Vancouver": "温哥华", "Sydney": "悉尼", "Melbourne": "墨尔本",
    "Tokyo": "东京", "Seoul": "首尔", "Paris": "巴黎", "Bangkok": "曼谷",
    "Kuala Lumpur": "吉隆坡", "Rome": "罗马", "Madrid": "马德里",
}

# ============================================================
# 界面文案（欢迎语、输入框提示、语言选择、提示语、快捷问题）
# ============================================================
UI_TEXT: dict[str, dict[str, object]] = {
    "zh": {
        "welcome": "你好{name}！我是齐镁学生智能助手，可以陪你聊情绪、查学业与申请进度、解答海外生活问题，也可以介绍提升课程与留学优惠。想从哪里开始？",
        "placeholder": "和助手说说你的近况、学业、生活或申请问题…（Enter 发送，Shift+Enter 换行）",
        "language_label": "语言",
        "auto_language": "按留学国家（自动）",
        "notice": "助手为 AI，不能替代专业心理咨询或医疗诊断；涉及生命安全时会启动人工介入并通知班主任（保密例外）。",
        "suggestions": [
            "最近压力很大，整夜睡不着",
            "帮我看看最近的学业节点",
            "我想了解新加坡的医疗就医",
            "查询我的申请进度",
        ],
    },
    "en": {
        "welcome": "Hello {name}! I'm the Qimei Student Assistant. I can talk with you about how you feel, check your study tasks and application progress, answer overseas-life questions, and introduce courses and offers. Where would you like to start?",
        "placeholder": "Tell me about your day, studies, life or application… (Enter to send, Shift+Enter for a new line)",
        "language_label": "Language",
        "auto_language": "Based on study country (auto)",
        "notice": "The assistant is AI and cannot replace professional psychological counseling or medical diagnosis. If your life is at risk, human staff will be alerted and your class teacher notified (confidentiality exception).",
        "suggestions": [
            "I've been very stressed and can't sleep",
            "Show me my upcoming academic deadlines",
            "I'd like to know about healthcare in Singapore",
            "Check my application progress",
        ],
    },
    "de": {
        "welcome": "Hallo {name}! Ich bin der Qimei-Studentenassistent. Ich kann mit dir über deine Gefühle sprechen, deine Studienaufgaben und deinen Bewerbungsfortschritt prüfen, Fragen zum Leben im Ausland beantworten und Kurse sowie Angebote vorstellen. Womit möchtest du beginnen?",
        "placeholder": "Erzähl mir von deinem Alltag, Studium, Leben oder deiner Bewerbung… (Enter senden, Umschalt+Enter für neue Zeile)",
        "language_label": "Sprache",
        "auto_language": "Nach Studienland (automatisch)",
        "notice": "Der Assistent ist KI und ersetzt keine professionelle psychologische Beratung oder medizinische Diagnose. Bei Lebensgefahr werden Mitarbeitende eingeschaltet und deine Klassenlehrkraft informiert (Ausnahme von der Vertraulichkeit).",
        "suggestions": [
            "Ich bin sehr gestresst und kann nicht schlafen",
            "Zeig mir meine nächsten Studienfristen",
            "Ich möchte etwas über die Gesundheitsversorgung in Singapur wissen",
            "Meinen Bewerbungsfortschritt prüfen",
        ],
    },
    "fr": {
        "welcome": "Bonjour {name} ! Je suis l'assistant étudiant Qimei. Je peux discuter de ton ressenti, vérifier tes échéances académiques et ta progression, répondre à tes questions sur la vie à l'étranger et te présenter des cours et des offres. Par quoi souhaites-tu commencer ?",
        "placeholder": "Parle-moi de ta journée, de tes études, de ta vie ou de ta candidature… (Entrée pour envoyer, Maj+Entrée pour une nouvelle ligne)",
        "language_label": "Langue",
        "auto_language": "Selon le pays d'études (auto)",
        "notice": "L'assistant est une IA et ne remplace pas un accompagnement psychologique professionnel ni un diagnostic médical. En cas de danger vital, une intervention humaine est déclenchée et ton professeur référent est prévenu (exception à la confidentialité).",
        "suggestions": [
            "Je suis très stressé et je n'arrive pas à dormir",
            "Montre-moi mes prochaines échéances académiques",
            "Je voudrais des informations sur les soins médicaux à Singapour",
            "Vérifier l'avancement de ma candidature",
        ],
    },
    "ja": {
        "welcome": "こんにちは、{name}さん！齊鎂（Qimei）学生アシスタントです。気持ちの相談、学業・出願の進捗確認、海外生活の質問への回答、講座やお得な情報の紹介ができます。どこから始めましょうか？",
        "placeholder": "近況や学業、生活、出願について話してみてください…（Enterで送信、Shift+Enterで改行）",
        "language_label": "言語",
        "auto_language": "留学先の国に合わせる（自動）",
        "notice": "このアシスタントはAIであり、専門的な心理カウンセリングや医療診断の代わりにはなりません。生命の危険がある場合は、スタッフが対応し担任の先生に通知します（守秘義務の例外）。",
        "suggestions": [
            "最近とてもストレスで眠れません",
            "次回の学業の締め切りを確認したい",
            "シンガポールの医療について知りたい",
            "出願の進捗を確認したい",
        ],
    },
    "ko": {
        "welcome": "안녕하세요, {name}님! 저는 치메이(Qimei) 학생 어시스턴트입니다. 고민 상담, 학업·지원 진행 상황 확인, 해외 생활 질문 답변, 과정·혜택 안내를 도와드릴 수 있어요. 어디서부터 시작할까요?",
        "placeholder": "요즘 근황, 학업, 생활, 지원에 대해 이야기해 주세요… (Enter로 전송, Shift+Enter로 줄바꿈)",
        "language_label": "언어",
        "auto_language": "유학 국가 기준 (자동)",
        "notice": "이 도우미는 AI이며 전문 심리 상담이나 의학적 진단을 대신할 수 없습니다. 생명이 위험한 경우 담당 직원이 개입하고 담임 선생님에게 알립니다(비밀 유지 예외).",
        "suggestions": [
            "요즘 스트레스가 심해서 잠을 못 자요",
            "다가오는 학업 마감 일정을 보여 주세요",
            "싱가포르의 의료 이용에 대해 알고 싶어요",
            "지원 진행 상황을 확인하고 싶어요",
        ],
    },
    "es": {
        "welcome": "¡Hola, {name}! Soy el asistente estudiantil de Qimei. Puedo hablar contigo sobre cómo te sientes, revisar tus tareas académicas y tu progreso de solicitud, responder preguntas sobre la vida en el extranjero y presentarte cursos y ofertas. ¿Por dónde quieres empezar?",
        "placeholder": "Cuéntame sobre tu día, estudios, vida o solicitud… (Enter para enviar, Mayús+Enter para nueva línea)",
        "language_label": "Idioma",
        "auto_language": "Según el país de estudios (auto)",
        "notice": "El asistente es una IA y no sustituye la atención psicológica profesional ni el diagnóstico médico. Si hay riesgo para tu vida, se activará ayuda humana y se avisará a tu profesor tutor (excepción de confidencialidad).",
        "suggestions": [
            "Últimamente tengo mucho estrés y no puedo dormir",
            "Muéstrame mis próximas fechas académicas",
            "Quiero saber sobre atención médica en Singapur",
            "Consultar el progreso de mi solicitud",
        ],
    },
    "it": {
        "welcome": "Ciao {name}! Sono l'assistente studenti di Qimei. Posso parlare con te di come ti senti, controllare i tuoi impegni di studio e i progressi della candidatura, rispondere a domande sulla vita all'estero e presentarti corsi e offerte. Da dove vuoi iniziare?",
        "placeholder": "Raccontami della tua giornata, degli studi, della vita o della candidatura… (Invio per inviare, Maiusc+Invio per andare a capo)",
        "language_label": "Lingua",
        "auto_language": "In base al paese di studio (auto)",
        "notice": "L'assistente è un'IA e non sostituisce un supporto psicologico professionale né una diagnosi medica. Se la tua vita è in pericolo, verrà attivato l'intervento umano e avvisato il tuo docente tutor (eccezione alla riservatezza).",
        "suggestions": [
            "Ultimamente sono molto stressato e non riesco a dormire",
            "Mostrami le prossime scadenze accademiche",
            "Vorrei informazioni sull'assistenza sanitaria a Singapore",
            "Controlla i progressi della mia candidatura",
        ],
    },
    "pt": {
        "welcome": "Olá, {name}! Sou o assistente estudantil da Qimei. Posso conversar sobre como você se sente, verificar suas tarefas acadêmicas e o progresso da candidatura, responder a perguntas sobre a vida no exterior e apresentar cursos e ofertas. Por onde quer começar?",
        "placeholder": "Conte-me sobre o seu dia, estudos, vida ou candidatura… (Enter para enviar, Shift+Enter para nova linha)",
        "language_label": "Idioma",
        "auto_language": "Conforme o país de estudo (auto)",
        "notice": "O assistente é uma IA e não substitui aconselhamento psicológico profissional nem diagnóstico médico. Se houver risco de vida, a equipe humana será acionada e seu professor responsável será notificado (exceção de confidencialidade).",
        "suggestions": [
            "Ultimamente estou muito estressado e não consigo dormir",
            "Mostre minhas próximas datas acadêmicas",
            "Quero saber sobre atendimento médico em Singapura",
            "Verificar o progresso da minha candidatura",
        ],
    },
    "ru": {
        "welcome": "Здравствуйте, {name}! Я студенческий помощник Qimei. Могу поговорить о ваших чувствах, проверить учебные задачи и статус заявки, ответить на вопросы о жизни за рубежом, рассказать о курсах и предложениях. С чего начнём?",
        "placeholder": "Расскажите о вашем дне, учёбе, жизни или заявке… (Enter — отправить, Shift+Enter — новая строка)",
        "language_label": "Язык",
        "auto_language": "По стране учёбы (авто)",
        "notice": "Помощник — это ИИ и не заменяет профессиональную психологическую помощь или медицинскую диагностику. Если вашей жизни угрожает опасность, будут подключены сотрудники и уведомлён куратор (исключение из конфиденциальности).",
        "suggestions": [
            "В последнее время я очень переживаю и не могу спать",
            "Покажи мои ближайшие учебные дедлайны",
            "Хочу узнать о медицинской помощи в Сингапуре",
            "Проверить статус моей заявки",
        ],
    },
}

# ============================================================
# 离线关键词归一化（联网翻译不可用时兜底；联网时以翻译结果为主）
# 目标：把各语言常见意图/工具词替换为中文关键词，供既有中文规则识别。
# ============================================================
KEYWORD_ALIASES: dict[str, dict[str, str]] = {
    "en": {
        "weather": "天气", "forecast": "天气", "temperature": "温度", "rain": "下雨",
        "what time": "现在几点", "current time": "现在几点", "date": "日期",
        "calculate": "计算", "convert": "换算", "remind": "提醒", "alarm": "提醒",
        "exam": "考试", "deadline": "截止", "progress": "进度", "application": "申请",
        "medical": "医疗", "hospital": "医院", "doctor": "就医", "visa": "签证",
        "link": "链接", "page": "页面", "human": "人工", "helper": "助手",
    },
    "de": {
        "Wetter": "天气", "Vorhersage": "天气", "Temperatur": "温度", "Regen": "下雨",
        "Uhrzeit": "现在几点", "rechnen": "计算", "umrechnen": "换算",
        "Erinnerung": "提醒", "Prüfung": "考试", "Frist": "截止", "Fortschritt": "进度",
        "Bewerbung": "申请", "Krankenhaus": "医院", "Arzt": "就医", "Visum": "签证",
        "Link": "链接", "Seite": "页面", "Mensch": "人工",
    },
    "fr": {
        "météo": "天气", "prévision": "天气", "température": "温度", "pluie": "下雨",
        "heure": "现在几点", "calculer": "计算", "convertir": "换算", "rappel": "提醒",
        "examen": "考试", "échéance": "截止", "progression": "进度", "candidature": "申请",
        "hôpital": "医院", "médecin": "就医", "visa": "签证", "lien": "链接", "page": "页面",
    },
    "es": {
        "tiempo": "天气", "clima": "天气", "temperatura": "温度", "lluvia": "下雨",
        "hora": "现在几点", "calcular": "计算", "convertir": "换算", "recordatorio": "提醒",
        "examen": "考试", "plazo": "截止", "progreso": "进度", "solicitud": "申请",
        "hospital": "医院", "médico": "就医", "visa": "签证", "enlace": "链接", "página": "页面",
    },
    "it": {
        "meteo": "天气", "previsione": "天气", "temperatura": "温度", "pioggia": "下雨",
        "ora": "现在几点", "calcolare": "计算", "convertire": "换算", "promemoria": "提醒",
        "esame": "考试", "scadenza": "截止", "progresso": "进度", "candidatura": "申请",
        "ospedale": "医院", "medico": "就医", "visto": "签证", "link": "链接", "pagina": "页面",
    },
    "pt": {
        "tempo": "天气", "clima": "天气", "temperatura": "温度", "chuva": "下雨",
        "hora": "现在几点", "calcular": "计算", "converter": "换算", "lembrete": "提醒",
        "exame": "考试", "prazo": "截止", "progresso": "进度", "candidatura": "申请",
        "hospital": "医院", "médico": "就医", "visto": "签证", "link": "链接", "página": "页面",
    },
    "ru": {
        "погода": "天气", "прогноз": "天气", "температура": "温度", "дождь": "下雨",
        "время": "现在几点", "вычислить": "计算", "перевести": "换算", "напоминание": "提醒",
        "экзамен": "考试", "дедлайн": "截止", "прогресс": "进度", "заявка": "申请",
        "больница": "医院", "врач": "就医", "виза": "签证", "ссылка": "链接", "страница": "页面",
    },
    "ja": {
        "天気": "天气", "気温": "温度", "雨": "下雨", "何時": "现在几点",
        "計算": "计算", "換算": "换算", "リマインド": "提醒", "試験": "考试",
        "締め切り": "截止", "進捗": "进度", "出願": "申请", "病院": "医院",
        "医者": "就医", "ビザ": "签证", "リンク": "链接", "ページ": "页面",
    },
    "ko": {
        "날씨": "天气", "기온": "温度", "비": "下雨", "몇 시": "现在几点",
        "계산": "计算", "변환": "换算", "알림": "提醒", "시험": "考试",
        "마감": "截止", "진행": "进度", "지원": "申请", "병원": "医院",
        "의사": "就医", "비자": "签证", "링크": "链接", "페이지": "页面",
    },
}
