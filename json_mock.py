# -*- coding: utf-8 -*-
"""
Mock 数据生成
================================================
按 JSON Schema（或用 `infer_schema` 从现有数据推出的 schema）造 N 条假数据，
拿来联调、填测试库、演示界面都省事。

支持的关键字：
    type（含类型数组、integer/number/string/boolean/array/object/null）
    properties / required / additionalProperties=false 时只出已定义字段
    items / minItems / maxItems
    enum / const / default
    minimum / maximum / exclusiveMinimum / exclusiveMaximum / multipleOf
    minLength / maxLength
    format：email / date / date-time / time / uri / uuid / ipv4 / hostname
    $ref（#/$defs/... 与 #/definitions/...）、oneOf / anyOf / allOf

没写 format 的字段会按字段名猜一猜：`email`/`mail` → 邮箱，`phone`/`mobile` →
手机号，`name`/`姓名` → 人名，`url`/`link` → 链接。猜错也只是假数据不真，
不影响结构。同一个 seed 永远生成同一批数据。
"""
from __future__ import annotations

import copy
import random
import string
import uuid

_FIRST = "张李王刘陈杨赵黄周吴徐孙马朱胡郭何高林罗"
_GIVEN = ["伟", "芳", "娜", "敏", "静", "秀英", "明", "强", "磊", "洋", "艳", "勇", "军", "杰", "娟", "涛"]
_DOMAINS = ("example.com", "test.com", "mail.example.cn", "demo.org")
_WORDS = ("alpha", "beta", "gamma", "delta", "north", "south", "rapid", "quiet",
          "amber", "crystal", "forest", "river", "cloud", "stone", "bright")
