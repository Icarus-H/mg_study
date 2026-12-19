# 教育服务网关

在 `backend/gateway` 下使用 Python 3.11+ 运行 `python -m pip install -r requirements.txt` 和 `python main.py`。默认监听本机 8000，开发时可用 `uvicorn main:app --reload --port 8000`。

- 根目录 `.env` 可指定 `GATEWAY_PORT` 和各成员的 `JUNQIN_PORT`、`ZENAN_PORT`、`LVQING_PORT`（兼容 `LVQIN_PORT`）、`WENHAO_PORT`、`JUNJIE_PORT`、`QIMEI_PORT`，默认依次为 8001 至 8006。
- `GET /health` 并发检查各服务的健康响应。`data.upstreams` 为成员名到可用状态的映射。
- `/api/{member}/*` 透传方法、查询、会话头、请求体及上游响应，连接失败返回 502 和业务码 5000。业务服务负责身份校验和行级授权。允许本机 localhost 和 127.0.0.1 跨端口访问。
- 打开 http://127.0.0.1:8000/ 进入工作台，微信模拟器位于 `/wechat_app/`，移动表单位于 `/wechat_app/h5/`。
