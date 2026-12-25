# -*- coding: utf-8 -*-
"""
扁平化 / 展开
================================================
`{"a": {"b": [1, 2]}}`  ⇄  `{"a.b.0": 1, "a.b.1": 2}`

用途：
· 把嵌套 JSON 摊平成一列，贴进 Excel、导进数据库表；
· 把数据库 / Excel 里 `a.b.0` 这种列名还原成嵌套 JSON。

约定（刻意保持简单）：
· 数组下标也是路径的一段，写成 `a.b.0`，和对象键一视同仁；
· 空对象 / 空数组当作叶子保留为 `{}` / `[]`，不丢信息；
· 展开时「一段全是数字」→ 数组，否则 → 对象；根节点若从 `0` 起连续编号
  也还原为数组。因此 `{"0": "x"}` 会被展开成 `["x"]`——需要保留数字键的
  对象时请换个前缀（如 `row.0`）。
"""
from __future__ import annotations

import copy
import re

_DIGITS = re.compile(r"^(?:0|[1-9]\d*)$")


def flatten(obj: object, sep: str = ".", max_depth: int | None = None) -> dict:
    """嵌套结构摊平成 {路径: 叶子值}。max_depth 达到上限的那一层整体保留。"""
    out: dict = {}
    stack: list[tuple[str, object, int]] = [("", obj, 0)]
    while stack:
        prefix, value, depth = stack.pop()
        branch = isinstance(value, (dict, list)) and value
        if branch and (max_depth is None or depth < max_depth):
            if isinstance(value, dict):
                items: list = list(value.items())
            elif isinstance(value, list):
                items = list(enumerate(value))
            else:
                items = []
            for key, item in reversed(items):
                child = f"{prefix}{sep}{key}" if prefix else str(key)
                stack.append((child, item, depth + 1))
        elif branch:
            # 只因 max_depth 提前停下：整棵子树原样保留，不能丢内容
            out[prefix] = copy.deepcopy(value)
        else:
            out[prefix] = _clone_leaf(value)
    return out


def _clone_leaf(value: object) -> object:
    """空容器保留原类型；非空容器不会走到这里。"""
    if isinstance(value, dict):
        return {}
    if isinstance(value, list):
        return []
    return value


def unflatten(data: dict, sep: str = ".") -> object:
    """{路径: 值} 还原成嵌套结构；数字段自动还原成数组。"""
    root: dict = {}
    for flat_key, value in data.items():
        parts = str(flat_key).split(sep) if sep else [str(flat_key)]
        node: object = root
        for i, part in enumerate(parts):
            if i == len(parts) - 1:
                _set_child(node, part, value)
            else:
                node = _child_container(node, part, bool(_DIGITS.match(parts[i + 1])))
    return _dict_to_lists(root)


def _set_child(node: object, part: str, value: object) -> None:
    if isinstance(node, list):
        idx = int(part) if _DIGITS.match(part) else 0
        while len(node) <= idx:
            node.append(None)
        node[idx] = value
    else:
        node[part] = value                     # type: ignore[index]


def _child_container(node: object, part: str, want_list: bool) -> object:
    child = None
    if isinstance(node, list):
        idx = int(part) if _DIGITS.match(part) else 0
        while len(node) <= idx:
            node.append(None)
        child = node[idx]
        target_empty: object = [] if want_list else {}
        if not isinstance(child, type(target_empty)):
            child = target_empty
            node[idx] = child
        return child
    assert isinstance(node, dict)              # 调用方保证：不是 list 就是 dict
    child = node.get(part)                     # type: ignore[union-attr]
    target_empty = [] if want_list else {}
    if not isinstance(child, type(target_empty)):
        child = target_empty
        node[part] = child                     # type: ignore[index]
    return child


def _dict_to_lists(node: object) -> object:
    """把「键全是 0..n-1 数字」的 dict 换成 list，递归处理。"""
    if isinstance(node, list):
        return [_dict_to_lists(x) for x in node]
    if isinstance(node, dict):
        converted = {k: _dict_to_lists(v) for k, v in node.items()}
        if converted and all(isinstance(k, str) and _DIGITS.match(k) for k in converted):
            indexes = sorted(int(k) for k in converted)
            if indexes == list(range(len(indexes))):
                return [converted[str(i)] for i in range(len(indexes))]
        return converted
    return node


def flatten_text(text: str, **kwargs) -> dict:
    """给界面用：解析失败由调用方捕获（json.JSONDecodeError / ValueError）。"""
    import json
    obj = json.loads(text)
    return flatten(obj, **kwargs)
