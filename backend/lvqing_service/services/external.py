"""跨组契约调用（通知 wenhao / 线索 zenan），未启动时按 MOCK_BASE_SERVICES 走 Mock。"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

import httpx

from ..config import Settings

logger = logging.getLogger("lvqing.external")


class ExternalClients:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._mock_log: List[Dict[str, Any]] = []
        self._mock_seq = 1

    def _mock(self, target: str, payload: Dict[str, Any], response: Dict[str, Any]) -> Dict[str, Any]:
        self._mock_seq += 1
        logger.info("[MOCK] %s %s", target, {k: v for k, v in payload.items() if k != "contact_info"})
        self._mock_log.append({"id": self._mock_seq, "target": target, "at": __import__("time").time()})
        return response

    def mock_calls(self) -> List[Dict[str, Any]]:
        return list(self._mock_log)

    # ---------- 通知：POST /api/wenhao/notify/send ----------
    def notify_send(
        self,
        user_id: int,
        notification_type: str,
        title: str,
        content: str,
        related_type: str = "",
        related_id: int = 0,
        target_url: str = "",
        channels: List[str] | None = None,
    ) -> Dict[str, Any]:
        payload = {
            "user_id": user_id or 0,
            "notification_type": notification_type,
            "title": title,
            "content": content,
            "target_url": target_url,
            "channels": channels or ["system", "wechat"],
            "related_type": related_type,
            "related_id": related_id,
        }
        if self.settings.mock_base_services:
            return self._mock(
                "notify.send",
                payload,
                {"send_status": "sent", "retry_count": 0, "log_id": self._mock_seq},
            )
        try:
            resp = httpx.post(
                self.settings.wenhao_base_url.rstrip("/") + "/api/wenhao/notify/send",
                json=payload,
                timeout=self.settings.external_timeout_seconds,
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("code") == 0 and isinstance(body.get("data"), dict):
                return body["data"]
            return {"send_status": "failed", "retry_count": 0, "log_id": 0, "error": body.get("message", "")}
        except Exception as exc:  # noqa: BLE001
            logger.warning("通知服务调用失败：%s", exc)
            return {"send_status": "failed", "retry_count": 0, "log_id": 0, "error": str(exc)[:200]}

    # ---------- 审计：POST /api/junjie/audit/check ----------
    def audit_check(
        self,
        module_name: str,
        action_type: str,
        target_table: str,
        payload: Dict[str, Any],
        primary_model: str = "deepseek-v3",
        operator_id: int = 0,
    ) -> Dict[str, Any]:
        body = {
            "module_name": module_name,
            "operator_id": operator_id,
            "action_type": action_type,
            "target_table": target_table,
            "primary_model": primary_model,
            "payload": payload,
        }
        if self.settings.mock_base_services:
            return self._mock(
                "junjie.audit.check",
                body,
                {
                    "audit_status": "approved",
                    "audit_model": "deepseek-v3",
                    "audit_reason": "校验通过",
                    "audit_log_id": self._mock_seq,
                    "mock": True,
                },
            )
        try:
            resp = httpx.post(
                self.settings.junjie_base_url.rstrip("/") + "/api/junjie/audit/check",
                json=body,
                timeout=self.settings.external_timeout_seconds,
            )
            resp.raise_for_status()
            result = resp.json()
            if result.get("code") == 0 and isinstance(result.get("data"), dict):
                return result["data"]
            return {
                "audit_status": "rejected",
                "audit_model": "",
                "audit_reason": result.get("message", "审计服务返回异常"),
                "audit_log_id": 0,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("审计服务调用失败：%s", exc)
            return {
                "audit_status": "rejected",
                "audit_model": "",
                "audit_reason": f"审计服务不可用：{str(exc)[:120]}",
                "audit_log_id": 0,
            }

    # ---------- 线索：POST /api/zenan/leads（待 zenan 确认最终契约） ----------
    def lead_create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.settings.mock_base_services:
            data = self._mock(
                "zenan.leads.create",
                payload,
                {
                    "lead_id": self._mock_seq,
                    "status": "created",
                    "source_channel": payload.get("source_channel", "customer_agent"),
                    "mock": True,
                },
            )
            return data
        try:
            resp = httpx.post(
                self.settings.zenan_base_url.rstrip("/") + "/api/zenan/leads",
                json=payload,
                timeout=self.settings.external_timeout_seconds,
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("code") == 0 and isinstance(body.get("data"), dict):
                return body["data"]
            return {"status": "failed", "error": body.get("message", "")}
        except Exception as exc:  # noqa: BLE001
            logger.warning("线索服务调用失败：%s", exc)
            return {"status": "failed", "error": str(exc)[:200]}

    # ---------- 用户画像研判：POST /api/zenan/profile/engine/evaluate ----------
    def profile_evaluate(self, fields: Dict[str, Any]) -> Dict[str, Any] | None:
        """用当前会话已知字段做只读画像试算；无主体时不写画像库或快照。"""
        payload = {
            "stage": "potential",
            "fields": fields,
            "source_type": "agent_chat",
            "record_snapshot": False,
        }
        if self.settings.mock_base_services:
            return self._mock(
                "zenan.profile.engine.evaluate",
                payload,
                {"products": [], "mock": True},
            )
        try:
            resp = httpx.post(
                self.settings.zenan_base_url.rstrip("/")
                + "/api/zenan/profile/engine/evaluate",
                json=payload,
                timeout=self.settings.external_timeout_seconds,
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("code") == 0 and isinstance(body.get("data"), dict):
                return body["data"]
            logger.warning("用户画像研判接口返回异常：%s", body.get("message", "unknown"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("用户画像研判接口调用失败：%s", exc)
        return None

    def profile_source_ingest(
        self, content: str, visitor_session_id: str, source_channel: str
    ) -> Dict[str, Any]:
        """经泽楠现有来源接口保存用户明确确认的画像事实。"""
        payload = {
            "content": content,
            "source_type": "text",
            "auto_extract": True,
            "visitor_session_id": visitor_session_id,
            "source_channel": source_channel,
        }
        if self.settings.mock_base_services:
            return self._mock(
                "zenan.sources.text",
                payload,
                {"status": "mock", "saved": False},
            )
        try:
            resp = httpx.post(
                self.settings.zenan_base_url.rstrip("/") + "/api/zenan/sources/text",
                json=payload,
                timeout=self.settings.external_timeout_seconds,
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("code") == 0 and isinstance(body.get("data"), dict):
                data = body["data"]
                if data.get("parse_status") == "success" and data.get("id"):
                    return {"status": "saved", "source_id": data["id"], "details": data}
                return {"status": "failed", "error": data.get("parse_error") or "来源解析未成功"}
            return {"status": "failed", "error": body.get("message", "来源接口返回异常")}
        except Exception as exc:  # noqa: BLE001
            logger.warning("画像来源录入接口调用失败：%s", exc)
            return {"status": "failed", "error": str(exc)[:200]}
