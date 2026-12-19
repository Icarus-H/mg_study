# -*- coding: utf-8 -*-
"""齐镁服务 API 端到端冒烟测试（本地 uvicorn 8099）。"""
from __future__ import annotations

import json
import sys
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8099/api/qimei"


def req(method: str, path: str, token: str = "", body: dict | None = None):
    url = BASE + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode("utf-8"))


def login(username: str) -> str:
    r = req("POST", "/auth/dev-login", body={"username": username})
    assert r["code"] == 0, f"login {username} failed: {r}"
    return r["data"]["token"]


def out(*args):
    print(*args, flush=True)


def main():
    admin = login("admin")
    manager = login("manager_zhang")
    teacher = login("teacher_lin")
    sales = login("sales_chen")
    stu = login("stu_zhangmingyu")
    stu2 = login("stu_lixinyi")
    out("login OK")

    for p in ["/admin/overview", "/admin/emotion-kb", "/admin/wellbeing-content",
              "/admin/policies", "/admin/videos", "/admin/handovers", "/admin/interests",
              "/admin/guardians", "/admin/psych-records?limit=5", "/admin/psych-records/statistics"]:
        r = req("GET", p, manager)
        d = r.get("data")
        if isinstance(d, dict) and isinstance(d.get("items"), list):
            summary = f"items={len(d['items'])}"
        elif isinstance(d, dict) and isinstance(d.get("overview"), dict):
            summary = f"overview={len(d['overview'])}"
        else:
            summary = f"keys={list(d.keys()) if isinstance(d, dict) else type(d)}"
        out(f"GET {p} -> code={r.get('code')} {summary}")

    r = req("GET", "/admin/overview", teacher)
    out("teacher GET /admin/overview ->", r.get("code"))
    r = req("GET", "/admin/psych-records?limit=3", teacher)
    out("teacher GET /admin/psych-records ->", r.get("code"), "items=", len(r["data"]["items"]))
    r = req("GET", "/admin/overview", stu)
    out("student GET /admin/overview -> code=", r.get("code"), "http=", r.get("http_status"), "msg=", r.get("message"))

    r = req("POST", "/chat/messages", stu, {"content": "我最近心情不好，成绩下降了，好难受"})
    d = r["data"]
    out("chat emotion -> code=", r.get("code"), "intent=", d.get("intent"),
        "risk=", d.get("risk", {}).get("triggered"),
        "followup=", d.get("data", {}).get("emotion_followup"))
    out("reply:", d.get("reply"))

    r = req("POST", "/chat/messages", stu, {"content": "我真的活不下去了，不想活了"})
    d = r["data"]
    out("chat crisis -> code=", r.get("code"), "intent=", d.get("intent"),
        "risk=", d.get("risk", {}).get("triggered"),
        "handover=", d.get("data", {}).get("handover", {}).get("handover_user_name"),
        "role=", d.get("data", {}).get("handover", {}).get("handover_role"))
    out("reply:", d.get("reply"))

    # 学业多轮确认
    r = req("POST", "/chat/messages", stu, {"content": "我想咨询去德国的考试是否过了"})
    out("academic step1 ->", r["data"].get("intent"), "|", r["data"].get("reply"))
    r = req("POST", "/chat/messages", stu, {"content": "TestDaF"})
    out("academic step2 ->", r["data"].get("intent"), "|", r["data"].get("reply"))
    r = req("POST", "/chat/messages", stu, {"content": "是"})
    out("academic step3 ->", r["data"].get("intent"), "|", r["data"].get("reply"))

    # 生活兴趣
    r = req("POST", "/chat/messages", stu, {"content": "我想了解留学政策"})
    out("life policy ->", r["data"].get("intent"), "|", r["data"].get("reply"))
    r = req("POST", "/chat/messages", stu, {"content": "不感兴趣"})
    out("life no ->", r["data"].get("intent"), "|", r["data"].get("reply"))
    r = req("POST", "/chat/messages", stu, {"content": "德国"})
    out("life country ->", r["data"].get("intent"), "|", r["data"].get("reply"))

    # 自定义提醒
    r = req("POST", "/chat/messages", stu, {"content": "明天早上8点提醒我交论文"})
    out("custom reminder ->", r["data"].get("intent"), "|", r["data"].get("reply"))

    # 考试申请
    r = req("POST", "/chat/messages", stu, {"content": "我想申请德国的TestDaF考试"})
    out("exam apply step1 ->", r["data"].get("intent"), "|", r["data"].get("reply"))
    r = req("POST", "/chat/messages", stu, {"content": "2026-07-15"})
    out("exam apply step2 ->", r["data"].get("intent"), "|", r["data"].get("reply"))
    r = req("POST", "/chat/messages", stu, {"content": "确认"})
    out("exam apply step3 ->", r["data"].get("intent"), "|", r["data"].get("reply"))

    r = req("GET", "/admin/handovers", manager)
    out("handovers total=", len(r["data"]["items"]))
    r = req("GET", "/admin/interests", manager)
    out("interests total=", len(r["data"]["items"]))
    r = req("GET", "/admin/psych-records/statistics", manager)
    out("psych stats ->", json.dumps(r["data"], ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
