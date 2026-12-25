# -*- coding: utf-8 -*-
"""
导出 XLSX（零依赖）
================================================
不引入 openpyxl 之类的库：xlsx 本质就是一个装着几份 XML 的 zip，
这里直接按 SpreadsheetML 规范拼出来，打包体积一个字节都不涨。

能力：
· 对象数组 → 一行一条记录，列 = 所有记录键的并集（顺序按首次出现）；
· 数字写数字、布尔写 TRUE/FALSE、对象/数组写紧凑 JSON 文本、null 留空；
· 表头加粗 + 浅色底纹，首行冻结，带自动筛选，列宽按内容粗算；
· 字符串一律 inlineStr，`007` 这类前导零不会被 Excel 吃成数字。
"""
from __future__ import annotations

import io
import json
import math
import re
import zipfile

from json_beautifier import collect_fields

MAX_ROWS = 1_048_576
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_BAD_SHEET = re.compile(r"[\[\]:*?/\\]")


def _esc(text: str) -> str:
    if _BAD_XML.search(text):
        text = _BAD_XML.sub("\ufffd", text)
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _col_letter(index: int) -> str:
    """0 → A，25 → Z，26 → AA。"""
    out = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def _sheet_name(name: str) -> str:
    cleaned = _BAD_SHEET.sub("_", (name or "数据").strip()).strip("'") or "数据"
    return cleaned[:31]


def _cell_xml(ref: str, value: object, style: int | None = None) -> str:
    attr = f' s="{style}"' if style else ""
    if value is None:
        return ""
    if isinstance(value, bool):
        return f'<c r="{ref}"{attr} t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            value = str(value)
        else:
            return f'<c r="{ref}"{attr}><v>{value}</v></c>'
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        text = str(value)
    return (f'<c r="{ref}"{attr} t="inlineStr"><is>'
            f'<t xml:space="preserve">{_esc(text)}</t></is></c>')


def _display_len(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, (dict, list)):
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    return len(str(value))


def to_xlsx_bytes(records: list, columns: list[str] | None = None,
                  sheet: str = "数据") -> tuple[bytes, int, int]:
    """返回 (xlsx 字节, 行数, 列数)；行数不含表头。"""
    rows: list[dict] = []
    for item in records:
        if isinstance(item, dict):
            rows.append(item)
        else:
            rows.append({"value": item})
    if not rows:
        raise ValueError("没有可导出的记录")
    if len(rows) + 1 > MAX_ROWS:
        raise ValueError(f"记录太多：{len(rows):,} 行，超过 Excel 单表上限 {MAX_ROWS:,} 行")
    cols = list(columns) if columns else collect_fields(rows)
    if not cols:
        raise ValueError("没有可导出的列")
    name = _sheet_name(sheet)

    # 列宽
    widths = [min(60, max(8, len(str(c)) * 2 + 2)) for c in cols]
    for row in rows[:2000]:                 # 抽样前 2000 行估宽，够用且不拖慢大表
        for i, col in enumerate(cols):
            widths[i] = max(widths[i], min(60, _display_len(row.get(col)) * 2 + 2))
    cols_xml = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
                       for i, w in enumerate(widths))

    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
             '<sheetViews><sheetView workbookViewId="0">'
             '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
             '</sheetView></sheetViews>',
             f"<cols>{cols_xml}</cols>", "<sheetData>"]
    head = "".join(_cell_xml(f"{_col_letter(i)}1", str(col), style=1) for i, col in enumerate(cols))
    lines.append(f'<row r="1">{head}</row>')
    for r_index, row in enumerate(rows, start=2):
        cells = "".join(_cell_xml(f"{_col_letter(i)}{r_index}", row.get(col))
                        for i, col in enumerate(cols))
        lines.append(f'<row r="{r_index}">{cells}</row>')
    last_ref = f"{_col_letter(len(cols) - 1)}{len(rows) + 1}"
    lines.append("</sheetData>")
    lines.append(f'<autoFilter ref="A1:{last_ref}"/>')
    lines.append("</worksheet>")
    sheet_xml = "".join(lines)

    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{_esc(name)}" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF7"/>'
        '<bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/styles.xml", styles)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buffer.getvalue(), len(rows), len(cols)


def save_xlsx(path: str, records: list, columns: list[str] | None = None,
              sheet: str = "数据") -> tuple[int, int]:
    """写到文件，返回 (行数, 列数)。"""
    data, rows, cols = to_xlsx_bytes(records, columns=columns, sheet=sheet)
    with open(path, "wb") as f:
        f.write(data)
    return rows, cols
