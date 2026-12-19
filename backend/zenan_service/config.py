"""zenan_service 配置：环境变量 + 根目录/服务目录 .env，不硬编码密钥。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote_plus

SERVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVICE_DIR.parents[1]
DEFAULT_CORS_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


def _load_env_file(path: Path) -> None:
    """把 .env 中的键值写入 os.environ（已存在的键不覆盖）。"""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def _cors_origins(raw: str) -> tuple[str, ...]:
    """逗号分隔的精确 Origin 白名单；拒绝通配符和非 HTTP(S) 值。"""
    origins: list[str] = []
    for item in raw.split(","):
        origin = item.strip().rstrip("/")
        if not origin.startswith(("http://", "https://")) or "*" in origin:
            continue
        if origin not in origins:
            origins.append(origin)
    return tuple(origins) or DEFAULT_CORS_ORIGINS


@dataclass
class Settings:
    service_name: str = "zenan_service"
    service_version: str = "0.1.0"
    port: int = 8002
    mock_base_services: bool = True
    # 业务接口默认必须携带共享登录态的 X-Session-Token；仅隔离演示/旧单测可关。
    auth_required: bool = True
    # 精确的浏览器 Origin 白名单，禁止 "*"。
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS

    # 数据库（与 lvqing 共用 education_service；不可用时默认降级本地 SQLite 便于自测）
    database_url: str = ""
    db_fallback_to_sqlite: bool = True
    data_dir: Path = field(default_factory=lambda: SERVICE_DIR / "data")

    # 独立审计走俊杰 M0-04 /api/junjie/audit/check；正式模式必须取得审计日志编号。
    # 以下 Dify 配置仅保留给抽取/润色等其他工作流及旧版客户端兼容，不再是正式审计出口。
    junjie_audit_url: str = "http://127.0.0.1:8005/api/junjie/audit/check"
    # 俊杰 M0-04 要求的可选服务间凭证头 X-Audit-Token；为空时不发该头（对方会阻断，不会放行）。
    junjie_audit_token: str = ""

    # Dify 共享实例（抽取、润色、规则草案等工作流）
    dify_base_url: str = ""
    dify_api_key: str = ""
    audit_app_name: str = "EX-01_audit_review"
    audit_model_name: str = "deepseek-v4-flash"
    audit_timeout_seconds: float = 20.0
    audit_confidence_threshold: float = 0.85
    audit_prompt_version: str = "audit_system_v2"
    payload_max_chars: int = 20000
    context_max_chars: int = 8000

    # M3-12 写操作安全
    write_confirm_ttl_seconds: int = 600
    write_compensate_window_minutes: int = 1440

    # M1-01/M1-02 输入解析与信息抽取（Dify 工作流：规则 + LLM 双通道）
    extract_app_name: str = "EX-02_profile_extract"
    extract_api_key: str = ""
    extract_timeout_seconds: float = 30.0
    extract_max_chars: int = 20000
    asr_app_name: str = "dify-audio-to-text"
    asr_api_key: str = ""
    asr_timeout_seconds: float = 60.0
    max_upload_bytes: int = 5242880
    max_audio_bytes: int = 10485760

    # M1-05 自然语言规则修改（Dify 工作流：把修改指令转成结构化规则）
    rule_edit_app_name: str = "EX-04_rule_edit"
    rule_edit_api_key: str = ""
    rule_edit_timeout_seconds: float = 30.0

    # M1-06 推荐理由润色（Dify 工作流：只润色规则级推荐理由，不给模型看内部维度/权重口径）
    report_polish_app_name: str = "EX-05_report_polish"
    report_polish_api_key: str = ""
    report_polish_timeout_seconds: float = 30.0

    # M1-06 报告叙述生成（Dify 工作流：基于规则结论生成自然语言叙述，不改变规则裁决）
    report_generate_app_name: str = "EX-06_report_generate"
    report_generate_api_key: str = ""
    report_generate_timeout_seconds: float = 30.0

    # M3-02 自然语言查询解析（Dify 工作流：规则打底 + LLM 补漏，权限服务端强制）
    lead_query_app_name: str = "EX-07_lead_query_parse"
    lead_query_api_key: str = ""
    lead_query_timeout_seconds: float = 30.0

    # M3-01 口语化录入解析（Dify 工作流：字段补充、置信度与追问）
    lead_intake_app_name: str = "EX-08_lead_intake"
    lead_intake_api_key: str = ""
    lead_intake_timeout_seconds: float = 30.0

    # M1-03 画像维度 LLM 判断（Dify 工作流：只给脱敏画像与维度问题）
    profile_dimension_app_name: str = "EX-09_profile_dimension_judge"
    profile_dimension_api_key: str = ""
    profile_dimension_timeout_seconds: float = 30.0

    # M1-08 数据脱敏与合规：额外敏感字段名（逗号分隔，兼容其他服务/团队字段）
    pii_extra_fields: str = ""

    @property
    def dify_base_url_normalized(self) -> str:
        """去掉末尾斜杠并保证以 /v1 结尾。"""
        base = self.dify_base_url.strip().rstrip("/")
        if not base:
            return ""
        if not base.endswith("/v1"):
            base += "/v1"
        return base

    @classmethod
    def from_env(cls) -> "Settings":
        # 先读服务本地 .env（本机开发覆盖项），再读仓库根 .env（团队公共配置）；
        # setdefault 语义下先读到的值生效。
        _load_env_file(SERVICE_DIR / ".env")
        _load_env_file(REPO_ROOT / ".env")
        database_url = _env_str("DB_DSN")
        if not database_url:
            host = os.environ.get("MYSQL_HOST", "127.0.0.1").strip() or "127.0.0.1"
            port = os.environ.get("MYSQL_PORT", "3306").strip() or "3306"
            user = os.environ.get("MYSQL_USER", "root").strip() or "root"
            password = os.environ.get("MYSQL_PASSWORD", "")
            database = os.environ.get("MYSQL_DATABASE", "education_service").strip() or "education_service"
            database_url = (
                f"mysql+pymysql://{quote_plus(user)}:{quote_plus(password)}"
                f"@{host}:{port}/{database}?charset=utf8mb4"
            )
        return cls(
            port=_env_int("ZENAN_PORT", 8002),
            mock_base_services=_env_bool("MOCK_BASE_SERVICES", True),
            auth_required=_env_bool("ZENAN_AUTH_REQUIRED", True),
            cors_origins=_cors_origins(_env_str("ZENAN_CORS_ORIGINS", ",".join(DEFAULT_CORS_ORIGINS))),
            junjie_audit_url=(
                _env_str("ZENAN_JUNJIE_AUDIT_URL")
                or _env_str("JUNJIE_AUDIT_URL")
                or f"http://127.0.0.1:{_env_str('JUNJIE_PORT', '8005')}/api/junjie/audit/check"
            ),
            junjie_audit_token=(
                _env_str("ZENAN_JUNJIE_AUDIT_TOKEN")
                or _env_str("JUNJIE_AUDIT_TOKEN")
                or _env_str("AUDIT_SERVICE_TOKEN")
            ),
            database_url=database_url,
            db_fallback_to_sqlite=_env_bool("ZENAN_DB_FALLBACK", True),
            data_dir=Path(_env_str("ZENAN_DATA_DIR", str(SERVICE_DIR / "data"))),
            dify_base_url=_env_str("DIFY_BASE_URL"),
            dify_api_key=_env_str("DIFY_API_KEY_ZENAN") or _env_str("DIFY_API_KEY"),
            audit_app_name=_env_str("ZENAN_AUDIT_APP_NAME", "EX-01_audit_review"),
            audit_model_name=_env_str("ZENAN_AUDIT_MODEL", "deepseek-v4-flash"),
            audit_timeout_seconds=_env_float("ZENAN_AUDIT_TIMEOUT_SECONDS", 20.0),
            audit_confidence_threshold=min(
                max(_env_float("ZENAN_AUDIT_CONFIDENCE_THRESHOLD", 0.85), 0.0), 1.0
            ),
            audit_prompt_version=_env_str("ZENAN_AUDIT_PROMPT_VERSION", "audit_system_v2"),
            payload_max_chars=_env_int("ZENAN_AUDIT_PAYLOAD_MAX_CHARS", 20000),
            context_max_chars=_env_int("ZENAN_AUDIT_CONTEXT_MAX_CHARS", 8000),
            write_confirm_ttl_seconds=max(_env_int("ZENAN_WRITE_CONFIRM_TTL_SECONDS", 600), 10),
            write_compensate_window_minutes=max(_env_int("ZENAN_WRITE_COMPENSATE_WINDOW_MINUTES", 1440), 0),
            extract_app_name=_env_str("ZENAN_EXTRACT_APP_NAME", "EX-02_profile_extract"),
            extract_api_key=_env_str("DIFY_API_KEY_ZENAN_EXTRACT"),
            extract_timeout_seconds=max(_env_float("ZENAN_EXTRACT_TIMEOUT_SECONDS", 30.0), 1.0),
            extract_max_chars=max(_env_int("ZENAN_EXTRACT_MAX_CHARS", 20000), 100),
            asr_app_name=_env_str("ZENAN_ASR_APP_NAME", "dify-audio-to-text"),
            asr_api_key=_env_str("DIFY_API_KEY_ZENAN_ASR"),
            asr_timeout_seconds=max(_env_float("ZENAN_ASR_TIMEOUT_SECONDS", 60.0), 1.0),
            max_upload_bytes=max(_env_int("ZENAN_MAX_UPLOAD_BYTES", 5242880), 1),
            max_audio_bytes=max(_env_int("ZENAN_MAX_AUDIO_BYTES", 10485760), 1),
            rule_edit_app_name=_env_str("ZENAN_RULE_EDIT_APP_NAME", "EX-04_rule_edit"),
            rule_edit_api_key=_env_str("DIFY_API_KEY_ZENAN_RULE_EDIT"),
            rule_edit_timeout_seconds=max(_env_float("ZENAN_RULE_EDIT_TIMEOUT_SECONDS", 30.0), 1.0),
            report_polish_app_name=_env_str("ZENAN_REPORT_POLISH_APP_NAME", "EX-05_report_polish"),
            report_polish_api_key=_env_str("DIFY_API_KEY_ZENAN_REPORT_POLISH"),
            report_polish_timeout_seconds=max(
                _env_float("ZENAN_REPORT_POLISH_TIMEOUT_SECONDS", 30.0), 1.0
            ),
            report_generate_app_name=_env_str(
                "ZENAN_REPORT_GENERATE_APP_NAME", "EX-06_report_generate"
            ),
            report_generate_api_key=_env_str("DIFY_API_KEY_ZENAN_REPORT_GENERATE"),
            report_generate_timeout_seconds=max(
                _env_float("ZENAN_REPORT_GENERATE_TIMEOUT_SECONDS", 30.0), 1.0
            ),
            lead_query_app_name=_env_str("ZENAN_LEAD_QUERY_APP_NAME", "EX-07_lead_query_parse"),
            lead_query_api_key=_env_str("DIFY_API_KEY_ZENAN_LEAD_QUERY"),
            lead_query_timeout_seconds=max(
                _env_float("ZENAN_LEAD_QUERY_TIMEOUT_SECONDS", 30.0), 1.0
            ),
            lead_intake_app_name=_env_str("ZENAN_LEAD_INTAKE_APP_NAME", "EX-08_lead_intake"),
            lead_intake_api_key=_env_str("DIFY_API_KEY_ZENAN_LEAD_INTAKE"),
            lead_intake_timeout_seconds=max(
                _env_float("ZENAN_LEAD_INTAKE_TIMEOUT_SECONDS", 30.0), 1.0
            ),
            profile_dimension_app_name=_env_str(
                "ZENAN_PROFILE_DIMENSION_APP_NAME", "EX-09_profile_dimension_judge"
            ),
            profile_dimension_api_key=_env_str("DIFY_API_KEY_ZENAN_PROFILE_DIMENSION"),
            profile_dimension_timeout_seconds=max(
                _env_float("ZENAN_PROFILE_DIMENSION_TIMEOUT_SECONDS", 30.0), 1.0
            ),
            pii_extra_fields=_env_str("ZENAN_PII_EXTRA_FIELDS", ""),
        )