_CITIES = ("北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "西安", "南京", "苏州")


def _rand_name(rng: random.Random) -> str:
    return rng.choice(_FIRST) + rng.choice(_GIVEN)


def _rand_phone(rng: random.Random) -> str:
    return "1" + rng.choice("3456789") + "".join(rng.choice(string.digits) for _ in range(9))


def _rand_email(rng: random.Random) -> str:
    local = rng.choice(_WORDS) + rng.choice(("", ".", "_")) + str(rng.randint(1, 999))
    return f"{local}@{rng.choice(_DOMAINS)}"


def _rand_date(rng: random.Random) -> str:
    return f"{rng.randint(2019, 2026):04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"


def _rand_datetime(rng: random.Random) -> str:
    return f"{_rand_date(rng)}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}"


def _rand_word(rng: random.Random) -> str:
    return rng.choice(_WORDS) + "-" + str(rng.randint(1, 999))


def _type_list(schema: dict) -> list[str]:
    declared = schema.get("type")
    if isinstance(declared, str):
        return [declared]
    if isinstance(declared, list):
        return [t for t in declared if isinstance(t, str)]
    if "properties" in schema:
        return ["object"]
    if "items" in schema:
        return ["array"]
    if "enum" in schema:
        return ["string"]
    return ["string"]


def _resolve_ref(root: dict, ref: str) -> dict:
    if not ref.startswith("#/"):
        raise ValueError(f"只支持文档内引用（#/...），收到：{ref}")
    node: object = root
    for token in ref[2:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or token not in node:
            raise ValueError(f"$ref 指向不存在的定义：{ref}")
        node = node[token]
    if not isinstance(node, dict):
        raise ValueError(f"$ref 指向的不是 schema：{ref}")
    return node


def _hint_format(name: str | None, schema: dict) -> str | None:
    if schema.get("format"):
        return str(schema["format"])
    if not name:
        return None
    low = name.casefold()
    if any(k in low for k in ("email", "mail", "邮箱")):
        return "email"
    if any(k in low for k in ("phone", "mobile", "tel", "手机", "电话")):
        return "phone"
    if any(k in low for k in ("url", "link", "uri", "链接", "地址")) and "address" not in low:
        return "uri"
    if low in ("name", "username", "realname", "fullname", "姓名", "名称") or low.endswith("name") and "file" not in low:
        return "name"
    if any(k in low for k in ("avatar", "image", "img", "pic", "photo")):
        return "image"
    if low in ("city", "城市"):
        return "city"
    if any(k in low for k in ("datetime", "createdat", "updatedat", "time", "时间")):
        return "date-time"
    if low.endswith("date") or low in ("birthday", "生日", "日期"):
        return "date"
    if "uuid" in low or "guid" in low:
        return "uuid"
    if low in ("ip", "ipv4", "ipv6", "ipaddr", "clientip", "serverip", "remoteip", "hostip"):
        return "ipv4"
    if low in ("zip", "zipcode", "postcode", "postal", "postalcode", "邮编"):
        return "zip"
    return None


def _gen_string(schema: dict, rng: random.Random, name: str | None) -> str:
    if "enum" in schema and schema["enum"]:
        return str(rng.choice(schema["enum"]))
    if "const" in schema:
        return str(schema["const"])
    pattern = schema.get("pattern")
    fmt = _hint_format(name, schema)
    if isinstance(pattern, str) and pattern:
        value = _from_simple_pattern(pattern, rng)
    elif fmt == "email":
        value = _rand_email(rng)
    elif fmt == "phone":
        value = _rand_phone(rng)
    elif fmt == "name":
        value = _rand_name(rng)
    elif fmt == "uri":
        value = f"https://www.example.com/{rng.choice(_WORDS)}/{rng.randint(1, 9999)}"
    elif fmt == "image":
        value = f"https://img.example.com/{rng.randint(100, 999)}.png"
    elif fmt == "city":
        value = rng.choice(_CITIES)
    elif fmt == "date":
        value = _rand_date(rng)
    elif fmt == "date-time":
        value = _rand_datetime(rng)
    elif fmt == "time":
        value = f"{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}"
    elif fmt == "uuid":
        value = str(uuid.UUID(int=rng.getrandbits(128), version=4))
    elif fmt == "ipv4":
        value = ".".join(str(rng.randint(1, 254)) for _ in range(4))
    elif fmt == "zip":
        value = str(rng.randint(100000, 999999))       # 6 位邮编（也兼容 pattern 覆盖）
    elif fmt == "hostname":
        value = rng.choice(_WORDS) + ".example.com"
    else:
        low = (name or "").casefold()
        if any(k in low for k in ("remark", "desc", "note", "content", "message", "备注", "描述", "说明")):
            value = f"{rng.choice(_WORDS)} {rng.choice(_WORDS)} {rng.randint(10, 99)}"
        elif any(k in low for k in ("code", "no", "编号", "编码", "单号")):
            value = "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(8))
        else:
            value = _rand_word(rng)
    min_len = schema.get("minLength")
    max_len = schema.get("maxLength")
    if isinstance(min_len, int) and len(value) < min_len:
        value += "x" * (min_len - len(value))
    if isinstance(max_len, int) and len(value) > max_len:
        value = value[:max_len]
    return value


def _from_simple_pattern(pattern: str, rng: random.Random) -> str:
    """只支持常见写法：字符类、\\d、\\w、量词 {n} {n,m} + * ?；其余当普通字符。"""
    out: list[str] = []
    i = 0
    n = len(pattern)
    tokens: list[tuple[str, int, int]] = []          # (字符池, 最少, 最多)
    while i < n:
        ch = pattern[i]
        if ch == "^" or ch == "$":
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            nxt = pattern[i + 1]
            pool = string.digits if nxt == "d" else (
                string.ascii_letters + string.digits if nxt == "w" else nxt)
            i += 2
        elif ch == "[":
            end = pattern.find("]", i + 1)
            if end < 0:
                tokens.append((ch, 1, 1))
                i += 1
                continue
            body = pattern[i + 1:end]
            pool_chars: list[str] = []
            j = 0
            while j < len(body):
                if j + 2 < len(body) and body[j + 1] == "-":
                    lo_ch, hi_ch = body[j], body[j + 2]
                    pool_chars.extend(chr(c) for c in range(ord(lo_ch), ord(hi_ch) + 1))
                    j += 3
                else:
                    pool_chars.append(body[j])
                    j += 1
            pool = "".join(pool_chars) or "a"
            i = end + 1
        elif ch == ".":
            pool = string.ascii_lowercase
            i += 1
        else:
            pool = ch
            i += 1
        lo = hi = 1
        if i < n and pattern[i] == "{":
            end = pattern.find("}", i)
            if end > 0:
                body = pattern[i + 1:end]
                parts = body.split(",")
                try:
                    lo = int(parts[0]) if parts[0] else 0
                    hi = int(parts[1]) if len(parts) > 1 and parts[1] else lo
                except ValueError:
                    lo = hi = 1
                if len(parts) > 1 and not parts[1]:
                    hi = lo + 4
                i = end + 1
        elif i < n and pattern[i] in "?*+":
            lo, hi = (0, 1) if pattern[i] == "?" else ((0, 3) if pattern[i] == "*" else (1, 3))
            i += 1
        tokens.append((pool, min(lo, 64), min(hi, 128)))
    for pool, lo, hi in tokens:
        count = rng.randint(lo, max(lo, hi))
        for _ in range(count):
            out.append(rng.choice(pool))
        if len(out) > 256:
            break
    return "".join(out) or "a"


def _gen_number(schema: dict, rng: random.Random, integer: bool) -> int | float:
    if "enum" in schema and schema["enum"]:
        return rng.choice([v for v in schema["enum"] if isinstance(v, (int, float))] or [0])
    if "const" in schema:
        return schema["const"]
    low = schema.get("minimum", schema.get("exclusiveMinimum"))
    high = schema.get("maximum", schema.get("exclusiveMaximum"))
    low = float(low) if isinstance(low, (int, float)) else 0.0
    high = float(high) if isinstance(high, (int, float)) else (low + 1000 if low > 0 else 1000.0)
    if high < low:
        low, high = high, low
    if str(low) in ("nan", "inf") or str(high) in ("nan", "inf"):
        low, high = 0.0, 1000.0
    if integer:
        value = rng.randint(int(round(low)), int(round(high))) if high > low else int(low)
        if "exclusiveMinimum" in schema and value <= low:
            value = int(low) + 1
        if "exclusiveMaximum" in schema and value >= high:
            value = int(high) - 1
        step = schema.get("multipleOf")
        if isinstance(step, int) and step > 0:
            value = (value // step) * step
        return value
    value_f = rng.uniform(low, high)
    if "exclusiveMinimum" in schema and value_f <= low:
        value_f = low + 0.01
    if "exclusiveMaximum" in schema and value_f >= high:
        value_f = high - 0.01
    step = schema.get("multipleOf")
    if isinstance(step, (int, float)) and step > 0:
        value_f = round(value_f / step) * step
    return round(value_f, 2)


def _gen(schema: object, rng: random.Random, root: dict, name: str | None, depth: int) -> object:
    if not isinstance(schema, dict) or depth > 24:
        return None
    if "$ref" in schema:
        target = _resolve_ref(root, str(schema["$ref"]))
        merged = dict(target)
        for key in ("default", "description", "title"):
            if key in schema:
                merged[key] = schema[key]
        return _gen(merged, rng, root, name, depth + 1)
    for combinator in ("allOf",):
        if isinstance(schema.get(combinator), list):
            merged_dict: dict = {}
            for sub in schema[combinator]:
                if isinstance(sub, dict) and isinstance(sub.get("properties"), dict):
                    merged_dict.update(copy.deepcopy(sub["properties"]))
            probe = dict(schema)
            probe.pop(combinator, None)
            if merged_dict:
                probe["properties"] = {**merged_dict, **(probe.get("properties") or {})}
                probe["type"] = "object"
            return _gen(probe, rng, root, name, depth + 1)
    for combinator in ("oneOf", "anyOf"):
        options = schema.get(combinator)
        if isinstance(options, list) and options:
            return _gen(rng.choice(options), rng, root, name, depth + 1)
    if "const" in schema:
        return copy.deepcopy(schema["const"])
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return copy.deepcopy(rng.choice(schema["enum"]))
    if "default" in schema and schema["default"] is not None and rng.random() < 0.3:
        return copy.deepcopy(schema["default"])

    types = _type_list(schema)
    concrete = [t for t in types if t != "null"]
    if "null" in types and not concrete:
        return None
    if "null" in types and rng.random() < 0.08:
        return None
    kind = rng.choice(concrete) if len(concrete) > 1 else concrete[0]

    if kind == "object":
        props = schema.get("properties")
        if not isinstance(props, dict) or not props:
            extra = schema.get("additionalProperties")
            if isinstance(extra, dict):
                return {f"key{i}": _gen(extra, rng, root, f"key{i}", depth + 1)
                        for i in range(1, 3)}
            return {}
        required = set(schema.get("required") or ())
        out = {}
        for key, sub in props.items():
            # 必填一定出；可选字段大概率也出，让数据看起来自然些
            if key in required or rng.random() < 0.8:
                out[key] = _gen(sub, rng, root, key, depth + 1)
        return out
    if kind == "array":
        items = schema.get("items")
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        lo = min_items if isinstance(min_items, int) and min_items >= 0 else 1
        hi = max_items if isinstance(max_items, int) and max_items >= lo else lo + 2
        count = rng.randint(lo, min(hi, lo + 8))
        if isinstance(items, dict):
            return [_gen(items, rng, root, name, depth + 1) for _ in range(count)]
        return []
    if kind == "string":
        return _gen_string(schema, rng, name)
    if kind == "integer":
        return int(_gen_number(schema, rng, integer=True))
    if kind == "number":
        return _gen_number(schema, rng, integer=False)
    if kind == "boolean":
        if "const" in schema:
            return bool(schema["const"])
        return rng.random() < 0.5
    if kind == "null":
        return None
    return None


def generate_mock(schema: dict, count: int = 3, seed: int | None = None) -> list:
    """按 schema 生成 count 条数据（永远是列表）。"""
    if not isinstance(schema, dict):
        raise ValueError("Schema 必须是对象")
    count = max(1, min(int(count), 500))
    rng = random.Random(seed)
    root = schema
    return [_gen(schema, rng, root, None, 0) for _ in range(count)]


def generate_from_example(example: object, count: int = 3, seed: int | None = None) -> list:
    """从一份样例数据出发：先推断 schema 再生成。"""
    from json_schema_gen import infer_schema
    return generate_mock(infer_schema(example), count=count, seed=seed)
