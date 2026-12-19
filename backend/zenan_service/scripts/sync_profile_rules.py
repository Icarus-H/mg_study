"""把 rules/*.json 同步进 profile_rule 表（幂等）。

用法（仓库根目录）：
    python -m backend.zenan_service.scripts.sync_profile_rules
    python -m backend.zenan_service.scripts.sync_profile_rules --rules-dir <目录>

行为：同一 product_line + 同一 rule_version 覆盖内容并保持启用；
之前启用的其他版本（含旧扁平 seed）统一停用（status=0）；没有对应文件的 product_line 不动。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_SERVICE_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _SERVICE_DIR.parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.zenan_service.config import Settings  # noqa: E402
from backend.zenan_service.db import Database  # noqa: E402
from backend.zenan_service.services.profile_rule_service import sync_rules  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步 M1-03 画像规则到 profile_rule")
    parser.add_argument("--rules-dir", default=None, help="规则 JSON 目录（默认 backend/zenan_service/rules）")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    db = Database(settings)
    try:
        db.init()
        print(f"数据库：{db.url_used}{'（已降级 SQLite，仅自测）' if db.fallback_used else ''}")
        summary = sync_rules(db, Path(args.rules_dir) if args.rules_dir else None)
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
