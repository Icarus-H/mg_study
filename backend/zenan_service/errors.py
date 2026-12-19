"""写操作安全（M3-12）统一业务异常。

错误码沿用团队约定并补充已有映射：
- 4001 参数/状态校验失败（HTTP 400）
- 4003 审计模型驳回（HTTP 200，与独立模型审计接口一致）
- 4010 缺少或无效的登录态（HTTP 401）
- 4030 权限不足 / 越权拦截（HTTP 403）
- 4040 写操作不存在（HTTP 404）
- 4090 数据/状态冲突、预览已过期失效（HTTP 409）
- 5000 服务内部异常/写库失败（HTTP 500）
- 5030 统一身份服务暂不可用（HTTP 503）
"""
from __future__ import annotations

from typing import Any


class WriteOpsError(Exception):
    def __init__(
        self,
        message: str,
        *,
        code: int = 4001,
        http_status: int = 400,
        data: Any = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.data = data

    def to_body(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "data": self.data}


class ValidationFailed(WriteOpsError):
    def __init__(self, message: str, data: Any = None):
        super().__init__(message, code=4001, http_status=400, data=data)


class AuthenticationRequired(WriteOpsError):
    def __init__(self, message: str = "缺少有效的登录态，请通过登录后重新请求"):
        super().__init__(message, code=4010, http_status=401)


class PermissionDenied(WriteOpsError):
    def __init__(self, message: str, data: Any = None):
        super().__init__(message, code=4030, http_status=403, data=data)


class NotFoundError(WriteOpsError):
    def __init__(self, message: str, data: Any = None):
        super().__init__(message, code=4040, http_status=404, data=data)


class ConflictError(WriteOpsError):
    def __init__(self, message: str, data: Any = None):
        super().__init__(message, code=4090, http_status=409, data=data)


class InternalFailure(WriteOpsError):
    def __init__(self, message: str, data: Any = None):
        super().__init__(message, code=5000, http_status=500, data=data)


class AuthServiceUnavailable(WriteOpsError):
    def __init__(self, message: str = "统一身份服务暂不可用，请稍后重试"):
        super().__init__(message, code=5030, http_status=503)
