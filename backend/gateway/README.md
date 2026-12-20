# 教育服务网关

在 `backend/gateway` 下使用 Python 3.11+ 运行 `python -m pip install -r requirements.txt` 和 `python main.py`。默认监听本机 8000，开发时可用 `uvicorn main:app --reload --port 8000`。

- `python main.py` 从仓库根目录的 `.env` 读取 `GATEWAY_HOST`，默认值为 `127.0.0.1`。需要接收局域网内远程 Dify 回调时，在本机 `.env` 设置 `GATEWAY_HOST=0.0.0.0` 并重启网关，回调地址使用本机局域网 IP。直接用 `uvicorn` 命令启动时需另加 `--host 0.0.0.0`。
- 根目录 `.env` 可指定 `GATEWAY_PORT` 和各成员的 `JUNQIN_PORT`、`ZENAN_PORT`、`LVQING_PORT`（兼容 `LVQIN_PORT`）、`WENHAO_PORT`、`JUNJIE_PORT`、`QIMEI_PORT`，默认依次为 8001 至 8006。
- `GET /health` 并发检查各服务的健康响应。`data.upstreams` 为成员名到可用状态的映射。
- `/api/{member}/*` 透传方法、查询、会话头、请求体及上游响应，连接失败返回 502 和业务码 5000。业务服务负责身份校验和行级授权。允许本机 localhost 和 127.0.0.1 跨端口访问。
- 打开 http://127.0.0.1:8000/ 时，`GET /` 默认以 HTTP 307 跳转到官网 `/portal/`。员工直接访问 `/workbench/`。两个入口分别挂载 `frontend/junqin_web/portal/` 和 `frontend/junqin_web/workbench/`，目前仅提供占位页。
- 过渡期保留旧站 `/junqin_web/` 和共享资源 `/junqin_web/assets/`，微信模拟器和移动表单仍可通过 `/wechat_app/` 和 `/wechat_app/h5/` 访问。
