from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.api.v1 import auth, business, dify, integration, portal, scheduler, wecom
from app.scheduler.reminders import run
from app.services.integration import run_worker


@asynccontextmanager
async def lifespan(app):
    stop = Event()
    workers = [Thread(target=fn, args=(stop,), daemon=True) for fn in (run_worker, run)]
    for thread in workers:
        thread.start()
    try:
        yield
    finally:
        stop.set()
        for thread in workers:
            thread.join(timeout=5)


class SuccessResponse(JSONResponse):
    def render(self, content):
        return super().render({"code": 0, "message": "ok", "data": content})


app = FastAPI(
    title="留学服务工作台", lifespan=lifespan, default_response_class=SuccessResponse
)
for module in (auth, business, dify, integration, portal, scheduler, wecom):
    app.include_router(module.router, prefix="/api/junqin")


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    error = exc.errors()[0]
    field = str(error["loc"][-1])
    message = (
        error["msg"].removeprefix("Value error, ")
        if error["type"] == "value_error"
        else f"请检查输入字段 {field}"
    )
    return error_response(422, message)


def error_response(status, message):
    code = 5000 if status >= 500 else 4003 if status in (401, 403) else 4001
    return JSONResponse(
        {"code": code, "message": message, "data": None}, status_code=status
    )


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return error_response(exc.status_code, exc.detail)


@app.exception_handler(Exception)
async def internal_error(request, exc):
    return error_response(500, "服务内部错误")


@app.get("/health")
def health():
    return {"service": "junqin_service"}
