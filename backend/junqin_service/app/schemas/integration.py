from typing import Literal

from pydantic import BaseModel, Field

Connector = Literal["crm", "academic", "oa", "wechat_mp", "sms_email"]


class FaultSetting(BaseModel):
    sim_behavior: Literal["normal", "timeout", "error"]
    sim_delay_ms: int | None = Field(None, ge=0, le=10000)


class ManualSync(BaseModel):
    connector_code: Connector
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")


class Reconciliation(BaseModel):
    connector_code: Connector | None = None
