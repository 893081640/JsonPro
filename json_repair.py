# -*- coding: utf-8 -*-
"""
诊断式 JSON 修复
=========================================================
与「宽松解析」不同，这里先定位问题（行、列、类型），再逐项修复，
最后返回修好的文本 + 问题清单，供界面标红并逐条跳转。

支持：注释、单引号、尾逗号、裸键、括号缺失/多余/不匹配、
      BOM 与零宽字符、双重编码（外层是字符串）。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass

from json_beautifier import (MAX_DEPTH, ParseFailure, ParseInfo, clean_text, dumps_json,
                             find_duplicate_keys, parse_indent, parse_jsonl, parse_lenient,
                             sanitize_surrogates, summarize, transform_obj)


@dataclass
class Issue:
    line: int
    col: int
    kind: str
    message: str
    action: str
    fixed: bool = True

    def as_dict(self) -> dict:
        return {"line": self.line, "col": self.col, "kind": self.kind,
                "message": self.message, "action": self.action, "fixed": self.fixed}


def _line_col(text: str, index: int) -> tuple[int, int]:
    index = max(0, min(index, len(text)))
    line = text.count("\n", 0, index) + 1
    newline = text.rfind("\n", 0, index)
    return line, index - (newline + 1) + 1


def _mask(text: str):
    """
    标记「代码区」：字符串内部、注释内部都不是代码。
    返回 (mask, comments, singles)，comments=[(start,end)]，
    singles=[(start, end, closed)]，end 为右开区间（未闭合时等于文本长度）。
    """
    n = len(text)
    mask = [True] * n
    comments: list[tuple[int, int]] = []
    singles: list[tuple[int, int, bool]] = []
    i = 0
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            escape = False
            while j < n:
                c = text[j]
                if escape:
                    escape = False
                elif c == "\\":
                    escape = True
                elif c == '"':
                    break
                j += 1
            for k in range(i, min(j + 1, n)):
                mask[k] = False
            i = j + 1
            continue
        if ch == "'":
            j = i + 1
            escape = False
            while j < n:
                c = text[j]
                if escape:
                    escape = False
                elif c == "\\":
                    escape = True
                elif c == "'":
                    break
                j += 1
            closed = j < n and text[j] == "'"
            end = j + 1 if closed else n      # 右开区间：未闭合时一直覆盖到文本末尾
            singles.append((i, end, closed))
            for k in range(i, end):
                mask[k] = False
            i = j + 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            if j == -1:
                j = n
            comments.append((i, j))
            for k in range(i, j):
                mask[k] = False
            i = j
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            j = n if end == -1 else end + 2
            comments.append((i, j))
            for k in range(i, j):
                mask[k] = False
            i = j
            continue
        i += 1
    return mask, comments, singles


def _find_trailing_commas(text: str, mask) -> list[int]:
    hits = []
    n = len(text)
    for i, ch in enumerate(text):
        if ch != "," or not mask[i]:
            continue
        j = i + 1
        while j < n and text[j] in " \t\r\n":
            j += 1
        if j < n and text[j] in "}]" and mask[j]:
            hits.append(i)
    return hits


def _find_bare_keys(text: str, mask) -> list[tuple[int, int, str]]:
    hits = []
    n = len(text)
    for i, ch in enumerate(text):
        if ch not in "{," or not mask[i]:
            continue
        j = i + 1
        while j < n and text[j] in " \t\r\n":
            j += 1
        if j >= n or not (text[j].isalpha() or text[j] in "_$"):
            continue
        k = j
        while k < n and (text[k].isalnum() or text[k] in "_$"):
            k += 1
        m = k
        while m < n and text[m] in " \t":
            m += 1
        if m < n and text[m] == ":" and mask[j] and text[j:k].isascii():
            hits.append((j, k, text[j:k]))
    return hits


def _scan_brackets(text: str, mask):
    stack: list[tuple[str, int]] = []
    mismatches: list[tuple[int, str, str]] = []   # (位置, 实际字符, 期望字符)
    extras: list[int] = []
    for i, ch in enumerate(text):
        if not mask[i]:
            continue
        if ch in "{[":
            stack.append((ch, i))
        elif ch in "}]":
            if not stack:
                extras.append(i)
                continue
            top, _pos = stack[-1]
            want = "}" if top == "{" else "]"
            stack.pop()
            if ch != want:
                mismatches.append((i, ch, want))
    return stack, mismatches, extras


def _apply_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    for index, length, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:index] + repl + text[index + length:]
    return text


def _single_to_double(text: str, start: int, end: int, closed: bool) -> str:
    """
    把 '...' 换成 "..."，end 为右开区间（未闭合时等于文本长度，一个字符都不丢）。
    顺带处理转义：\\' → '、\\" → \\"、裸 " → \\"、孤立反斜杠 → \\\\。
    """
    inner = text[start + 1:end - 1] if closed else text[start + 1:end]
    out: list[str] = []
    i = 0
    while i < len(inner):
        ch = inner[i]
        if ch == "\\" and i + 1 < len(inner):
            nxt = inner[i + 1]
            if nxt == "'":
                out.append("'")
            elif nxt == '"':
                out.append('\\"')
            else:
                out.append(ch)
                out.append(nxt)
            i += 2
            continue
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        else:
            out.append(ch)
        i += 1
    return '"' + "".join(out) + '"'


def _repair_layer(text: str, base_line: int = 1) -> tuple[object | None, list[Issue], dict | None]:
    """对单层文本做诊断 + 修复；失败时返回错误信息。"""
    issues: list[Issue] = []
    mask, comments, singles = _mask(text)
    trailing = _find_trailing_commas(text, mask)
    bare = _find_bare_keys(text, mask)
    stack, mismatches, extras = _scan_brackets(text, mask)

    for start, end in comments:
        line, col = _line_col(text, start)
        issues.append(Issue(line, col, "注释", "JSON 里不允许注释", "删除注释", True))
    for start, end, _closed in singles:
        line, col = _line_col(text, start)
        issues.append(Issue(line, col, "引号", "用了单引号，JSON 只认双引号", "改成双引号", True))
    for index in trailing:
        line, col = _line_col(text, index)
        issues.append(Issue(line, col, "尾逗号", "对象/数组最后多了一个逗号", "删除逗号", True))
    for start, _end, key in bare:
        line, col = _line_col(text, start)
        issues.append(Issue(line, col, "裸键", f"键 {key} 少了双引号", "给键补引号", True))
    for index, actual, want in mismatches:
        line, col = _line_col(text, index)
        issues.append(Issue(line, col, "括号不匹配",
                            f"这里的 {actual} 与前面的括号对不上", f"改成 {want}", True))
    for index in extras:
        line, col = _line_col(text, index)
        issues.append(Issue(line, col, "多余括号", "多了一个没有配对的右括号", "删除该括号", True))
    for ch, pos in stack:
        line, col = _line_col(text, pos)
        want = "}" if ch == "{" else "]"
        issues.append(Issue(line, col, "缺少括号", f"这里的 {ch} 没有闭合", f"在结尾补 {want}", True))

    if not issues:
        try:
            return json.loads(text), issues, None
        except json.JSONDecodeError as exc:
            line = base_line + exc.lineno - 1
            issues.append(Issue(line, exc.colno, "语法错误", _short_msg(exc.msg),
                                "无法自动修复，需要手工改", False))
            return None, issues, {"line": line, "col": exc.colno,
                                  "message": f"第 {line} 行第 {exc.colno} 列：{exc.msg}"}
        except RecursionError:
            issues.append(Issue(base_line, 1, "嵌套过深",
                                "JSON 嵌套层级过深（超过约 1000 层），无法诊断",
                                "需先精简数据", False))
            return None, issues, {"line": base_line, "col": 1,
                                  "message": "JSON 嵌套层级过深（超过约 1000 层），无法诊断"}

    # 逐项应用修复
    edits: list[tuple[int, int, str]] = []
    for start, end in comments:
        edits.append((start, end - start, ""))
    for start, end, closed in singles:
        edits.append((start, end - start, _single_to_double(text, start, end, closed)))
    for index, actual, want in mismatches:
        edits.append((index, 1, want))
    for index in extras:
        edits.append((index, 1, ""))
    for index in trailing:
        edits.append((index, 1, ""))
    for start, end, key in bare:
        edits.append((start, end - start, f'"{key}"'))

    work = _apply_edits(text, edits)

    # 补齐缺失的右括号
    closers = "".join("]" if ch == "[" else "}" for ch, _ in reversed(stack))
    if closers:
        work = work.rstrip() + closers

    # 补括号后可能又暴露新的尾逗号 / 裸键，再清一次
    mask2, _comments2, _singles2 = _mask(work)
    trailing2 = _find_trailing_commas(work, mask2)
    bare2 = _find_bare_keys(work, mask2)
    if trailing2:
        work = _apply_edits(work, [(i, 1, "") for i in trailing2])
    if bare2:
        work = _apply_edits(work, [(s, e - s, f'"{k}"') for s, e, k in bare2])

    try:
        return json.loads(work), issues, None
    except json.JSONDecodeError as exc:
        # 结构修复没救回来，交给宽松解析兜底
        try:
            obj, _info = parse_lenient(work, repair=True, unwrap=False)
            issues.append(Issue(base_line, 1, "其它", "还有其它格式问题，已用宽松解析修复",
                                "已自动处理", True))
            return obj, issues, None
        except ParseFailure:
            line = base_line + exc.lineno - 1
            issues.append(Issue(line, exc.colno, "语法错误", _short_msg(exc.msg),
                                "无法自动修复，需要手工改", False))
            return None, issues, {"line": line, "col": exc.colno,
                                  "message": f"第 {line} 行第 {exc.colno} 列：{exc.msg}"}
    except RecursionError:
        issues.append(Issue(base_line, 1, "嵌套过深",
                            "JSON 嵌套层级过深（超过约 1000 层），无法修复",
                            "需先精简数据", False))
        return None, issues, {"line": base_line, "col": 1,
                              "message": "JSON 嵌套层级过深（超过约 1000 层），无法修复"}


def _short_msg(msg: str) -> str:
    table = {
        "Expecting property name enclosed in double quotes": "这里需要一个带双引号的键",
        "Expecting ':' delimiter": "键后面缺少冒号",
        "Expecting ',' delimiter": "少了逗号，或多了内容",
        "Expecting value": "这里缺少值",
        "Unterminated string starting at": "字符串没有闭合",
        "Extra data": "JSON 结束后还有多余内容",
        "Invalid control character": "字符串里有未转义的控制字符",
    }
    for key, value in table.items():
        if key in msg:
            return value
    return msg


def diagnose_and_repair(text: str, *, indent: str = "4", sort_keys: bool = False,
                        hide_empty: bool = False, keep_fields: list[str] | None = None,
                        max_layers: int = 6) -> dict:
    """诊断 + 修复 + 格式化，返回 {ok, text, obj, issues, error, stats, elapsed,...}"""
    t0 = time.perf_counter()
    issues: list[Issue] = []

    if isinstance(text, str) and any(ch in text for ch in ("\ufeff", "\u200b", "\u00a0")):
        issues.append(Issue(1, 1, "不可见字符", "开头有 BOM / 零宽字符 / 不换行空格", "清理不可见字符", True))

    raw = clean_text(text)
    if not raw:
        return {"ok": False, "text": "", "obj": None, "issues": issues, "layers": 0,
                "error": {"line": 1, "col": 1, "message": "内容为空"},
                "stats": {}, "elapsed": 0, "size": 0, "src_size": 0,
                "hidden": 0, "removed": 0}

    layers = 0
    obj = None
    error = None
    before = len(issues)
    while layers < max_layers:
        obj, layer_issues, error = _repair_layer(raw, base_line=1)
        issues.extend(layer_issues)
        if error:
            break
        # 双重编码：外层是字符串，里面才是 JSON
        if isinstance(obj, str):
            inner = obj.strip()
            if inner[:1] in "{[" and inner[-1:] in "}]":
                issues.append(Issue(1, 1, "双重编码",
                                    f"第 {layers + 1} 层是字符串，里面才是 JSON",
                                    "剥掉外层字符串并反转义", True))
                raw = clean_text(inner)
                layers += 1
                continue
        break

    # NDJSON / JSONL：整段不是单个 JSON，但每行都是
    if error is not None:
        try:
            jsonl = parse_jsonl(raw)
        except RecursionError:
            jsonl = None
        if jsonl is not None:
            values, count = jsonl
            del issues[before:]
            issues.append(Issue(1, 1, "NDJSON",
                                f"整段是 {count} 行的 NDJSON，每行一个 JSON",
                                "按行解析并合并成数组", True))
            obj, error = values, None

    info = ParseInfo(layers=layers, root_type=type(obj).__name__)
    info.duplicates = find_duplicate_keys(raw)
    if error is None:
        obj, bad_chars, depth = sanitize_surrogates(obj)
        if depth > MAX_DEPTH:
            issues.append(Issue(1, 1, "嵌套过深",
                                f"JSON 嵌套超过 {MAX_DEPTH} 层，超出处理上限",
                                "需先精简数据", False))
            error = {"line": 1, "col": 1,
                     "message": f"JSON 嵌套超过 {MAX_DEPTH} 层，超出处理上限"}
        elif bad_chars:
            issues.append(Issue(1, 1, "非法字符",
                                f"{bad_chars} 个孤立代理字符（如 \\ud800）无法编码为 UTF-8",
                                "替换为 �", True))
    if error is not None:
        return {"ok": False, "text": "", "obj": None, "issues": issues, "layers": layers,
                "error": error, "stats": {}, "elapsed": (time.perf_counter() - t0) * 1000,
                "size": 0, "src_size": len(text.encode("utf-8", "replace")), "hidden": 0,
                "removed": 0}

    hidden = 0
    if hide_empty or keep_fields is not None:
        obj, hidden = transform_obj(obj, hide_empty=hide_empty, keep_fields=keep_fields)

    out_box: dict = {}
    out = dumps_json(obj, indent=parse_indent(indent), sort_keys=sort_keys, stats=out_box)
    if out_box.get("nonfinite"):
        issues.append(Issue(1, 1, "数值超范围",
                            f"{out_box['nonfinite']} 个数字超出双精度范围（如 1e400）",
                            "写成 null，需要原值请改成字符串", True))
        obj = out_box.get("clean_obj", obj)
    stats = summarize(obj)
    return {"ok": True, "text": out, "obj": obj, "issues": issues, "layers": layers,
            "error": None, "info": info, "stats": stats,
            "elapsed": (time.perf_counter() - t0) * 1000,
            "size": len(out.encode("utf-8")), "src_size": len(text.encode("utf-8")),
            "hidden": hidden, "removed": 0}
