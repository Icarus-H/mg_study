from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

Short = Annotated[str, Field(min_length=1, max_length=255)]
Content = Annotated[str, Field(min_length=1, max_length=4000)]
Score = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
Link = Annotated[HttpUrl, Field(max_length=512)]
LeaveType = Literal["sick", "personal", "emergency"]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Create(Input):
    idempotency_key: str | None = Field(None, min_length=1, max_length=64)


class LeaveFilter(Input):
    status: (
        Literal["pending", "approved", "rejected", "cancelled", "returned"] | None
    ) = None
    leave_type: LeaveType | None = None
    student_id: int | None = Field(None, gt=0)
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def order(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("结束日期不能早于开始日期")
        return self


class Leave(Create):
    leave_type: LeaveType
    start_time: datetime
    end_time: datetime
    reason: Content
    attachment_url: Link | None = None

    @field_validator("start_time", "end_time")
    @classmethod
    def local_time(cls, value):
        if value.tzinfo:
            value = value.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        if value.year < 1000:
            raise ValueError("日期无效")
        return value.replace(microsecond=0)

    @model_validator(mode="after")
    def order(self):
        if self.start_time >= self.end_time:
            raise ValueError("结束时间应晚于开始时间")
        return self


class Version(Input):
    version: int = Field(ge=1)


class Approval(Version):
    status: Literal["approved", "rejected"]
    approval_comment: str = Field("", max_length=512)
    preview_token: str | None = Field(None, max_length=128)


class Cancellation(Version):
    cancel_reason: str = Field("", max_length=255)


class Feedback(Create):
    ticket_type: Literal["complaint", "suggestion", "consult"] = "complaint"
    content: Content
    title: Short | None = None
    attachment_urls: list[Link] = Field(default_factory=list, max_length=10)


class Follow(Version):
    status: Literal["processing", "resolved", "closed"]
    solution: str = Field("", max_length=4000)


class Supplement(Version):
    content: str = Field("", max_length=2000)
    attachment_urls: list[Link] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def material(self):
        if not self.content and not self.attachment_urls:
            raise ValueError("请填写补充内容或附件地址")
        return self


class Rating(Version):
    satisfaction: int = Field(ge=1, le=5)


class NewScore(Create):
    student_id: int = Field(gt=0)
    course_name: str = Field(min_length=1, max_length=128)
    semester: str = Field(min_length=1, max_length=32)
    score: Score
    remark: str = Field("", max_length=255)


class Correction(Version):
    score: Score
    remark: Short
    preview_token: str | None = Field(None, max_length=128)
