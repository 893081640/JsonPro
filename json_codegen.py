# -*- coding: utf-8 -*-
"""
JsonPro · 代码生成
=========================================================
把一份 JSON 变成能直接粘进项目的类型定义：
TypeScript 接口 / Java POJO / C# 类 / Python dataclass，
外加 SQL INSERT、Python 字面量、转义字符串这几种「复制为」。

只做结构推断，不猜业务含义：可选字段 = 不是每条记录都有；
同名字段类型不一致时退化成联合类型（TS）或 Object（Java）。
"""
from __future__ import annotations

import json
import keyword
import pprint
import re
from dataclasses import dataclass, field

_IDENT_BAD = re.compile(r"[^0-9A-Za-z_\u4e00-\u9fff]")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                   r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_URI = re.compile(r"^https?://", re.I)


# ---------------------------------------------------------------- 结构推断

def _shape_of(value) -> dict:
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
        node = {"types": {"array"}, "items": None, "count": len(value)}
        for item in value:
            node["items"] = _merge(node["items"], _shape_of(item))
        return node
    if isinstance(value, dict):
        return {"types": {"object"}, "count": 1,
                "properties": {k: _shape_of(v) for k, v in value.items()},
                "required": set(value.keys())}
    return {"types": {"any"}}


def _merge(a: dict | None, b: dict) -> dict:
    if a is None:
        return _clone(b)
    a["types"] |= b["types"]
    if "integer" in a["types"] and "number" in a["types"]:
        a["types"].discard("integer")          # 一旦出现小数就当 number
    if "object" in a["types"] and "object" in b["types"]:
        props = a.setdefault("properties", {})
        for key, sub in (b.get("properties") or {}).items():
            props[key] = _merge(props.get(key), sub)
        a["required"] = set(a.get("required") or ()) & set(b.get("required") or ())
        a["count"] = a.get("count", 1) + b.get("count", 1)
    if "array" in a["types"] and "array" in b["types"]:
        b_items = b.get("items")
        if b_items:
            a["items"] = _merge(a.get("items"), b_items)
        a["count"] = max(a.get("count", 0), b.get("count", 0))
    if "string" in a["types"] and b.get("values"):
        vals = a.setdefault("values", [])
        if len(vals) < 40:
            vals.extend(b["values"][:40 - len(vals)])
    return a


def _clone(node: dict) -> dict:
    out = {k: v for k, v in node.items() if k not in ("properties", "required",
                                                      "items", "values", "types")}
    out["types"] = set(node.get("types") or ())
    if "properties" in node:
        out["properties"] = {k: _clone(v) for k, v in node["properties"].items()}
    if "required" in node:
        out["required"] = set(node["required"])
    if "items" in node:
        out["items"] = _clone(node["items"]) if node["items"] else None
    if "values" in node:
        out["values"] = list(node["values"])[:40]
    return out


def _field_name(key: str) -> str:
    """键名 → 合法标识符；尽量保留可读性，坏了就用下划线。"""
    name = _IDENT_BAD.sub("_", str(key)).strip("_")
    if not name:
        name = "value"
    if name[0].isdigit():
        name = "_" + name
    if keyword.iskeyword(name):
        name += "_"
    return name


def _pascal(text: str) -> str:
    parts = re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", str(text))
    out = "".join(p[:1].upper() + p[1:] for p in parts if p)
    return out or "Item"


def _camel(text: str) -> str:
    pascal = _pascal(text)
    return pascal[:1].lower() + pascal[1:]


def _records(obj):
    """找出记录数组：顶层是对象数组，或常见的 data/rows/items/list/records 包装。"""
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        for key in ("data", "rows", "items", "list", "records", "result", "results"):
            value = obj.get(key)
            if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
                return value
        for value in obj.values():
            if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
                return value
    return []


# ---------------------------------------------------------------- TypeScript

