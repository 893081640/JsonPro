# -*- coding: utf-8 -*-
"""
JSON Patch（RFC 6902）
================================================
两份 JSON 的差异 → 一组标准操作，别人用一个库就能把 A 变成 B：

    [{"op": "replace", "path": "/data/2/name", "value": "新名字"},
     {"op": "add", "path": "/data/-", "value": {"id": 99}},
     {"op": "remove", "path": "/data/0"}]

也支持把别人给的 Patch 应用到当前 JSON 上（add / remove / replace /
move / copy / test），方便核对后端接口到底改了哪些字段。

路径用 JSON Pointer（`/a/b/0`），不是 JSONPath；`-` 表示数组末尾。
应用会就地修改传入的对象（与 json 模块 load 的结果一致），根节点被替换时
返回新对象——想拿到结果请用返回值，别只依赖原地修改。
"""
from __future__ import annotations

import copy

__all__ = ["PatchError", "make_patch", "apply_patch", "parse_pointer",
           "build_pointer", "patch_summary"]


class PatchError(ValueError):
    """Patch 不合法或无法应用，消息可直接给用户看。"""


# ---------------------------------------------------------------- JSON Pointer

def parse_pointer(path: object) -> list[str]:
    """`/a/b~1c/0` → ["a", "b/c", "0"]；空串表示根。"""
    if not isinstance(path, str):
        raise PatchError(f"path 必须是字符串，实际是 {type(path).__name__}")
    if path == "":
        return []
    if not path.startswith("/"):
        raise PatchError(f"路径必须从 / 开始：{path!r}")
    parts = path[1:].split("/")
    out = []
    for part in parts:
        if "~" in part:
            # 先解 ~1 再解 ~0，否则 ~01 会被错解成 /
            part = part.replace("~1", "/").replace("~0", "~")
            if "~" in part and not any(s in part for s in ("~0", "~1")):
                pass                            # 剩下的孤立 ~ 按字面保留，宽容处理
        out.append(part)
    return out


def build_pointer(parts: list[str]) -> str:
    return "" if not parts else "/" + "/".join(
        str(p).replace("~", "~0").replace("/", "~1") for p in parts)


# ---------------------------------------------------------------- 生成 Patch

def _same_type(a: object, b: object) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    return type(a) is type(b)


def make_patch(old: object, new: object) -> list[dict]:
    """比较两个 JSON 值，生成最小化的 RFC 6902 Patch。"""
    ops: list[dict] = []
    _diff(old, new, [], ops)
    return ops


def _diff(old: object, new: object, path: list[str], ops: list[dict]) -> None:
    if isinstance(old, dict) and isinstance(new, dict):
        for key in old:
            if key not in new:
                ops.append({"op": "remove", "path": build_pointer(path + [key])})
        for key in new:
            if key not in old:
                ops.append({"op": "add", "path": build_pointer(path + [key]),
                            "value": copy.deepcopy(new[key])})
            else:
                _diff(old[key], new[key], path + [key], ops)
        return
    if isinstance(old, list) and isinstance(new, list):
        common = min(len(old), len(new))
        for index in range(common):
            _diff(old[index], new[index], path + [str(index)], ops)
        # 删除从后往前：先删小的会让后面的下标整体前移，指向错的元素
        for index in range(len(old) - 1, common - 1, -1):
            ops.append({"op": "remove", "path": build_pointer(path + [str(index)])})
        for index in range(common, len(new)):
            ops.append({"op": "add", "path": build_pointer(path + [str(index)]),
                        "value": copy.deepcopy(new[index])})
        return
    if _same_type(old, new) and old == new:
        return
    if not path:
        ops.append({"op": "replace", "path": "", "value": copy.deepcopy(new)})
    else:
        ops.append({"op": "replace", "path": build_pointer(path),
                    "value": copy.deepcopy(new)})


# ---------------------------------------------------------------- 应用 Patch

def _list_index(token: str, length: int, *, allow_end: bool) -> int:
    if token == "-":
        if not allow_end:
            raise PatchError("这里不能用 -（只允许在 add 的末尾追加）")
        return length
    if not token.isdigit() or (len(token) > 1 and token.startswith("0")):
        raise PatchError(f"数组下标不合法：{token!r}")
    index = int(token)
    limit = length if allow_end else length - 1
    if index > limit:
        raise PatchError(f"数组下标越界：{index}（长度 {length}）")
    return index


