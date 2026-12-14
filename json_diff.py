# -*- coding: utf-8 -*-
"""
JSON 结构化比对引擎
================================================
不是逐行文本 diff，而是按结构比较：谁多了字段、谁少了字段、哪个值变了。

为什么要按结构：文本 diff 会对大数组的每一次「插入一条」把后面所有行都标成改动，
20 条记录的改动能刷出 2000 行红绿，完全没法看。按路径比较则准确报出 `$.data[3]` 被删了。

数组默认按位置比较；若两边都是对象数组且指定了主键（如 id），则按主键对齐，
这样中间插入一条不会让后续全部错位。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from json_path import format_index, format_key

# 变更条数上限，超过就停（避免 10 万条差异把界面塞死）
DEFAULT_MAX_CHANGES = 20_000

ADDED = "新增"
REMOVED = "删除"
CHANGED = "修改"
TYPE = "类型变化"


@dataclass(slots=True)
class Change:
    path: str
    kind: str
    old: object
    new: object
    raw: bool = False        # True 表示 old/new 已经是展示文本（文本模式的行）

    @property
    def old_text(self) -> str:
        if self.kind == ADDED:
            return ""
        return str(self.old) if self.raw else format_value(self.old)

    @property
    def new_text(self) -> str:
        if self.kind == REMOVED:
            return ""
        return str(self.new) if self.raw else format_value(self.new)


def format_value(value: object, limit: int = 120) -> str:
    """值的一行预览，字符串带引号，容器显示规模。"""
    if isinstance(value, dict):
        return f"{{…{len(value)} 个键}}"
    if isinstance(value, list):
        return f"[…{len(value)} 项]"
    if isinstance(value, str):
        text = value.replace("\n", "\\n")
        return '"' + (text if len(text) <= limit else text[:limit] + "…") + '"'
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    return repr(value)


def _same_type(a: object, b: object) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    return type(a) is type(b)


def diff(a: object, b: object, *, array_key: str | None = None,
         max_changes: int = DEFAULT_MAX_CHANGES) -> tuple[list[Change], bool]:
    """
    比较两个已解析的 JSON 对象，返回 (变更列表, 是否被截断)。
    array_key：对象数组的对齐主键，None 时按位置比较。
    """
    changes: list[Change] = []
    truncated = [False]

    def add(path: str, kind: str, old: object, new: object) -> bool:
        changes.append(Change(path, kind, old, new))
        if len(changes) >= max_changes:
            truncated[0] = True
            return False
        return True

    def walk(x: object, y: object, path: str) -> bool:
        if not _same_type(x, y):
            return add(path, TYPE, x, y)
        if isinstance(x, dict):
            for key in x:
                if key in y:
                    if not walk(x[key], y[key], path + format_key(key)):
                        return False
                elif not add(path + format_key(key), REMOVED, x[key], None):
                    return False
            for key in y:
                if key not in x and not add(path + format_key(key), ADDED, None, y[key]):
                    return False
            return True
        if isinstance(x, list):
            if array_key and _all_have_key(x, array_key) and _all_have_key(y, array_key):
                return _walk_by_key(x, y, path, array_key, walk, add)
            for idx in range(min(len(x), len(y))):
                if not walk(x[idx], y[idx], path + format_index(idx)):
                    return False
            for idx in range(len(y), len(x)):
                if not add(path + format_index(idx), REMOVED, x[idx], None):
                    return False
            for idx in range(len(x), len(y)):
                if not add(path + format_index(idx), ADDED, None, y[idx]):
                    return False
            return True
        if x != y:
            return add(path, CHANGED, x, y)
        return True

    walk(a, b, "$")
    return changes, truncated[0]


def _all_have_key(items: list, key: str) -> bool:
    if not items:
        return False
    return all(isinstance(item, dict) and key in item for item in items)


def _walk_by_key(x: list, y: list, path: str, key: str, walk, add) -> bool:
    """按主键对齐两个对象数组：只报真正新增/删除/修改的那些记录。"""
    x_map: dict[object, dict] = {}
    y_map: dict[object, dict] = {}
    x_order: list[object] = []
    y_order: list[object] = []

    def index(items: list, store: dict, order: list) -> None:
        for item in items:
            value = item.get(key)
            marker: object = value
            if marker in store:  # 主键重复：退化成「主键 + 出现序号」
                marker = f"{value}#{sum(1 for k in order if isinstance(k, str) and k.startswith(f'{value}#'))}"
            store[marker] = item
            order.append(marker)

    index(x, x_map, x_order)
    index(y, y_map, y_order)

    for marker in x_order:
        if marker not in y_map:
            if not add(f"{path}[{key}={marker}]", REMOVED, x_map[marker], None):
                return False
    for marker in y_order:
        if marker not in x_map:
            if not add(f"{path}[{key}={marker}]", ADDED, None, y_map[marker]):
                return False
        else:
            if not walk(x_map[marker], y_map[marker], f"{path}[{key}={marker}]"):
                return False
    return True


def summary(changes: list[Change]) -> dict:
    """按类型计数，界面用来显示「新增 3 · 删除 1 · 修改 12」。"""
    counts = {ADDED: 0, REMOVED: 0, CHANGED: 0, TYPE: 0}
    for change in changes:
        counts[change.kind] = counts.get(change.kind, 0) + 1
    return counts


def to_text(changes: list[Change], truncated: bool = False) -> str:
    """纯文本形式的变更报告，命令行与剪贴板用。"""
    lines = []
    for change in changes:
        if change.kind == ADDED:
            lines.append(f"+ {change.path} = {change.new_text}")
        elif change.kind == REMOVED:
            lines.append(f"- {change.path} = {change.old_text}")
        elif change.kind == TYPE:
            lines.append(f"~ {change.path}: {change.old_text} → {change.new_text}（类型变化）")
        else:
            lines.append(f"~ {change.path}: {change.old_text} → {change.new_text}")
    if truncated:
        lines.append("…变更过多，已截断")
    if not lines:
        lines.append("两边完全一致")
    return "\n".join(lines)


_ALIGN_BRACKET = re.compile(r"\[([^\[\]]+?)=([^\[\]]*)\]")
_NUM_LITERAL = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def to_query_path(path: str) -> str:
    """
    对比报告里的对齐写法 → 查询栏能直接用的 JSONPath。

    按主键对齐时报告写的是 `$.data[id=2].v`，这是对比模块自己的标记，
    粘回查询栏会被当成字段名、静默 0 命中。转成 `$.data[?(@.id==2)].v`：
    数字 / true / false / null 原样，其余按字符串加引号。
    文本模式的「第 N 行」原样返回。
    """
    def repl(match: re.Match) -> str:
        raw = match.group(1)
        if "?(" in raw:                     # 已经是过滤表达式，别再套一层
            return match.group(0)
        key = raw.strip()
        value = re.sub(r"#\d+$", "", match.group(2).strip())   # 去掉重复主键的序号后缀
        if _NUM_LITERAL.match(value) or value in ("true", "false", "null"):
            literal = value
        else:
            literal = "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
        return f"[?(@.{key}=={literal})]"

    return _ALIGN_BRACKET.sub(repl, path)


def text_diff(a: str, b: str, limit: int = DEFAULT_MAX_CHANGES) -> tuple[list[Change], bool]:
    """
    按行比较纯文本（结构无关），用于「只想看哪几行变了」的场景。

    结构化比较会忽略缩进与键序，但有时用户恰恰要看这两样；
    文本模式补上这一块，两边换行、空行、顺序差异都会如实报出来。
    """
    left, right = a.splitlines(), b.splitlines()
    changes: list[Change] = []
    truncated = False
    matcher = difflib.SequenceMatcher(None, left, right, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "delete":
            changes.extend(Change(f"第 {i + 1} 行", REMOVED, left[i], None, True)
                           for i in range(i1, i2))
        elif tag == "insert":
            changes.extend(Change(f"第 {j + 1} 行", ADDED, None, right[j], True)
                           for j in range(j1, j2))
        else:                                   # replace：能配对的行算「修改」
            paired = min(i2 - i1, j2 - j1)
            changes.extend(Change(f"第 {i1 + k + 1} 行", CHANGED, left[i1 + k], right[j1 + k], True)
                           for k in range(paired))
            changes.extend(Change(f"第 {i + 1} 行", REMOVED, left[i], None, True)
                           for i in range(i1 + paired, i2))
            changes.extend(Change(f"第 {j + 1} 行", ADDED, None, right[j], True)
                           for j in range(j1 + paired, j2))
        if len(changes) >= limit:
            truncated = True
            del changes[limit:]
            break
    return changes, truncated


def guess_key(a: object, b: object) -> str | None:
    """
    猜一个对齐主键：两边都是对象数组且都含 id / code / key 之一时返回它。
    猜错也不致命——界面上主键是可改的下拉框。
    """
    for name in ("id", "ID", "Id", "code", "eventCode", "key", "uuid"):
        if isinstance(a, list) and isinstance(b, list) and _all_have_key(a, name) and _all_have_key(b, name):
            return name
    return None
