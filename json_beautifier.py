# -*- coding: utf-8 -*-
"""
JsonPro · 核心引擎
================================================
解析 / 修复 / 变换 / 导出 / 命令行批处理。界面在 json_beautifier_fluent.py，
全部计算在本机完成，不联网、不上传。

本模块可单独 import：parse_lenient、dumps_json、dedup_records、transform_obj、
summarize、export_csv，均不依赖任何 GUI 库。

核心能力
  1. 美化 / 压缩：缩进 2·4·8 或 Tab，中文不转义，保留原始键顺序
  2. 后台线程解析：大文件不再卡界面，解析期间有进度条与按钮保护
  3. 宽松解析：自动剥掉「外层是 JSON 字符串」的双重编码
  4. 容错修复：补齐缺失的括号、删尾逗号、给裸键补引号
  5. 主键去重：可按 id / eventCode 等字段判重，支持保留首条或末条
  6. 字段筛选：隐藏 null/空串字段、自由勾选保留字段，宽表一键瘦身
  7. 结构统计：记录条数、字段数、重复记录（按当前去重规则计算）
  8. 导出 CSV：按筛选后的字段导出，UTF-8-SIG，Excel 直接打开
  9. 语法高亮、Ctrl+F 查找并逐个跳转、明暗双主题
 10. 出错定位：解析失败时左侧自动滚到出错行并标红
 11. 支持拖入文件、剪贴板粘贴、命令行批处理

命令行
  python json_beautifier.py 输入.json -o 输出.json --indent 4
  python json_beautifier.py 目录/*.json -o 输出目录 --dedup --dedup-key id --hide-empty --csv
"""

import argparse
import csv
import glob
import io
import json
import os
import re
import sys
import traceback
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 常量

APP_NAME = "JsonPro"
APP_VERSION = "5.0.4"
APP_TITLE = f"{APP_NAME} v{APP_VERSION}"
INDENT_CHOICES = ("2", "4", "8", "Tab")
# 超过这么多条记录就不逐条编码判重了（5 万条约 0.2 秒），界面显示「—」
DUP_SCAN_LIMIT = 50_000
SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "JsonBeautifier")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")

# Python 3.11 起默认拒绝转换超过 4300 位的整数，合法 JSON 里的大数（雪花 ID 拼接、
# 高精度小数）会被判成「解析失败」并抛出 set_int_max_str_digits 这种内部错误。
# 放到 10 万位：足够容纳真实数据，仍挡得住明显的超长攻击串。
if hasattr(sys, "set_int_max_str_digits"):
    try:
        sys.set_int_max_str_digits(100_000)
    except (ValueError, AttributeError):      # pragma: no cover - 老解释器/被禁用
        pass

# ---------------------------------------------------------------- 文本清洗与修复

def clean_text(text: str) -> str:
    """去掉 BOM、零宽字符、不换行空格，统一换行符并裁剪首尾空白。"""
    if not isinstance(text, str):
        return text
    text = text.replace("\ufeff", "").replace("\u200b", "")
    text = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()


def remove_trailing_commas(text: str) -> tuple[str, bool]:
    """删除对象/数组末尾多余的逗号：{"a":1,} → {"a":1}。"""
    new = re.sub(r",(\s*[}\]])", r"\1", text)
    return new, new != text


def quote_bare_keys(text: str) -> tuple[str, bool]:
    """给未加引号的键补双引号：{a:1} → {"a":1}，只在 { [ , 之后匹配，减少误伤。"""
    pattern = re.compile(r'([{\[,]\s*)([A-Za-z_][A-Za-z0-9_\-]{0,80})(\s*:)')
    new = pattern.sub(r'\1"\2"\3', text)
    return new, new != text


def scan_brackets(text: str) -> tuple[list[str], bool]:
    """扫描括号栈，自动跳过字符串与转义符；返回 (待闭合栈, 是否停在字符串内)。"""
    stack: list[str] = []
    in_str = False
    escaped = False
    for ch in text:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]" and stack and stack[-1] == ch:
            stack.pop()
    return stack, in_str


def balance_brackets(text: str) -> tuple[str, bool]:
    """按扫描结果在末尾补齐缺失的闭合符号（先补字符串引号，再补括号）。"""
    stack, in_str = scan_brackets(text)
    if not stack and not in_str:
        return text, False
    tail = ('"' if in_str else "") + "".join(reversed(stack))
    return text + tail, True


# ---------------------------------------------------------------- 重复键检测

class _DupDict(dict):
    """解析时顺手记下同一层里重复出现的键。"""
    __slots__ = ("dups",)


def _path_join(path: str, key: str) -> str:
    """键名是合法标识符时用 .key，否则用 ["带空格的名"]，与查询栏语法保持一致。"""
    if key and (key[0].isalpha() or key[0] == "_") and all(
            c.isalnum() or c in "_-" for c in key):
        return f"{path}.{key}"
    return f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def _walk_dups(node, out: list, limit: int, wanted: set[int]) -> None:
    """
    只走到「确实有重复键」的那些字典，路径也在命中处才拼。

    以前每个节点都拼一次 a.b[0] 字符串，15 MB / 20 万条要 1.7 秒，
    而其中绝大多数文件根本没有重复键——纯属白跑。现在解析时用 hook 记下
    哪些字典有重复（wanted 是它们的 id），无重复直接返回；有重复也只遍历
    到找齐为止。深度优先顺序与旧实现一致，报告里第一条仍是最靠前的那个。
    """
    stack = [(node, ())]
    while stack:
        current, path = stack.pop()
        if isinstance(current, _DupDict):
            dups = current.dups
            if dups and id(current) in wanted:
                wanted.discard(id(current))
                for key, count in dups.items():
                    out.append((_format_dup_path(path), key, count))
                    if len(out) >= limit:
                        return
                if not wanted:              # 全部命中都已定位，不用再往下翻
                    return
        if isinstance(current, dict):
            stack.extend((value, path + (key,))
                         for key, value in reversed(list(current.items())))
        elif isinstance(current, list):
            stack.extend((value, path + (index,))
                         for index, value in reversed(list(enumerate(current))))


