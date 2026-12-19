"""Unified global response helpers for junjie_service."""

from __future__ import annotations

from typing import Any

CODE_OK = 0
CODE_PARAM = 4001
CODE_AUDIT_REJECTED = 4003
CODE_INTERNAL = 5000


def ok(data: Any = None, message: str = "ok") -> dict[str, Any]:
    return {"code": CODE_OK, "message": message, "data": data}


def fail(code: int, message: str, data: Any = None) -> dict[str, Any]:
    return {"code": code, "message": message, "data": data}
