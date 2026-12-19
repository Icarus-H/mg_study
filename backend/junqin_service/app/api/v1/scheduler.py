from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.auth import admin
from app.core.db import get_db
from app.scheduler.reminders import scan

router = APIRouter(tags=["超时扫描"])


@router.post("/scheduler/scan", dependencies=[Depends(admin)])
def run(db: Annotated[object, Depends(get_db, scope="function")]):
    return scan(db)
