from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Phone(BaseModel):
    phone: str = Field(pattern=r"^1[3-9]\d{9}$")
    scene: Literal["login", "register"] = "login"


class Login(BaseModel):
    phone: str | None = Field(default=None, pattern=r"^1[3-9]\d{9}$")
    code: str | None = Field(default=None, pattern=r"^\d{6}$")
    username: str | None = Field(default=None, max_length=64)
    password: str | None = Field(default=None, max_length=255)
    login_channel: Literal["web", "wechat_h5"] = "web"
    portal_scope: Literal["any", "portal", "workbench"] = "any"

    @model_validator(mode="after")
    def one_method(self):
        if not (
            (self.phone and self.code and not self.username and not self.password)
            or (self.username and self.password and not self.phone and not self.code)
        ):
            raise ValueError("请使用手机号与验证码，或账号与密码")
        return self


class DemoLogin(BaseModel):
    role_code: Literal[
        "prospect", "student", "employee", "team_leader", "manager", "admin"
    ]
    portal_scope: Literal["portal", "workbench"]


class Switch(BaseModel):
    role_code: Literal["student", "employee", "team_leader", "manager", "admin"]


class Verify(BaseModel):
    session_token: str = Field(max_length=256, default="")


class VerifyContext(Verify):
    required_permission: str | None = None
    include_profile: bool = True
