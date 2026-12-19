from pydantic import BaseModel, Field

from app.services.wecom_portal import MAX_PRESETS, Preset


class TicketExchange(BaseModel):
    ticket: str = Field(min_length=1, max_length=256, repr=False)


class PresetList(BaseModel):
    items: list[Preset] = Field(max_length=MAX_PRESETS)


class MediaUpload(BaseModel):
    filename: str = Field(min_length=1, max_length=512)
    content_type: str = Field(max_length=128)
    data_base64: str = Field(min_length=1, repr=False)
    purpose: str = Field(default="", max_length=128)
