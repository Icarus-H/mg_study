"""统一业务异常与响应体。"""
from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """业务异常，由 main.py 的全局处理器转换为统一响应。"""

    def __init__(self, message: str, code: int = 4001, http_status: int = 200):
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status


def ok(data: Any = None) -> dict:
    return {"code": 0, "message": "ok", "data": data}


def fail(message: str, code: int = 5000, data: Any = None) -> dict:
    return {"code": code, "message": message, "data": data}


# 常用错误码（与 TEAM_DEV_GUIDE 对齐）
CODE_PARAM = 4001
CODE_AUDIT_REJECTED = 4003
CODE_INTERNAL = 5000