def _format_dup_path(path: tuple) -> str:
    """内部路径元组 → 查询栏可用的 $.data[0].key（只在命中处调用）。"""
    out = "$"
    for part in path:
        out = f"{out}[{part}]" if isinstance(part, int) else _path_join(out, str(part))
    return out


def find_duplicate_keys(text: str, limit: int = 50) -> list[tuple[str, str, int]]:
    """
    找出同一个对象内重复出现的键。

    JSON 规范允许重复键，但绝大多数解析器（含本工具）都是后者覆盖前者，
    所以数据会静默变少一半。只在文本本身能被标准 json 解析时有效——
    需要修复的脏数据先交给修复流程，避免在错误文本上误报。
    返回 [(JSONPath, 键名, 出现次数)]。
    """
    text = (text or "").strip()
    if not text:
        return []
    hits: list[_DupDict] = []

    def hook(pairs):
        d = _DupDict()
        d.dups = {}
        for key, value in pairs:
            if key in d:
                d.dups[key] = d.dups.get(key, 1) + 1
            d[key] = value
        if d.dups:                          # 解析时就收集，省掉一次全树遍历
            hits.append(d)
        return d

    try:
        obj = json.loads(text, object_pairs_hook=hook)
    except (json.JSONDecodeError, RecursionError, ValueError):
        return []
    if not hits:
        return []
    out: list[tuple[str, str, int]] = []
    _walk_dups(obj, out, limit, {id(d) for d in hits})
    return out


# ---------------------------------------------------------------- 解析引擎

@dataclass
class ParseInfo:
    """解析过程记录，用于界面提示做过哪些修复。"""
    layers: int = 0
    repairs: list[str] = field(default_factory=list)
    root_type: str = ""
    duplicates: list = field(default_factory=list)     # [(路径, 键名)]


class ParseFailure(Exception):
    """所有修复手段都失败时抛出；带行列号，便于界面定位到出错位置。"""

    def __init__(self, message: str, lineno: int | None = None, colno: int | None = None):
        super().__init__(message)
        self.lineno = lineno
        self.colno = colno


_LINE_FAILED = object()


def _loads_line(text: str, repair: bool) -> object:
    """解析 NDJSON 的单行：失败时尝试去尾逗号、补裸键，返回 _LINE_FAILED 表示救不回来。"""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        if not repair:
            return _LINE_FAILED

    work, changed_a = remove_trailing_commas(text)
    work, changed_b = quote_bare_keys(work)
    candidates = [work]
    trimmed = work.rstrip()
    if trimmed.endswith(","):
        candidates.append(trimmed[:-1].rstrip())
    if not (changed_a or changed_b) and len(candidates) == 1:
        return _LINE_FAILED
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return _LINE_FAILED


def parse_jsonl(raw: str, repair: bool = True) -> tuple[list, int] | None:
    """
    按 NDJSON / JSONL 读取：每行一个独立 JSON，要求至少 2 行且每行都能解析。
    任何一行失败都返回 None，交回原有报错逻辑，避免把坏文件猜成好文件。
    """
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(lines) < 2:
        return None

    values: list = []
    for line in lines:
        value = _loads_line(line.strip(), repair)
        if value is _LINE_FAILED:
            return None
        values.append(value)
    return values, len(values)


def parse_lenient(text: str, repair: bool = True, unwrap: bool = True) -> tuple[object, ParseInfo]:
    """宽松解析：单层内做三种修复，外层若是 JSON 字符串则反复剥壳（最多 6 层）；
    整段不是单个 JSON 但每行都是，则按 NDJSON / JSONL 合并成数组。"""
    info = ParseInfo()
    # 清洗时悄悄改掉的字符要说一声，否则用户以为文件本来就这么干净
    clean_notes: list[str] = []
    for ch, note in (("\ufeff", "已去除 BOM"),
                     ("\u200b", "已去除零宽字符"),
                     ("\u00a0", "不换行空格已换成普通空格")):
        if ch in text:
            clean_notes.append(note)
    raw = clean_text(text)
    if not raw:
        raise ParseFailure("内容为空，请先粘贴或打开 JSON")

    failure: ParseFailure | None = None
    for _ in range(6):
        try:
            obj, info = _parse_with_repair(raw, repair, info)
        except ParseFailure as exc:
            failure = exc
            break
        except RecursionError:
            # 1000 层以上的嵌套会把递归解释器打穿，这时候报语法错误是误导
            raise ParseFailure(DEPTH_LIMIT_MSG) from None
        if unwrap and isinstance(obj, str):
            inner = clean_text(obj)
            if inner[:1] in "{[" and inner[-1:] in "}]":
                raw = inner
                info.layers += 1
                continue
        info.root_type = type(obj).__name__
        obj, bad, depth = sanitize_surrogates(obj)
        if depth > MAX_DEPTH:
            raise ParseFailure(DEPTH_LIMIT_MSG)
        if bad:
            info.repairs.append(f"{bad} 处孤立代理字符（如 \\ud800）已替换为 �")
        if info.layers:
            clean_notes.append(f"已剥掉 {info.layers} 层 JSON 字符串外壳")
        if clean_notes:
            info.repairs[:0] = clean_notes
        info.duplicates = find_duplicate_keys(raw)
        return obj, info

    try:
        jsonl = parse_jsonl(raw, repair=repair)
    except RecursionError:
        raise ParseFailure(DEPTH_LIMIT_MSG) from None
    if jsonl is not None:
        values, count = jsonl
        values, bad, depth = sanitize_surrogates(values)
        if depth > MAX_DEPTH:
            raise ParseFailure(DEPTH_LIMIT_MSG)
        info.repairs.append(f"按 NDJSON 读取：{count} 行，已合并成一个数组")
        if bad:
            info.repairs.append(f"{bad} 处孤立代理字符（如 \\ud800）已替换为 �")
        info.root_type = "list"
        if clean_notes:
            info.repairs[:0] = clean_notes
        dups: list[tuple[str, str, int]] = []
        for index, line in enumerate((l.strip() for l in raw.splitlines() if l.strip()), 1):
            dups.extend((f"第 {index} 行 · {path}", key, count)
                        for path, key, count in find_duplicate_keys(line, limit=20))
            if len(dups) >= 50:
                break
        info.duplicates = dups[:50]
        return values, info
    if failure is not None:
        raise failure
    raise ParseFailure("JSON 字符串嵌套过深，已停止剥壳")


