"""Dify Chatflow adapter used by customer FAQ and knowledge questions."""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

import httpx

from ..config import DifySettings
from .dify_service import _visible_answer

logger = logging.getLogger("lvqing.customer_dify")


class CustomerDifyError(Exception):
    """A safe-to-log customer-service workflow error."""


class CustomerServiceDify:
    def __init__(
        self,
        settings: DifySettings,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport

    def invoke(
        self,
        query: str,
        *,
        session_id: str,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "inputs": {},
            "query": query,
            "response_mode": "blocking",
            # Do not send customer identity or session ID to Dify.
            "user": hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:20],
        }
        if conversation_id:
            payload["conversation_id"] = conversation_id

        started_at = time.monotonic()
        try:
            with httpx.Client(transport=self.transport) as client:
                response = client.post(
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
            logger.warning("Customer Dify Chatflow timed out")
            raise CustomerDifyError("客服知识工作流调用超时") from exc
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "Customer Dify Chatflow returned HTTP %s",
                exc.response.status_code,
            )
            raise CustomerDifyError("客服知识工作流暂不可用") from exc
        except httpx.RequestError as exc:
            logger.warning("Customer Dify Chatflow connection failed")
            raise CustomerDifyError("客服知识工作流暂不可用") from exc

        try:
            body = response.json()
            answer = body["answer"]
            if not isinstance(answer, str):
                raise ValueError("answer is not text")
            answer = _visible_answer(answer)
            if not answer:
                raise ValueError("answer is empty")
            returned_conversation_id = body.get("conversation_id")
            if not isinstance(returned_conversation_id, str):
                returned_conversation_id = None
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Customer Dify Chatflow returned an invalid response")
            raise CustomerDifyError("客服知识工作流响应格式错误") from exc

        logger.info(
            "Customer Dify Chatflow succeeded: elapsed_ms=%d",
            round((time.monotonic() - started_at) * 1000),
        )
        return {
            "reply": answer,
            "conversation_id": returned_conversation_id,
            "citations": self._citations(body),
        }

    @staticmethod
    def _citations(body: dict[str, Any]) -> list[dict[str, Any]]:
        metadata = body.get("metadata") or {}
        resources = metadata.get("retriever_resources") or []
        citations: list[dict[str, Any]] = []
        seen: set[str] = set()
        for resource in resources:
            if not isinstance(resource, dict):
                continue
            title = (
                resource.get("document_name")
                or resource.get("title")
                or resource.get("dataset_name")
                or "知识库资料"
            )
            title = str(title).strip()
            if not title or title in seen:
                continue
            seen.add(title)
            citation: dict[str, Any] = {
                "title": title,
                "source_file": str(resource.get("document_name") or title),
                "version": resource.get("document_version"),
                "effective_date": None,
            }
            if isinstance(resource.get("score"), (int, float)):
                citation["score"] = float(resource["score"])
            citations.append(citation)
        return citations[:5]
