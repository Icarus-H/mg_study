"""Configuration for junjie_service (M3-06 / M5-07 / M5-06 / M5-02 input).

Priority: process environment > backend/junjie_service/.env > repo-root .env.
The report service is pure Python/SQL; notifications only call wenhao's HTTP
interface when NOTIFICATION_BASE_URL is configured (otherwise the caller keeps
an explicit stub record).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

SERVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVICE_DIR.parents[1]

load_dotenv(SERVICE_DIR / ".env", override=False)
load_dotenv(REPO_ROOT / ".env", override=False)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    mysql_host: str
    mysql_port: int
    mysql_database: str
    mysql_user: str
    mysql_password: str
    # M5-06 scheduler / notification settings (defaults preserve existing callers)
    report_scheduler_enabled: bool = True
    report_timezone: str = "Asia/Shanghai"
    notification_base_url: str = ""
    notification_send_path: str = "/api/wenhao/notify/send"
    notification_service_token: str = ""
    notification_timeout_seconds: float = 3.0
    # M5-08 按需 AI 解读：调用外部 Dify 通用分析工作流；两项留空即明确未启用。
    # 该工作流不是四份专项 M5 报告 DSL 的一部分，需在 Dify 单独发布后配置。
    dify_m5_08_api_url: str = ""
    dify_m5_08_api_key: str = ""
    dify_m5_08_timeout_seconds: float = 45.0
    # M0-04 independent audit. Credentials stay server-side; the caller never
    # chooses which audit model is used.
    audit_service_token: str = ""
    audit_dify_base_url: str = ""
    audit_dify_api_key: str = ""
    audit_dify_review_path: str = "/workflows/run"
    audit_dify_model: str = "deepseek-v4-flash"
    audit_dify_timeout_seconds: float = 45.0
    audit_dify_insecure_tls: bool = False

    @property
    def notification_url(self) -> str:
        base = (self.notification_base_url or "").strip().rstrip("/")
        path = (self.notification_send_path or "").strip()
        if not base:
            return ""
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if not path:
            return base
        return f"{base}/{path.lstrip('/')}"

    @property
    def audit_dify_url(self) -> str:
        base = (self.audit_dify_base_url or "").strip().rstrip("/")
        path = (self.audit_dify_review_path or "").strip()
        if not base:
            return ""
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if not path:
            return base
        return f"{base}/{path.lstrip('/')}"

    @property
    def audit_ready(self) -> bool:
        return bool(
            self.audit_service_token.strip()
            and self.audit_dify_url
            and self.audit_dify_api_key.strip()
            and self.audit_dify_model.strip()
        )


def load_settings() -> Settings:
    return Settings(
        mysql_host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        mysql_port=_env_int("MYSQL_PORT", 3306),
        mysql_database=os.getenv("MYSQL_DATABASE", "education_service"),
        mysql_user=os.getenv("MYSQL_USER", "root"),
        mysql_password=os.getenv("MYSQL_PASSWORD", ""),
        report_scheduler_enabled=_env_bool("REPORT_SCHEDULER_ENABLED", True),
        report_timezone=os.getenv("REPORT_TIMEZONE", "Asia/Shanghai"),
        notification_base_url=os.getenv("NOTIFICATION_BASE_URL", ""),
        notification_send_path=os.getenv(
            "NOTIFICATION_SEND_PATH", "/api/wenhao/notify/send"
        ),
        notification_service_token=os.getenv("NOTIFICATION_SERVICE_TOKEN", ""),
        notification_timeout_seconds=_env_float("NOTIFICATION_TIMEOUT_SECONDS", 3.0),
        dify_m5_08_api_url=os.getenv("DIFY_M5_08_API_URL", "").strip(),
        dify_m5_08_api_key=os.getenv("DIFY_M5_08_API_KEY", "").strip(),
        dify_m5_08_timeout_seconds=_env_float("DIFY_M5_08_TIMEOUT_SECONDS", 45.0),
        audit_service_token=os.getenv("AUDIT_SERVICE_TOKEN", "").strip(),
        audit_dify_base_url=os.getenv("AUDIT_DIFY_BASE_URL", "").strip(),
        audit_dify_api_key=os.getenv("AUDIT_DIFY_API_KEY", "").strip(),
        audit_dify_review_path=os.getenv("AUDIT_DIFY_REVIEW_PATH", "/workflows/run").strip(),
        audit_dify_model=os.getenv("AUDIT_DIFY_MODEL", "deepseek-v4-flash").strip(),
        audit_dify_timeout_seconds=_env_float("AUDIT_DIFY_TIMEOUT_SECONDS", 45.0),
        audit_dify_insecure_tls=_env_bool("AUDIT_DIFY_INSECURE_TLS", False),
    )
