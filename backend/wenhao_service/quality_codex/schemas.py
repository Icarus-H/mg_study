from typing import Annotated, Literal

from pydantic import Field, PositiveInt, StringConstraints, model_validator

from ..schemas.contracts import Channel, Clock, Content, Input

Short = Annotated[str, StringConstraints(min_length=1, max_length=48)]
Percent = Annotated[int, Field(ge=0, le=100)]
Days = Annotated[int, Field(ge=1, le=3650)]


class Word(Input):
    text: Short
    side: Literal["user", "reply"]
    level: Literal["high", "medium"]
    enabled: bool = True


class Settings(Input):
    enabled: bool = True
    at: Clock = "09:00"
    sample: Percent = 5
    human_sample: Percent = 20
    fallback_sample: Percent = 30
    low: int = Field(2, ge=1, le=5)
    reviewer: PositiveInt
    deadline_hours: int = Field(24, ge=1, le=720)
    days: Days = 90
    marked_days: Days = 180
    high_days: Days = 365
    idle_minutes: int = Field(30, ge=5, le=43200)
    channels: list[Channel] = Field(default=["system"], min_length=1, max_length=5)
    words: list[Word] = Field(
        default=[
            Word(text="投诉", side="user", level="high"),
            Word(text="退款", side="user", level="medium"),
            Word(text="保证录取", side="reply", level="high"),
            Word(text="私下给你最低价", side="reply", level="high"),
        ],
        max_length=100,
    )


class Start(Input):
    channel: Literal["pc", "h5", "wechat", "mini"]
    name: Short = "访客"


class Send(Input):
    content: Content
    event_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,64}$")

    @model_validator(mode="after")
    def reserved(self):
        if type(self) is Send and self.event_id.casefold().startswith(
            ("agent_", "demo_")
        ):
            raise ValueError("保留的消息编号")
        return self


class Reply(Send):
    source: Literal["faq", "rag", "model", "human", "fallback", "excerpt"]
    operator_id: PositiveInt
    primary_model: Short | None = None
    citation: str = Field("", max_length=255)
    intent: str = Field("", max_length=64)
    latency: int = Field(0, ge=0, le=2147483647)
    tokens: int = Field(0, ge=0, le=2147483647)

    @model_validator(mode="after")
    def check_source(self):
        if self.source in ("model", "rag") and not self.primary_model:
            raise ValueError("请指定主模型")
        if self.source in ("faq", "rag", "excerpt") and not self.citation:
            raise ValueError("缺少引用")
        return self


class Rating(Input):
    stars: int = Field(ge=1, le=5)
    resolved: Literal["yes", "partial", "no"]
    feedback: str = Field("", max_length=500)


class Review(Input):
    action: Literal["mark", "fix", "submit", "finish"]
    version: int = Field(ge=0)
    message_id: PositiveInt | None = None
    category: Short
    note: str = Field("", max_length=1000)
    assignee: PositiveInt | None = None

    @model_validator(mode="after")
    def valid(self):
        if self.action == "fix" and not (self.assignee and self.note):
            raise ValueError("请选择整改人并填写建议")
        if self.action in ("mark", "fix") and not self.message_id:
            raise ValueError("请选择消息")
        if self.action == "submit" and not self.note:
            raise ValueError("请填写整改结果")
        return self
