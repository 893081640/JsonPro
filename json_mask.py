# -*- coding: utf-8 -*-
"""
数据脱敏
================================================
发给别人之前，把 JSON 里的手机号、身份证、银行卡、邮箱和敏感字段遮掉。

两种规则同时生效：
1. 内容规则：不管键叫什么，字符串里长得像手机号 / 身份证 / 银行卡 / 邮箱的
   片段都会被遮（`"联系我 13812345678"` 也会变）；
2. 字段规则：键名是 password / token / 手机号 / 身份证 之类时，整个值直接换成 `***`。

只做「遮」，不做「可逆加密」——脱敏后的数据本来就不该能还原。
"""
from __future__ import annotations

import re

KINDS = ("phone", "idcard", "bankcard", "email")
KIND_LABELS = {
    "phone": "手机号",
    "idcard": "身份证号",
    "bankcard": "银行卡号",
    "email": "邮箱",
}

# 顺序有讲究：身份证（18 位）要先于银行卡 / 手机号，否则会被拆成别的样式
_PATTERNS: dict[str, tuple[re.Pattern, object]] = {}


def _star_middle(match: re.Match) -> str:
    whole = match.group(0)
    return whole[:6] + "*" * 8 + whole[-4:]


def _star_card(match: re.Match) -> str:
    whole = match.group(0)
    return whole[:4] + "*" * (len(whole) - 8) + whole[-4:]


def _compiled() -> dict[str, tuple[re.Pattern, object]]:
    if _PATTERNS:
        return _PATTERNS
    _PATTERNS.update({
        "idcard": (re.compile(r"(?<![0-9A-Za-z])\d{6}\d{8}\d{3}[\dXx](?![0-9A-Za-z])"), _star_middle),
        "bankcard": (re.compile(r"(?<!\d)\d{16,19}(?!\d)"), _star_card),
        "phone": (re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)"),
                  lambda m: f"{m.group(1)}****{m.group(2)}"),
        "email": (re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*"
                             r"(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"),
                  lambda m: f"{m.group(1)}***{m.group(2)}"),
    })
    return _PATTERNS


def _idcard_ok(text: str) -> bool:
    """18 位身份证校验位；校验不过的 18 位数字更可能是订单号，别乱遮。"""
    if len(text) != 18:
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(text[:17], weights))
    return "10X98765432"[total % 11] == text[-1].upper()


def _mask_idcard(match: re.Match) -> str:
    whole = match.group(0)
    if _idcard_ok(whole):
        return _star_middle(match)
    return whole


def mask_text(text: str, kinds: tuple[str, ...] | list[str] = KINDS) -> str:
    """按内容规则遮字符串里的敏感片段。"""
    table = _compiled()
    out = text
    if "idcard" in kinds:
        pattern, _ = table["idcard"]
        out = pattern.sub(_mask_idcard, out)
    if "bankcard" in kinds:
        pattern, repl = table["bankcard"]
        out = pattern.sub(repl, out)
    if "phone" in kinds:
        pattern, repl = table["phone"]
        out = pattern.sub(repl, out)
    if "email" in kinds:
        pattern, repl = table["email"]
        out = pattern.sub(repl, out)
    return out


# ---------------------------------------------------------------- 字段名规则

_SECRET_KEYS = {
    "password", "passwd", "pwd", "pass", "secret", "token", "accesstoken",
    "refreshtoken", "authorization", "auth", "apikey", "session", "sessionid",
    "cookie", "privatekey", "密码", "口令", "密钥", "令牌",
}
_KEY_RULES = (
    ("phone", {"phone", "mobile", "tel", "telephone", "cellphone", "手机", "手机号",
               "手机号码", "联系电话", "电话"}),
    ("idcard", {"idcard", "idno", "idnumber", "identity", "identitycard", "身份证",
                "身份证号", "身份证号码", "证件号"}),
    ("bankcard", {"bankcard", "cardno", "cardnumber", "银行卡", "银行卡号", "卡号"}),
    ("email", {"email", "mail", "邮箱", "电子邮箱", "邮件地址"}),
    ("name", {"name", "realname", "fullname", "username", "姓名", "真实姓名", "用户名"}),
)


def _norm_key(key: object) -> str:
    return re.sub(r"[\s_\-]+", "", str(key)).casefold()


def _key_kind(key: object, kinds: tuple[str, ...] | list[str]) -> str | None:
    norm = _norm_key(key)
    if not norm:
        return None
    if any(hint in norm for hint in ("password", "passwd", "secret", "token", "密码", "密钥")):
        return "secret"
    for kind, words in _KEY_RULES:
        if kind in kinds and norm in words:
            return kind
    return None


def _mask_by_key(kind: str, value: object) -> object:
    if kind == "secret":
        return "***" if value not in (None, "") else value
    if not isinstance(value, str):
        return value
    if kind == "phone":
        digits = re.sub(r"\D", "", value)
        return value[:3] + "****" + value[-4:] if len(digits) >= 7 else "***"
    if kind == "idcard":
        return value[:6] + "*" * max(0, len(value) - 10) + value[-4:] if len(value) > 10 else "***"
    if kind == "bankcard":
        return value[:4] + "*" * max(0, len(value) - 8) + value[-4:] if len(value) > 8 else "***"
    if kind == "email":
        local, sep, domain = value.partition("@")
        return (local[:1] + "***" + sep + domain) if sep else "***"
    if kind == "name":
        return value[:1] + "*" * max(1, len(value) - 1)
    return value


def _walk(node: object, kinds: tuple[str, ...] | list[str], mask_keys: bool,
          stats: dict) -> object:
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            kind = _key_kind(key, kinds) if mask_keys else None
            if kind:
                masked = _mask_by_key(kind, value)
                if masked != value:
                    stats[kind] = stats.get(kind, 0) + 1
                out[key] = masked
            else:
                out[key] = _walk(value, kinds, mask_keys, stats)
        return out
    if isinstance(node, list):
        return [_walk(item, kinds, mask_keys, stats) for item in node]
    if isinstance(node, str):
        masked = mask_text(node, kinds)
        if masked != node:
            stats["text"] = stats.get("text", 0) + 1
        return masked
    return node


def mask_object(obj: object, kinds: tuple[str, ...] | list[str] = KINDS,
                mask_keys: bool = True) -> object:
    """返回脱敏后的新对象（不修改原对象）。"""
    return _walk(obj, kinds, mask_keys, {})


def count_sensitive(obj: object, kinds: tuple[str, ...] | list[str] = KINDS,
                    mask_keys: bool = True) -> dict:
    """预计会遮多少处：{"phone": 2, "text": 1, ...}。界面用来提示「共 5 处」。"""
    stats: dict = {}
    _walk(obj, kinds, mask_keys, stats)
    return stats
