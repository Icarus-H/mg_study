import json
import re

import httpx

from app.core.config import settings
from app.repositories.clean import clean

CATEGORIES = {
    "签证办理": ("签证", "护照", "面签", "使馆", "签注", "出入境"),
    "院校申请": ("院校", "学校", "申请", "录取", "文书", "offer", "推荐信"),
    "生活服务": ("住宿", "租房", "宿舍", "饮食", "接机", "生活", "公寓"),
    "其他": (),
}


def strip_think(text: str) -> str:
    text = re.sub(
        r"<think>.*?</think>", "", text, flags=re.IGNORECASE | re.DOTALL
    ).strip()
    # 未闭合时无法确定正文起点，只剥离前导标签。
    return re.sub(r"^<think>", "", text, flags=re.IGNORECASE).strip()


def workflow_answer(outputs: dict) -> str:
    if not isinstance(outputs, dict):
        return ""
    data = outputs.copy()
    for field in ("answer", "text", "result", "summary", "output"):
        value = data.get(field)
        if isinstance(value, str):
            if answer := strip_think(value):
                return clean(answer)[:1200]
            del data[field]
    data = clean(data)
    if not data:
        return ""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return clean(strip_think(text))[:1200]


def invoke(path, key, body):
    if not key:
        return {}
    try:
        response = httpx.post(
            f"{settings.dify_base_url.rstrip('/')}/v1/{path}",
            headers={"Authorization": f"Bearer {key}"},
            json={**body, "response_mode": "blocking"},
            timeout=45 if path == "chat-messages" else settings.dify_timeout,
            trust_env=False,
        )
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return {}


def upload_file(key, uid, filename, content_bytes, content_type) -> str | None:
    if not key:
        return None
    try:
        response = httpx.post(
            f"{settings.dify_base_url.rstrip('/')}/v1/files/upload",
            headers={"Authorization": f"Bearer {key}"},
            data={"user": f"uid_{uid}"},
            files={"file": (filename, content_bytes, content_type)},
            timeout=settings.dify_timeout,
            trust_env=False,
        )
        response.raise_for_status()
        data = response.json()
        file_id = data.get("id") if isinstance(data, dict) else None
        return file_id if isinstance(file_id, str) and file_id.strip() else None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None


def workflow(key, uid, inputs):
    result = invoke("workflows/run", key, {"inputs": inputs, "user": f"uid_{uid}"}).get(
        "data"
    )
    if (
        isinstance(result, dict)
        and result.get("status") == "succeeded"
        and isinstance(result.get("outputs"), dict)
    ):
        return result["outputs"]
    return {}


def summarize(content, uid):
    text = " ".join(clean(content).split())
    result = workflow(settings.dify_summary_api_key, uid, {"content": text})
    summary, category = result.get("summary"), result.get("category")
    if (
        isinstance(summary, str)
        and summary.strip()
        and isinstance(category, str)
        and category in CATEGORIES
    ):
        return {
            "summary": clean(summary)[:500],
            "category": category,
            "summary_source": "dify",
        }
    category = next(
        (k for k, words in CATEGORIES.items() if any(w in text.lower() for w in words)),
        "其他",
    )
    return {
        "summary": text[:96] + ("…" if len(text) > 96 else ""),
        "category": category,
        "summary_source": "local_rule",
    }
