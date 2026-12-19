"""Dify Chatflow adapter for the shared M0-06 model invocation API."""

from __future__ import annotations

import logging
import re
import time

import httpx

from ..config import DifySettings
from ..schemas import LlmInvokeRequest


logger = logging.getLogger("lvqing.dify")
_DIFY_REASONING_MARKER = re.compile(r"<!--\s*dify-deepseek-reasoning\s*-->", re.IGNORECASE)
_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_OPEN_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*\Z", re.IGNORECASE | re.DOTALL)


def _visible_answer(value: str) -> str:
    answer = _DIFY_REASONING_MARKER.sub("", value)
    answer = _THINK_BLOCK.sub("", answer)
    answer = _OPEN_THINK_BLOCK.sub("", answer)
    return answer.strip()


class ModelCallError(Exception):
    def __init__(self, message: str, http_status: int = 502) -> None:
        super().__init__(message)
        self.http_status = http_status


class DifyChatflowService:
    def __init__(
        self,
        settings: DifySettings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport

    async def invoke(self, request: LlmInvokeRequest) -> dict[str, object]:
        query = self._build_query(request)
        payload: dict[str, object] = {
            "inputs": {},
            "query": query,
            "response_mode": "blocking",
            "user": request.user_id or request.scene,
        }
        if request.conversation_id:
            payload["conversation_id"] = request.conversation_id

        started_at = time.monotonic()
        try:
            async with httpx.AsyncClient(transport=self.transport) as client:
                response = await client.post(
                    f"{self.settings.base_url}/chat-messages",
                    headers={
                        "Authorization": f"Bearer {self.settings.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.settings.timeout_seconds,
                )
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            logger.warning("Dify Chatflow timeout: scene=%s", request.scene)
            raise ModelCallError("Dify 工作流调用超时", http_status=504) from exc
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "Dify Chatflow HTTP error: scene=%s status=%s",
                request.scene,
                exc.response.status_code,
            )
            status = 503 if exc.response.status_code in (401, 403, 404) else 502
            message = "Dify 应用配置未就绪" if status == 503 else "Dify 工作流暂不可用"
            raise ModelCallError(message, http_status=status) from exc
        except httpx.RequestError as exc:
            logger.warning("Dify Chatflow connection error: scene=%s", request.scene)
            raise ModelCallError("Dify 工作流暂不可用") from exc

        try:
            body = response.json()
            reply = body["answer"]
            conversation_id = body.get("conversation_id")
            if not isinstance(reply, str):
                raise ValueError("empty Dify answer")
            reply = _visible_answer(reply)
            if not reply:
                raise ValueError("empty visible Dify answer")
            if conversation_id is not None and not isinstance(conversation_id, str):
                conversation_id = None
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Invalid Dify Chatflow response: scene=%s", request.scene)
            raise ModelCallError("Dify 工作流响应格式错误") from exc

        logger.info(
            "Dify Chatflow success: scene=%s elapsed_ms=%d",
            request.scene,
            round((time.monotonic() - started_at) * 1000),
        )
        return {
            "reply": reply,
            "model_used": "dify_chatflow",
            "is_fallback": None,
            "conversation_id": conversation_id,
        }

    @staticmethod
    def _build_query(request: LlmInvokeRequest) -> str:
        turns: list[str] = []
        for message in request.messages or []:
            role = (message.get("role") or "").strip()
            content = (message.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                turns.append(f"{role}: {content}")
        prompt = (request.prompt or "").strip()
        if prompt and (not turns or turns[-1] != f"user: {prompt}"):
            turns.append(f"user: {prompt}")
        query = "\n".join(turns).strip()
        if not query:
            raise ModelCallError("请求内容为空", http_status=400)
        return query
