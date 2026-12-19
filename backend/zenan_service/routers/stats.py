"""M1-09 效果统计与规则迭代路由（只读）。

前缀：/api/zenan/stats
  GET  /overview   处理量 / 符合率 / 字段缺失率 / 人工改判率 / 各规则触发分布
  GET  /badcases   按 ISO 周输出误判 badcase
  POST /backtest   规则调整后回测（不改库、不写审计）
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.zenan_service.schemas.stats import BacktestRequest

router = APIRouter(prefix="/api/zenan/stats", tags=["stats"])


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


@router.get("/overview")
def overview(
    request: Request,
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    product_line: str | None = Query(default=None),
):
    """效果总览：处理量、符合率、字段缺失率、人工改判率、规则触发分布。"""
    return _ok(
        request.app.state.stats_service.overview(
            start_date=start_date,
            end_date=end_date,
            product_line=product_line,
        )
    )


@router.get("/badcases")
def badcases(
    request: Request,
    weeks: int = Query(default=8, ge=1, le=52),
    end_date: str | None = Query(default=None),
    product_line: str | None = Query(default=None),
    max_items_per_week: int = Query(default=50, ge=1, le=200),
):
    """按 ISO 周输出误判 badcase（is_misjudgment=True 的复核任务）。"""
    return _ok(
        request.app.state.stats_service.badcases_weekly(
            weeks=weeks,
            end_date=end_date,
            product_line=product_line,
            max_items_per_week=max_items_per_week,
        )
    )


@router.post("/backtest")
def backtest(req: BacktestRequest, request: Request):
    """把候选规则回放到历史评估快照，对比旧规则结果（只读回测）。"""
    return _ok(
        request.app.state.stats_service.backtest(
            rule_id=req.rule_id,
            rule_content=req.rule_content,
            product_line=req.product_line,
            start_date=req.start_date,
            end_date=req.end_date,
            latest_only=req.latest_only,
            sample_limit=req.sample_limit,
        )
    )
