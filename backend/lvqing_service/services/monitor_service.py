"""M0-10 监控告警：接口成功率/时延、模型超时/限流、任务失败，异常告警与确认。"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Any, Deque, Dict, List

from ..config import Settings
from ..utils import now_shanghai


def _percentile(sorted_values: List[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    k = (len(sorted_values) - 1) * pct
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return round(sorted_values[f], 2)
    return round(sorted_values[f] + (sorted_values[c] - sorted_values[f]) * (k - f), 2)


class Monitor:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.RLock()
        self._started = time.time()
        self._requests: Deque[Dict[str, Any]] = deque(maxlen=3000)
        self._route_stats: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {"count": 0, "error": 0, "latencies": deque(maxlen=500)}
        )
        self._llm_events: Deque[Dict[str, Any]] = deque(maxlen=5000)
        self._counters: Dict[str, int] = {}
        self._alerts: List[Dict[str, Any]] = []
        self._alert_last_fired: Dict[str, float] = {}
        self._alert_seq = 0

    # ---------------- 记录 ----------------
    def record_request(self, method: str, path: str, status_code: int, latency_ms: float):
        ok = 200 <= status_code < 400
        rec = {
            "ts": time.time(),
            "method": method,
            "path": path,
            "status": status_code,
            "latency_ms": round(float(latency_ms), 2),
            "ok": ok,
        }
        with self._lock:
            self._requests.append(rec)
            st = self._route_stats[f"{method} {path}"]
            st["count"] += 1
            if not ok:
                st["error"] += 1
            st["latencies"].append(rec["latency_ms"])
        if not ok or rec["latency_ms"] >= self.settings.alert_p95_latency_ms:
            self.evaluate_alerts()

    def record_llm_event(self, event: Dict[str, Any]):
        item = dict(event)
        item["ts"] = time.time()
        with self._lock:
            self._llm_events.append(item)
        if event.get("type") == "rate_limited" or (
            event.get("type") == "call" and not event.get("success")
        ):
            self.evaluate_alerts()

    def incr_counter(self, name: str):
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + 1

    # ---------------- 统计 ----------------
    def _last_minute(self) -> List[Dict[str, Any]]:
        cutoff = time.time() - 60
        return [r for r in self._requests if r["ts"] >= cutoff]

    def metrics(self) -> Dict[str, Any]:
        self.evaluate_alerts()
        with self._lock:
            reqs = list(self._requests)
            total = len(reqs)
            success = sum(1 for r in reqs if r["ok"])
            error = total - success
            error_rate = round(error / total, 4) if total else 0.0
            latencies = sorted(r["latency_ms"] for r in reqs)
            by_route = []
            for route, st in sorted(self._route_stats.items()):
                lats = sorted(st["latencies"])
                by_route.append(
                    {
                        "route": route,
                        "count": st["count"],
                        "error": st["error"],
                        "success_rate": round(1 - st["error"] / st["count"], 4)
                        if st["count"]
                        else 0.0,
                        "avg_latency_ms": round(sum(lats) / len(lats), 2) if lats else 0.0,
                        "p95_latency_ms": _percentile(lats, 0.95),
                    }
                )

            llm_calls = 0
            llm_failures = 0
            llm_timeouts = 0
            llm_rate_limited = 0
            llm_fallback = 0
            llm_degraded = 0
            llm_tokens = 0
            llm_cost = 0.0
            by_model: Dict[str, Dict[str, Any]] = defaultdict(
                lambda: {"calls": 0, "failures": 0, "tokens": 0, "cost": 0.0}
            )
            by_scene: Dict[str, Dict[str, Any]] = defaultdict(
                lambda: {"calls": 0, "failures": 0, "tokens": 0, "cost": 0.0}
            )
            for e in self._llm_events:
                kind = e.get("type")
                if kind == "rate_limited":
                    llm_rate_limited += 1
                    continue
                if kind != "call":
                    continue
                llm_calls += 1
                ok = bool(e.get("success"))
                tokens = int(e.get("prompt_tokens") or 0) + int(
                    e.get("completion_tokens") or 0
                )
                cost = float(e.get("cost") or 0.0)
                llm_tokens += tokens
                llm_cost += cost
                if not ok:
                    llm_failures += 1
                    if e.get("timeout"):
                        llm_timeouts += 1
                if e.get("fallback"):
                    llm_fallback += 1
                if e.get("degraded"):
                    llm_degraded += 1
                model = e.get("model") or "unknown"
                scene = e.get("scene") or "unknown"
                for bucket in (by_model[model], by_scene[scene]):
                    bucket["calls"] += 1
                    bucket["tokens"] += tokens
                    bucket["cost"] += cost
                    if not ok:
                        bucket["failures"] += 1

            active_alerts = [a for a in self._alerts if not a["acked"]]
            return {
                "uptime_seconds": round(time.time() - self._started, 1),
                "timestamp": now_shanghai().isoformat(timespec="seconds"),
                "requests": {
                    "total": total,
                    "success": success,
                    "error": error,
                    "success_rate": round(success / total, 4) if total else 1.0,
                    "error_rate": error_rate,
                    "counters": dict(self._counters),
                    "latency_ms": {
                        "avg": round(sum(latencies) / len(latencies), 2)
                        if latencies
                        else 0.0,
                        "p50": _percentile(latencies, 0.5),
                        "p95": _percentile(latencies, 0.95),
                        "p99": _percentile(latencies, 0.99),
                    },
                    "last_minute": len(self._last_minute()),
                },
                "by_route": by_route,
                "llm": {
                    "calls": llm_calls,
                    "failures": llm_failures,
                    "failure_rate": round(llm_failures / llm_calls, 4)
                    if llm_calls
                    else 0.0,
                    "timeouts": llm_timeouts,
                    "rate_limited": llm_rate_limited,
                    "fallback_count": llm_fallback,
                    "degraded_count": llm_degraded,
                    "tokens": llm_tokens,
                    "cost": round(llm_cost, 6),
                    "by_model": {
                        k: {
                            "calls": v["calls"],
                            "failures": v["failures"],
                            "tokens": v["tokens"],
                            "cost": round(v["cost"], 6),
                        }
                        for k, v in by_model.items()
                    },
                    "by_scene": {
                        k: {
                            "calls": v["calls"],
                            "failures": v["failures"],
                            "tokens": v["tokens"],
                            "cost": round(v["cost"], 6),
                        }
                        for k, v in by_scene.items()
                    },
                },
                "alerts": {
                    "total": len(self._alerts),
                    "active": len(active_alerts),
                },
            }

    # ---------------- 告警 ----------------
    def _fire_alert(self, rule: str, level: str, message: str):
        now = time.time()
        last = self._alert_last_fired.get(rule, 0)
        if now - last < self.settings.alert_cooldown_seconds:
            return
        self._alert_last_fired[rule] = now
        self._alert_seq += 1
        self._alerts.append(
            {
                "id": self._alert_seq,
                "rule": rule,
                "level": level,
                "message": message,
                "created_at": now_shanghai().isoformat(timespec="seconds"),
                "acked": False,
            }
        )
        # 留档最近 200 条
        if len(self._alerts) > 200:
            self._alerts = self._alerts[-200:]

    def evaluate_alerts(self) -> List[Dict[str, Any]]:
        with self._lock:
            reqs = list(self._requests)
            total = len(reqs)
            error = sum(1 for r in reqs if not r["ok"])
            if total >= self.settings.alert_min_requests:
                rate = error / total
                if rate >= self.settings.alert_error_rate:
                    self._fire_alert(
                        "api_error_rate",
                        "warning",
                        f"接口错误率 {rate:.1%} 超过阈值 {self.settings.alert_error_rate:.0%}（样本 {total}）",
                    )
                latencies = sorted(r["latency_ms"] for r in reqs)
                p95 = _percentile(latencies, 0.95)
                if p95 >= self.settings.alert_p95_latency_ms:
                    self._fire_alert(
                        "api_p95_latency",
                        "warning",
                        f"接口 P95 时延 {p95}ms 超过阈值 {self.settings.alert_p95_latency_ms}ms",
                    )
            calls = [
                e
                for e in self._llm_events
                if e.get("type") == "call"
            ]
            if len(calls) >= self.settings.alert_llm_min_calls:
                failures = sum(1 for e in calls if not e.get("success"))
                rate = failures / len(calls)
                if rate >= self.settings.alert_llm_failure_rate:
                    self._fire_alert(
                        "llm_failure_rate",
                        "critical",
                        f"模型调用失败率 {rate:.1%} 超过阈值 {self.settings.alert_llm_failure_rate:.0%}（调用 {len(calls)} 次）",
                    )
            recent_cutoff = time.time() - 60
            recent_rl = sum(
                1
                for e in self._llm_events
                if e.get("type") == "rate_limited" and e.get("ts", 0) >= recent_cutoff
            )
            if recent_rl >= 3:
                self._fire_alert(
                    "llm_rate_limited",
                    "warning",
                    f"最近 1 分钟模型限流 {recent_rl} 次",
                )
            task_failures = sum(
                1
                for r in reqs
                if r["status"] >= 500 and r["ts"] >= recent_cutoff
            )
            if task_failures >= 3:
                self._fire_alert(
                    "task_failures",
                    "warning",
                    f"最近 1 分钟任务失败（5xx）{task_failures} 次",
                )
            return [a for a in self._alerts if not a["acked"]]

    def alerts(self, include_acked: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                dict(a)
                for a in self._alerts
                if include_acked or not a["acked"]
            ]

    def ack_alert(self, alert_id: int) -> bool:
        with self._lock:
            for a in self._alerts:
                if a["id"] == alert_id:
                    a["acked"] = True
                    a["acked_at"] = now_shanghai().isoformat(timespec="seconds")
                    return True
        return False
