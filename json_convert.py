# -*- coding: utf-8 -*-
"""
格式互转
================================================
JSON → YAML / XML，CSV → JSON。

设计取舍：
· YAML 用 safe_dump，只输出基础类型，不引入 Python 专属标签；
· XML 不猜属性，一律「键即元素、数组项用 <item>」，保证可预测；
· CSV 默认把纯数字转成数值，但保留前导零的编号（如 007）当字符串，避免单号被吃掉。
"""
from __future__ import annotations

import csv
import importlib.util
import io
import re

# 只探测不导入：PyYAML 会连带编译版加速器，导入近百毫秒，用到时再加载
HAS_YAML = importlib.util.find_spec("yaml") is not None

# 自己转义，避免 import xml.sax（它会连带 urllib.request，白等 170 ms）
_ESCAPES = (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"))

# XML 1.0 不认的控制字符（含孤立代理与 U+FFFE/FFFF）：留着会产出「非法 XML」，
# Excel / 浏览器直接打不开。替换成 U+FFFD，比整份导出失败好。
_XML_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _escape(text: str) -> str:
    if _XML_BAD.search(text):
        text = _XML_BAD.sub("\ufffd", text)
    for raw, escaped in _ESCAPES:
        text = text.replace(raw, escaped)
    return text

# XML 标签名：字母数字下划线、汉字、点、减号，其余替换成下划线
_BAD_TAG = re.compile(r"[^\w\u4e00-\u9fa5.\-]")
_INT_RE = re.compile(r"-?(?:0|[1-9]\d{0,17})")          # 前导零不算整数，避免 007 → 7
_FLOAT_RE = re.compile(r"-?(?:0|[1-9]\d*)\.\d+(?:[eE][+-]?\d+)?")


def to_yaml(obj: object) -> str:
    """JSON 对象转 YAML 文本。"""
    if not HAS_YAML:
        raise RuntimeError("未安装 PyYAML，无法转 YAML（pip install PyYAML）")
    import yaml
    try:
        return yaml.safe_dump(obj, allow_unicode=True, sort_keys=False,
                              default_flow_style=False, width=200)
    except RecursionError:
        # PyYAML 每层要吃几个栈帧，300 层往上就顶不住了
        raise ValueError("嵌套层级过深（约 300 层以上），YAML 转换会栈溢出；"
                         "请先精简数据或改用 JSON 格式") from None


def _tag(name: object) -> str:
    tag = _BAD_TAG.sub("_", str(name))
    if not tag or tag[0].isdigit() or tag[0] in ".-":
        tag = "_" + tag
    return tag


def _scalar(value: object) -> str:
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _emit(value: object, tag: str, depth: int, lines: list[str]) -> None:
    pad = "  " * depth
    if value is None:                       # null 和空对象得分开，否则信息丢了
        lines.append(f'{pad}<{tag} nil="true"/>')
        return
    if isinstance(value, dict):
        if not value:
            lines.append(f"{pad}<{tag}/>")
            return
        lines.append(f"{pad}<{tag}>")
        bases = [_tag(key) for key in value]
        reserved = set(bases)               # 别的键本来就叫这个名字，别去抢
        used: set[str] = set()
        for base, item in zip(bases, value.values()):
            child = base
            if child in used:
                seq = 1
                while f"{base}_{seq}" in reserved or f"{base}_{seq}" in used:
                    seq += 1
                child = f"{base}_{seq}"
            used.add(child)
            _emit(item, child, depth + 1, lines)
        lines.append(f"{pad}</{tag}>")
    elif isinstance(value, list):
        if not value:
            lines.append(f"{pad}<{tag}/>")
            return
        lines.append(f"{pad}<{tag}>")
        for item in value:
            _emit(item, "item", depth + 1, lines)
        lines.append(f"{pad}</{tag}>")
    else:
        text = _scalar(value)
        if text == "":
            lines.append(f"{pad}<{tag}/>")
        else:
            lines.append(f"{pad}<{tag}>{_escape(text)}</{tag}>")


def to_xml(obj: object, root: str = "root") -> str:
    """JSON 对象转 XML 文本：键即元素，数组项统一用 <item>。"""
    lines = ['<?xml version="1.0" encoding="utf-8"?>']
    try:
        _emit(obj, _tag(root), 0, lines)
    except RecursionError:
        raise ValueError("嵌套层级过深，XML 转换会栈溢出；请先精简数据") from None
    return "\n".join(lines)


def _infer(value: str) -> object:
    text = (value or "").strip()
    if text == "":
        return ""
    if text in ("true", "True"):
        return True
    if text in ("false", "False"):
        return False
    if _INT_RE.fullmatch(text):
        return int(text)
    if _FLOAT_RE.fullmatch(text):
        return float(text)
    return value


def csv_to_records(text: str, infer_types: bool = True) -> list[dict]:
    """CSV 文本转记录数组；表头会去掉首尾空白，空列名的列直接丢掉。"""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV 没有表头行，无法确定字段名")
    # Excel 导出的表头常带空格，" id " 和 "id" 得算同一个字段
    fieldnames: list[str] = []
    seen: dict[str, int] = {}
    for name in reader.fieldnames:
        # 顺手去掉 BOM：调用方若已用 utf-8-sig 读则没有，但粘贴文本时可能带上
        key = (name or "").lstrip("\ufeff").strip()
        if key:
            if key in seen:                 # trim 之后撞名，加序号区分
                seen[key] += 1
                key = f"{key}_{seen[key]}"
            else:
                seen[key] = 0
        fieldnames.append(key)
    reader.fieldnames = fieldnames

    records: list[dict] = []
    for row in reader:
        item = {}
        for key, value in row.items():
            if not key:                     # 多出来的列 / 空表头
                continue
            item[key] = _infer(value) if infer_types else (value if value is not None else "")
        if item:
            records.append(item)
    if not records:
        raise ValueError("CSV 里没有数据行")
    return records
