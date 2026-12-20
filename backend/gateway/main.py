import asyncio
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
HOST = os.getenv("GATEWAY_HOST", "127.0.0.1")
PORT = int(os.getenv("GATEWAY_PORT", "8000"))
MEMBERS = ("junqin", "zenan", "lvqing", "wenhao", "junjie", "qimei")
UPSTREAMS = {
    name: "http://127.0.0.1:"
    + os.getenv(
        f"{name.upper()}_PORT",
        os.getenv("LVQIN_PORT", "8003") if name == "lvqing" else str(port),
    )
    for port, name in enumerate(MEMBERS, 8001)
}
app = FastAPI(title="教育服务统一网关")
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://(localhost|127[.]0[.]0[.]1)(:[0-9]+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return JSONResponse(
        {"code": 4001, "message": exc.detail, "data": None}, exc.status_code
    )


@app.get("/")
async def home():
    return RedirectResponse("/portal/")


async def probe(client, url):
    try:
        response = await client.get(url + "/health")
        return response.is_success and response.json().get("code") == 0
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


@app.get("/health")
async def health():
    async with httpx.AsyncClient(timeout=0.8, trust_env=False) as client:
        results = await asyncio.gather(
            *(probe(client, url) for url in UPSTREAMS.values())
        )
    data = {"service": "gateway", "upstreams": dict(zip(UPSTREAMS, results))}
    return {"code": 0, "message": "ok", "data": data}


HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


@app.api_route(
    "/api/{member}/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def proxy(member: str, path: str, request: Request):
    if member not in UPSTREAMS:
        raise HTTPException(404, "未知成员服务")
    url = httpx.URL(UPSTREAMS[member]).copy_with(raw_path=request.scope["raw_path"])
    if request.scope["query_string"]:
        url = url.copy_with(query=request.scope["query_string"])
    headers = {k: v for k, v in request.headers.items() if k not in HOP_HEADERS}
    try:
        # 每次请求独立 cookie 容器，避免跨用户复用上游的 OAuth cookie。
        async with httpx.AsyncClient(timeout=50, trust_env=False) as client:
            upstream = await client.request(
                request.method, url, headers=headers, content=await request.body()
            )
    except httpx.HTTPError:
        return JSONResponse(
            {
                "code": 5000,
                "message": "upstream unavailable",
                "data": {"member": member},
            },
            502,
        )
    response = Response(upstream.content, status_code=upstream.status_code)
    # httpx 已解压，保留原始重复的 Set-Cookie，由网关统一设置 CORS。
    for key, value in upstream.headers.raw:
        name = key.decode("ascii").lower()
        if (
            name not in HOP_HEADERS
            and name != "content-encoding"
            and not name.startswith("access-control-")
        ):
            response.raw_headers.append((key.lower(), value))
    return response


for directory in ("junqin_web", "wechat_app"):
    app.mount(
        f"/{directory}",
        StaticFiles(
            directory=ROOT / "frontend" / directory, html=True, check_dir=False
        ),
    )

for path, directory in (
    ("/portal", "junqin_web/portal"),
    ("/workbench", "junqin_web/workbench"),
    ("/arch", "junqin_web/arch"),
):
    app.mount(
        path,
        StaticFiles(
            directory=ROOT / "frontend" / directory, html=True, check_dir=False
        ),
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)
