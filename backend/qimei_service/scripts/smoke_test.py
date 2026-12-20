"""齐镁服务 smoke test（需要服务已在 http://127.0.0.1:8006 启动）。

用法：python scripts/smoke_test.py
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import quote

BASE = "http://127.0.0.1:8006"
PREFIX = "/api/qimei"
FAILURES: list[str] = []
CHECKS = 0


def http(method: str, path: str, token: str | None = None, body: dict | None = None):
    url = path if path.startswith("http") else BASE + path
    if not url.isascii():
        url = quote(url, safe=":/?&=%+")
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urlrequest.Request(url, data=data, headers=headers, method=method)
    try:
        with urlrequest.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urlerror.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            return exc.code, {"raw": raw}


def api(method: str, path: str, token: str | None = None, body: dict | None = None):
    status, payload = http(method, PREFIX + path, token=token, body=body)
    return status, payload


def check(name: str, cond: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def login(username: str) -> tuple[str, dict]:
    status, payload = api("POST", "/auth/dev-login", body={"username": username})
    check(f"login {username}", status == 200 and payload.get("code") == 0,
          f"status={status} payload={payload}")
    data = payload.get("data") or {}
    return data.get("token", ""), data


def main() -> int:
    status, payload = http("GET", BASE + "/health")
    check("health", status == 200 and payload.get("code") == 0
          and (payload.get("data") or {}).get("status") == "ok", f"{status} {payload}")

    status, payload = api("GET", "/meta")
    check("meta", status == 200 and payload.get("code") == 0, str(payload)[:300])
    meta = payload.get("data", {})

    tokens: dict[str, str] = {}
    info: dict[str, dict] = {}
    for u in ("stu_zhangmingyu", "stu_lixinyi", "stu_wanghaoyu", "teacher_lin", "sales_chen", "manager_zhang", "admin"):
        tokens[u], info[u] = login(u)

    stu = tokens["stu_zhangmingyu"]
    lin = tokens["teacher_lin"]
    sales = tokens["sales_chen"]
    admin = tokens["admin"]
    stu6 = tokens["stu_lixinyi"]

    # ---- auth / me ----
    status, payload = api("GET", "/auth/me", stu)
    check("auth/me student", status == 200 and payload.get("data", {}).get("student_id") == 1, str(payload)[:300])

    # ---- psych ----
    status, payload = api("POST", "/psych/chat", stu, {"content": "最近压力好大，整夜睡不着，感觉快撑不下去了"})
    d = payload.get("data", {})
    check("psych chat high risk", status == 200 and payload.get("code") == 0 and d.get("risk", {}).get("triggered") is True,
          f"{status} {str(payload)[:500]}")
    risk = d.get("risk") or {}
    handover = risk.get("handover") or {}
    receipt = handover.get("notification") or {}
    simulated = receipt.get("is_mock") is True
    check("psych dispatch matches receipt",
          receipt.get("send_status") == "sent" and handover.get("target_id") is not None
          and handover.get("dispatch_status") == ("simulation" if simulated else "sent")
          and handover.get("notified") is (not simulated)
          and risk.get("teacher_notified") is (not simulated), str(risk))
    resources = d.get("resources") or [{}]
    check("psych asks location without guessing", bool(resources[0].get("choices"))
          and not resources[0].get("phone") and "所在地" in resources[0].get("desc", ""), str(resources)[:200])
    check("psych chat ai notice", "专业" in (d.get("notice") or ""), str(d.get("notice")))

    status, payload = api("GET", "/psych/me/overview", stu)
    check("psych me overview", status == 200 and payload.get("code") == 0, str(payload)[:300])

    status, payload = api("GET", "/psych/students", lin)
    items = payload.get("data", {}).get("items", [])
    check("psych students teacher", status == 200 and len(items) >= 1, str(payload)[:300])

    status, payload = api("GET", "/psych/alerts", lin)
    alerts = payload.get("data", {}).get("items", [])
    check("psych alerts listed", status == 200 and len(alerts) >= 1, str(payload)[:300])
    if alerts:
        aid = alerts[0]["id"]
        status, payload = api("POST", f"/psych/alerts/{aid}/follow", lin,
                              {"follow_record": "已电话安抚并安排面谈", "status": "following"})
        check("psych alert follow", status == 200 and payload.get("code") == 0, str(payload)[:300])

    status, payload = api("GET", "/psych/statistics", lin)
    check("psych statistics", status == 200 and payload.get("code") == 0, str(payload)[:300])

    # ---- business high risk via chat ----
    status, payload = api("POST", "/psych/chat", stu, {"content": "我不想学了，想退学，学费能退吗"})
    d = payload.get("data", {})
    check("chat business risk detected", status == 200 and d.get("risk", {}).get("triggered") is True,
          f"{status} {str(payload)[:500]}")
    check("chat dropout/refund type",
          any(t in ("refund", "dropout") for t in d.get("risk", {}).get("business_types", [])),
          str(d.get("risk")))

    status, payload = api("GET", "/risk/business-alerts", lin)
    check("business alerts listed", status == 200 and len(payload.get("data", {}).get("items", [])) >= 1,
          str(payload)[:300])
    status, payload = api("GET", "/risk/summary", lin)
    check("risk summary", status == 200 and payload.get("code") == 0, str(payload)[:300])

    # ---- academic ----
    status, payload = api("GET", "/academic/deadlines", stu)
    check("academic deadlines student", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/academic/summary", stu)
    check("academic summary", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/academic/scores", stu)
    check("academic scores", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/academic/service-records", stu)
    check("academic service records", status == 200 and payload.get("code") == 0, str(payload)[:300])

    soon = (date.today() + timedelta(days=1)).isoformat()
    status, payload = api("POST", "/academic/deadlines", lin, {
        "student_id": 2, "deadline_type": "exam", "title": "【测试】模拟考试报名",
        "description": "smoke test 节点", "deadline": f"{soon} 23:59:59",
        "reminder_enabled": True, "reminder_days": [3, 1],
    })
    created = payload.get("data", {})
    check("academic create deadline teacher", status == 200 and payload.get("code") == 0, str(payload)[:400])
    did = created.get("id")
    if did:
        status, payload = api("PUT", f"/academic/deadlines/{did}/status", lin, {"status": "done"})
        check("academic set status", status == 200 and payload.get("code") == 0, str(payload)[:300])
        status, payload = api("PUT", f"/academic/deadlines/{did}/settings", stu6,
                              {"enabled": True, "remind_days": [2, 1]})
        check("academic student reminder setting", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("POST", "/academic/reminders/scan", lin)
    check("academic reminder scan", status == 200 and payload.get("code") == 0, str(payload)[:300])
    # student cannot create deadline
    status, payload = api("POST", "/academic/deadlines", stu, {
        "student_id": 1, "deadline_type": "other", "title": "x", "deadline": f"{soon} 10:00:00",
    })
    check("academic student forbidden create", status == 403 and payload.get("code") == 4001, f"{status} {payload}")

    # ---- progress ----
    status, payload = api("GET", "/progress", stu)
    check("progress student", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/progress", lin)
    check("progress teacher", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("PUT", "/progress/1", lin, {"next_action": "提交语言成绩", "stage": "submitted"})
    check("progress update", status == 200 and payload.get("code") == 0, str(payload)[:300])

    # ---- life ----
    status, payload = api("GET", "/life/countries", stu)
    check("life countries", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/life/knowledge?keyword=医疗", stu)
    check("life knowledge search", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/life/emergency?country=新加坡", stu)
    support = payload.get("data", {}).get("resource", {})
    check("life emergency", status == 200 and payload.get("code") == 0
          and support.get("region") == "新加坡" and bool(support.get("phone"))
          and bool(support.get("source")), str(payload)[:300])
    status, payload = api("POST", "/life/knowledge", lin, {
        "country": "新加坡", "category": "daily_life", "title": "【测试】银行卡办理", "content": "携带护照与入学证明",
    })
    check("life create knowledge", status == 200 and payload.get("code") == 0, str(payload)[:300])
    kid = payload.get("data", {}).get("id")
    if kid:
        status, payload = api("DELETE", f"/life/knowledge/{kid}", lin)
        check("life delete knowledge", status == 200 and payload.get("code") == 0, str(payload)[:300])

    # ---- upsell ----
    status, payload = api("GET", "/upsell/consent", stu6)
    check("upsell consent get", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("PUT", "/upsell/consent", stu6, {"consent": True, "contact_preference": "电话"})
    check("upsell consent set", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/upsell/recommendations", stu6)
    check("upsell recommendations", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("POST", "/upsell/leads", stu6, {
        "interest_type": "升学规划", "intended_country": "英国", "note": "smoke test",
    })
    d = payload.get("data", {})
    check("upsell create lead consent", status == 200 and payload.get("code") == 0 and d.get("consent_required") is False,
          str(payload)[:400])
    check("upsell zenan waiting api", (d.get("lead", {}).get("status") == "waiting_api") or
          (d.get("push_result") or {}).get("status") == "waiting_api", str(d)[:300])
    status, payload = api("GET", "/upsell/leads", stu6)
    check("upsell student own leads", status == 200 and payload.get("code") == 0, str(payload)[:300])
    status, payload = api("GET", "/upsell/leads", sales)
    check("upsell staff leads", status == 200 and payload.get("code") == 0, str(payload)[:300])
    leads = payload.get("data", {}).get("items", [])
    if leads:
        lid = leads[0]["id"]
        status, payload = api("POST", f"/upsell/leads/{lid}/push", sales)
        check("upsell manual push", status == 200 and payload.get("code") == 0, str(payload)[:300])

    status, payload = api("GET", "/upsell/referral-program", stu6)
    check("referral program", status == 200 and payload.get("code") == 0 and payload["data"]["reward_type"] == "unconfirmed",
          str(payload)[:300])
    status, payload = api("POST", "/upsell/referrals", stu6, {})
    rd = payload.get("data", {})
    check("referral create", status == 200 and payload.get("code") == 0 and rd.get("referral_code"),
          str(payload)[:400])
    rid = rd.get("id")
    status, payload = api("POST", "/upsell/referrals/respond", stu, {"code":rd["referral_code"],"consent":True})
    check("referral opt in", status==200 and payload["data"]["status"]=="registered", str(payload)[:200])
    status, payload = api("GET", "/upsell/referrals", stu6)
    check("referral student list", status == 200 and payload.get("code") == 0, str(payload)[:300])
    if rid:
        status, payload = api("PUT", f"/upsell/referrals/{rid}/status", sales, {"status": "enrolled"})
        check("referral outside scope", status==403,str(payload)[:200])
        status, payload = api("PUT", f"/upsell/referrals/{rid}/status", tokens["manager_zhang"], {"status": "enrolled"})
        check("referral mark enrolled", status == 200 and payload.get("code") == 0 and
              payload.get("data", {}).get("reward_status") == "none", str(payload)[:400])
    # student cannot update referral status
    if rid:
        status, payload = api("PUT", f"/upsell/referrals/{rid}/status", stu6, {"status": "cancelled"})
        check("referral student forbidden", status == 403 and payload.get("code") == 4001, f"{status} {payload}")

    # ---- chat general ----
    status, payload = api("POST", "/chat/messages", stu6, {"content": "我的申请进度到哪了"})
    d = payload.get("data", {})
    check("chat progress intent", status == 200 and d.get("intent") == "progress_query", str(payload)[:500])
    status, payload = api("POST", "/chat/messages", stu6, {"content": "新加坡生活要注意什么，生病怎么办"})
    d = payload.get("data", {})
    check("chat life intent", status == 200 and d.get("intent") == "overseas_life", str(payload)[:500])
    status, payload = api("POST", "/chat/messages", stu6, {"content": "我要请假"})
    d = payload.get("data", {})
    check("chat leave intent", status == 200 and d.get("intent") == "leave_request", str(payload)[:500])
    status, payload = api("GET", "/chat/sessions", stu6)
    check("chat sessions", status == 200 and payload.get("code") == 0, str(payload)[:300])

    # ---- isolation ----
    status, payload = api("GET", "/academic/scores?student_id=1", stu6)
    check("student cross-access blocked", status == 403 and payload.get("code") == 4001, f"{status} {payload}")
    status, payload = api("POST", "/psych/chat", sales, {"content": "你好"})
    check("staff cannot use student chat", status == 403 and payload.get("code") == 4001, f"{status} {payload}")
    status, payload = api("GET", "/psych/alerts", stu)
    check("student cannot view alerts", status == 403 and payload.get("code") == 4001, f"{status} {payload}")
    status, payload = api("GET", "/psych/students", admin)
    check("admin psych students", status == 200 and payload.get("code") == 0, str(payload)[:300])

    print(f"\n==== {CHECKS - len(FAILURES)}/{CHECKS} checks passed ====")
    if FAILURES:
        print("FAILURES:")
        for f in FAILURES:
            print(" -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