class _TsWriter:
    def __init__(self, root: str = "Root"):
        self.root = _pascal(root or "Root")
        self.blocks: list[str] = []
        self.used: dict[str, int] = {}

    def name(self, base: str) -> str:
        base = _pascal(base)
        count = self.used.get(base, 0)
        self.used[base] = count + 1
        return base if count == 0 else f"{base}{count + 1}"

    def ts_type(self, node: dict, hint: str) -> str:
        types = set(node.get("types") or ())
        parts: list[str] = []
        if "null" in types:
            parts.append("null")
        if "boolean" in types:
            parts.append("boolean")
        if "integer" in types or "number" in types:
            parts.append("number")
        if "string" in types:
            parts.append("string")
        if "any" in types:
            parts.append("unknown")
        if "array" in types:
            items = node.get("items")
            inner = self.ts_type(items, hint + "Item") if items else "unknown"
            if "|" in inner and not inner.startswith("("):
                inner = f"({inner})"
            parts.append(f"{inner}[]")
        if "object" in types:
            # 数组里的对象用单数化的名字，避免所有元素都叫 XItemItem
            obj_name = self.emit_object(node, hint)
            parts.append(obj_name)
        if not parts:
            parts.append("unknown")
        # 去重但保持顺序
        seen, ordered = set(), []
        for part in parts:
            if part not in seen:
                seen.add(part)
                ordered.append(part)
        return " | ".join(ordered)

    def emit_object(self, node: dict, hint: str) -> str:
        name = self.name(hint)
        props = node.get("properties") or {}
        required = node.get("required") or set()
        lines = [f"export interface {name} {{"]
        for key, sub in props.items():
            field_name = _field_name(key)
            optional = "" if key in required else "?"
            ts_key = field_name if field_name == key else json.dumps(key, ensure_ascii=False)
            type_text = self.ts_type(sub, name + _pascal(key))
            if ts_key != key:
                lines.append(f"  /** 原键：{key} */")
            lines.append(f"  {ts_key}{optional}: {type_text};")
        lines.append("}")
        self.blocks.append("\n".join(lines))
        return name

    def render(self, obj) -> str:
        node = _shape_of(obj)
        types = node.get("types") or set()
        if "object" in types:
            root = self.emit_object(node, self.root)
            body = "\n\n".join(reversed(self.blocks))
            return body + f"\n\nexport type JsonRoot = {root};\n"
        if "array" in types and (node.get("items") or {}).get("types", set()) & {"object"}:
            item = self.emit_object(node["items"], self.root + "Item")
            body = "\n\n".join(reversed(self.blocks))
            return body + f"\n\nexport type JsonRoot = {item}[];\n"
        return f"export type JsonRoot = {self.ts_type(node, 'Root')};\n"


def to_typescript(obj, root: str = "Root") -> str:
    return _TsWriter(root).render(obj)


# ---------------------------------------------------------------- Java

class _JavaWriter:
    def __init__(self, package: str = "", root: str = "Root"):
        self.root = _pascal(root or "Root")
        self.blocks: list[str] = []
        self.used: dict[str, int] = {}
        self.package = package.strip()

    def name(self, base: str) -> str:
        base = _pascal(base)
        count = self.used.get(base, 0)
        self.used[base] = count + 1
        return base if count == 0 else f"{base}{count + 1}"

    def java_type(self, node: dict, hint: str) -> str:
        types = set(node.get("types") or ())
        types.discard("null")
        if not types:
            return "Object"
        if types == {"boolean"}:
            return "Boolean"
        if types == {"integer"}:
            return "Long"
        if types <= {"integer", "number"}:
            return "Double"
        if types == {"string"}:
            return "String"
        if types == {"array"}:
            items = node.get("items") or {"types": {"any"}}
            inner = self.java_type(items, hint + "Item")
            return f"List<{inner}>"
        if types == {"object"}:
            return self.emit_object(node, hint)
        return "Object"

    def emit_object(self, node: dict, hint: str, root: bool = False) -> str:
        name = self.name(hint)
        props = node.get("properties") or {}
        # 一个 .java 文件只能有一个 public 类，其余用包级可见，粘过去能直接编译
        head = f"public class {name} {{" if root else f"class {name} {{"
        lines = [head]
        for key, sub in props.items():
            field = _field_name(key)
            type_text = self.java_type(sub, name + _pascal(key))
            if field != key:
                lines.append(f"    // JSON 键：{key}")
            lines.append(f"    private {type_text} {field};")
        lines.append("}")
        self.blocks.append("\n".join(lines))
        return name

    def render(self, obj) -> str:
        node = _shape_of(obj)
        types = node.get("types") or set()
        imports = ["import java.util.List;"]
        if "object" in types:
            root = self.emit_object(node, self.root, root=True)
            note = ""
        elif "array" in types and (node.get("items") or {}).get("types", set()) & {"object"}:
            root = self.emit_object(node["items"], self.root + "Item", root=True)
            note = f"// 根是数组：List<{root}>\n"
        else:
            return "// 根不是对象或对象数组，Java 模型生成不适用\n"
        head = (f"package {self.package};\n\n" if self.package else "") + "\n".join(imports) + "\n\n"
        return head + note + "\n\n".join(reversed(self.blocks)) + "\n"


