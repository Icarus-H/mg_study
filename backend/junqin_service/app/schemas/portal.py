from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.schemas.dify import Chat

Mobile = Annotated[str, Field(pattern=r"^1[3-9][0-9]{9}$")]
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)
]


class Register(BaseModel):
    phone: Mobile
    real_name: str = Field(min_length=1, max_length=64)
    username: str | None = Field(None, min_length=1, max_length=64)
    code: str | None = Field(None, pattern=r"^[0-9]{6}$")
    password: str | None = Field(None, min_length=6, max_length=255)

    @model_validator(mode="after")
    def credentials(self):
        if bool(self.code) == bool(self.password):
            raise ValueError("请任选注册验证码或密码")
        if not self.real_name.strip() or (
            self.username is not None and not self.username.strip()
        ):
            raise ValueError("姓名和用户名不能为空")
        return self


class ActivateStudent(BaseModel):
    binding_code: ShortText | None = None
    student_no: ShortText | None = None
    phone: Mobile | None = None
    preview_only: bool = False

    @model_validator(mode="after")
    def one_method(self):
        if self.binding_code:
            if self.phone or self.student_no:
                raise ValueError("绑定码和学号核验只能选择一种")
        elif not (self.student_no and self.phone):
            raise ValueError("请填写绑定码，或同时填写学号与手机号")
        return self


class Enroll(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    user_id: PositiveInt | None = None
    phone: Mobile | None = None
    student_no: ShortText | None = None
    school: str | None = Field(None, max_length=128)
    major: str | None = Field(None, max_length=128)
    grade: ShortText | None = None
    abroad_country: str | None = Field(None, max_length=64)
    class_teacher_id: PositiveInt | None = None
    issue_binding_code_only: bool = False
    preview_only: bool = False

    @model_validator(mode="after")
    def target(self):
        if not (self.user_id or self.phone):
            raise ValueError("请提供潜客账号 ID 或手机号")
        return self


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class Turn(BaseModel):
    query: str
    answer: str


class ChatHistory(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    client_history: list[Message | Turn] = Field(default_factory=list)

    @field_validator("client_history", mode="before")
    @classmethod
    def recent_history(cls, value):
        if value is None:
            return []
        return value[-10:] if isinstance(value, list) else value


class ButlerChat(ChatHistory):
    query: str = Field(min_length=1, max_length=4000)
    language: str = Field(default="zh", max_length=16)
    conversation_id: str = Field(default="", max_length=128)


class PortalChat(ChatHistory, Chat):
    entry_intent: (
        Literal[
            "general_chat",
            "event_signup",
            "contact_advisor",
            "business_query",
            "faq",
            "course_recommend",
            "leave",
            "feedback",
            "scores",
            "academic",
            "progress",
        ]
        | None
    ) = None