def _resolve(doc: object, parts: list[str]) -> object:
    node = doc
    for depth, token in enumerate(parts):
        if isinstance(node, dict):
            if token not in node:
                raise PatchError(f"路径不存在：{build_pointer(parts[:depth + 1])}")
            node = node[token]
        elif isinstance(node, list):
            index = _list_index(token, len(node), allow_end=False)
            node = node[index]
        else:
            raise PatchError(f"路径走不过去：{build_pointer(parts[:depth + 1])}"
                             f"（{type(node).__name__} 没有子项）")
    return node


def _add(doc: object, parts: list[str], value: object) -> object:
    if not parts:
        return value
    parent = _resolve(doc, parts[:-1])
    token = parts[-1]
    if isinstance(parent, dict):
        parent[token] = value
    elif isinstance(parent, list):
        parent.insert(_list_index(token, len(parent), allow_end=True), value)
    else:
        raise PatchError(f"无法在 {type(parent).__name__} 上添加 {token!r}")
    return doc


def _remove(doc: object, parts: list[str]) -> object:
    if not parts:
        raise PatchError("不能删除根节点")
    parent = _resolve(doc, parts[:-1])
    token = parts[-1]
    if isinstance(parent, dict):
        if token not in parent:
            raise PatchError(f"要删除的键不存在：{build_pointer(parts)}")
        return parent.pop(token)
    if isinstance(parent, list):
        return parent.pop(_list_index(token, len(parent), allow_end=False))
    raise PatchError(f"无法从 {type(parent).__name__} 上删除 {token!r}")


def apply_patch(doc: object, patch: object) -> object:
    """按顺序执行 Patch，返回结果；任何一步失败抛 PatchError。"""
    if not isinstance(patch, list):
        raise PatchError("Patch 必须是数组（[{\"op\": ...}, ...]）")
    for number, op in enumerate(patch, 1):
        if not isinstance(op, dict):
            raise PatchError(f"第 {number} 条操作不是对象")
        kind = op.get("op")
        try:
            parts = parse_pointer(op.get("path", ""))
        except PatchError as exc:
            raise PatchError(f"第 {number} 条：{exc}") from None
        if kind == "add":
            if "value" not in op:
                raise PatchError(f"第 {number} 条 add 缺少 value")
            doc = _add(doc, parts, copy.deepcopy(op["value"]))
        elif kind == "remove":
            _remove(doc, parts)
        elif kind == "replace":
            if "value" not in op:
                raise PatchError(f"第 {number} 条 replace 缺少 value")
            if not parts:
                doc = copy.deepcopy(op["value"])
            else:
                parent = _resolve(doc, parts[:-1])
                token = parts[-1]
                if isinstance(parent, dict):
                    if token not in parent:
                        raise PatchError(f"第 {number} 条：要替换的键不存在 {build_pointer(parts)}")
                    parent[token] = copy.deepcopy(op["value"])
                elif isinstance(parent, list):
                    parent[_list_index(token, len(parent), allow_end=False)] = \
                        copy.deepcopy(op["value"])
                else:
                    raise PatchError(f"第 {number} 条：无法替换 {type(parent).__name__} 的子项")
        elif kind in ("move", "copy"):
            source = parse_pointer(op.get("from", ""))
            if kind == "move":
                if source == parts:
                    continue                    # 原地移动等于什么都没做
                if parts[:len(source)] == source and len(parts) > len(source):
                    raise PatchError(f"第 {number} 条：不能把节点移动到自己的子路径下")
                value = _remove(doc, source)
            else:
                if not source and not parts:
                    value = copy.deepcopy(doc)
                else:
                    value = copy.deepcopy(_resolve(doc, source))
            doc = _add(doc, parts, value)
        elif kind == "test":
            if "value" not in op:
                raise PatchError(f"第 {number} 条 test 缺少 value")
            actual = _resolve(doc, parts)
            if actual != op["value"] or not _same_type(actual, op["value"]):
                raise PatchError(f"第 {number} 条 test 失败：{build_pointer(parts)} 的值不匹配")
        else:
            raise PatchError(f"第 {number} 条：不认识的 op {kind!r}")
    return doc


def patch_summary(patch: object) -> dict:
    """统计各类操作数，界面显示「新增 2 · 删除 1 · 修改 3」。"""
    counts = {"add": 0, "remove": 0, "replace": 0, "move": 0, "copy": 0, "test": 0}
    if isinstance(patch, list):
        for op in patch:
            if isinstance(op, dict) and op.get("op") in counts:
                counts[op["op"]] += 1
    return counts