def to_java(obj, package: str = "", root: str = "Root") -> str:
    return _JavaWriter(package, root).render(obj)


# ---------------------------------------------------------------- C#

class _CsWriter:
    def __init__(self, namespace: str = "", root: str = "Root"):
        self.root = _pascal(root or "Root")
        self.blocks: list[str] = []
        self.used: dict[str, int] = {}
        self.namespace = namespace.strip()

    def name(self, base: str) -> str:
        base = _pascal(base)
        count = self.used.get(base, 0)
        self.used[base] = count + 1
        return base if count == 0 else f"{base}{count + 1}"

    def cs_type(self, node: dict, hint: str) -> str:
        types = set(node.get("types") or ())
        nullable = "null" in types
        types.discard("null")
        suffix = "?" if nullable else ""
        if not types:
            return "object"
        if types == {"boolean"}:
            return "bool" + suffix
        if types == {"integer"}:
            return "long" + suffix
        if types <= {"integer", "number"}:
            return "double" + suffix
        if types == {"string"}:
            return "string?" if nullable else "string"
        if types == {"array"}:
            items = node.get("items") or {"types": {"any"}}
            inner = self.cs_type(items, hint + "Item").rstrip("?")
            return f"List<{inner}>" + suffix
        if types == {"object"}:
            name = self.emit_object(node, hint)
            return name + suffix
        return "object"

    def emit_object(self, node: dict, hint: str) -> str:
        name = self.name(hint)
        props = node.get("properties") or {}
        lines = [f"public class {name}", "{"]
        for key, sub in props.items():
            prop = _pascal(key)
            type_text = self.cs_type(sub, name + _pascal(key))
            if prop.lower() != _field_name(key).lower():
                lines.append(f"    // JSON 键：{key}")
            lines.append(f"    public {type_text} {prop} {{ get; set; }}")
        lines.append("}")
        self.blocks.append("\n".join(lines))
        return name

    def render(self, obj) -> str:
        node = _shape_of(obj)
        types = node.get("types") or set()
        if "object" in types:
            root = self.emit_object(node, self.root)
            note = ""
        elif "array" in types and (node.get("items") or {}).get("types", set()) & {"object"}:
            root = self.emit_object(node["items"], self.root + "Item")
            note = f"// 根是数组：List<{root}>\n"
        else:
            return "// 根不是对象或对象数组，C# 模型生成不适用\n"
        body = "using System.Collections.Generic;\n\n" + note + "\n\n".join(reversed(self.blocks))
        if self.namespace:
            body = f"namespace {self.namespace}\n{{\n" + "\n".join(
                "    " + line for line in body.splitlines()) + "\n}\n"
        return body + "\n"


def to_csharp(obj, namespace: str = "", root: str = "Root") -> str:
    return _CsWriter(namespace, root).render(obj)


# ---------------------------------------------------------------- Python

