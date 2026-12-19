"""M1-08 通用脱敏工具：输出统一脱敏，兼容各服务字段命名。

设计目标（任务卡 M1-08）：
- 列表/详情/导出/日志里的手机号、邮箱、证件号、微信等一律脱敏展示；
- 不绑定单一服务字段名：内置常见别名，并允许各服务注册自己的字段名；
- 可递归处理任意 JSON（响应体、报告、证据、日志）。

用法：
    from backend.zenan_service.services.pii_mask import mask_output
    masked = mask_output(payload)                       # 默认别名
    masked = mask_output(payload, extra_fields={"tel_no"})  # 追加本服务字段名

说明：
- 已知敏感字段按字段语义脱敏（phone/email/wechat/id_card...）；
- 其余所有字符串仍会经过既有 ``mask_string`` 做手机号/邮箱/身份证/密钥兜底脱敏，
  因此 ``evidence_text``、``background_info`` 等自由文本里的手机号/邮箱也会被处理；
- ``*_id`` / ``*_key`` / ``*_hash`` / ``*_token`` / ``*_ref`` / ``*_url`` / ``*_time`` 等标识类键
  不参与脱敏，避免破坏 request_id、evidence_key、plan_hash 等定位信息。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from backend.zenan_service.services.masking import mask_string

# 归一化后的字段名 -> 敏感类型
DEFAULT_FIELD_ALIASES: dict[str, str] = {
    # 手机/电话
    "phone": "phone",
    "mobile": "phone",
    "mobilephone": "phone",
    "tel": "phone",
    "telephone": "phone",
    "cellphone": "phone",
    "phonenumber": "phone",
    "contactphone": "phone",
    "userphone": "phone",
    "backupphone": "phone",
    "备用手机": "phone",
    "手机": "phone",
    "手机号": "phone",
    "手机号码": "phone",
    "电话": "phone",
    "联系电话": "phone",
    # 邮箱
    "email": "email",
    "mail": "email",
    "emailaddress": "email",
    "useremail": "email",
    "邮箱": "email",
    "电子邮箱": "email",
    "邮件": "email",
    # 联系方式/混合文本
    "contactinfo": "contact",
    "contact": "contact",
    "contactway": "contact",
    "contactinformation": "contact",
    "联系方式": "contact",
    "联系信息": "contact",
    # 微信/企业微信
    "wechat": "wechat",
    "weixin": "wechat",
    "wx": "wechat",
    "wechatid": "wechat",
    "wechatopenid": "wechat",
    "openid": "wechat",
    "unionid": "wechat",
    "wecomuserid": "wechat",
    "微信": "wechat",
    "微信号": "wechat",
    # QQ
    "qq": "qq",
    "qqnumber": "qq",
    "qq号": "qq",
    # 证件
    "idcard": "id_card",
    "idcardno": "id_card",
    "idnumber": "id_card",
    "idno": "id_card",
    "identityno": "id_card",
    "identitycard": "id_card",
    "passport": "id_card",
    "passportno": "id_card",
    "身份证": "id_card",
    "身份证号": "id_card",
    "证件号": "id_card",
    # 银行卡
    "bankcard": "bank_card",
    "bankcardno": "bank_card",
    "cardno": "bank_card",
    "银行卡": "bank_card",
    "银行卡号": "bank_card",
}

# 允许外部服务注册自己的字段名（key 为服务名，仅文档用途；或者直接 register_aliases）
_REGISTERED_EXTRA_ALIASES: dict[str, str] = {}

_SKIP_EXACT = {
    "id",
    "requestid",
    "evidencekey",
    "sourceref",
    "planhash",
    "planfingerprint",
    "fingerprint",
    "confirmtoken",
    "traceid",
    "correlationid",
}
_SKIP_SUFFIXES = (
    "id",
    "key",
    "hash",
    "token",
    "ref",
    "url",
    "time",
    "at",
    "version",
    "type",
    "code",
    "status",
    "count",
    "days",
    "offset",
    "limit",
)


def _normalize_key(key: str) -> str:
    return re.sub(r"[\s_\-]", "", str(key)).lower()


def register_aliases(fields: Iterable[str], kind: str = "generic") -> None:
    """注册本服务额外的敏感字段名（默认仅做字符串兜底脱敏，kind 可指定 phone/email/wechat 等）。"""
    for name in fields or ():
        normalized = _normalize_key(name)
        if normalized:
            _REGISTERED_EXTRA_ALIASES[normalized] = kind


def _lookup_kind(normalized: str, extra: dict[str, str]) -> str | None:
    if normalized in extra:
        return extra[normalized]
    if normalized in _REGISTERED_EXTRA_ALIASES:
        return _REGISTERED_EXTRA_ALIASES[normalized]
    return DEFAULT_FIELD_ALIASES.get(normalized)


def _build_extra(extra_fields: Iterable[str] | None) -> dict[str, str]:
    if not extra_fields:
        return {}
    return {_normalize_key(name): "generic" for name in extra_fields if _normalize_key(name)}


def _should_skip(normalized: str) -> bool:
    if normalized in _SKIP_EXACT:
        return True
    # 仅跳过纯标识类键；像 "contactinfo" 这类不含下划线的别名不命中（它们通常不以这些后缀结尾）
    return normalized.endswith(_SKIP_SUFFIXES)


def _mask_by_kind(value: Any, kind: str | None) -> Any:
    if not isinstance(value, str) or not value:
        return value
    if "*" in value:
        return value  # 已脱敏（幂等）
    if kind == "phone":
        masked = mask_string(value)
        if masked != value:
            return masked
        digits = re.sub(r"\D", "", value)
        if len(digits) >= 7:
            return digits[:3] + "****" + digits[-4:]
        return "***"
    if kind == "email":
        masked = mask_string(value)
        if masked != value:
            return masked
        if "@" in value:
            local, domain = value.split("@", 1)
            head = local[:1] if local else ""
            return f"{head}***@{domain}"
        return mask_string(value)
    if kind == "id_card":
        masked = mask_string(value)
        if masked != value:
            return masked
        if len(value) >= 8:
            return value[:4] + "*" * (len(value) - 8) + value[-4:]
        return "***"
    if kind == "bank_card":
        if len(value) >= 8:
            return value[:4] + "*" * (len(value) - 8) + value[-4:]
        return "***"
    if kind == "wechat":
        if len(value) > 4:
            return value[:2] + "***" + value[-2:]
        return "***"
    if kind == "qq":
        masked = mask_string(value)
        if masked != value:
            return masked
        if len(value) > 4:
            return value[:2] + "***" + value[-2:]
        return "***"
    return mask_string(value)


def _mask(value: Any, kind: str | None, extra: dict[str, str]) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            normalized = _normalize_key(key)
            own_kind = _lookup_kind(normalized, extra)
            if own_kind is None and _should_skip(normalized):
                out[key] = item
                continue
            # 进入 dict 后按子键语义重新判断，不把父级敏感类型（如 phone）传给
            # sources/status/confidence 等元信息字段，避免把 "rule" 误判成 ***。
            out[key] = _mask(item, own_kind, extra)
        return out
    if isinstance(value, (list, tuple)):
        return [_mask(item, kind, extra) for item in value]
    if isinstance(value, str):
        return _mask_by_kind(value, kind)
    return value


def mask_output(data: Any, extra_fields: Iterable[str] | None = None) -> Any:
    """递归脱敏任意 JSON 结构；返回新对象，不修改入参。"""
    return _mask(data, None, _build_extra(extra_fields))


def mask_text(text: str) -> str:
    """对单个字符串做兜底脱敏（供日志/单元格等非 JSON 场景使用）。"""
    return mask_string(text)