def _parse_with_repair(raw: str, repair: bool, info: ParseInfo) -> tuple[object, ParseInfo]:
    """对单层文本做解析；失败后按「尾逗号 → 裸键 → 补括号 → 叠加」顺序尝试。

    修成功的每一步都记进 info.repairs：只写在失败分支里的话，
    {a:1,} 这种两处问题的输入只会报「补了引号」，用户看不到尾逗号也被改了。
    """
    try:
        return json.loads(raw), info
    except json.JSONDecodeError as exc:
        if not repair:
            raise ParseFailure(_format_json_error(exc), exc.lineno, exc.colno) from exc
        original_error = exc

    pending: list[str] = []
    work, changed = remove_trailing_commas(raw)
    if changed:
        pending.append("已删除多余的尾逗号")
        try:
            obj = json.loads(work)
        except json.JSONDecodeError:
            pass
        else:
            info.repairs.extend(pending)
            return obj, info

    work2, changed2 = quote_bare_keys(work)
    if changed2:
        pending.append("已给未加引号的键补上双引号")
        try:
            obj = json.loads(work2)
        except json.JSONDecodeError:
            pass
        else:
            info.repairs.extend(pending)
            return obj, info

    work3, changed3 = balance_brackets(work)
    if changed3:
        pending.append(f"原文缺少 {len(work3) - len(work)} 个结尾符号，已自动补齐")
        try:
            obj = json.loads(work3)
        except json.JSONDecodeError:
            pass
        else:
            info.repairs.extend(pending)
            return obj, info

    work4, _ = balance_brackets(work2)
    try:
        obj = json.loads(work4)
    except json.JSONDecodeError:
        pass
    else:
        pending.append("已叠加多种修复后解析成功")
        info.repairs.extend(pending)
        return obj, info

    raise ParseFailure(_format_json_error(original_error),
                       original_error.lineno, original_error.colno) from original_error


def _format_json_error(exc: json.JSONDecodeError) -> str:
    """把报错翻译成「行:列 + 原因」，并在 120 字符内截取原文片段。"""
    snippet = (exc.doc or "")[:120].replace("\n", " ")
    return f"JSON 语法错误：第 {exc.lineno} 行第 {exc.colno} 列 —— {exc.msg}\n片段：{snippet}"


# ---------------------------------------------------------------- 输出与统计

_INF = float("inf")
_NINF = float("-inf")

# JSON 里的 "\ud800" 这种孤立代理字符是合法转义，但 UTF-8 编不出来，
# 一路带到写文件 / 打印 / 转 XML 时才会炸，所以解析完就地换掉。
_SURROGATE_RE = re.compile("[\ud800-\udfff]")

# 递归实现（json.dumps / diff / 树）在 1000 层左右就会栈溢出；
# 留出余量，超过这个深度直接给一句人话，而不是抛 RecursionError。
MAX_DEPTH = 900
DEPTH_LIMIT_MSG = (f"JSON 嵌套层级过深（超过 {MAX_DEPTH} 层），超出处理上限；"
                   "请先确认数据是否被异常嵌套")

def sanitize_surrogates(obj: object) -> tuple[object, int, int]:
    """替换孤立代理字符，并顺带量出最大嵌套深度。

    返回 (新对象, 替换个数, 最大深度)。迭代实现，输入再深也不会自己先栈溢出。
    """
    total = 0
    depth_max = 0
    root = obj
    stack: list[tuple[object | None, object | None, object, int]] = [(None, None, obj, 1)]
    while stack:
        parent, key, node, depth = stack.pop()
        depth_max = max(depth_max, depth)
        if isinstance(node, str):
            hits = _SURROGATE_RE.findall(node)
            if hits:
                fixed = _SURROGATE_RE.sub("\ufffd", node)
                total += len(hits)
                if parent is None:
                    root = fixed
                else:
                    parent[key] = fixed            # type: ignore[index]
        elif isinstance(node, list):
            for index, value in enumerate(node):
                stack.append((node, index, value, depth + 1))
        elif isinstance(node, dict):
            for old_key in list(node.keys()):
                value = node[old_key]
                new_key = old_key
                if isinstance(old_key, str) and _SURROGATE_RE.search(old_key):
                    hits = _SURROGATE_RE.findall(old_key)
                    new_key = _SURROGATE_RE.sub("\ufffd", old_key)
                    total += len(hits)
                    node[new_key] = value
                    del node[old_key]
                stack.append((node, new_key, value, depth + 1))
    return root, total, depth_max



def _replace_nonfinite(obj: object) -> tuple[object, int]:
    """
    把 inf / -inf / nan 换成 None，返回 (新对象, 替换个数)。

    JSON 没有这几个字面量：1e400 这类超范围数字解析后就是 inf，
    直接 dumps 会写出 Infinity，浏览器和别的语言都读不了。
    """
    if isinstance(obj, float):
        if obj != obj or obj == _INF or obj == _NINF:
            return None, 1
        return obj, 0
    if isinstance(obj, dict):
        out: dict = {}
        fixed = 0
        for key, value in obj.items():
            new_value, count = _replace_nonfinite(value)
            out[key] = new_value
            fixed += count
        return out, fixed
    if isinstance(obj, list):
        out_list: list = []
        fixed = 0
        for value in obj:
            new_value, count = _replace_nonfinite(value)
            out_list.append(new_value)
            fixed += count
        return out_list, fixed
    return obj, 0


