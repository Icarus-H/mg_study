"""zenan 业务接口的统一登录态与操作人绑定。

登录态由俊钦 M0-05 的共享鉴权客户端校验。业务路由通过
``include_router(..., dependencies=[Depends(get_current_actor)])`` 保护；
涉及操作人/角色的处理器再用本模块的身份绑定函数覆盖请求中的自称身份。
``ZENAN_AUTH_REQUIRED=false`` 仅供本地隔离演示和既有单元测试，不能用于上线。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, Request

from backend.shared.auth_client import verify_context
from backend.zenan_service.errors import (
    AuthServiceUnavailable,
    AuthenticationRequired,
    PermissionDenied,
)

logger = logging.getLogger("zenan.auth")


@dataclass(frozen=True)
class Actor:
    user_id: str
    role: str
    context: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)


def get_current_actor(request: Request) -> Actor | None:
    """校验 ``X-Session-Token`` 并返回已认证操作人；本地演示开关关闭时返回 None。"""
    settings = request.app.state.settings
    if not settings.auth_required:
        request.state.actor = None
        return None
    token = (request.headers.get("x-session-token") or "").strip()
    if not token:
        raise AuthenticationRequired("缺少登录态，请先在请求头 X-Session-Token 中携带登录令牌")
    try:
        context = verify_context(token)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail else "统一身份校验失败"
        if exc.status_code == 401:
            raise AuthenticationRequired(detail) from None
        if exc.status_code == 403:
            raise PermissionDenied(detail) from None
        raise AuthServiceUnavailable("统一身份服务暂不可用，请稍后重试") from None
    except Exception:  # noqa: BLE001
        logger.exception("调用共享鉴权客户端异常")
        raise AuthServiceUnavailable() from None

    if not isinstance(context, dict) or context.get("valid") is not True:
        raise AuthenticationRequired("登录态无效或已过期，请重新登录")
    if context.get("authorized") is False:
        raise PermissionDenied("当前登录态无权访问 zenan 服务")
    identity = context.get("identity")
    if not isinstance(identity, dict):
        raise AuthenticationRequired("统一身份上下文缺少 identity")
    raw_id = identity.get("user_id")
    raw_role = identity.get("role_code")
    if raw_id is None or str(raw_id).strip() == "" or not str(raw_role or "").strip():
        raise AuthenticationRequired("统一身份上下文缺少有效的用户编号或角色")
    actor = Actor(
        user_id=str(raw_id).strip(),
        role=str(raw_role).strip(),
        context=context,
    )
    # 路由级依赖先执行并写入；业务 handler 从这里取可信操作人覆盖请求自称身份。
    request.state.actor = actor
    return actor


def actor_int_id(actor: Actor) -> int:
    """把统一身份 user_id 转成 zenan 数值型 operator_id；非法身份拒绝请求。"""
    try:
        value = int(str(actor.user_id).strip())
    except (TypeError, ValueError):
        raise PermissionDenied("当前登录态缺少有效的操作人编号，无法执行该操作") from None
    if value <= 0:
        raise PermissionDenied("当前登录态缺少有效的操作人编号，无法执行该操作")
    return value


def bind_identity(
    actor: Actor | None,
    operator_id: Any,
    operator_role: Any = None,
    *,
    as_text: bool = False,
    default_role: str | None = None,
):
    """认证开启时覆盖请求自称的 operator_id/operator_role；演示关闭时保持旧行为。"""
    if actor is None:
        if operator_role is None and default_role is not None:
            operator_role = default_role
        return operator_id, operator_role
    bound_id: Any = actor.user_id if as_text else actor_int_id(actor)
    return bound_id, actor.role
