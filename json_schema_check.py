# -*- coding: utf-8 -*-
"""
JSON Schema 校验
================================================
把 schema 里的约束（类型、必填、枚举、数值范围、正则）落到具体路径上，
输出「哪一条数据的哪个字段错了」，而不是一句笼统的 valid / invalid。

jsonschema 是可选依赖：没装时 HAS_JSONSCHEMA 为 False，界面据此给出提示，
其余功能不受影响。
"""
from __future__ import annotations

import importlib.util
import json
import re

from json_path import format_index, format_key

# 只探测是否装了，不真的 import：jsonschema 导入要 500 ms，不能拖慢启动
HAS_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None

MAX_ERRORS = 500


def load_schema(path: str) -> dict:
    """读 schema 文件（容忍 BOM）。"""
    with open(path, "r", encoding="utf-8-sig") as f:
        schema = json.load(f)
    if not isinstance(schema, dict):
        raise ValueError("schema 顶层必须是对象")
    return schema


def _format_path(parts) -> str:
    path = "$"
    for part in parts:
        path += format_index(part) if isinstance(part, int) else format_key(str(part))
    return path


_REQUIRED_MISSING = re.compile(r"^'(.+?)' is a required property")


def _error_path(error) -> str:
    """
    违规位置。required 的 absolute_path 指向父对象（常常就是 $），
    只说「缺少必填字段」却不说是哪个字段，用户还得从 message 里自己抠；
    这里把缺失的键补进路径：$.missing。
    """
    path = _format_path(error.absolute_path)
    if error.validator == "required":
        match = _REQUIRED_MISSING.match(error.message or "")
        if match:
            path += format_key(match.group(1))
    return path


def check(obj: object, schema: dict, limit: int = MAX_ERRORS) -> tuple[list[tuple[str, str]], bool]:
    """
    校验对象，返回 ([(路径, 说明)], 是否截断)。

    schema 本身写错时抛 ValueError，让界面能区分「数据不对」和「规则写错」。
    """
    if not HAS_JSONSCHEMA:
        raise RuntimeError("未安装 jsonschema，无法校验（pip install jsonschema）")
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError

    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError(f"Schema 本身不合法：{exc.message}") from exc

    validator = Draft202012Validator(schema)
    found: list[tuple[str, str]] = []
    for error in validator.iter_errors(obj):
        found.append((_error_path(error), error.message))
        if len(found) >= limit:
            return found, True
    found.sort(key=lambda item: item[0])
    return found, False
