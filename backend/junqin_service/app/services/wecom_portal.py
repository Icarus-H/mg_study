"""企微门户。运行时可覆盖快捷提问和流程接入参数，角色权限由部署配置提供。"""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import BASE, settings

ROLES = frozenset(
    {"prospect", "student", "employee", "team_leader", "manager", "admin"}
)
MAX_PRESETS = 20
_lock = Lock()


class Preset(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    id: str = Field(
        default_factory=lambda: uuid4().hex, pattern=r"^[a-zA-Z0-9_-]{1,64}$"
    )
    label: str = Field(min_length=1, max_length=40)
    query: str = Field(min_length=1, max_length=200)
    module: str | None = None
    enabled: bool = True


def _check_role(role_code):
    if role_code not in ROLES:
        raise HTTPException(422, "角色无效")


def _validate(items, role_code, flows):
    if len(items) > MAX_PRESETS:
        raise HTTPException(422, f"每个角色最多配置 {MAX_PRESETS} 条快捷提问")
    presets = [Preset.model_validate(item).model_dump() for item in items]
    if len({item["id"] for item in presets}) != len(presets):
        raise HTTPException(422, "快捷提问 ID 重复")
    for item in presets:
        module = item["module"]
        if module is not None and role_code not in flows.get(module, {}).get(
            "allowed_roles", []
        ):
            raise HTTPException(422, "该角色不可使用此流程")
    return presets


def _path():
    return Path(
        settings.wecom_portal_overrides_path or BASE / "tmp/wecom_portal_overrides.json"
    )


def _load():
    path = Path(settings.wecom_portal_config or BASE / "config/wecom_portal.json")
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if config["presets"].keys() != ROLES:
        raise HTTPException(422, "门户配置须包含全部六个角色的快捷提问")
    path = _path()
    overrides = (
        json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    )
    for role in overrides.setdefault("presets", {}):
        _check_role(role)
    return config, overrides


def get_portal():
    with _lock:
        config, overrides = _load()
        for flow_id, patch in overrides.get("flows", {}).items():
            flow = config["flows"].get(flow_id)
            if flow is None or not isinstance(patch, dict):
                continue
            for field in ("enabled", "input_field", "placeholder_reply"):
                if field in patch:
                    flow[field] = patch[field]
            if patch.get("kind") in ("dify_chat", "dify_workflow"):
                flow["kind"] = patch["kind"]
        config["presets"].update(overrides["presets"])
        for role, items in config["presets"].items():
            config["presets"][role] = _validate(items, role, config["flows"])
        return config


def get_menu():
    return get_portal()["menu"]


def get_presets(role_code=None):
    if role_code is None:
        return get_portal()["presets"]
    _check_role(role_code)
    return get_portal()["presets"][role_code]


def _save(overrides):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as tmp:
        json.dump(overrides, tmp, ensure_ascii=False, indent=2)
    try:
        os.replace(tmp.name, path)
    except OSError:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def _edit(role_code, editor, change):
    _check_role(role_code)
    with _lock:
        config, overrides = _load()
        defaults = config["presets"][role_code]
        presets = overrides["presets"]
        authors = overrides.setdefault("updated_by", {})
        if change is None:
            presets.pop(role_code, None)
            authors.pop(role_code, None)
            result = _validate(defaults, role_code, config["flows"])
        else:
            items = change(presets.get(role_code, defaults))
            result = _validate(items, role_code, config["flows"])
            presets[role_code] = result
            authors[role_code] = editor
        _save(overrides)
        return result


def replace_presets(role_code, items, editor):
    return _edit(role_code, editor, lambda _: items)


def upsert_preset(role_code, data: Preset, editor):
    def upsert(items):
        by_id = {item["id"]: item for item in items}
        by_id[data.id] = data
        return list(by_id.values())

    return _edit(role_code, editor, upsert)


def delete_preset(role_code, item_id, editor=None):
    def delete(items):
        remaining = [item for item in items if item["id"] != item_id]
        if len(remaining) == len(items):
            raise HTTPException(404, "未找到快捷提问")
        return remaining

    return _edit(role_code, editor, delete)


def reset_presets(role_code):
    return _edit(role_code, None, None)


def resolve_flow(role_code, user_id=None, wecom_userid=None, module=None):
    _check_role(role_code)
    config = get_portal()
    routing = config["routing"]
    for flow_id in (
        module,
        routing["by_wecom_userid"].get(wecom_userid) if wecom_userid else None,
        routing["by_user_id"].get(str(user_id)) if user_id is not None else None,
        routing["by_role"].get(role_code),
    ):
        flow = config["flows"].get(flow_id)
        if flow and role_code in flow["allowed_roles"]:
            return {**flow, "flow_id": flow_id}
    raise HTTPException(403, "当前身份没有可用流程")
