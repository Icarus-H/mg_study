from pydantic import BaseModel, Field


class Chat(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    pending_action: dict | None = None
    conversation_id: str | None = Field(default=None, max_length=128)


class Command(BaseModel):
    query: str = Field(max_length=4000)
    action: str = Field(max_length=64)
    params: dict = Field(default_factory=dict)
