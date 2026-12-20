"""Each call is one attempt. The SQL outbox owns deduplication, leases and backoff."""

import logging
from dataclasses import dataclass
from http.client import HTTPException as TransportError
from time import monotonic, sleep

import httpx
from pymysql.err import MySQLError

from app.core.config import settings


class DeliveryFailure(Exception):
    """Only locally generated messages are safe to show in the dashboard."""


@dataclass(frozen=True)
class Attempt:
    status: str
    latency_ms: int
    error: str | None
    retry_delay_us: int


class BaseConnectorAdapter:
    def __init__(self, config, retry_count):
        self.config = config
        self.retry_count = retry_count

    def execute_with_resilience(self, idempotency_key, biz_type, biz_id, payload):
        started = monotonic()
        error = None
        try:
            self._simulate()
            self.deliver(idempotency_key, biz_type, biz_id, payload)
        except (TimeoutError, httpx.TimeoutException):
            error = "通道响应超时"
        except DeliveryFailure as exc:
            error = str(exc)
        except (
            OSError,
            TransportError,
            httpx.HTTPError,
            httpx.InvalidURL,
            ValueError,
            TypeError,
            LookupError,
            MySQLError,
        ):
            # Transport exceptions can contain access tokens, URLs or message bodies.
            error = "外部服务调用失败，请核对连接配置"
        elapsed = round((monotonic() - started) * 1000)
        if not error:
            return Attempt("success", elapsed, None, 0)
        if biz_type == "remote_notify":
            logging.getLogger("uvicorn.error").warning(
                "M0-08 通知异常 #%s 第 %s 次尝试，%s", biz_id, self.retry_count + 1, error
            )
        if self.retry_count < self.config["max_retries"]:
            delay = 100_000 * 2 ** min(self.retry_count, 8)
            return Attempt("retrying", elapsed, error, delay)
        return Attempt("failed", elapsed, error, 0)

    def _simulate(self):
        if not self.config["enabled"]:
            raise DeliveryFailure("通道停用或缺少配置")
        behavior = self.config["sim_behavior"]
        timeout = min(self.config["timeout_ms"], 10000)
        delay = self.config["sim_delay_ms"]
        if behavior == "timeout" or delay > timeout:
            sleep(timeout / 1000)
            raise TimeoutError
        sleep(delay / 1000)
        if behavior == "error":
            raise DeliveryFailure("已注入通道故障")

    def _post(self, endpoint, key, body, token=None, extra_headers=None):
        if not endpoint:
            raise DeliveryFailure("未配置目标地址")
        headers = {"Idempotency-Key": key}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if extra_headers:
            headers.update(extra_headers)
        response = httpx.post(
            endpoint,
            headers=headers,
            json=body,
            timeout=min(10, max(1, self.config["timeout_ms"] / 1000)),
            trust_env=False,
        )
        if not response.is_success:
            raise DeliveryFailure(f"外部服务返回 HTTP {response.status_code}")

        return response

    def deliver(self, key, biz_type, biz_id, payload):
        if biz_type == "remote_notify":
            body = {**payload, "idempotency_key": key}
            if not (body.get("target_url") or "").strip():
                body.pop("target_url", None)
            headers = {}
            if settings.wenhao_notify_key:
                headers["X-Service-Key"] = settings.wenhao_notify_key
            result = self._post(
                settings.notification_url, key, body, extra_headers=headers
            ).json()
            if (
                not isinstance(result, dict)
                or result.get("code") != 0
                or not isinstance(data := result.get("data"), dict)
            ):
                raise DeliveryFailure("通知中心未接受消息")
            send_status = data.get("send_status")
            deliveries = data.get("deliveries")
            statuses = []
            if isinstance(deliveries, list) and deliveries:
                statuses = [
                    item.get("send_status") if isinstance(item, dict) else None
                    for item in deliveries
                ]
            if send_status == "failed" or "failed" in statuses:
                raise DeliveryFailure("通知中心投递失败")
            if (
                send_status not in ("sent", "pending", "partial")
                or (send_status == "partial" and not statuses)
                or any(status not in ("sent", "pending") for status in statuses)
            ):
                raise DeliveryFailure("通知中心未接受消息")
            if "pending" in statuses:
                logging.getLogger("uvicorn.error").warning("通知中心已受理，等待投递")
        elif self.config["mode"] == "REMOTE_HTTP":
            token = None
            if self.config["auth_type"] != "none":
                token = settings.connector_tokens.get(self.config["connector_code"])
                if self.config["auth_type"] != "bearer" or not token:
                    raise DeliveryFailure("请检查通道鉴权配置")
            self._post(
                self.config["base_url"],
                key,
                {"biz_type": biz_type, "biz_id": biz_id, "payload": payload},
                token,
            )
        elif self.config["mode"] != "LOCAL_MOCK":
            raise DeliveryFailure("通道运行模式不匹配")
