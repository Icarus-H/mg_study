"""模型接入与场景配置路由（M0-06）。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..config import get_dify_settings
from ..deps import get_db, ok
from ..errors import AppError
from ..schemas import LlmInvokeRequest, LlmModelUpdateRequest, SceneUpdateRequest
from ..services.dify_service import DifyChatflowService, ModelCallError

router = APIRouter(prefix="/api/lvqing/llm", tags=["模型接入"])


def get_dify_service() -> DifyChatflowService:
    try:
        return DifyChatflowService(get_dify_settings())
    except ValueError as exc:
        raise AppError("Dify 应用配置未就绪", code=5000, http_status=503) from exc


@router.post("/invoke")
async def llm_invoke(
    req: LlmInvokeRequest,
    request: Request,
    service: DifyChatflowService = Depends(get_dify_service),
):
    started_at = time.perf_counter()
    success = False
    timed_out = False
    try:
        data = await service.invoke(req)
        success = True
    except ModelCallError as exc:
        timed_out = exc.http_status == 504
        code = 4001 if exc.http_status == 400 else 5000
        raise AppError(str(exc), code=code, http_status=exc.http_status) from exc
    finally:
        request.app.state.monitor.record_llm_event(
            {
                "type": "call",
                "scene": req.scene,
                "model": "dify_chatflow",
                "success": success,
                "timeout": timed_out,
                "latency_ms": round((time.perf_counter() - started_at) * 1000, 2),
            }
        )
    data["scene"] = req.scene
    return ok(data)


@router.get("/models")
def list_models(request: Request, db: Session = Depends(get_db)):
    return ok(request.app.state.llm.list_models(db))


@router.get("/models/health")
def models_health(request: Request, db: Session = Depends(get_db)):
    return ok(request.app.state.llm.health(db))


@router.put("/models/{model_code}")
def update_model(
    model_code: str,
    req: LlmModelUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    llm = request.app.state.llm
    row = llm.update_model(db, model_code, req.model_dump(exclude_none=True))
    if row is None:
        raise AppError("模型不存在", code=4040, http_status=404)
    item = next(
        (m for m in llm.list_models(db) if m.get("model_code") == model_code), None
    )
    return ok(item)


@router.post("/models/{model_code}/reset")
def reset_model(model_code: str, request: Request, db: Session = Depends(get_db)):
    llm = request.app.state.llm
    row = llm.get_model(db, model_code)
    if row is None:
        raise AppError("模型不存在", code=4040, http_status=404)
    row.status = 1
    row.fail_count = 0
    db.commit()
    llm._runtime.pop(model_code, None)
    item = next(
        (m for m in llm.list_models(db) if m.get("model_code") == model_code), None
    )
    return ok(item)


@router.get("/scenes")
def list_scenes(request: Request):
    return ok(request.app.state.llm.scene_config())


@router.put("/scenes/{scene}")
def update_scene(scene: str, req: SceneUpdateRequest, request: Request):
    updated = request.app.state.llm.update_scene(
        scene, req.model_dump(exclude_none=True)
    )
    if updated is None:
        raise AppError("场景不存在", code=4040, http_status=404)
    return ok(updated)
