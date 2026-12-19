# 共享身份校验

泽楠、吕庆、文浩、俊杰、齐镁的 FastAPI 服务可直接复用。安装 `fastapi httpx python-dotenv`，将仓库的 `backend/` 加入 `PYTHONPATH`。在已导入 `Depends` 的路由模块中加入两行。

```python
from shared.auth_client import require_context
context = Depends(require_context("feedback.view", include_profile=False))
```

将上面的依赖用作路由参数默认值，例如 `def tickets(ctx=context): ...`。客户端从请求头 `X-Session-Token` 取令牌，返回解包后的 `data`。仅校验登录时使用 `Depends(require_context())`。同步任务可直接调 `verify_context(token, "feedback.view")`。

业务端仍须用 `ctx["identity"]` 中的用户、学生和角色限定可读写记录。只使用脱敏的 `basic_profile` 和安全摘要 `profile_summary`，关闭摘要时后者为空。未登录返回 401，缺少权限返回 403，鉴权服务异常返回 503。

根目录 `.env` 配置 `JUNQIN_PORT`（默认 8001）和 `MOCK_BASE_SERVICES`（默认 false），进程环境变量优先。仅本地联调可设为 true，此时 `mock_student`、`mock_teacher`、`mock_employee`、`mock_manager`、`mock_admin` 直接使用演示身份。其他非空令牌先请求真实服务，仅连接或传输失败时按张明宇降级并记录 `[MOCK]`。真实校验拒绝时不会降级。
