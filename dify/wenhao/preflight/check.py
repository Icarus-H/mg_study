"""Offline only. Validate assets and contracts without touching Dify or MySQL."""

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "backend"))

from wenhao_service.assistant.knowledge import KB, Query, catalog, csv_rows, documents
from wenhao_service.assistant.reception import Assign
from wenhao_service.schemas.contracts import Notice, Run


def check(strict):
    rows = csv_rows(KB / "faq/faq_master_v1.csv")
    active = {r["standard_question"] for r in rows if r["status"] == "启用"}
    print(
        f"FAQ 启用问法 {len(active)}，公开文档 {len(documents())}，有效期内 {len(catalog())}"
    )
    errors = []
    if len(active) != 36 or len(documents()) != 5:
        errors.append("请核对 v1 FAQ 和公开文档目录")
    if len(catalog()) != len(documents()):
        errors.append("部分文档不在有效期内，检索已排除")
    contract = json.loads((HERE / "examples.json").read_text("utf-8"))
    for name, schema in {
        "knowledge/search": Query,
        "notify/send": Notice,
        "reminders/run": Run,
        "chat-sessions/{sid}/handoff": Assign,
    }.items():
        schema.model_validate(contract[name])
        print("通过 POST /api/wenhao/" + name)
    if not contract["reminders/run"]["dry_run"]:
        errors.append("待办检查必须只预览")
    keys = [
        "WENHAO_KNOWLEDGE_KEY",
        "WENHAO_NOTIFY_KEY",
        "WENHAO_REMINDER_KEY",
        "WENHAO_CHAT_KEY",
    ]
    values = [os.getenv(k) for k in keys if os.getenv(k)]
    if len(set(values)) != len(values) or os.getenv("WENHAO_SERVICE_KEY") in values:
        errors.append("请分离各用途密钥")
    for name in [
        *keys,
        "WENHAO_DATASET_KEY",
        "WENHAO_PUBLIC_DATASET",
        "DIFY_BASE_URL",
        "DB_DSN",
    ]:
        if not os.getenv(name):
            print("待配置", name)
            if strict:
                errors.append("缺少 " + name)
    if strict and os.getenv("MOCK_BASE_SERVICES", "").lower() != "false":
        errors.append("正式联调需关闭模拟开关")
    if os.getenv("DIFY_BASE_URL") and not os.environ["DIFY_BASE_URL"].rstrip(
        "/"
    ).endswith("/v1"):
        errors.append("DIFY_BASE_URL 需包含 /v1")
    for error in errors:
        print("请检查", error)
    return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--strict", action="store_true", help="检查正式环境变量是否齐全"
    )
    try:
        sys.exit(check(parser.parse_args().strict))
    except (OSError, KeyError, ValueError):
        sys.exit("校验失败，请检查知识库文件、日期和 examples.json 格式。")
