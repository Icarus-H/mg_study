"""统一默认数据种子：情绪知识库、推送内容、政策/视频、海外资源、服务目录（全部幂等）。"""
from __future__ import annotations

from sqlalchemy.orm import Session


def seed_all(db: Session) -> dict:
    from services import fee_service, lifecycle_service, ops_service

    result: dict = {}
    result["ops"] = ops_service.seed_defaults(db)
    result["lifecycle"] = lifecycle_service.seed_lifecycle_defaults(db)
    result["fee"] = fee_service.seed_fee_defaults(db)
    return result
