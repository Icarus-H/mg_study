"""Unified local dev/integration stack launcher for EducationServiceSystem.

Starts, stops, restarts, inspects, and tails logs for:
- junqin (8001), zenan (8002), lvqing (8003), wenhao full suite (8004),
  junjie (8005), qimei (8006), and gateway (8000)
- optional junjie_web Vite dashboard (5178) and background schedulers
- Tencent Cloud CVM reverse proxy SSH tunnels (gateway :18000 + Dify :18080)
  with live CVM proxy health probes (auto-enabled when CVM_SSH_TARGET is set)

Never prints secrets, passwords, tokens, or public IPs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = Path(__file__).resolve().parent
DEFAULT_LOCAL_CONFIG = REPO_ROOT / "local_config.json"
STATE_DIR = REPO_ROOT / "tmp" / "dev_stack"
STATE_FILE = STATE_DIR / "state.json"

BACKEND_ORDER = ("junqin", "zenan", "lvqing", "wenhao", "junjie", "qimei")
CORE_SERVICES = (*BACKEND_ORDER, "gateway")
OPTIONAL_SERVICES = ("junjie_web",)
ALL_SERVICES = (*CORE_SERVICES, *OPTIONAL_SERVICES)
TUNNEL_ALIASES = {"cvm", "tunnel"}
PUBLIC_IP_RE = re.compile(
    r"\b(?!127\.0\.0\.1\b)(?!0\.0\.0\.0\b)(?!192\.168\.\d+\.\d+\b)"
    r"(?!10\.\d+\.\d+\.\d+\b)(?!172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+\b)"
    r"(?:\d{1,3}\.){3}\d{1,3}\b"
)

DEFAULT_PORTS = {
    "gateway": 8000,
    "junqin": 8001,
    "zenan": 8002,
    "lvqing": 8003,
    "wenhao": 8004,
    "junjie": 8005,
    "qimei": 8006,
    "junjie_web": 5178,
}


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    port: int
    cwd: Path
    cmd: list[str]
    env: dict[str, str]
    health_path: str = "/health"
    health_kind: str = "json"


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _resolve_repo_path(raw: str | None) -> Path | None:
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    return (REPO_ROOT / candidate).resolve()


def _load_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _env_bool(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_mock_mode(
    args: argparse.Namespace,
    env_file: dict[str, str],
    has_local_config: bool,
) -> bool:
    explicit = getattr(args, "mock", None)
    if explicit is not None:
        return bool(explicit)
    if has_local_config:
        return False
    return _env_bool(
        os.getenv("MOCK_BASE_SERVICES") or env_file.get("MOCK_BASE_SERVICES"),
        True,
    )


def _venv_python(venv_dir: Path) -> Path | None:
    candidates = (
        venv_dir / "Scripts" / "python.exe",
        venv_dir / "bin" / "python",
    )
    for item in candidates:
        if item.is_file():
            return item
    return None


def _pick_python(preferred: Path | None, fallback: Path) -> str:
    if preferred and preferred.is_file():
        return str(preferred)
    return str(fallback)


def _normalize_dify_urls(raw_url: str) -> tuple[str, str]:
    base = (raw_url or "").strip().rstrip("/")
    if not base:
        return "", ""
    if base.endswith("/v1"):
        return base[:-3], base
    return base, f"{base}/v1"


def _derive_dify_upstream(dify_root: str, override: str = "") -> str:
    explicit = (override or "").strip()
    if explicit:
        return explicit
    if not dify_root:
        return ""
    parsed = urlparse(dify_root if "://" in dify_root else f"http://{dify_root}")
    host = parsed.hostname or ""
    if not host:
        return ""
    # CVM :8080 terminates TLS and forwards HTTP to 18080 -> LAN Dify HTTP port
    port = parsed.port if parsed.port and parsed.port != 443 else 80
    return f"{host}:{port}"


def _derive_cvm_urls(cvm_target: str, env_file: dict[str, str]) -> tuple[str, str, int]:
    pub = (
        (os.getenv("WECOM_PUBLIC_URL") or env_file.get("WECOM_PUBLIC_URL") or "")
        .strip()
        .rstrip("/")
    )
    cvm_host = ""
    if pub:
        cvm_host = urlparse(pub if "://" in pub else f"http://{pub}").hostname or ""
    if not cvm_host and cvm_target:
        raw_host = cvm_target.rsplit("@", 1)[-1].strip()
        if raw_host and not raw_host.startswith("-"):
            cvm_host = raw_host
    if not pub and cvm_host:
        pub = f"http://{cvm_host}"
    dify_listen_raw = (
        os.getenv("DIFY_LISTEN_PORT") or env_file.get("DIFY_LISTEN_PORT") or "8080"
    ).strip()
    dify_listen = int(dify_listen_raw) if dify_listen_raw.isdigit() else 8080
    return pub, cvm_host, dify_listen


def _parse_ports(env_file: dict[str, str]) -> dict[str, int]:
    ports = dict(DEFAULT_PORTS)
    for name in DEFAULT_PORTS:
        env_key = f"{name.upper()}_PORT"
        raw = os.getenv(env_key) or env_file.get(env_key)
        if not raw and name == "lvqing":
            raw = os.getenv("LVQIN_PORT") or env_file.get("LVQIN_PORT")
        if raw and raw.isdigit():
            ports[name] = int(raw)
    return ports


def _load_runtime(args: argparse.Namespace) -> dict[str, Any]:
    env_file = _read_env_file(REPO_ROOT / ".env")
    config_arg = getattr(args, "config", "") or os.getenv("DEV_STACK_CONFIG", "")
    config_path = _resolve_repo_path(config_arg) if config_arg else DEFAULT_LOCAL_CONFIG
    local_cfg = _load_json(config_path)

    secrets_path = _resolve_repo_path(local_cfg.get("secrets_file"))
    secrets = _load_json(secrets_path)

    junqin_py = _venv_python(
        REPO_ROOT / "backend" / "junqin_service" / ".venv"
    ) or Path(sys.executable)
    cfg_int_py = _resolve_repo_path(local_cfg.get("int_python"))
    int_py = Path(_pick_python(cfg_int_py, junqin_py))

    db_name = (
        getattr(args, "database", "")
        or local_cfg.get("db_name")
        or env_file.get("MYSQL_DATABASE")
        or "education_service"
    )
    dify_raw = local_cfg.get("dify_base_url") or env_file.get("DIFY_BASE_URL") or ""
    dify_root, dify_v1 = _normalize_dify_urls(dify_raw)

    overrides_path = _resolve_repo_path(local_cfg.get("wecom_portal_overrides_path"))
    ports = _parse_ports(env_file)
    gateway_host = (
        getattr(args, "gateway_host", "") or env_file.get("GATEWAY_HOST") or "0.0.0.0"
    )

    cvm_target = (
        getattr(args, "cvm_target", "")
        or os.getenv("CVM_SSH_TARGET", "")
        or env_file.get("CVM_SSH_TARGET", "")
    ).strip()
    cvm_public_url, cvm_host, cvm_dify_port = _derive_cvm_urls(cvm_target, env_file)
    dify_upstream = _derive_dify_upstream(dify_root, getattr(args, "dify_upstream", ""))
    tunnel_port = int(getattr(args, "tunnel_port", 18000) or 18000)
    dify_tunnel_port = int(getattr(args, "dify_tunnel_port", 18080) or 18080)

    return {
        "env_file": env_file,
        "config_path": config_path if config_path and config_path.is_file() else None,
        "local_cfg": local_cfg,
        "secrets": secrets,
        "junqin_py": str(junqin_py),
        "int_py": str(int_py),
        "db_name": db_name,
        "dify_root": dify_root,
        "dify_v1": dify_v1,
        "dify_upstream": dify_upstream,
        "overrides_path": overrides_path,
        "ports": ports,
        "gateway_host": gateway_host,
        "mock": _resolve_mock_mode(
            args, env_file, bool(config_path and config_path.is_file())
        ),
        "quick_login": not bool(getattr(args, "no_quick_login", False)),
        "schedulers": bool(getattr(args, "with_schedulers", False)),
        "cvm_target": cvm_target,
        "cvm_public_url": cvm_public_url,
        "cvm_host": cvm_host,
        "cvm_dify_port": cvm_dify_port,
        "tunnel_port": tunnel_port,
        "dify_tunnel_port": dify_tunnel_port,
    }


def _service_python(name: str, rt: dict[str, Any]) -> str:
    if name in ("gateway", "junqin"):
        return rt["junqin_py"]
    svc_venv = _venv_python(REPO_ROOT / "backend" / f"{name}_service" / ".venv")
    if svc_venv:
        return str(svc_venv)
    return rt["int_py"]


def _build_specs(rt: dict[str, Any]) -> dict[str, ServiceSpec]:
    env_file: dict[str, str] = rt["env_file"]
    sec: dict[str, Any] = rt["secrets"]
    v1: dict[str, Any] = sec.get("v1_apps") or {}
    ports: dict[str, int] = rt["ports"]

    def secret(*names: str) -> str:
        for name in names:
            value = sec.get(name) or env_file.get(name) or os.getenv(name)
            if value:
                return str(value)
        return ""

    mysql_host = env_file.get("MYSQL_HOST") or "127.0.0.1"
    mysql_port = env_file.get("MYSQL_PORT") or "3306"
    mysql_user = env_file.get("MYSQL_USER") or "root"
    mysql_pw = env_file.get("MYSQL_PASSWORD") or ""
    db_name = rt["db_name"]
    dsn = (
        f"mysql+pymysql://{quote_plus(mysql_user)}:{quote_plus(mysql_pw)}"
        f"@{mysql_host}:{mysql_port}/{db_name}?charset=utf8mb4"
    )

    mock_flag = "true" if rt["mock"] else "false"
    base_env = os.environ.copy()
    base_env.update(
        {
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "MYSQL_HOST": mysql_host,
            "MYSQL_PORT": mysql_port,
            "MYSQL_USER": mysql_user,
            "MYSQL_PASSWORD": mysql_pw,
            "MYSQL_DATABASE": db_name,
            "DB_NAME": db_name,
            "DB_DSN": dsn,
            "QIMEI_DB_URL": dsn,
            "MOCK_BASE_SERVICES": mock_flag,
            "PYTHONPATH": str(REPO_ROOT / "backend"),
            "GATEWAY_PORT": str(ports["gateway"]),
            "JUNQIN_PORT": str(ports["junqin"]),
            "ZENAN_PORT": str(ports["zenan"]),
            "LVQING_PORT": str(ports["lvqing"]),
            "WENHAO_PORT": str(ports["wenhao"]),
            "JUNJIE_PORT": str(ports["junjie"]),
            "QIMEI_PORT": str(ports["qimei"]),
        }
    )

    notify_key = secret("wenhao_notify_key", "WENHAO_NOTIFY_KEY", "WENHAO_SERVICE_KEY")
    audit_token = secret(
        "audit_service_token", "AUDIT_SERVICE_TOKEN", "JUNJIE_AUDIT_TOKEN"
    )
    dify_audit_key = secret("dify_audit_api_key", "AUDIT_DIFY_API_KEY") or (
        (v1.get("m0_04_audit") or {}).get("api_key", "")
    )
    dify_root: str = rt["dify_root"]
    dify_v1: str = rt["dify_v1"]

    specs: dict[str, ServiceSpec] = {}

    # 1. junqin (8001)
    junqin_env = dict(base_env)
    junqin_env.update(
        {
            "INTEGRATION_DEPENDENCY_MODE": (
                "LOCAL_MOCK" if rt["mock"] else "REMOTE_HTTP"
            ),
            "DEMO_ENABLED": "false",
            "DEMO_QUICK_LOGIN": "true" if rt["quick_login"] else "false",
            "SCAN_INTERVAL": (
                (env_file.get("SCAN_INTERVAL") or "300") if rt["schedulers"] else "0"
            ),
            "WECOM_ENABLED": env_file.get("WECOM_ENABLED") or "false",
            "AUDIT_TIMEOUT": "30",
            "AUDIT_URL": f"http://127.0.0.1:{ports['junjie']}/api/junjie/audit/check",
            "NOTIFICATION_URL": (
                f"http://127.0.0.1:{ports['wenhao']}/api/wenhao/notify/send"
            ),
            "LVQING_BASE_URL": f"http://127.0.0.1:{ports['lvqing']}",
            "DIFY_TIMEOUT": "25",
        }
    )
    if notify_key:
        junqin_env["WENHAO_NOTIFY_KEY"] = notify_key
    if audit_token:
        junqin_env["JUNJIE_AUDIT_TOKEN"] = audit_token
        junqin_env["AUDIT_SERVICE_TOKEN"] = audit_token
    if dify_root:
        junqin_env["DIFY_BASE_URL"] = dify_root
    if rt["overrides_path"] and rt["overrides_path"].is_file():
        junqin_env["WECOM_PORTAL_OVERRIDES_PATH"] = str(rt["overrides_path"])

    router_key = (v1.get("m0_05_router") or {}).get("api_key") or secret(
        "DIFY_API_KEY_JUNQIN", "DIFY_CHAT_API_KEY"
    )
    if router_key:
        junqin_env["DIFY_API_KEY_JUNQIN"] = router_key
        junqin_env["DIFY_CHAT_API_KEY"] = router_key
    summary_key = (v1.get("m4_03_summary") or {}).get("api_key") or secret(
        "DIFY_SUMMARY_API_KEY"
    )
    if summary_key:
        junqin_env["DIFY_SUMMARY_API_KEY"] = summary_key
    butler_key = (v1.get("m0_06_fallback") or {}).get("api_key") or secret(
        "DIFY_BUTLER_API_KEY", "DIFY_APP_API_KEY"
    )
    if butler_key:
        junqin_env["DIFY_BUTLER_API_KEY"] = butler_key

    flow_keys: dict[str, str] = {}
    if (v1.get("m2_04_cs") or {}).get("api_key"):
        flow_keys["m2_customer_service"] = v1["m2_04_cs"]["api_key"]
    extract_key = (v1.get("ex_02_extract") or {}).get("api_key") or secret(
        "DIFY_API_KEY_ZENAN_EXTRACT"
    )
    if extract_key:
        flow_keys["m1_customer_eval"] = extract_key
    flow_keys_raw = secret("WECOM_FLOW_KEYS")
    if flow_keys_raw:
        junqin_env["WECOM_FLOW_KEYS"] = flow_keys_raw
    elif flow_keys:
        junqin_env["WECOM_FLOW_KEYS"] = json.dumps(flow_keys, ensure_ascii=False)

    specs["junqin"] = ServiceSpec(
        name="junqin",
        port=ports["junqin"],
        cwd=REPO_ROOT / "backend" / "junqin_service",
        cmd=[
            _service_python("junqin", rt),
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(ports["junqin"]),
            "--no-access-log",
        ],
        env=junqin_env,
    )

    # 2. zenan (8002)
    zenan_env = dict(base_env)
    zenan_env.update(
        {
            "ZENAN_DB_FALLBACK": "false",
            "ZENAN_AUTH_REQUIRED": "true",
            "ZENAN_JUNJIE_AUDIT_URL": (
                f"http://127.0.0.1:{ports['junjie']}/api/junjie/audit/check"
            ),
        }
    )
    if audit_token:
        zenan_env["ZENAN_JUNJIE_AUDIT_TOKEN"] = audit_token
        zenan_env["AUDIT_SERVICE_TOKEN"] = audit_token
    if dify_v1:
        zenan_env["DIFY_BASE_URL"] = dify_v1
    if extract_key:
        zenan_env["DIFY_API_KEY_ZENAN_EXTRACT"] = extract_key

    specs["zenan"] = ServiceSpec(
        name="zenan",
        port=ports["zenan"],
        cwd=REPO_ROOT / "backend" / "zenan_service",
        cmd=[
            _service_python("zenan", rt),
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(ports["zenan"]),
            "--no-access-log",
        ],
        env=zenan_env,
    )

    # 3. lvqing (8003)
    lvqing_env = dict(base_env)
    lvqing_env.update(
        {
            "LVQING_DB_FALLBACK": "false",
            "LVQING_AUTO_SEED": "false",
            "LVQING_AUTO_INGEST": "false",
            "ZENAN_BASE_URL": f"http://127.0.0.1:{ports['zenan']}",
            "WENHAO_BASE_URL": f"http://127.0.0.1:{ports['wenhao']}",
            "JUNJIE_BASE_URL": f"http://127.0.0.1:{ports['junjie']}",
        }
    )
    if dify_v1:
        lvqing_env["DIFY_BASE_URL"] = dify_v1
        lvqing_env["DIFY_API_BASE_URL"] = dify_v1
    if butler_key:
        lvqing_env["DIFY_APP_API_KEY"] = butler_key
    if (v1.get("m2_04_cs") or {}).get("api_key") or secret("DIFY_M2_CHATFLOW_API_KEY"):
        lvqing_env["DIFY_M2_CHATFLOW_API_KEY"] = (v1.get("m2_04_cs") or {}).get(
            "api_key"
        ) or secret("DIFY_M2_CHATFLOW_API_KEY")

    specs["lvqing"] = ServiceSpec(
        name="lvqing",
        port=ports["lvqing"],
        cwd=REPO_ROOT / "backend" / "lvqing_service",
        cmd=[
            _service_python("lvqing", rt),
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(ports["lvqing"]),
            "--no-access-log",
        ],
        env=lvqing_env,
    )

    # 4. wenhao (8004, full suite: M0-08 + M3-10 + M2-02/07/08/12/13)
    wenhao_env = dict(base_env)
    if notify_key:
        wenhao_env["WENHAO_NOTIFY_KEY"] = notify_key
        wenhao_env["WENHAO_SERVICE_KEY"] = notify_key
        wenhao_env["WENHAO_REMINDER_KEY"] = sec.get("wenhao_reminder_key") or notify_key
    if dify_v1:
        wenhao_env["DIFY_BASE_URL"] = dify_v1
    if (v1.get("m3_10_reminder") or {}).get("api_key"):
        wenhao_env["DIFY_WENHAO_REMINDER_API_KEY"] = v1["m3_10_reminder"]["api_key"]

    wenhao_schedule = "True" if rt["schedulers"] else "False"
    specs["wenhao"] = ServiceSpec(
        name="wenhao",
        port=ports["wenhao"],
        cwd=REPO_ROOT / "backend",
        cmd=[
            _service_python("wenhao", rt),
            "-c",
            (
                "import os, uvicorn; "
                "from wenhao_service.__main__ import configure; "
                "from wenhao_service.main import Store; "
                "from wenhao_service.quality_codex.app import create_app; "
                "store = configure(Store(os.environ['DB_DSN'])); "
                f"uvicorn.run(create_app(store, schedule={wenhao_schedule}), "
                f"host='127.0.0.1', port={ports['wenhao']}, access_log=False)"
            ),
        ],
        env=wenhao_env,
    )

    # 5. junjie (8005)
    junjie_env = dict(base_env)
    junjie_env.update(
        {
            "REPORT_SCHEDULER_ENABLED": "true" if rt["schedulers"] else "false",
            "AUDIT_DIFY_MODEL": "deepseek-v4-flash",
            "AUDIT_DIFY_TIMEOUT_SECONDS": "30",
            "NOTIFICATION_BASE_URL": f"http://127.0.0.1:{ports['wenhao']}",
        }
    )
    if audit_token:
        junjie_env["AUDIT_SERVICE_TOKEN"] = audit_token
    if dify_v1:
        junjie_env["AUDIT_DIFY_BASE_URL"] = dify_v1
    if dify_audit_key:
        junjie_env["AUDIT_DIFY_API_KEY"] = dify_audit_key
    if notify_key:
        junjie_env["NOTIFICATION_SERVICE_TOKEN"] = notify_key

    specs["junjie"] = ServiceSpec(
        name="junjie",
        port=ports["junjie"],
        cwd=REPO_ROOT / "backend" / "junjie_service",
        cmd=[
            _service_python("junjie", rt),
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(ports["junjie"]),
            "--no-access-log",
        ],
        env=junjie_env,
    )

    # 6. qimei (8006)
    qimei_env = dict(base_env)
    qimei_env.update(
        {
            "QIMEI_SCHEDULER_ENABLED": "true" if rt["schedulers"] else "false",
            "QIMEI_SHARED_AUTH_ENABLED": "true",
            "QIMEI_AUTO_MIGRATE": "false",
            "QIMEI_REMINDER_SCAN_ON_STARTUP": "false",
            "QIMEI_DEV_LOGIN": "false",
            "ZENAN_BASE_URL": f"http://127.0.0.1:{ports['zenan']}",
            "LVQING_BASE_URL": f"http://127.0.0.1:{ports['lvqing']}",
            "WENHAO_BASE_URL": f"http://127.0.0.1:{ports['wenhao']}",
            "JUNJIE_BASE_URL": f"http://127.0.0.1:{ports['junjie']}",
        }
    )

    specs["qimei"] = ServiceSpec(
        name="qimei",
        port=ports["qimei"],
        cwd=REPO_ROOT / "backend" / "qimei_service",
        cmd=[
            _service_python("qimei", rt),
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(ports["qimei"]),
            "--no-access-log",
        ],
        env=qimei_env,
    )

    # 7. gateway (8000)
    gateway_env = dict(base_env)
    gateway_env["GATEWAY_HOST"] = rt["gateway_host"]

    specs["gateway"] = ServiceSpec(
        name="gateway",
        port=ports["gateway"],
        cwd=REPO_ROOT / "backend" / "gateway",
        cmd=[
            _service_python("gateway", rt),
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            rt["gateway_host"],
            "--port",
            str(ports["gateway"]),
            "--no-access-log",
        ],
        env=gateway_env,
    )

    # 8. junjie_web (5178, optional Vite dev server for M5-08 dashboard)
    npm_exe = (
        shutil.which("npm.cmd")
        or shutil.which("npm")
        or ("npm.cmd" if os.name == "nt" else "npm")
    )
    specs["junjie_web"] = ServiceSpec(
        name="junjie_web",
        port=ports["junjie_web"],
        cwd=REPO_ROOT / "frontend" / "junjie_web",
        cmd=[
            npm_exe,
            "run",
            "dev",
            "--",
            "--host",
            "127.0.0.1",
            "--port",
            str(ports["junjie_web"]),
        ],
        env=os.environ.copy(),
        health_path="/",
        health_kind="http",
    )

    return specs


def _load_state() -> dict[str, Any]:
    if not STATE_FILE.is_file():
        return {"processes": {}}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("processes"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"processes": {}}


def _save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        res = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
        return f'"{pid}"' in res.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_pid(pid: int) -> None:
    if not _pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except OSError:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _probe_health(
    port: int, path: str = "/health", kind: str = "json"
) -> tuple[bool, dict[str, Any] | None]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with opener.open(url, timeout=1.5) as resp:
            if resp.status < 200 or resp.status >= 300:
                return False, None
            if kind == "http":
                return True, None
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            ok = isinstance(payload, dict) and payload.get("code") == 0
            return ok, payload if isinstance(payload, dict) else None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False, None


def _spawn_background(
    cmd: list[str], cwd: Path, env: dict[str, str], log_path: Path
) -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log_handle = log_path.open("ab")
    banner = (
        f"\n===== [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
        f"LAUNCH cwd={cwd} =====\n"
    ).encode()
    log_handle.write(banner)
    log_handle.flush()

    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": log_handle,
        "stderr": subprocess.STDOUT,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        )
    else:
        kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **kwargs)
    finally:
        log_handle.close()
    return proc.pid


def _selected_services(
    raw: list[str] | None,
    *,
    allow_tunnel: bool = False,
    include_junjie_web: bool = False,
) -> tuple[list[str], bool]:
    if not raw:
        default = list(CORE_SERVICES)
        if include_junjie_web:
            default.append("junjie_web")
        return default, False
    items: list[str] = []
    explicit_tunnel = False
    valid = (*ALL_SERVICES, "cvm", "tunnel") if allow_tunnel else ALL_SERVICES
    for chunk in raw:
        for part in chunk.split(","):
            name = part.strip().lower()
            if not name:
                continue
            if allow_tunnel and name in TUNNEL_ALIASES:
                explicit_tunnel = True
                continue
            if name not in ALL_SERVICES:
                raise SystemExit(
                    f"Unknown service '{name}'. Choose from: {', '.join(valid)}"
                )
            if name not in items:
                items.append(name)
    if include_junjie_web and "junjie_web" not in items:
        items.append("junjie_web")
    ordered = [name for name in ALL_SERVICES if name in items]
    return ordered, explicit_tunnel


def _scrub_public_ips(text: str) -> str:
    return PUBLIC_IP_RE.sub("<CVM_HOST>", text)


def _find_ssh_exe() -> str | None:
    if os.name == "nt":
        win_ssh = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "OpenSSH"
            / "ssh.exe"
        )
        if win_ssh.is_file():
            return str(win_ssh)
    return shutil.which("ssh")


def _validate_tunnel_params(
    target: str, tunnel_port: int, dify_tunnel_port: int, dify_upstream: str
) -> None:
    if not target or target.startswith("-") or any(ch.isspace() for ch in target):
        raise SystemExit(
            "Invalid or missing CVM_SSH_TARGET. Set it in .env or pass --cvm-target."
        )
    if tunnel_port < 1 or tunnel_port > 65535 or tunnel_port == 8010:
        raise SystemExit("Invalid gateway tunnel port (must be 1-65535 and != 8010).")
    if dify_tunnel_port > 0:
        if (
            dify_tunnel_port > 65535
            or dify_tunnel_port == 8010
            or dify_tunnel_port == tunnel_port
        ):
            raise SystemExit(
                "Invalid Dify tunnel port (must be 1-65535, != 8010, and != gateway tunnel port)."
            )
        m = re.match(
            r"^(?:[a-zA-Z0-9._-]+|\[[a-fA-F0-9:]+\]):([1-9][0-9]{0,4})$",
            dify_upstream,
        )
        if not m or int(m.group(1)) > 65535:
            raise SystemExit("Supply --dify-upstream as host:port with a valid port.")


def _cmd_tunnel_worker(args: argparse.Namespace) -> int:
    target = os.getenv("DEV_STACK_CVM_TARGET", "").strip()
    _validate_tunnel_params(
        target, args.tunnel_port, args.dify_tunnel_port, args.dify_upstream
    )
    ssh_exe = _find_ssh_exe()
    if not ssh_exe:
        print("[ERROR] OpenSSH client not found on this machine.", flush=True)
        return 1

    forwards = [
        "-R",
        f"127.0.0.1:{args.tunnel_port}:127.0.0.1:{args.gateway_port}",
    ]
    desc = f"gateway(127.0.0.1:{args.tunnel_port} -> 127.0.0.1:{args.gateway_port})"
    if args.dify_tunnel_port > 0 and args.dify_upstream:
        forwards.extend(
            ["-R", f"127.0.0.1:{args.dify_tunnel_port}:{args.dify_upstream}"]
        )
        desc += f" + dify(127.0.0.1:{args.dify_tunnel_port} -> {args.dify_upstream})"

    stop_requested = False
    active_proc: subprocess.Popen[str] | None = None

    def _on_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
        if active_proc and active_proc.poll() is None:
            active_proc.terminate()

    for sig_name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            signal.signal(sig, _on_signal)

    print(f"[TUNNEL] Supervising CVM reverse SSH tunnel: {desc}", flush=True)
    ssh_cmd = [
        ssh_exe,
        "-N",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "ExitOnForwardFailure=yes",
        *forwards,
        target,
    ]
    try:
        while not stop_requested:
            stamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{stamp}] Connecting CVM reverse SSH tunnel...", flush=True)
            active_proc = subprocess.Popen(
                ssh_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            assert active_proc.stdout is not None
            for line in active_proc.stdout:
                cleaned = _scrub_public_ips(line.rstrip())
                if cleaned:
                    print(f"[ssh] {cleaned}", flush=True)
            rc = active_proc.wait()
            active_proc = None
            if stop_requested:
                break
            stamp = datetime.now().strftime("%H:%M:%S")
            print(
                f"[{stamp}] SSH tunnel exited (code={rc}); reconnecting in 5s.",
                flush=True,
            )
            for _ in range(10):
                if stop_requested:
                    break
                time.sleep(0.5)
    except KeyboardInterrupt:
        if active_proc and active_proc.poll() is None:
            active_proc.terminate()
    finally:
        if active_proc and active_proc.poll() is None:
            active_proc.terminate()
            try:
                active_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                active_proc.kill()
    return 0


def _http_status(
    url: str, *, timeout: float = 3.5, insecure_tls: bool = False
) -> tuple[int, str]:
    handlers: list[Any] = [urllib.request.ProxyHandler({})]
    if insecure_tls:
        handlers.append(
            urllib.request.HTTPSHandler(context=ssl._create_unverified_context())
        )
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(url, timeout=timeout) as resp:
            body = resp.read(2048).decode("utf-8", errors="replace").strip()
            return resp.status, body
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, ""


def _probe_cvm_proxy(rt: dict[str, Any], check_dify: bool) -> dict[str, Any]:
    pub = rt.get("cvm_public_url") or ""
    host = rt.get("cvm_host") or ""
    dify_port = int(rt.get("cvm_dify_port") or 8080)
    result: dict[str, Any] = {
        "configured": bool(pub or host),
        "proxy80_ok": False,
        "wecom_mode_status": 0,
        "wecom_mode_ok": False,
        "web_health_status": 0,
        "web_upstreams_ok": None,
        "dify_checked": bool(check_dify and host),
        "dify_proxy_ok": False,
        "dify_signin_status": 0,
    }
    if not pub:
        return result

    st, body = _http_status(f"{pub}/proxy-health", timeout=3.0)
    result["proxy80_ok"] = st == 200 and body == "ok"

    st, body = _http_status(f"{pub}/api/junqin/wecom/mode", timeout=4.0)
    result["wecom_mode_status"] = st
    if st == 200:
        try:
            payload = json.loads(body)
            result["wecom_mode_ok"] = (
                isinstance(payload, dict) and payload.get("code") == 0
            )
        except ValueError:
            result["wecom_mode_ok"] = False

    st, body = _http_status(f"{pub}/health", timeout=4.0)
    result["web_health_status"] = st
    if st == 200:
        try:
            payload = json.loads(body)
            upstreams = (payload.get("data") or {}).get("upstreams")
            if isinstance(upstreams, dict):
                result["web_upstreams_ok"] = all(upstreams.values())
        except (ValueError, AttributeError):
            pass

    if result["dify_checked"]:
        st, body = _http_status(
            f"https://{host}:{dify_port}/dify-proxy-health",
            timeout=3.5,
            insecure_tls=True,
        )
        result["dify_proxy_ok"] = st == 200 and body == "ok"
        st, _ = _http_status(
            f"https://{host}:{dify_port}/signin",
            timeout=4.5,
            insecure_tls=True,
        )
        result["dify_signin_status"] = st

    return result


def _start_tunnel(
    rt: dict[str, Any], with_dify: bool, state: dict[str, Any]
) -> tuple[bool, bool]:
    """Start the CVM reverse SSH tunnel worker.

    Returns (started_new_process, tunnel_active_or_started).
    """
    target = rt.get("cvm_target") or ""
    if not target:
        return False, False
    if not _find_ssh_exe():
        print("[WARN] OpenSSH client (ssh) not found; cannot start CVM tunnel.")
        return False, False

    existing = state["processes"].get("tunnel") or {}
    if _pid_alive(existing.get("pid")):
        print(f"[SKIP] tunnel   already running (PID {existing['pid']})")
        return False, True

    gw_port = rt["ports"]["gateway"]
    tunnel_port = rt["tunnel_port"]
    dify_upstream = rt["dify_upstream"] or ("192.168.2.137:80" if with_dify else "")
    dify_port = rt["dify_tunnel_port"] if (with_dify and dify_upstream) else 0
    _validate_tunnel_params(target, tunnel_port, dify_port, dify_upstream)

    cmd = [
        rt["junqin_py"],
        str(Path(__file__).resolve()),
        "_tunnel-worker",
        "--gateway-port",
        str(gw_port),
        "--tunnel-port",
        str(tunnel_port),
        "--dify-tunnel-port",
        str(dify_port),
        "--dify-upstream",
        dify_upstream,
    ]
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["DEV_STACK_CVM_TARGET"] = target

    log_path = STATE_DIR / "tunnel.log"
    pid = _spawn_background(cmd, REPO_ROOT, env, log_path)
    state["processes"]["tunnel"] = {
        "pid": pid,
        "port": tunnel_port,
        "gateway_port": gw_port,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "log_path": str(log_path),
        "dify_tunnel": bool(dify_port > 0),
        "dify_tunnel_port": dify_port,
        "dify_upstream": dify_upstream if dify_port > 0 else "",
    }
    _save_state(state)
    mode = (
        f"gateway({tunnel_port}->{gw_port}) + dify({dify_port}->{dify_upstream})"
        if dify_port > 0
        else f"gateway({tunnel_port}->{gw_port})"
    )
    print(f"[START] tunnel  {mode} -> PID {pid} (log: tmp/dev_stack/tunnel.log)")
    return True, True


def _wait_cvm_ready(rt: dict[str, Any], state: dict[str, Any], timeout: int) -> None:
    pub = rt.get("cvm_public_url") or ""
    if not pub:
        return
    deadline = time.monotonic() + min(max(timeout, 5), 18)
    while time.monotonic() < deadline:
        entry = state["processes"].get("tunnel") or {}
        if not _pid_alive(entry.get("pid")):
            return
        st_wecom, _ = _http_status(f"{pub}/api/junqin/wecom/mode", timeout=2.5)
        if st_wecom == 200:
            return
        st_health, _ = _http_status(f"{pub}/health", timeout=2.5)
        if st_health == 200:
            return
        time.sleep(0.6)


def _stop_managed(names: list[str], state: dict[str, Any]) -> None:
    procs: dict[str, Any] = state.get("processes") or {}
    for name in reversed(names):
        entry = procs.get(name)
        if not entry:
            continue
        pid = entry.get("pid")
        if _pid_alive(pid):
            _kill_pid(pid)
            print(f"[STOP] {name:<8} (PID {pid}) terminated", flush=True)
        else:
            print(f"[STOP] {name:<8} already stopped", flush=True)
        procs.pop(name, None)
    _save_state(state)


def _hold_foreground(watched: list[str], state: dict[str, Any]) -> int:
    if not watched:
        print(
            "[FOREGROUND] All requested services were already running; "
            "nothing new to supervise. Use 'restart --foreground' to take over.",
            flush=True,
        )
        return 0

    stop_requested = False

    def _on_signal(signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    previous_handlers: list[tuple[int, Any]] = []
    for sig_name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            previous_handlers.append((sig, signal.getsignal(sig)))
            signal.signal(sig, _on_signal)

    print(
        f"\n[FOREGROUND] Supervising {len(watched)} process(es): "
        f"{', '.join(watched)}. Press Ctrl+C to stop all.",
        flush=True,
    )
    warned_dead: set[str] = set()
    try:
        while not stop_requested:
            for name in watched:
                if name in warned_dead:
                    continue
                entry = (state.get("processes") or {}).get(name) or {}
                pid = entry.get("pid")
                if not _pid_alive(pid):
                    warned_dead.add(name)
                    print(
                        f"[WARN] {name} (PID {pid}) exited unexpectedly; "
                        f"see tmp/dev_stack/{name}.log",
                        flush=True,
                    )
            time.sleep(1.0)
    except KeyboardInterrupt:
        print(
            "\n[FOREGROUND] Interrupt received; stopping managed services...",
            flush=True,
        )
    else:
        print(
            "\n[FOREGROUND] Termination signal received; stopping managed services...",
            flush=True,
        )
    finally:
        for sig, handler in previous_handlers:
            signal.signal(sig, handler)
        _stop_managed(watched, state)
        print("[FOREGROUND] All supervised services stopped.", flush=True)
    return 0


def _resolve_cvm_plan(
    args: argparse.Namespace,
    rt: dict[str, Any],
    selected: list[str],
    explicit_tunnel: bool,
) -> tuple[bool, bool]:
    no_cvm = bool(getattr(args, "no_cvm", False))
    force_tunnel = bool(getattr(args, "with_tunnel", False))
    force_dify = bool(getattr(args, "with_dify_tunnel", False))
    no_dify = bool(getattr(args, "no_dify_tunnel", False))

    if no_cvm and not (force_tunnel or force_dify or explicit_tunnel):
        return False, False

    if force_tunnel or force_dify or explicit_tunnel:
        want_cvm = True
    else:
        want_cvm = (
            bool(rt.get("cvm_target")) and "gateway" in selected and not rt["mock"]
        )

    if not want_cvm:
        return False, False
    if force_dify:
        return True, True
    if no_dify:
        return True, False
    return True, bool(rt.get("dify_upstream"))


def cmd_start(args: argparse.Namespace) -> int:
    rt = _load_runtime(args)
    specs = _build_specs(rt)
    selected, explicit_tunnel = _selected_services(
        args.services,
        allow_tunnel=True,
        include_junjie_web=bool(getattr(args, "with_junjie_web", False)),
    )
    state = _load_state()
    want_cvm, want_dify = _resolve_cvm_plan(args, rt, selected, explicit_tunnel)

    if any(name in CORE_SERVICES for name in selected):
        mysql_port = int(rt["env_file"].get("MYSQL_PORT") or 3306)
        if not _port_open(mysql_port):
            print(
                f"[WARN] MySQL port {mysql_port} is not listening on 127.0.0.1. "
                "Database-backed services may fail health checks."
            )

    cfg_label = (
        str(rt["config_path"].relative_to(REPO_ROOT))
        if rt["config_path"] and rt["config_path"].is_relative_to(REPO_ROOT)
        else ("root .env" if not rt["config_path"] else str(rt["config_path"]))
    )
    cvm_label = (
        ("gateway+dify" if want_dify else "gateway-only")
        if want_cvm
        else ("disabled" if getattr(args, "no_cvm", False) else "local-only")
    )
    print(
        f"[STACK] db={rt['db_name']} | mock={rt['mock']} | "
        f"quick_login={rt['quick_login']} | schedulers={rt['schedulers']} | "
        f"cvm={cvm_label} | config={cfg_label}"
    )

    backends = [name for name in selected if name in BACKEND_ORDER]
    want_gateway = "gateway" in selected
    frontends = [name for name in selected if name in OPTIONAL_SERVICES]
    started_now: list[str] = []
    conflicts: list[str] = []

    def launch_one(name: str) -> None:
        spec = specs[name]
        existing = state["processes"].get(name) or {}
        if _pid_alive(existing.get("pid")):
            print(
                f"[SKIP] {name:<10} :{spec.port} already running (PID {existing['pid']})"
            )
            return
        if _port_open(spec.port):
            conflicts.append(name)
            print(
                f"[WARN] {name:<10} :{spec.port} occupied by an unmanaged process; "
                "skipping launch."
            )
            return
        if name == "junjie_web":
            if not (shutil.which("npm.cmd") or shutil.which("npm")):
                print(
                    "[WARN] junjie_web requires Node.js / npm (not found in PATH); "
                    "skipping launch."
                )
                return
            if not (spec.cwd / "node_modules").is_dir():
                print(
                    "[WARN] junjie_web dependencies not installed "
                    "(missing frontend/junjie_web/node_modules). "
                    "Run 'npm --prefix frontend/junjie_web install' first."
                )
                return
        log_path = STATE_DIR / f"{name}.log"
        pid = _spawn_background(spec.cmd, spec.cwd, spec.env, log_path)
        state["processes"][name] = {
            "pid": pid,
            "port": spec.port,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "log_path": str(log_path),
            "db_name": rt["db_name"],
            "mock": rt["mock"],
        }
        _save_state(state)
        started_now.append(name)
        print(f"[START] {name:<9} :{spec.port} -> PID {pid}")

    # Launch backend services first, wait for them to become healthy before gateway
    for name in backends:
        launch_one(name)

    if backends:
        _wait_healthy(backends, specs, state, args.timeout)

    if want_gateway:
        launch_one("gateway")
        _wait_healthy(["gateway"], specs, state, args.timeout)

    for name in frontends:
        launch_one(name)

    if frontends:
        _wait_healthy(frontends, specs, state, args.timeout)

    if want_cvm:
        started_tunnel, active_tunnel = _start_tunnel(rt, want_dify, state)
        if started_tunnel:
            started_now.append("tunnel")
        if active_tunnel:
            _wait_cvm_ready(rt, state, args.timeout)

    exit_code = _print_status_report(
        selected,
        specs,
        state,
        conflicts,
        rt=rt,
        check_cvm=want_cvm,
        check_dify=want_dify,
    )
    if getattr(args, "foreground", False):
        if exit_code != 0:
            if started_now:
                print(
                    "\n[FOREGROUND] Startup health check failed; cleaning up newly started services...",
                    flush=True,
                )
                _stop_managed(started_now, state)
            return exit_code
        return _hold_foreground(started_now, state)
    return exit_code


def _wait_healthy(
    names: list[str],
    specs: dict[str, ServiceSpec],
    state: dict[str, Any],
    timeout: int,
) -> None:
    deadline = time.monotonic() + max(timeout, 5)
    pending = set(names)
    while pending and time.monotonic() < deadline:
        done: list[str] = []
        for name in list(pending):
            spec = specs[name]
            ok, _ = _probe_health(spec.port, spec.health_path, spec.health_kind)
            if ok:
                done.append(name)
                continue
            proc = state["processes"].get(name) or {}
            pid = proc.get("pid")
            if (not pid or not _pid_alive(pid)) and not _port_open(spec.port):
                done.append(name)
        for name in done:
            pending.discard(name)
        if pending:
            time.sleep(0.5)


def _print_status_report(
    selected: list[str],
    specs: dict[str, ServiceSpec],
    state: dict[str, Any],
    conflicts: list[str] | None = None,
    *,
    rt: dict[str, Any] | None = None,
    check_cvm: bool = False,
    check_dify: bool = False,
) -> int:
    all_ok = True
    gw_upstreams: dict[str, bool] | None = None
    conflict_set = set(conflicts or [])

    if selected:
        print("\n=== Service Health Summary ===")
    for name in selected:
        spec = specs[name]
        proc = state["processes"].get(name) or {}
        pid = proc.get("pid")
        alive = _pid_alive(pid)
        listening = _port_open(spec.port)
        healthy, payload = _probe_health(spec.port, spec.health_path, spec.health_kind)

        if name == "gateway" and isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict) and isinstance(data.get("upstreams"), dict):
                gw_upstreams = data["upstreams"]

        if healthy:
            status_text = "HEALTHY"
        elif listening:
            status_text = "UNHEALTHY"
            all_ok = False
        elif alive:
            status_text = "STARTING"
            all_ok = False
        else:
            status_text = "DOWN"
            all_ok = False

        pid_text = str(pid) if alive else ("unmanaged" if listening else "-")
        note = " (port conflict)" if name in conflict_set else ""
        print(
            f"  {name:<10} :{spec.port:<4}  {status_text:<9}  PID={pid_text:<10}"
            f"  log=tmp/dev_stack/{name}.log{note}"
        )
        if not healthy:
            _print_log_tail(STATE_DIR / f"{name}.log", lines=10, prefix="    | ")

    if gw_upstreams is not None:
        summary = ", ".join(
            f"{k}={'OK' if v else 'FAIL'}" for k, v in gw_upstreams.items()
        )
        print(f"\n[GATEWAY] /health upstreams -> {summary}")
        if not all(gw_upstreams.values()) and set(BACKEND_ORDER).issubset(
            set(selected)
        ):
            all_ok = False

    tunnel = state["processes"].get("tunnel")
    show_cvm = check_cvm or bool(tunnel)
    if show_cvm:
        print("\n=== CVM Reverse Proxy Summary ===")
        t_pid = tunnel.get("pid") if tunnel else None
        t_alive = _pid_alive(t_pid)
        t_port = (tunnel or {}).get("port") or (rt or {}).get("tunnel_port", 18000)
        t_gw = (tunnel or {}).get("gateway_port") or specs["gateway"].port
        t_dify = bool((tunnel or {}).get("dify_tunnel"))
        t_dify_port = (tunnel or {}).get("dify_tunnel_port") or (rt or {}).get(
            "dify_tunnel_port", 18080
        )
        t_mode = (
            f"gateway({t_port}->{t_gw}) + dify({t_dify_port}->lan)"
            if t_dify
            else f"gateway({t_port}->{t_gw})"
        )
        t_state = "RUNNING" if t_alive else "DOWN"
        print(
            f"  tunnel   :{t_port:<5} {t_state:<9}  PID={str(t_pid) if t_alive else '-':<10}"
            f"  mode={t_mode}  log=tmp/dev_stack/tunnel.log"
        )
        if not t_alive:
            all_ok = False
            _print_log_tail(STATE_DIR / "tunnel.log", lines=10, prefix="    | ")

        if rt and (rt.get("cvm_public_url") or rt.get("cvm_host")):
            probe = _probe_cvm_proxy(rt, check_dify or t_dify)
            gw_tunnel_ok = probe["wecom_mode_ok"] or probe["web_health_status"] == 200
            if probe["proxy80_ok"] and gw_tunnel_ok:
                cvm80_state = "HEALTHY"
            elif probe["proxy80_ok"]:
                cvm80_state = "UNHEALTHY"
                if check_cvm or t_alive:
                    all_ok = False
            else:
                cvm80_state = "DOWN"
                if check_cvm or t_alive:
                    all_ok = False

            if probe["web_health_status"] == 200:
                web_mode = (
                    "PUBLIC_WEB_MODE=1 (upstreams=OK)"
                    if probe["web_upstreams_ok"]
                    else "PUBLIC_WEB_MODE=1 (upstreams=DEGRADED)"
                )
            elif probe["web_health_status"] == 404:
                web_mode = "PUBLIC_WEB_MODE=0 (WeCom whitelist)"
            else:
                web_mode = f"/health=HTTP {probe['web_health_status'] or 'ERR'}"

            wecom_text = (
                "OK"
                if probe["wecom_mode_ok"]
                else f"HTTP {probe['wecom_mode_status'] or 'ERR'}"
            )
            print(
                f"  cvm:80   proxy  {cvm80_state:<9}  proxy-health="
                f"{'OK' if probe['proxy80_ok'] else 'FAIL'} | "
                f"wecom-tunnel={wecom_text} | {web_mode}"
            )
            if cvm80_state != "HEALTHY" and t_alive:
                _print_log_tail(STATE_DIR / "tunnel.log", lines=10, prefix="    | ")

            if probe["dify_checked"]:
                dify_port = int(rt.get("cvm_dify_port") or 8080)
                signin_ok = probe["dify_signin_status"] in (200, 302, 307)
                if probe["dify_proxy_ok"] and signin_ok:
                    cvm_dify_state = "HEALTHY"
                elif probe["dify_proxy_ok"]:
                    cvm_dify_state = "WARN"
                else:
                    cvm_dify_state = "DOWN"
                dify_text = (
                    "OK"
                    if signin_ok
                    else f"HTTP {probe['dify_signin_status'] or 'ERR'} (LAN Dify?)"
                )
                print(
                    f"  cvm:{dify_port:<4} https  {cvm_dify_state:<9}  dify-proxy="
                    f"{'OK' if probe['dify_proxy_ok'] else 'FAIL'} | "
                    f"dify-tunnel={dify_text}"
                )

    gw_port = specs["gateway"].port
    if "gateway" in selected and all_ok:
        print("\n=== Local Entrypoints ===")
        print(f"  Portal    : http://127.0.0.1:{gw_port}/portal/")
        print(f"  Workbench : http://127.0.0.1:{gw_port}/workbench/")
        print(f"  Arch Map  : http://127.0.0.1:{gw_port}/arch/")
        print(f"  WeChat    : http://127.0.0.1:{gw_port}/wechat_app/")
        print(f"  Health    : http://127.0.0.1:{gw_port}/health")
        if show_cvm and rt and rt.get("cvm_public_url"):
            print(
                "  CVM Proxy : active via WECOM_PUBLIC_URL (:80) "
                "and Dify HTTPS (:8080) - IP hidden per security policy"
            )

    teammate_ui_services = {"gateway", "wenhao", "lvqing", "qimei", "junjie_web"}
    if all_ok and any(name in teammate_ui_services for name in selected):
        jw_port = specs["junjie_web"].port
        jw_running = "junjie_web" in selected or _port_open(jw_port)
        print("\n=== Teammate Web UIs ===")
        if "wenhao" in selected or "gateway" in selected:
            print(
                f"  Wenhao UI : http://127.0.0.1:{gw_port}/api/wenhao/web/  "
                f"(Quality: http://127.0.0.1:{specs['wenhao'].port}/quality)"
            )
        if "lvqing" in selected:
            print(f"  Lvqing UI : http://127.0.0.1:{specs['lvqing'].port}/web/")
        if "qimei" in selected:
            print(f"  Qimei UI  : http://127.0.0.1:{specs['qimei'].port}/qimei/")
        if jw_running:
            print(f"  Junjie UI : http://127.0.0.1:{jw_port}/  (M5-08 Vite)")
        elif "junjie" in selected or "gateway" in selected:
            print(
                f"  Junjie UI : http://127.0.0.1:{jw_port}/  "
                "(optional: pass --with-junjie-web / -WithJunjieWeb)"
            )

    return 0 if all_ok else 1


def cmd_stop(args: argparse.Namespace) -> int:
    state = _load_state()
    procs: dict[str, Any] = state.get("processes") or {}
    if args.services:
        selected, explicit_tunnel = _selected_services(args.services, allow_tunnel=True)
        targets = list(selected)
        if explicit_tunnel:
            targets.append("tunnel")
    else:
        targets = list(procs.keys())
        if "tunnel" in procs and "tunnel" not in targets:
            targets.append("tunnel")

    if not targets:
        print("[STOP] No managed services recorded.")
        return 0

    _stop_managed(targets, state)
    return 0


def cmd_restart(args: argparse.Namespace) -> int:
    cmd_stop(args)
    time.sleep(0.6)
    return cmd_start(args)


def cmd_status(args: argparse.Namespace) -> int:
    rt = _load_runtime(args)
    specs = _build_specs(rt)
    state = _load_state()
    include_jw = bool(getattr(args, "with_junjie_web", False)) or (
        "junjie_web" in state["processes"]
    )
    selected, explicit_tunnel = _selected_services(
        args.services, allow_tunnel=True, include_junjie_web=include_jw
    )
    has_tunnel = bool(state["processes"].get("tunnel"))
    check_cvm = explicit_tunnel or (
        not getattr(args, "no_cvm", False)
        and (has_tunnel or bool(rt.get("cvm_target")))
    )
    check_dify = check_cvm and not getattr(args, "no_dify_tunnel", False)
    return _print_status_report(
        selected,
        specs,
        state,
        rt=rt,
        check_cvm=check_cvm,
        check_dify=check_dify,
    )


def _print_log_tail(path: Path, lines: int = 40, prefix: str = "") -> None:
    if not path.is_file():
        print(f"{prefix}(no log file yet: {path.name})")
        return
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in content[-lines:]:
        print(f"{prefix}{line}")


def cmd_logs(args: argparse.Namespace) -> int:
    include_jw = not args.services and (STATE_DIR / "junjie_web.log").is_file()
    selected, explicit_tunnel = _selected_services(
        args.services, allow_tunnel=True, include_junjie_web=include_jw
    )
    targets = list(selected)
    if explicit_tunnel or (not args.services and (STATE_DIR / "tunnel.log").is_file()):
        targets.append("tunnel")
    for name in targets:
        print(f"\n===== {name} (last {args.tail} lines) =====")
        _print_log_tail(STATE_DIR / f"{name}.log", lines=args.tail)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "One-click manager for EducationServiceSystem gateway + 6 services "
            "+ Tencent Cloud CVM reverse proxy tunnels."
        )
    )
    sub = parser.add_subparsers(dest="command")

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--services",
            nargs="*",
            help="Subset of services (e.g. junqin gateway cvm), comma or space separated",
        )
        p.add_argument("--config", default="", help="Optional local_config.json path")
        p.add_argument("--database", default="", help="Override MySQL database name")
        p.add_argument("--gateway-host", default="", help="Override gateway bind host")
        mock_group = p.add_mutually_exclusive_group()
        mock_group.add_argument(
            "--mock",
            dest="mock",
            action="store_const",
            const=True,
            default=None,
            help="Run with MOCK_BASE_SERVICES=true instead of real cross-service calls",
        )
        mock_group.add_argument(
            "--no-mock",
            dest="mock",
            action="store_const",
            const=False,
            help="Run with real cross-service calls",
        )
        p.add_argument(
            "--no-quick-login",
            action="store_true",
            help="Set DEMO_QUICK_LOGIN=false on junqin:8001",
        )
        p.add_argument(
            "--with-schedulers",
            action="store_true",
            help="Enable background schedulers on junqin, wenhao, junjie, and qimei",
        )
        p.add_argument(
            "--with-junjie-web",
            action="store_true",
            help="Also launch optional frontend/junjie_web Vite dev server (:5178)",
        )
        p.add_argument(
            "--no-cvm",
            action="store_true",
            help="Disable CVM reverse proxy tunnel (local-only mode)",
        )
        p.add_argument(
            "--no-dify-tunnel",
            action="store_true",
            help="Keep CVM gateway tunnel (18000) only; skip Dify tunnel (18080)",
        )
        p.add_argument(
            "--cvm-target",
            default="",
            help="Override CVM_SSH_TARGET from .env",
        )
        p.add_argument(
            "--tunnel-port",
            type=int,
            default=18000,
            help="CVM loopback port for gateway tunnel (default: 18000)",
        )
        p.add_argument(
            "--dify-tunnel-port",
            type=int,
            default=18080,
            help="CVM loopback port for Dify tunnel (default: 18080)",
        )
        p.add_argument(
            "--dify-upstream",
            default="",
            help="Override LAN Dify upstream host:port (default derived from DIFY_BASE_URL)",
        )

    for cmd_name in ("start", "restart"):
        p = sub.add_parser(
            cmd_name, help=f"{cmd_name.capitalize()} services and CVM proxy"
        )
        add_common(p)
        p.add_argument(
            "--timeout",
            type=int,
            default=35,
            help="Seconds to wait for services to pass /health (default: 35)",
        )
        p.add_argument(
            "--with-tunnel",
            action="store_true",
            help="Force-enable CVM reverse SSH tunnel (auto-enabled when CVM_SSH_TARGET is set)",
        )
        p.add_argument(
            "--with-dify-tunnel",
            action="store_true",
            help="Force-enable Dify reverse SSH tunnel (auto-enabled with CVM when Dify is set)",
        )
        p.add_argument(
            "-f",
            "--foreground",
            action="store_true",
            help="Keep supervising started services & CVM tunnel in foreground; Ctrl+C stops all",
        )

    p_stop = sub.add_parser("stop", help="Stop managed services and CVM tunnel")
    p_stop.add_argument("--services", nargs="*", help="Subset of services to stop")

    p_status = sub.add_parser("status", help="Show service health, CVM proxy and PIDs")
    add_common(p_status)

    p_logs = sub.add_parser("logs", help="Show recent service / tunnel logs")
    p_logs.add_argument("--services", nargs="*", help="Subset of services to inspect")
    p_logs.add_argument("--tail", type=int, default=40, help="Lines per service")

    p_worker = sub.add_parser("_tunnel-worker", help=argparse.SUPPRESS)
    p_worker.add_argument("--gateway-port", type=int, default=8000)
    p_worker.add_argument("--tunnel-port", type=int, default=18000)
    p_worker.add_argument("--dify-tunnel-port", type=int, default=18080)
    p_worker.add_argument("--dify-upstream", default="")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or raw_argv[0].startswith("-"):
        raw_argv = ["start", *raw_argv]
    args = parser.parse_args(raw_argv)

    handlers = {
        "start": cmd_start,
        "stop": cmd_stop,
        "restart": cmd_restart,
        "status": cmd_status,
        "logs": cmd_logs,
        "_tunnel-worker": _cmd_tunnel_worker,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