def dumps_json(obj: object, indent: int | str | None = 4, sort_keys: bool = False,
               stats: dict | None = None) -> str:
    """
    序列化：中文不转义，缩进可为 2/4/8/Tab，None 表示压缩成单行。

    正常数据走一次 dumps；只有出现 inf/nan 时才复制一遍树做净化，
    净化个数写进 stats["nonfinite"]，供界面和命令行提示。
    """
    kwargs = {"ensure_ascii": False, "sort_keys": sort_keys, "allow_nan": False}
    if indent is None:
        kwargs["separators"] = (",", ":")
    else:
        kwargs["indent"] = indent
    try:
        return json.dumps(obj, **kwargs)
    except ValueError:
        clean, fixed = _replace_nonfinite(obj)
        if stats is not None:
            stats["nonfinite"] = fixed
            # 把净化后的树一并带出去：文本已经是 null 了，树形视图 / 导出
            # 若还拿着原对象，会显示 inf，和右侧对不上
            stats["clean_obj"] = clean
        return json.dumps(clean, **kwargs)


def parse_indent(value: str) -> int | str:
    """界面缩进选项 → json.dumps 参数。"""
    return "\t" if str(value) == "Tab" else int(value)


def _find_record_list(obj: object) -> tuple[list | None, tuple[str, ...]]:
    """
    找出最像「记录集」的数组：优先常见键名，其次取最大的对象数组；
    向下钻 2 层，兼容 {"ifResultInfo": {"data": [...]}} 这类包裹。

    路径以「键的元组」返回，不用 a.b.c 字符串：键名本身带点（{"user.name": …}）
    时，拼成字符串再按点拆开会把路径拆错，回写时必然 KeyError。
    """
    preferred = ("data", "rows", "list", "items", "records", "result", "results")
    if isinstance(obj, list):
        return obj, ()

    candidates: list[tuple[int, int, tuple[str, ...], list]] = []

    def walk(node: object, path: tuple[str, ...], depth: int) -> None:
        if not isinstance(node, dict) or depth < 0:
            return
        for key, value in node.items():
            if isinstance(value, list) and any(isinstance(x, dict) for x in value):
                score = 2 if key.lower() in preferred else 1
                candidates.append((score, len(value), path + (key,), value))
            elif isinstance(value, dict):
                walk(value, path + (key,), depth - 1)

    walk(obj, (), 2)
    if not candidates:
        return None, ()
    best = max(candidates, key=lambda item: (item[0], item[1]))
    return best[3], best[2]


def _path_label(path: tuple[str, ...]) -> str:
    """路径元组 → 给人看的 a.b.c；键名自带点时切成 $['a.b'] 形式，避免和层级混淆。"""
    if not path:
        return ""
    if all("." not in key for key in path):
        return ".".join(path)
    out = "$"
    for key in path:
        if "." not in key:
            out += "." + key
        elif "'" in key:
            out += f'["{key}"]'
        else:
            out += f"['{key}']"
    return out


