# -*- coding: utf-8 -*-
"""
JsonPro · Schema 推断
=========================================================
从一份真实数据反推出 JSON Schema（Draft 2020-12）：
字段类型、必填、可空、字符串格式、少量枚举值。

推断只求「能直接拿去校验同类数据」，所以不生成 oneOf/anyOf 这类复杂结构：
- 同一字段出现多种类型 → type 数组
- 不是每条记录都有的字段 → 不进入 required
- 字符串全部符合日期/日期时间/邮箱/UUID/URL → 补 format
- 少量重复出现的字符串 → enum
"""
from __future__ import annotations

import re

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                   r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_URI = re.compile(r"^https?://", re.I)


def _shape(value) -> dict:
    if value is None:
        return {"types": {"null"}}
    if isinstance(value, bool):
        return {"types": {"boolean"}}
    if isinstance(value, int):
        return {"types": {"integer"}}
    if isinstance(value, float):
        return {"types": {"number"}}
    if isinstance(value, str):
        return {"types": {"string"}, "values": [value]}
    if isinstance(value, list):
        node = {"types": {"array"}, "items": None}
        for item in value:
            node["items"] = _merge(node["items"], _shape(item))
        return node
    if isinstance(value, dict):
        return {"types": {"object"}, "count": 1,
                "properties": {k: _shape(v) for k, v in value.items()},
                "required": set(value.keys())}
    return {"types": {"any"}}


def _merge(a: dict | None, b: dict) -> dict:
    if a is None:
        return _clone(b)
    a["types"] |= b["types"]
    if "integer" in a["types"] and "number" in a["types"]:
        a["types"].discard("integer")
    if "object" in a["types"] and "object" in b["types"]:
        props = a.setdefault("properties", {})
        for key, sub in (b.get("properties") or {}).items():
            props[key] = _merge(props.get(key), sub)
        a["required"] = set(a.get("required") or ()) & set(b.get("required") or ())
        a["count"] = a.get("count", 1) + b.get("count", 1)
    if "array" in a["types"] and "array" in b["types"]:
        if b.get("items"):
            a["items"] = _merge(a.get("items"), b["items"])
    if "string" in a["types"] and b.get("values"):
        vals = a.setdefault("values", [])
        if len(vals) < 200:
            vals.extend(b["values"][:200 - len(vals)])
    return a


def _clone(node: dict) -> dict:
    out = {k: v for k, v in node.items()
           if k not in ("properties", "required", "items", "values", "types")}
    out["types"] = set(node.get("types") or ())
    if "properties" in node:
        out["properties"] = {k: _clone(v) for k, v in node["properties"].items()}
    if "required" in node:
        out["required"] = set(node["required"])
    if "items" in node and node["items"]:
        out["items"] = _clone(node["items"])
    if "values" in node:
        out["values"] = list(node["values"])[:200]
    return out


_TYPE_ORDER = ["object", "array", "string", "number", "integer", "boolean", "null"]


def _string_format(values: list[str]) -> str | None:
    if not values:
        return None
    checks = (("date-time", _DATETIME), ("date", _DATE), ("email", _EMAIL),
              ("uuid", _UUID), ("uri", _URI))
    for name, pattern in checks:
        if all(pattern.search(v) for v in values):
            # date-time 的样本通常也符合 date 的前缀，先命中哪个算哪个
            return name
    return None


def _finalize(node: dict, root: bool = False) -> dict:
    types = [t for t in _TYPE_ORDER if t in (node.get("types") or ())]
    if not types:
        return {}
    out: dict = {}
    if len(types) == 1:
        out["type"] = types[0]
    else:
        out["type"] = types

    if "object" in types and node.get("properties"):
        out["properties"] = {k: _finalize(v) for k, v in node["properties"].items()}
        required = sorted(k for k in (node.get("required") or ())
                          if k in out["properties"])
        if required:
            out["required"] = required
    if "array" in types:
        items = node.get("items")
        out["items"] = _finalize(items) if items else {}
    if "string" in types:
        values = node.get("values") or []
        values = [v for v in values if isinstance(v, str)]
        fmt = _string_format(values)
        if fmt:
            out["format"] = fmt
        distinct = list(dict.fromkeys(values))
        if 2 <= len(distinct) <= 8 and len(values) >= len(distinct) * 2:
            out["enum"] = distinct
    return out


def infer_schema(obj, title: str = "") -> dict:
    """从数据推断一份可直接保存使用的 schema。"""
    schema: dict = {"$schema": "https://json-schema.org/draft/2020-12/schema"}
    if title:
        schema["title"] = title
    body = _finalize(_shape(obj), root=True)
    schema.update(body)
    return schema
