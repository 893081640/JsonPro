# -*- coding: utf-8 -*-
"""
JSONPath 查询引擎（精简实现，零第三方依赖）
================================================
支持的语法：

    $                       根
    .key  /  ['key']        取字段（键名含空格、点、中文时用方括号）
    [0]  [-1]  [0:3]  [::2]  数组下标 / 负数下标 / 切片
    .*  /  [*]              通配：对象所有值、数组所有元素
    ..key  /  ..*           递归下降
    [?(@.id == 1)]          过滤：== != > < >= <=，支持 && / ||
    [?(@.name)]             字段是否存在（值为 null / [] / "" 也算存在）
    [?(!@.name)]            字段不存在 / 为空

刻意不支持：脚本表达式、函数调用、`$..` 之外的正则——这些用 Python 直接处理更省事，
在这里塞一个半吊子解释器只会让人困惑。

返回的是 (命中列表, 是否被截断)，每个命中带 `path`（可直接回贴成新的查询）和 `value`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 命中数量默认上限：再多的结果界面也看不过来，而且 snippet 会撑爆
DEFAULT_LIMIT = 5000


class PathSyntaxError(ValueError):
    """查询语句语法错误，消息直接给用户看。"""


@dataclass(slots=True)
class Match:
    path: str
    value: object

    def preview(self, limit: int = 80) -> str:
        return preview(self.value, limit)


# ---------------------------------------------------------------- 表达式解析

_OPS = ("==", "!=", ">=", "<=", ">", "<")
_NUMBER = re.compile(r"^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def _read_name(text: str, i: int) -> tuple[str, int]:
    """读点号后面的键名，遇到 . [ 或空白结束（键名含空格请用 ['a b']）。"""
    start = i
    n = len(text)
    while i < n and text[i] not in ".[ \t\r\n":
        i += 1
    name = text[start:i]
    if not name:
        raise PathSyntaxError(f"第 {start + 1} 个字符处缺少字段名")
    return name, i


def _read_bracket(text: str, i: int) -> tuple[str, int]:
    """读取 [...] 里的内容，正确处理引号内的括号。"""
    j, depth, quote, escape = i + 1, 1, "", False
    n = len(text)
    while j < n:
        ch = text[j]
        if quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        j += 1
    raise PathSyntaxError("方括号没有闭合，检查 [ ] 是否成对")


def _split_top(text: str, sep: str) -> list[str]:
    """按分隔符拆分，忽略引号和括号内部的分隔符。"""
    parts, buf, quote, escape, depth = [], [], "", False, 0
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch in "([":
            depth += 1
            buf.append(ch)
        elif ch in ")]":
            depth -= 1
            buf.append(ch)
        elif depth == 0 and text.startswith(sep, i):
            parts.append("".join(buf))
            buf = []
            i += len(sep)
            continue
        else:
            buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f",
            "v": "\v", "0": "\0", "/": "/", "\\": "\\", '"': '"', "'": "'"}


def _unescape(inner: str) -> str:
    """
    解码引号里的反斜杠转义。

    以前是 `re.sub(r"\\\\(.)", r"\\1", ...)`，只把 \\n 变成字母 n，
    键名里真有换行时（["a\\nb"]）永远匹配不上，用户只能手打一个真换行。
    现在按 JSON 规则解码；不认识的转义保留原文（Windows 路径里的 \\d 别被吃掉）。
    """
    if "\\" not in inner:
        return inner
    out: list[str] = []
    i, n = 0, len(inner)
    while i < n:
        ch = inner[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            raise PathSyntaxError("字符串末尾有多余的反斜杠")
        esc = inner[i]
        i += 1
        if esc == "u":
            hex4 = inner[i:i + 4]
            if len(hex4) < 4 or any(c not in "0123456789abcdefABCDEF" for c in hex4):
                raise PathSyntaxError("\\u 后面要跟 4 位十六进制，例如 \\u4e2d")
            out.append(chr(int(hex4, 16)))
            i += 4
        elif esc in _ESCAPES:
            out.append(_ESCAPES[esc])
        else:
            out.append("\\" + esc)
    return "".join(out)


def _parse_literal(text: str) -> object:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return _unescape(text[1:-1])
    if text == "true":
        return True
    if text == "false":
        return False
    if text == "null":
        return None
    if _NUMBER.match(text):
        return float(text) if ("." in text or "e" in text.lower()) else int(text)
    raise PathSyntaxError(f"不认识的值：{text}（字符串请加引号）")


def _parse_field_path(text: str) -> list[str]:
    """把 @.a.b / @['a']['b'] 解析成键名列表。"""
    text = text.strip()
    if not text.startswith("@"):
        raise PathSyntaxError(f"过滤条件里的字段要以 @ 开头，例如 @.id，而不是 {text}")
    rest, i, keys = text[1:], 0, []
    while i < len(rest):
        if rest[i] == ".":
            key, i = _read_name(rest, i + 1)
            keys.append(key)
        elif rest[i] == "[":
            body, i = _read_bracket(rest, i)
            key = _parse_literal(body)
            if not isinstance(key, str):
                raise PathSyntaxError("过滤条件里只支持按字段名取值")
            keys.append(key)
        else:
            raise PathSyntaxError(f"无法解析的字段路径：{rest[i:]}")
    if not keys:
        raise PathSyntaxError("过滤条件缺少字段，例如 ?(@.id == 1)")
    return keys


def _parse_condition(text: str) -> tuple:
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    negated = text.startswith("!")
    if negated:
        text = text[1:].strip()

    # 不支持正则：不拦的话会被当成「字段名里带 =~/…/」的存在性判断，
    # 结果静默为空，用户只会以为数据不对
    for bad in ("=~", "!~"):
        if _find_op(text, bad) >= 0:
            raise PathSyntaxError(
                f"不支持 {bad} 正则匹配；可用 == / != / > / < / >= / <=，"
                "或写 ?(@.字段) 判断字段存在")

    for op in _OPS:
        idx = _find_op(text, op)
        if idx >= 0:
            left, right = text[:idx].strip(), text[idx + len(op):].strip()
            return ("cmp", _parse_field_path(left), op, _parse_literal(right), negated)

    # 单等号：?(@.id=1) 看着像比较，实际会被当成「字段名叫 id=1」的存在性判断，
    # 结果是静默 0 命中。这里直接报错，别让用户以为数据不对。
    if _find_op(text, "=") >= 0:
        raise PathSyntaxError(
            "比较要用两个等号 ==，例如 ?(@.id == 1)；单个 = 会被当成字段名的一部分")
    return ("exists", _parse_field_path(text), negated)


def _find_op(text: str, op: str) -> int:
    """找比较符的位置，跳过引号内部。"""
    quote, escape, i = "", False, 0
    while i <= len(text) - len(op):
        ch = text[i]
        if quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "'\"":
            quote = ch
        elif text.startswith(op, i):
            # 避免把 >= 里的 > 误认成 >
            if op == ">" and text.startswith(">=", i):
                i += 1
                continue
            if op == "<" and text.startswith("<=", i):
                i += 1
                continue
            return i
        i += 1
    return -1


def _parse_filter(body: str) -> list[list[tuple]]:
    """?(...) 内部：or 的每一项是 and 的列表。"""
    body = body.strip()
    if body.startswith("?(") and body.endswith(")"):
        body = body[2:-1]
    groups = _split_top(body, "||") or [body]
    result = []
    for group in groups:
        conds = [_parse_condition(c) for c in _split_top(group, "&&")]
        if conds:
            result.append(conds)
    if not result:
        raise PathSyntaxError("过滤条件为空")
    return result


def _parse_bracket(body: str) -> tuple:
    body = body.strip()
    if not body:
        raise PathSyntaxError("空方括号 []")
    if body == "*":
        return ("wild",)
    if body.startswith("?"):
        return ("filter", _parse_filter(body))

    # 多个带引号的键：['a','b']
    if body[0] in "'\"":
        keys, i = [], 0
        while i < len(body):
            if body[i] not in "'\"":
                if body[i] in " ,":
                    i += 1
                    continue
                raise PathSyntaxError(f"方括号里混了不认识的内容：{body}")
            quote, j = body[i], i + 1
            buf = []
            while j < len(body) and body[j] != quote:
                if body[j] == "\\" and j + 1 < len(body):
                    buf.append(body[j:j + 2])   # 成对留下，交给 _unescape 统一解码
                    j += 2
                    continue
                buf.append(body[j])
                j += 1
            if j >= len(body):
                raise PathSyntaxError(f"键名的引号没有闭合：{body}")
            keys.append(_unescape("".join(buf)))
            i = j + 1
            while i < len(body) and body[i] in " ,":
                i += 1
        return ("keys", keys)

    if ":" in body:
        parts = body.split(":")
        if len(parts) > 3:
            raise PathSyntaxError("切片最多三段：[start:stop:step]")
        try:
            nums = [int(p) if p.strip() else None for p in parts]
        except ValueError:
            raise PathSyntaxError(f"切片里必须是整数：{body}") from None
        while len(nums) < 3:
            nums.append(None)
        if nums[2] == 0:
            # 以前 step or 1 会把 0 悄悄当成 1，返回整段，用户以为切片没生效
            raise PathSyntaxError("切片步长不能是 0；[::2] 是隔一个取一个，[::-1] 是倒序")
        return ("slice", nums[0], nums[1], nums[2])

    try:
        return ("index", int(body))
    except ValueError:
        raise PathSyntaxError(f"方括号里只能是下标、切片、*、?() 或带引号的键，收到：{body}") from None


def tokenize(expr: str) -> list[tuple]:
    """把查询串解析成步骤列表，语法错误抛 PathSyntaxError。"""
    text = (expr or "").strip()
    if not text:
        raise PathSyntaxError("请输入查询，例如 $.data[*].id")
    if text == "$":
        return []
    if text[0] == "[":
        text = "$" + text
    elif text[0] == ".":
        text = "$" + text
    if text[0] != "$":
        raise PathSyntaxError("查询要以 $ 开头，例如 $.data[?(@.status=='正常')]")

    steps, i, n = [], 1, len(text)
    while i < n:
        ch = text[i]
        if ch == ".":
            if i + 1 < n and text[i + 1] == ".":
                i += 2
                if i >= n:
                    raise PathSyntaxError(".. 后面缺少字段名或 *")
                if text[i] == "*":
                    steps.append(("recurse_all",))
                    i += 1
                elif text[i] == "[":
                    steps.append(("recurse_all",))
                else:
                    name, i = _read_name(text, i)
                    steps.append(("recurse_key", name))
            else:
                i += 1
                if i < n and text[i] == "*":
                    steps.append(("wild",))
                    i += 1
                elif i < n and text[i] == "[":
                    continue
                else:
                    name, i = _read_name(text, i)
                    steps.append(("key", name))
        elif ch == "[":
            body, i = _read_bracket(text, i)
            steps.append(_parse_bracket(body))
        else:
            raise PathSyntaxError(f"第 {i + 1} 个字符处无法解析：{text[i:]}")
    return steps


# ---------------------------------------------------------------- 求值

def format_key(key: str) -> str:
    return f".{key}" if re.match(r"^[\w\u4e00-\u9fa5\-]+$", key) else f"['{key.replace(chr(39), chr(92) + chr(39))}']"


def format_index(index: int) -> str:
    return f"[{index}]"


def preview(value: object, limit: int = 60) -> str:
    """把任意值压成一行短预览，用于列表展示。"""
    if isinstance(value, dict):
        return f"{{…{len(value)} 个键}}"
    if isinstance(value, list):
        return f"[…{len(value)} 项]"
    if isinstance(value, str):
        text = value.replace("\n", "\\n")
        return '"' + (text[: limit - 2] + "…" if len(text) > limit - 2 else text) + '"'
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    return str(value)


def _walk(node: object, path: str):
    """深度优先遍历 node 及其所有子孙，产出 (path, value)。"""
    stack = [(path, node)]
    while stack:
        cur_path, cur = stack.pop()
        yield cur_path, cur
        if isinstance(cur, dict):
            for key in reversed(list(cur)):
                stack.append((cur_path + format_key(key), cur[key]))
        elif isinstance(cur, list):
            for idx in range(len(cur) - 1, -1, -1):
                stack.append((cur_path + format_index(idx), cur[idx]))


def _attr(node: object, keys: list[str]) -> tuple[bool, object]:
    cur = node
    for key in keys:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        elif isinstance(cur, list) and key.isdigit() and int(key) < len(cur):
            cur = cur[int(key)]
        else:
            return False, None
    return True, cur


def _to_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and _NUMBER.match(value.strip()):
        return float(value.strip())
    return None


def _compare(left: object, op: str, right: object) -> bool:
    if op in ("==", "!="):
        if isinstance(left, bool) or isinstance(right, bool):
            same = left is right
        else:
            ln, rn = _to_number(left), _to_number(right)
            if ln is not None and rn is not None:
                same = ln == rn
            elif isinstance(left, str) and isinstance(right, str):
                same = left.strip() == right.strip()
            else:
                same = left == right
        return same if op == "==" else not same

    left_n, right_n = _to_number(left), _to_number(right)
    if left_n is None or right_n is None:
        if op not in (">", "<", ">=", "<="):
            return False
        # 只有两边都是非数字字符串时才比字典序（日期、版本号靠这个）；
        # null / true / 数组 / 对象跟数字比大小没有意义，
        # 以前会退化成 str(None)="None" > "100" 这种误命中
        if not (isinstance(left, str) and isinstance(right, str)):
            return False
        left_s, right_s = left.strip(), right.strip()
        return {">": left_s > right_s, "<": left_s < right_s,
                ">=": left_s >= right_s, "<=": left_s <= right_s}[op]
    return {">": left_n > right_n, "<": left_n < right_n,
            ">=": left_n >= right_n, "<=": left_n <= right_n}[op]


def _match_filter(node: object, spec: list[list[tuple]]) -> bool:
    for group in spec:
        if all(_match_condition(node, cond) for cond in group):
            return True
    return False


def _match_condition(node: object, cond: tuple) -> bool:
    if cond[0] == "exists":
        _, keys, negated = cond
        found, _value = _attr(node, keys)
        # 存在性只看「有没有这个键」。以前把空数组/空串/null 也算不存在，
        # 导致 ?(@.tags) 漏掉 tags: [] 的记录，跟语法说明对不上。
        return (not found) if negated else found
    _, keys, op, right, negated = cond
    found, left = _attr(node, keys)
    if not found:
        return False if not negated else True
    hit = _compare(left, op, right)
    return (not hit) if negated else hit


def find(obj: object, expr: str, limit: int = DEFAULT_LIMIT) -> tuple[list[Match], bool]:
    """
    执行查询，返回 (命中, 是否因超过 limit 被截断)。
    limit <= 0 表示不限数量（大结果集慎用）。
    """
    steps = tokenize(expr)
    current: list[tuple[str, object]] = [("$", obj)]
    for step in steps:
        kind = step[0]
        nxt: list[tuple[str, object]] = []
        if kind == "key":
            for path, node in current:
                if isinstance(node, dict) and step[1] in node:
                    nxt.append((path + format_key(step[1]), node[step[1]]))
        elif kind == "keys":
            for path, node in current:
                if isinstance(node, dict):
                    for key in step[1]:
                        if key in node:
                            nxt.append((path + format_key(key), node[key]))
        elif kind == "index":
            for path, node in current:
                if isinstance(node, list) and -len(node) <= step[1] < len(node):
                    idx = step[1] if step[1] >= 0 else len(node) + step[1]
                    nxt.append((path + format_index(idx), node[idx]))
        elif kind == "slice":
            for path, node in current:
                if isinstance(node, list):
                    start, stop, stride = step[1], step[2], step[3] or 1
                    for idx in range(*slice(start, stop, stride).indices(len(node))):
                        nxt.append((path + format_index(idx), node[idx]))
        elif kind == "wild":
            for path, node in current:
                if isinstance(node, dict):
                    for key, value in node.items():
                        nxt.append((path + format_key(key), value))
                elif isinstance(node, list):
                    for idx, value in enumerate(node):
                        nxt.append((path + format_index(idx), value))
        elif kind == "recurse_key":
            target = step[1]
            for path, node in current:
                for sub_path, sub in _walk(node, path):
                    if isinstance(sub, dict) and target in sub:
                        nxt.append((sub_path + format_key(target), sub[target]))
        elif kind == "recurse_all":
            for path, node in current:
                for sub_path, sub in _walk(node, path):
                    if sub_path != path:
                        nxt.append((sub_path, sub))
        elif kind == "filter":
            for path, node in current:
                if isinstance(node, list):
                    for idx, item in enumerate(node):
                        if _match_filter(item, step[1]):
                            nxt.append((path + format_index(idx), item))
                elif isinstance(node, dict) and _match_filter(node, step[1]):
                    nxt.append((path, node))
        else:  # pragma: no cover - 解析器不会产出其它类型
            raise PathSyntaxError(f"未实现的步骤：{kind}")
        current = nxt
        if limit and len(current) > limit:
            return [Match(p, v) for p, v in current[:limit]], True
        if not current:
            break
    matches = [Match(p, v) for p, v in current]
    return matches, False


def values(obj: object, expr: str, limit: int = DEFAULT_LIMIT) -> tuple[list, bool]:
    """只要值，不要路径。"""
    matches, truncated = find(obj, expr, limit)
    return [m.value for m in matches], truncated


def looks_like_path(expr: str) -> bool:
    """粗略判断是不是查询语句，用于界面提示「你可能想用查询」。"""
    return (expr or "").strip().startswith(("$", "."))