def _copy_along_path(obj: object, path: tuple[str, ...]) -> object:
    """
    只复制路径沿途的字典，其余分支沿用原对象（后续只读）。
    替代 deepcopy：2 万条记录时 107 ms → 0.1 ms 量级。
    """
    if not path or not isinstance(obj, dict):
        return obj
    root = dict(obj)
    node = root
    for key in path[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            return root
        child = dict(child)
        node[key] = child
        node = child
    return root


def _set_by_path(obj: object, path: tuple[str, ...], value: object) -> object:
    """按路径回写，用于去重/字段处理后替换原数组。"""
    if not path:
        return value
    node = obj
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return obj


def collect_fields(records: list) -> list[str]:
    """按出现顺序收集记录集里出现过的全部键（并集）。"""
    fields: list[str] = []
    seen: set[str] = set()
    for item in records:
        if isinstance(item, dict):
            for key in item.keys():
                if key not in seen:
                    seen.add(key)
                    fields.append(key)
    return fields


def summarize(obj: object, keys: list[str] | None = None, count_dups: bool = True) -> dict:
    """
    结构摘要：记录条数、字段数、重复条数、重复 id。
    count_dups=False 时跳过逐条序列化（去重后必然为 0）；
    记录数超过 DUP_SCAN_LIMIT 时同样跳过，dups 返回 None，界面显示「—」。
    返回字典，界面用它渲染统计卡片，命令行用它打印一行。
    """
    records, path_keys = _find_record_list(obj)
    if records is None:
        if isinstance(obj, dict):
            return {"path": "", "count": 0, "fields": len(obj), "dups": 0, "ids": [],
                    "label": f"对象 · {len(obj)} 个顶层键"}
        if isinstance(obj, list):
            return {"path": "", "count": len(obj), "fields": 0, "dups": 0, "ids": [],
                    "label": f"数组 · {len(obj)} 个元素"}
        return {"path": "", "count": 0, "fields": 0, "dups": 0, "ids": [],
                "label": f"标量 · {type(obj).__name__}"}

    path = _path_label(path_keys)
    fields = collect_fields(records)
    dups: int | None
    if not count_dups:
        dups, ids = 0, []                 # 刚去重完，不可能还有重复
    elif len(records) > DUP_SCAN_LIMIT:
        dups, ids = None, []               # 记录太多，判重不值当，显示「—」
    else:
        dups, ids = _count_duplicates(records, keys)
    label = f"{path or '根数组'} · {len(records)} 条记录"
    if fields:
        label += f" · {len(fields)} 个字段"
    if dups:
        # 指定主键时判的是「主键相同」，不是「整条完全一样」，文案不能含糊
        if keys:
            label += f" · {dups} 条重复（按 {'、'.join(keys)}）"
        else:
            label += f" · {dups} 条完全重复"
    elif dups is None:
        label += f" · 重复未统计（>{DUP_SCAN_LIMIT:,} 条）"
    return {"path": path, "count": len(records), "fields": len(fields),
            "dups": dups, "ids": ids, "label": label,
            "dup_mode": "key" if keys else "full"}


# 复用同一个编码器：比每次 json.dumps 传参少一次构造，2 万条约快 20%
_KEY_ENCODER = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _count_duplicates(records: list, keys: list[str] | None = None) -> tuple[int, list[str]]:
    """统计重复条数；指定主键时按主键判重，否则按整条内容。"""
    seen: dict[str, int] = {}
    ids: list[str] = []
    for item in records:
        try:
            key = _record_key(item, keys) if keys else "C|" + _KEY_ENCODER.encode(item)
        except (TypeError, ValueError):
            continue
        if key in seen:
            seen[key] += 1
            if len(ids) < 3 and isinstance(item, dict) and item.get("id") is not None:
                ids.append(str(item["id"]))
        else:
            seen[key] = 1
    return sum(count - 1 for count in seen.values() if count > 1), ids


def _record_key(item: object, keys: list[str] | None) -> str:
    """
    计算单条记录的去重键：
      指定主键且字段齐全 → 用主键值拼接（K|...）
      否则退回整条内容哈希（C|...），避免误删
    """
    if keys and isinstance(item, dict) and all(k in item for k in keys):
        return "K|" + "|".join(str(item.get(k)) for k in keys)
    try:
        return "C|" + _KEY_ENCODER.encode(item)
    except (TypeError, ValueError):
        return "R|" + repr(item)


def dedup_records(obj: object, keys: list[str] | None = None,
                  keep: str = "first") -> tuple[object, int]:
    """
    对记录集去重。
      keys：主键字段列表，如 ["id"]；为空则按整条内容判重
      keep：first 保留首次出现，last 保留最后一次出现
    返回 (新对象, 去掉的条数)。
    """
    records, path_keys = _find_record_list(obj)
    if records is None:
        return obj, 0

    if keep == "last":
        # 记录每个键最后一次出现的下标，再按原顺序保留最后出现项（键只算一遍）
        last_index: dict[str, int] = {}
        item_keys: list[str] = []
        for idx, item in enumerate(records):
            key = _record_key(item, keys)
            item_keys.append(key)
            last_index[key] = idx
        unique = [item for idx, (item, key) in enumerate(zip(records, item_keys))
                  if last_index[key] == idx]
        removed = len(records) - len(unique)
    else:
        seen: set[str] = set()
        unique = []
        removed = 0
        for item in records:
            key = _record_key(item, keys)
            if key in seen:
                removed += 1
                continue
            seen.add(key)
            unique.append(item)

    if removed == 0:
        return obj, 0
    if isinstance(obj, list):
        return unique, removed
    return _set_by_path(_copy_along_path(obj, path_keys), path_keys, unique), removed


def transform_obj(obj: object, hide_empty: bool = False,
                  keep_fields: list[str] | None = None,
                  info: dict | None = None) -> tuple[object, int]:
    """
    字段筛选：可按需隐藏空值字段（null / 空串），并只保留指定字段。
    仅作用于记录集的每条记录，嵌套子对象保持原样，避免误伤。
    返回 (新对象, 被移除的字段总数)。

    info 可选，回传 {"applicable": bool}：数据不是记录集时 applicable=False，
    调用方据此提示「开关对它不生效」，而不是让用户以为操作没反应。
    """
    if info is not None:
        info.clear()
    if not hide_empty and not keep_fields:
        return obj, 0

    removed = 0
    records, path_keys = _find_record_list(obj)
    if records is None:
        # 没有记录集时把顶层对象当一条记录处理：否则勾了「隐藏空值」完全没反应，
        # 用户只会以为开关坏了（{"a":null} 这种配置型数据很常见）
        if isinstance(obj, dict):
            row = {}
            for key, value in obj.items():
                if keep_fields is not None and key not in keep_fields:
                    removed += 1
                    continue
                if hide_empty and (value is None or value == ""):
                    removed += 1
                    continue
                row[key] = value
            if info is not None:
                info["applicable"] = True
            return row, removed
        if info is not None:
            info["applicable"] = False
        return obj, 0
    if info is not None:
        info["applicable"] = True

    new_records: list = []
    for item in records:
        if not isinstance(item, dict):
            new_records.append(item)
            continue
        row = {}
        for key, value in item.items():
            if keep_fields is not None and key not in keep_fields:
                removed += 1
                continue
            if hide_empty and (value is None or value == ""):
                removed += 1
                continue
            row[key] = value
        new_records.append(row)

    if isinstance(obj, list):
        return new_records, removed
    return _set_by_path(_copy_along_path(obj, path_keys), path_keys, new_records), removed


def export_csv(obj: object, path: str, fields: list[str] | None = None) -> tuple[int, int]:
    """
    把记录集导出为 CSV：字段默认取并集，也可只导出指定字段；
    缺值留空，UTF-8-SIG 编码 Excel 可直接打开。
    返回 (记录数, 字段数)；找不到记录集则抛 ValueError。
    """
    records, _ = _find_record_list(obj)
    if records is None:
        raise ValueError("没有找到可导出的记录数组")

    fields = list(fields) if fields else collect_fields(records)
    written = 0
    with io.open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for item in records:
            if not isinstance(item, dict):
                continue
            row = {}
            for key in fields:
                value = item.get(key)
                if isinstance(value, (dict, list)):
                    row[key] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                elif value is None:
                    row[key] = ""
                else:
                    row[key] = value
            writer.writerow(row)
            written += 1
    return written, len(fields)       # 只算真正写出的行，别把非对象元素也报成记录


# ---------------------------------------------------------------- 小工具

def human_size(num: int) -> str:
    """字节数转易读单位（最大到 TB）。"""
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def resource_path(name: str) -> str:
    """兼容源码运行与 PyInstaller 单文件运行的资源定位。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# ---------------------------------------------------------------- 编码识别

# 编码名 → 界面显示
ENCODING_LABELS = {
    "utf-8": "UTF-8",
    "utf-8-sig": "UTF-8 BOM",
    "utf-16": "UTF-16",
    "utf-16-le": "UTF-16 LE",
    "utf-16-be": "UTF-16 BE",
    "utf-32": "UTF-32",
    "gb18030": "GB18030",
    "utf-8?": "UTF-8（含无法识别的字节）",
}

_BOMS = (
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
)


def _probe_utf16(raw: bytes) -> tuple[str, str] | None:
    """
    探测无 BOM 的 UTF-16，解不出来返回 None。

    UTF-8 解码器把 0x00 当合法字符，所以纯 ASCII 的 UTF-16 文件（记事本存的
    「Unicode」）能一路"成功"解出满是 \\x00 的字符串 —— 探测必须在 UTF-8 之前。
    UTF-16 里 ASCII 字符的高字节是 0，NUL 会整齐地落在奇数位（LE）或偶数位（BE）。
    """
    if len(raw) < 4 or len(raw) % 2:
        return None
    sample = raw[:4096]
    # 只要出现 NUL 就值得试：中文为主的 UTF-16 文件里 NUL 可能只有几个
    # （{"内容":"很长一段中文"} 的比例不到 2%），按占比卡会整片漏掉。
    if not sample.count(0):
        return None

    best: tuple[tuple[int, int], str, str] | None = None
    for enc in ("utf-16-le", "utf-16-be"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:                  # 还有残留 NUL，说明不是 UTF-16
            continue
        head = text[:2000]
        if not head:
            continue
        bad = sum(1 for ch in head if ord(ch) < 32 and ch not in "\r\n\t")
        if bad > len(head) * 0.02:          # 控制字符太多，是错位解出来的乱码
            continue
        # 用 JSON 结构字符当判据：真 UTF-16 解出来该有 {}[]":,，
        # 而 UTF-8/GBK 字节按 UTF-16 错位解码几乎不会凑出这些 ASCII。
        struct = sum(head.count(c) for c in '{}[]",:')
        score = (struct, -bad)
        if best is None or score > best[0]:
            best = (score, text, enc)
    if best is None or best[0][0] < 1:
        return None
    return best[1], best[2]


def decode_bytes(raw: bytes) -> tuple[str, str]:
    """
    把文件字节解码成文本，返回 (文本, 编码名)。

    顺序：BOM → UTF-16 无 BOM 探测 → UTF-8 → GB18030 → 有损 UTF-8。
    UTF-16 必须排在 UTF-8 前面，否则会被 0x00 骗过；比原来「utf-8-sig 失败就
    gbk」多覆盖了记事本存的 UTF-16、GB18030 生僻字。
    """
    for bom, enc in _BOMS:
        if raw.startswith(bom):
            try:
                return raw.decode(enc), enc
            except UnicodeDecodeError:
                break                       # BOM 不可信，落到后面的通用探测

    probed = _probe_utf16(raw)
    if probed is not None:
        return probed

    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass

    # 中文老文件：GB18030 是 GBK 的超集，能解出来的字更多
    try:
        return raw.decode("gb18030"), "gb18030"
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), "utf-8?"


def read_text_file(path: str) -> tuple[str, str]:
    """读文件并自动识别编码，返回 (文本, 编码名)。"""
    with open(path, "rb") as f:
        return decode_bytes(f.read())


def encoding_label(enc: str) -> str:
    return ENCODING_LABELS.get(enc, enc.upper())


TOKEN_PATTERN = re.compile(
    r'"(?:\\.|[^"\\])*"(?=\s*:)'          # 键
    r'|"(?:\\.|[^"\\])*"'                 # 字符串值
    r'|true|false|null'                   # 字面量
    r'|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?'  # 数字
    r'|[{}\[\],:]'                        # 标点
)


# ---------------------------------------------------------------- 命令行

def _expand_inputs(patterns: list[str]) -> list[str]:
    """展开 Windows 下不会被 shell 自动展开的通配符，如 *.json。"""
    out: list[str] = []
    for pattern in patterns:
        if any(ch in pattern for ch in "*?["):
            hits = sorted(glob.glob(pattern))
            if hits:
                out.extend(hits)
                continue
        out.append(pattern)
    return out


def _stdin_available() -> bool:
    """有管道输入时返回 True；GUI 进程里 stdin 常常是 None。"""
    try:
        return sys.stdin is not None and not sys.stdin.isatty()
    except Exception:                       # noqa: BLE001
        return False


def read_stdin_text() -> str:
    """
    读取管道输入，按字节解码。

    不能直接用 sys.stdin.read()：PyInstaller 冻结后 stdio 会绑到 ANSI 代码页
    （中文 Windows 上是 GBK）并按 errors="replace" 解码，UTF-8 字节被解成
    U+FFFD，随后输出再按 GBK 编码就抛 UnicodeEncodeError。源码运行时 Python
    用 UTF-8，问题不显形，所以只有打包版会踩。
    这里拿原始字节，走和文件一样的 BOM / UTF-16 / UTF-8 / GB18030 探测。
    """
    stream = sys.stdin
    buffer = getattr(stream, "buffer", None)
    if buffer is None:                      # stdio 已被替换成纯文本流
        return stream.read()
    try:
        raw = buffer.read()
    except (AttributeError, OSError, ValueError):
        return stream.read()
    if isinstance(raw, str):                # 少见：buffer 也返回了文本
        return raw
    if not raw:
        return ""
    return decode_bytes(raw)[0]


def _cli_diff(path_a: str, path_b: str, array_key: str = "") -> int:
    """命令行对比：打印结构化变更报告。"""
    from json_diff import diff, guess_key, to_text

    try:
        a, _ = parse_lenient(read_text_file(path_a)[0])
        b, _ = parse_lenient(read_text_file(path_b)[0])
    except (ParseFailure, OSError) as exc:
        print(f"[FAIL] {exc}")
        return 1
    key = array_key or guess_key(a, b) or None
    changes, truncated = diff(a, b, array_key=key)
    print(to_text(changes, truncated))
    print(f"--- {len(changes)} 条变更" + ("（已截断）" if truncated else ""))
    return 0


def _prepare_stdio() -> None:
    """
    调整输出流的编码，避免冻结版的 ANSI 代码页把结果写坏。

    PyInstaller 打包后 sys.stdout 绑在系统代码页（中文 Windows 上是 GBK）：
    控制台里遇到编不出的字符（emoji、有损解码留下的 U+FFFD）会抛
    UnicodeEncodeError 打断整条命令；重定向到文件时又会把 JSON 写成 GBK，
    别的工具按 UTF-8 读就是乱码。
    所以控制台保持原编码、只把编不出的字符降级成 ?；管道与文件一律 UTF-8。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def _parse_for_cli(text: str, repair: bool) -> tuple[object, ParseInfo]:
    """
    命令行解析：先用宽松解析，救不回来再交给诊断式修复。

    界面的「修复」按钮走 diagnose_and_repair（单引号、注释、多余括号都能修），
    命令行过去只走 parse_lenient，同一份文件两边结论不一样，用户只会以为命令行有 bug。
    """
    try:
        return parse_lenient(text, repair=repair)
    except ParseFailure as exc:
        if not repair:
            raise
        try:
            from json_repair import diagnose_and_repair
        except ImportError:                  # pragma: no cover - 单文件裁剪时可缺
            raise exc from None
        fixed = diagnose_and_repair(text)
        if not fixed.get("ok"):
            raise exc from None
        info = ParseInfo(layers=fixed.get("layers") or 0,
                         root_type=type(fixed.get("obj")).__name__)
        issues = fixed.get("issues") or []
        kinds: list[str] = []
        for issue in issues:
            if issue.kind not in kinds:
                kinds.append(issue.kind)
        if kinds:
            info.repairs.append(f"按诊断结果修复 {len(issues)} 处（{'、'.join(kinds)}）")
        info.duplicates = find_duplicate_keys(text)
        return fixed.get("obj"), info


def run_cli(argv: list[str]) -> int:
    """批处理入口：多文件、stdin、通配符、目录输出、去重、查询、对比、CSV 导出。"""
    _prepare_stdio()

    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION}（离线版）")
    parser.add_argument("inputs", nargs="*",
                        help="待处理的 JSON 文件，可多个；写 - 表示从标准输入读")
    parser.add_argument("-o", "--output", help="输出文件或目录")
    parser.add_argument("--indent", default="4", choices=list(INDENT_CHOICES))
    parser.add_argument("--minify", action="store_true", help="压缩为单行")
    parser.add_argument("--sort-keys", action="store_true")
    parser.add_argument("--no-repair", action="store_true")
    parser.add_argument("--dedup", action="store_true")
    parser.add_argument("--dedup-key", default="", help="去重主键，如 id 或 id,eventCode；留空按整条内容")
    parser.add_argument("--dedup-keep", default="first", choices=["first", "last"],
                        help="重复时保留首条还是末条")
    parser.add_argument("--hide-empty", action="store_true", help="隐藏 null / 空串字段")
    parser.add_argument("--fields", default="", help="只保留这些字段，逗号分隔")
    parser.add_argument("--csv", action="store_true", help="额外导出 CSV")
    parser.add_argument("--check", action="store_true", help="只校验并打印统计")
    parser.add_argument("--query", default="", help="对结果执行 JSONPath 查询，如 $.data[*].id")
    parser.add_argument("--diff", nargs=2, metavar=("A", "B"), help="比较两份 JSON 并打印变更")
    parser.add_argument("--diff-key", default="", help="对比时的数组对齐主键，如 id")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")

    args = parser.parse_args(argv)

    if args.diff:
        return _cli_diff(args.diff[0], args.diff[1], args.diff_key)

    stdin_text: str | None = None
    if "-" in args.inputs:
        # `-` 可以和文件混着写（a.json - b.json）：以前只有单独一个 `-` 才走管道，
        # 混用时它被当文件名，报一句英文 [Errno 2] No such file or directory。
        # 管道只读一次，多个 `-` 复用同一份文本。
        stdin_text = read_stdin_text()
        args.inputs = ["<stdin>" if item == "-" else item for item in args.inputs]
    elif not args.inputs and _stdin_available():
        stdin_text = read_stdin_text()
        args.inputs = ["<stdin>"]
    elif not args.inputs:
        parser.error("请至少指定一个输入文件；也可用 cat a.json | 本程序 - 从管道读取")

    args.inputs = _expand_inputs(args.inputs)
    indent = None if args.minify else parse_indent(args.indent)
    # -o 结尾带分隔符就当成目录建出来，免得用户还得先 mkdir
    if args.output and args.output.endswith(("/", "\\")):
        try:
            os.makedirs(args.output, exist_ok=True)
        except OSError as exc:
            parser.error(f"无法创建输出目录 {args.output}：{exc}")
    out_dir = args.output if args.output and os.path.isdir(args.output) else None
    if out_dir and args.inputs == ["<stdin>"]:
        # 管道没有文件名，拼不出 <目录>/xxx_格式化.json，硬写会 open(目录) 报错
        parser.error("管道输入没有文件名，-o 请指定一个具体的输出文件，不能是目录")
    if args.output and out_dir is None and len(args.inputs) > 1:
        parser.error(
            f"有 {len(args.inputs)} 个输入文件，-o 必须是一个已存在的目录；"
            "否则它们会依次写进同一个文件，只剩最后一个的内容")
    dedup_keys = [k.strip() for k in re.split(r"[,，\s]+", args.dedup_key) if k.strip()] or None
    keep_fields = [k.strip() for k in re.split(r"[,，\s]+", args.fields) if k.strip()] or None
    failed = 0
    used_targets: set[str] = set()          # 本轮已写出的路径，用于给重名文件加序号

    for src in args.inputs:
        try:
            if src == "<stdin>":
                text, enc = stdin_text or "", "utf-8"
            else:
                text, enc = read_text_file(src)
            obj, info = _parse_for_cli(text, repair=not args.no_repair)
            removed = 0
            if args.dedup:
                obj, removed = dedup_records(obj, keys=dedup_keys, keep=args.dedup_keep)
            filtered = 0
            hide_box: dict = {}
            if args.hide_empty or keep_fields:
                obj, filtered = transform_obj(obj, args.hide_empty, keep_fields, info=hide_box)
            out_box: dict = {}
            content = dumps_json(obj, indent=indent, sort_keys=args.sort_keys, stats=out_box)
            if "clean_obj" in out_box:      # 有超范围数字，后续统计/CSV 也用净化后的树
                obj = out_box["clean_obj"]
            query_note = ""
            csv_obj = obj                     # --csv 默认导出原记录集
            csv_fields = keep_fields
            if args.query:
                from json_path import find as path_find
                matches, truncated = path_find(obj, args.query, limit=10000)
                payload = [{"path": m.path, "value": m.value} for m in matches]
                # 单独一个 box：查询结果里的净化树不能覆盖主对象的
                query_box: dict = {}
                content = dumps_json(payload, indent=indent, sort_keys=False, stats=query_box)
                if query_box.get("nonfinite"):
                    out_box["nonfinite"] = out_box.get("nonfinite", 0) + query_box["nonfinite"]
                query_note = f" · 查询命中 {len(matches)} 处" + ("（已截断）" if truncated else "")
                # --csv 以前遇到 --query 直接静默跳过，用户以为导出成功。
                # 查询结果本身就是 [{"path","value"}]，完全可以导出。
                csv_obj, csv_fields = payload, None
            summary = summarize(obj, dedup_keys)
            notes = "；".join(info.repairs) or "无需修复"
            if out_box.get("nonfinite"):
                notes += f"；{out_box['nonfinite']} 个数字超出范围，已写成 null"
            dups = getattr(info, "duplicates", None) or []
            if dups:
                # 图形版一直会提示重复键，命令行以前静默，同一份数据两边说法不一致
                dup_path, dup_key, dup_count = dups[0]
                more = f"，另有 {len(dups) - 1} 处" if len(dups) > 1 else ""
                notes += (f"；发现 {len(dups)} 处重复键（{dup_path} 的「{dup_key}」"
                          f"出现 {dup_count} 次{more}），只保留最后一个")
            if hide_box.get("applicable") is False:
                notes += "；当前数据里没有可处理的字段，「隐藏空值 / 字段筛选」未生效"
            if enc == "utf-8-sig":
                # BOM 会被 clean_text 去掉，但用户看到「UTF-8」会以为没识别到 BOM
                notes = f"编码 UTF-8 带 BOM（已去除） · {notes}"
            elif enc not in ("utf-8",):
                notes = f"编码 {encoding_label(enc)} · {notes}"
            extra = f" · 去重 {removed} 条" if removed else ""
            extra += f" · 隐藏 {filtered} 个字段值" if filtered else ""
            print(f"[OK] {src} · {summary['label']} · {notes}{extra}{query_note}")

            target = None
            renamed = ""
            if out_dir:
                # 管道与文件混用时（a.json - -o 目录），给管道输入一个固定名字，
                # 否则 target 会退化成目录本身，open() 报 Permission denied
                stem = "stdin" if src == "<stdin>" else \
                    os.path.splitext(os.path.basename(src))[0]
                # 不同目录下的同名文件会拼出同一个 xxx_格式化.json。以前直接覆盖，
                # 前一个结果无声消失；现在先到先得，后来的加序号。
                candidate = os.path.join(out_dir, stem + "_格式化.json")
                n = 2
                while os.path.normcase(os.path.abspath(candidate)) in used_targets:
                    candidate = os.path.join(out_dir, f"{stem}_{n}_格式化.json")
                    n += 1
                if n > 2:
                    renamed = "（与前面的输入重名，已改名，未覆盖）"
                target = candidate
                used_targets.add(os.path.normcase(os.path.abspath(target)))
            elif args.output:
                target = args.output

            if not args.check:
                if target:
                    with io.open(target, "w", encoding="utf-8") as f:
                        f.write(content)
                    print(f"     -> {target}{renamed}")
                else:
                    print(content)
                if args.csv:
                    # 管道输入的 src 是 "<stdin>"，直接拼 .csv 会得到 Windows 非法文件名
                    csv_path = ""
                    if target:
                        csv_path = os.path.splitext(target)[0] + ".csv"
                    elif src != "<stdin>":
                        csv_path = os.path.splitext(src)[0] + ".csv"
                    if not csv_path:
                        print("     [跳过] CSV 未导出：管道输入没有文件名，请用 -o 指定输出路径")
                    else:
                        try:
                            rows, cols = export_csv(csv_obj, csv_path, fields=csv_fields)
                        except (ValueError, OSError) as exc:
                            # JSON 正文已经产出，CSV 只是附加动作，不该把整条判失败
                            print(f"     [跳过] CSV 未导出：{exc}")
                        else:
                            where = "（查询结果）" if args.query else ""
                            print(f"     -> CSV {rows} 条 / {cols} 字段{where}：{csv_path}")
        except (ParseFailure, OSError, ValueError) as exc:
            failed += 1
            print(f"[FAIL] {src} · {exc}")
    return 1 if failed else 0


def main() -> int:
    """带参数或管道输入时走命令行；否则打开图形界面。"""
    if "--selftest" in sys.argv:
        from json_beautifier_fluent import selftest
        return selftest()
    if "--smoke" in sys.argv:
        # 无窗口冒烟属于图形版的能力，源码直跑时也要能走通，别被 argparse 挡掉
        from json_beautifier_fluent import main as gui_main
        return gui_main()
    args = sys.argv[1:]
    if args and args[0] != "--gui":
        return run_cli(args)
    if not args and _stdin_available():
        return run_cli([])                  # cat a.json | 本程序
    from json_beautifier_fluent import main as gui_main
    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