class _PyWriter:
    def __init__(self, root: str = "Root"):
        self.root = _pascal(root or "Root")
        self.blocks: list[str] = []
        self.used: dict[str, int] = {}

    def name(self, base: str) -> str:
        base = _pascal(base)
        count = self.used.get(base, 0)
        self.used[base] = count + 1
        return base if count == 0 else f"{base}{count + 1}"

    def py_type(self, node: dict, hint: str) -> tuple[str, bool]:
        types = set(node.get("types") or ())
        nullable = "null" in types
        types.discard("null")
        if not types:
            return "Any", True
        if types == {"boolean"}:
            return "bool", nullable
        if types == {"integer"}:
            return "int", nullable
        if types <= {"integer", "number"}:
            return "float", nullable
        if types == {"string"}:
            return "str", nullable
        if types == {"array"}:
            items = node.get("items")
            inner, _ = self.py_type(items or {"types": {"any"}}, hint + "Item")
            return f"List[{inner}]", nullable
        if types == {"object"}:
            return self.emit_object(node, hint), nullable
        return "Any", True

    def emit_object(self, node: dict, hint: str) -> str:
        name = self.name(hint)
        props = node.get("properties") or {}
        required = node.get("required") or set()
        required_lines, optional_lines = [], []
        for key, sub in props.items():
            field_name = _field_name(key)
            type_text, nullable = self.py_type(sub, name + _pascal(key))
            optional = key not in required or nullable
            if optional:
                type_text = f"Optional[{type_text}]"
            block = []
            if field_name != key:
                block.append(f"    # JSON 键：{key}")
            line = f"    {field_name}: {type_text}"
            if optional:
                line += " = None"
            block.append(line)
            (optional_lines if optional else required_lines).extend(block)
        lines = ["@dataclass", f"class {name}:"]
        body = required_lines + optional_lines
        if not body:
            body = ["    pass"]
        self.blocks.append("\n".join(lines + body))
        return name

    def render(self, obj) -> str:
        node = _shape_of(obj)
        types = node.get("types") or set()
        if "object" in types:
            root = self.emit_object(node, self.root)
            alias = f"JsonRoot = {root}"
        elif "array" in types and (node.get("items") or {}).get("types", set()) & {"object"}:
            root = self.emit_object(node["items"], self.root + "Item")
            alias = f"JsonRoot = List[{root}]"
        else:
            type_text, _ = self.py_type(node, "Root")
            alias = f"JsonRoot = {type_text}"
        head = ("from __future__ import annotations\n\n"
                "from dataclasses import dataclass\n"
                "from typing import Any, List, Optional\n\n\n")
        return head + "\n\n\n".join(reversed(self.blocks)) + f"\n\n\n{alias}\n"


def to_python(obj, root: str = "Root") -> str:
    return _PyWriter(root).render(obj)


# ---------------------------------------------------------------- 复制为

def to_python_literal(obj) -> str:
    return pprint.pformat(obj, width=100, sort_dicts=False)


def to_escaped_string(text: str) -> str:
    """把一整段文本转成可直接嵌进代码的带引号字符串。"""
    return json.dumps(text, ensure_ascii=False)


def _sql_value(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    text = str(value).replace("\\", "\\\\").replace("'", "''")
    return f"'{text}'"


def to_sql_insert(obj, table: str = "my_table") -> str:
    records = _records(obj)
    if not records:
        raise ValueError("没有找到对象数组，无法生成 INSERT")
    columns: list[str] = []
    seen = set()
    for record in records:
        for key in record:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    quoted = ", ".join(f"`{c}`" for c in columns)
    rows = []
    for record in records:
        values = ", ".join(_sql_value(record.get(c)) for c in columns)
        rows.append(f"({values})")
    return (f"INSERT INTO `{table}` ({quoted}) VALUES\n" + ",\n".join(rows) + ";\n")


COPY_AS = {
    "python": ("Python 字面量", lambda obj, text: to_python_literal(obj)),
    "escaped": ("转义字符串", lambda obj, text: to_escaped_string(text)),
    "sql": ("SQL INSERT", lambda obj, text: to_sql_insert(obj)),
    "json": ("标准 JSON", lambda obj, text: json.dumps(obj, ensure_ascii=False, indent=2)),
}


def copy_as(kind: str, obj, text: str) -> str:
    if kind not in COPY_AS:
        raise ValueError(f"不支持的复制格式：{kind}")
    return COPY_AS[kind][1](obj, text)


def generate(kind: str, obj, *, name: str = "Root", extra: str = "") -> str:
    """kind: typescript / java / csharp / python。name/extra 是根名与包名/命名空间。"""
    if kind == "typescript":
        return to_typescript(obj, root=name)
    if kind == "java":
        return to_java(obj, package=extra, root=name)
    if kind == "csharp":
        return to_csharp(obj, namespace=extra, root=name)
    if kind == "python":
        return to_python(obj, root=name)
    raise ValueError(f"不支持的模型语言：{kind}")
