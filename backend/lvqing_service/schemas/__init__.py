"""请求/响应 Pydantic 模型。"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------------- 对话（M2-04/05/06/09/10/11/14） ----------------
class ChatRequest(ApiModel):
    message: str = Field(..., min_length=1, max_length=4000)
    session_id: Optional[str] = Field(default=None, max_length=64)
    user_id: Optional[int] = None
    channel: Literal["web", "h5", "wechat_official_account", "wecom", "mini_program"] = "web"


# ---------------- 模型接入（M0-06） ----------------
class LlmInvokeRequest(ApiModel):
    scene: str = "customer_service"
    prompt: Optional[str] = None
    messages: Optional[List[Dict[str, str]]] = None
    user_id: Optional[str] = None
    conversation_id: Optional[str] = None
    allow_fallback: bool = True

    @model_validator(mode="after")
    def validate_user_input(self) -> "LlmInvokeRequest":
        prompt = (self.prompt or "").strip()
        messages = self.messages or []
        if not prompt and not messages:
            raise ValueError("prompt or messages is required")
        if not prompt and messages[-1].get("role") != "user":
            raise ValueError("the last message must be from the user")
        if any(not (message.get("content") or "").strip() for message in messages):
            raise ValueError("message content must not be blank")
        return self


class LlmModelUpdateRequest(ApiModel):
    provider: Optional[str] = None
    endpoint_url: Optional[str] = None
    priority: Optional[int] = Field(default=None, ge=1, le=1000)
    role_type: Optional[str] = None
    status: Optional[int] = Field(default=None, ge=0, le=1)
    fail_count: Optional[int] = Field(default=None, ge=0)


class SceneUpdateRequest(ApiModel):
    model_code: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=8192)


# ---------------- 知识库（M2-01/05） ----------------
class KnowledgeIngestRequest(ApiModel):
    keys: Optional[List[str]] = None
    version: Optional[str] = None
    effective_date: Optional[str] = None
    with_embedding: bool = True


class KnowledgeAnswerRequest(ApiModel):
    query: str = Field(..., min_length=1)
    top_k: int = Field(default=3, ge=1, le=10)
    min_score: Optional[float] = Field(default=None, ge=0, le=1)


# ---------------- 推荐（M2-06） ----------------
class RecommendRequest(ApiModel):
    text: Optional[str] = None
    education: Optional[str] = None
    country: Optional[str] = None
    major: Optional[str] = None
    budget: Optional[str] = None
    budget_max: Optional[int] = Field(default=None, ge=0)
    timeline: Optional[str] = None


# ---------------- 活动报名（M2-09） ----------------
class EventRegisterRequest(ApiModel):
    customer_name: str = Field(..., min_length=1, max_length=64)
    contact_info: str = Field(..., min_length=1, max_length=128)
    user_id: Optional[int] = None
    remark: Optional[str] = Field(default=None, max_length=255)


class RegistrationCancelRequest(ApiModel):
    user_id: Optional[int] = None
    contact_info: Optional[str] = None


# ---------------- 意图（M2-04） ----------------
class IntentClassifyRequest(ApiModel):
    text: str = Field(..., min_length=1)
    context: Optional[Dict[str, Any]] = None


# ---------------- 转人工（M2-11） ----------------
class HandoffCreateRequest(ApiModel):
    session_id: str = Field(..., min_length=1, max_length=64)
    user_id: Optional[int] = None
    summary: Optional[str] = None
    intent: Optional[str] = None
    slots: Optional[Dict[str, Any]] = None
    contact: Optional[str] = None
    name: Optional[str] = None
    priority: str = "normal"
    source: str = "customer_agent"
    extra: str = ""
    create_lead: bool = True


class HandoffContactRequest(ApiModel):
    contact: str = Field(..., min_length=1)
    name: Optional[str] = None
