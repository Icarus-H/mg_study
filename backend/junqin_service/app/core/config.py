from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(BASE / ".env", BASE.parents[1] / ".env"),
        env_file_encoding="utf-8-sig",
        extra="ignore",
        populate_by_name=True,
    )
    junqin_port: int = 8001
    db_host: str = Field(
        "127.0.0.1", validation_alias=AliasChoices("MYSQL_HOST", "DB_HOST")
    )
    db_port: int = Field(3306, validation_alias=AliasChoices("MYSQL_PORT", "DB_PORT"))
    db_name: str = Field(
        "education_service", validation_alias=AliasChoices("MYSQL_DATABASE", "DB_NAME")
    )
    db_user: str = Field("root", validation_alias=AliasChoices("MYSQL_USER", "DB_USER"))
    db_password: str = Field(
        "", repr=False, validation_alias=AliasChoices("MYSQL_PASSWORD", "DB_PASSWORD")
    )
    demo_enabled: bool = False
    demo_quick_login: bool = False
    demo_password: str = Field(default="", repr=False)
    sms_test_code: str = Field(default="", repr=False)
    session_hours: int = Field(default=8, ge=1)
    dify_base_url: str = "http://localhost:80"
    dify_api_key_junqin: str = Field(default="", repr=False)
    dify_api_key: str = Field(default="", repr=False)
    dify_chat_api_key: str = Field(default="", repr=False)
    dify_butler_api_key: str = Field(default="", repr=False)
    dify_summary_api_key: str = Field(default="", repr=False)
    dify_audit_api_key: str = Field(default="", repr=False)
    dify_timeout: float = Field(default=4, gt=0)
    audit_mock_use_dify: bool = False
    integration_dependency_mode: Literal["LOCAL_MOCK", "REMOTE_HTTP"] = "LOCAL_MOCK"
    mock_base_services: bool | None = None
    signup_draft_key: str = Field(default="", repr=False)
    lvqing_port: int = 8003
    lvqing_base_url: str = ""
    junjie_port: int = 8005
    wenhao_port: int = 8004
    primary_model: str = "qwen-plus"
    audit_url: str = ""
    junjie_audit_token: str = Field(
        default="",
        repr=False,
        validation_alias=AliasChoices("JUNJIE_AUDIT_TOKEN", "AUDIT_SERVICE_TOKEN"),
    )
    audit_timeout: float = Field(default=15.0, gt=0)
    notification_url: str = ""
    wenhao_notify_key: str = Field(
        default="",
        repr=False,
        validation_alias=AliasChoices("WENHAO_NOTIFY_KEY", "WENHAO_SERVICE_KEY"),
    )
    connector_tokens: dict[str, str] = Field(default_factory=dict, repr=False)
    wechat_mode: Literal["LOCAL_MOCK", "WECHAT_SANDBOX"] = "LOCAL_MOCK"
    wechat_token: str = Field(default="", repr=False)
    wechat_app_id: str = ""
    wechat_app_secret: str = Field(default="", repr=False)
    wechat_template_id: str = ""
    wechat_public_url: str = ""
    wecom_enabled: bool = False
    wecom_business_push: bool = True
    wecom_corp_id: str = ""
    wecom_agent_id: int = 0
    wecom_secret: str = Field(default="", repr=False)
    wecom_token: str = Field(default="", repr=False)
    wecom_encoding_aes_key: str = Field(default="", repr=False)
    wecom_api_base: str = "https://qyapi.weixin.qq.com"
    wecom_proxy_token: str = Field(default="", repr=False)
    wecom_public_url: str = ""
    wecom_card_mode: Literal["compatible", "rich"] = "compatible"
    wecom_h5_bridge_enabled: bool = True
    wecom_portal_config: str = ""
    wecom_portal_overrides_path: str = ""
    wecom_portal_api_token: str = Field(default="", repr=False)
    wecom_media_dir: str = ""
    wecom_max_upload_mb: int = Field(default=10, ge=1, le=50)
    wecom_flow_keys: dict[str, str] = Field(default_factory=dict, repr=False)
    scan_interval: int = Field(default=300, ge=0)
    leave_timeout_minutes: int = Field(default=1440, ge=1)
    reminder_cooldown_minutes: int = Field(default=60, ge=1)
    ticket_sla_hours: int = Field(default=48, ge=1)

    @model_validator(mode="after")
    def defaults(self):
        if self.mock_base_services is None:
            self.mock_base_services = self.integration_dependency_mode == "LOCAL_MOCK"
        self.lvqing_base_url = (
            self.lvqing_base_url or f"http://127.0.0.1:{self.lvqing_port}"
        )
        self.audit_url = (
            self.audit_url
            or f"http://127.0.0.1:{self.junjie_port}/api/junjie/audit/check"
        )
        self.notification_url = (
            self.notification_url
            or f"http://127.0.0.1:{self.wenhao_port}/api/wenhao/notify/send"
        )
        self.dify_chat_api_key = (
            self.dify_api_key_junqin or self.dify_chat_api_key or self.dify_api_key
        )
        return self


settings = Settings()
