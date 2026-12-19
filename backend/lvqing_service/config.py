"""服务配置：全部从环境变量 / 根目录 .env 读取，不在代码里硬编码密钥。"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

# backend/lvqing_service/config.py -> repo root = parents[2]
SERVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVICE_DIR.parents[1]
DEFAULT_DIFY_BASE_URL = "http://192.168.2.137/v1"


@dataclass(frozen=True)
class DifySettings:
    api_key: str
    base_url: str
    timeout_seconds: float


def get_dify_settings(api_key_name: str = "DIFY_APP_API_KEY") -> DifySettings:
    """Load Dify credentials from environment, service .env, or repository .env."""
    service_values = _read_env_values(SERVICE_DIR / ".env")
    root_values = _read_env_values(REPO_ROOT / ".env")

    def setting(name: str, default: str = "") -> str:
        return (
            os.getenv(name)
            or service_values.get(name)
            or root_values.get(name)
            or default
        ).strip()

    api_key = setting(api_key_name)
    base_url = setting("DIFY_API_BASE_URL", DEFAULT_DIFY_BASE_URL).rstrip("/")
    try:
        timeout = float(setting("DIFY_API_TIMEOUT_SECONDS", "60"))
    except ValueError as exc:
        raise ValueError("DIFY_API_TIMEOUT_SECONDS must be a number") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("DIFY_API_TIMEOUT_SECONDS must be positive")
    if not api_key or not base_url:
        raise ValueError("Dify API settings are incomplete")
    return DifySettings(api_key=api_key, base_url=base_url, timeout_seconds=timeout)


def _read_env_values(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def _load_env_file(path: Path) -> None:
    """轻量 .env 读取：只用 os.environ.setdefault，不依赖第三方库。"""
    if not path.is_file():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)
    except OSError:
        pass


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


@dataclass
class Settings:
    """运行期配置。测试可直接构造 Settings(...) 覆盖。"""

    database_url: str = ""
    db_fallback_to_sqlite: bool = True
    mock_base_services: bool = True

    data_dir: Path = field(default_factory=lambda: SERVICE_DIR / "data")
    repo_root: Path = field(default_factory=lambda: REPO_ROOT)

    service_name: str = "lvqing_service"
    service_version: str = "0.1.0"
    lvqing_port: int = 8003

    # 外部服务地址（跨组契约）
    zenan_base_url: str = "http://127.0.0.1:8002"
    wenhao_base_url: str = "http://127.0.0.1:8004"
    junjie_base_url: str = "http://127.0.0.1:8005"
    dify_base_url: str = ""
    external_timeout_seconds: float = 5.0

    # LLM 调用控制
    mock_llm: bool = False
    llm_timeout_seconds: float = 15.0
    llm_circuit_failure_threshold: int = 3
    llm_circuit_cooldown_seconds: int = 60
    llm_rate_limit_per_minute: int = 60
    llm_default_system_prompt: str = "你是广东教育服务有限公司的 AI 助手，回答简洁、准确、友好。"

    # 监控告警阈值
    alert_error_rate: float = 0.2
    alert_min_requests: int = 20
    alert_p95_latency_ms: float = 2000.0
    alert_llm_failure_rate: float = 0.3
    alert_llm_min_calls: int = 5
    alert_cooldown_seconds: int = 60

    # 知识库
    knowledge_min_score: float = 0.12
    knowledge_default_effective_date: str = "未核验"
    embedding_provider: str = "hash"
    embedding_model_name: str = "BAAI/bge-small-zh-v1.5"
    embedding_cache_dir: Path = field(default_factory=lambda: SERVICE_DIR / "data" / "models")
    auto_ingest: bool = True
    auto_seed: bool = True
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost", "http://127.0.0.1"])

    # 客服业务
    human_online_hours: str = "工作日 9:00-18:00"
    max_clarify_rounds: int = 2
    default_consultant_id: int = 4
    default_consultant_name: str = "陈顾问"
    consultant_routing: Dict[str, Dict[str, object]] = field(
        default_factory=lambda: {
            "新加坡": {"id": 4, "name": "陈顾问"},
            "德国": {"id": 4, "name": "陈顾问"},
        }
    )

    # 模型价格表（元/1K tokens，仅用于成本估算，可按需通过环境变量覆盖）
    llm_prices: Dict[str, Dict[str, float]] = field(
        default_factory=lambda: {
            "qwen-plus": {"input": 0.0008, "output": 0.002},
            "deepseek-v3": {"input": 0.002, "output": 0.008},
            "glm-4-flash": {"input": 0.0001, "output": 0.0001},
            "default": {"input": 0.001, "output": 0.002},
        }
    )

    @classmethod
    def from_env(cls, env_file: Optional[Path] = None) -> "Settings":
        if env_file is not None:
            _load_env_file(env_file)
        else:
            # 先读服务私有配置，再读仓库公共配置；已存在的系统环境变量优先。
            _load_env_file(SERVICE_DIR / ".env")
            _load_env_file(REPO_ROOT / ".env")
        s = cls()
        s.mock_base_services = _env_bool("MOCK_BASE_SERVICES", True)
        s.db_fallback_to_sqlite = _env_bool("LVQING_DB_FALLBACK", True)
        s.data_dir = Path(os.getenv("LVQING_DATA_DIR", str(SERVICE_DIR / "data")))
        s.lvqing_port = _env_int("LVQING_PORT", 8003)
        s.zenan_base_url = os.getenv("ZENAN_BASE_URL", "http://127.0.0.1:8002")
        s.wenhao_base_url = os.getenv("WENHAO_BASE_URL", "http://127.0.0.1:8004")
        s.junjie_base_url = os.getenv("JUNJIE_BASE_URL", "http://127.0.0.1:8005")
        s.dify_base_url = os.getenv("DIFY_BASE_URL", "")
        s.mock_llm = _env_bool("MOCK_LLM", False)
        s.llm_timeout_seconds = _env_float("LLM_TIMEOUT_SECONDS", 15.0)
        s.llm_rate_limit_per_minute = _env_int("LLM_RATE_LIMIT_PER_MINUTE", 60)
        s.human_online_hours = os.getenv("HUMAN_ONLINE_HOURS", "工作日 9:00-18:00")
        s.knowledge_default_effective_date = os.getenv(
            "KNOWLEDGE_EFFECTIVE_DATE", "未核验"
        )
        s.embedding_provider = os.getenv("EMBEDDING_PROVIDER", "hash").strip().lower()
        s.embedding_model_name = os.getenv(
            "EMBEDDING_MODEL_NAME", "BAAI/bge-small-zh-v1.5"
        ).strip()
        s.embedding_cache_dir = Path(
            os.getenv("EMBEDDING_CACHE_DIR", str(s.data_dir / "models"))
        )
        s.auto_ingest = _env_bool("LVQING_AUTO_INGEST", False)
        s.auto_seed = _env_bool("LVQING_AUTO_SEED", False)
        s.cors_origins = [
            origin.strip()
            for origin in os.getenv(
                "LVQING_CORS_ORIGINS", "http://localhost,http://127.0.0.1"
            ).split(",")
            if origin.strip()
        ]

        dsn = os.getenv("DB_DSN", "").strip()
        if not dsn:
            host = os.getenv("MYSQL_HOST", "127.0.0.1")
            port = os.getenv("MYSQL_PORT", "3306")
            user = os.getenv("MYSQL_USER", "root")
            password = os.getenv("MYSQL_PASSWORD", "")
            database = os.getenv("MYSQL_DATABASE", "education_service")
            from urllib.parse import quote_plus

            dsn = (
                f"mysql+pymysql://{quote_plus(user)}:{quote_plus(password)}"
                f"@{host}:{port}/{database}?charset=utf8mb4"
            )
        s.database_url = dsn
        return s
