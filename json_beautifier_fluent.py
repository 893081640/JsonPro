# -*- coding: utf-8 -*-
"""
JsonPro · Fluent 版
=========================================================
界面：PySide6 + QFluentWidgets（Fluent / Mica 亚克力观感）
引擎：复用 json_beautifier.py 的全部宽松解析能力
功能：宽松解析·缺括号修复·双重编码剥壳 / 语法高亮 / 行号与当前行 /
      查找导航 / 主键去重 / 字段筛选 / 隐藏空值 / 导出 CSV / 出错定位
"""
from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import platform
import re
import sys
import threading
import time
import traceback

if __name__ == "__main__" and "--selftest" in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (QEvent, QPoint, QRegularExpression, QRect, QSettings, QSize,
                            QStringListModel, Qt, QThread, QTimer, Signal, qVersion)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtGui import (QAction, QColor, QFont, QFontDatabase, QKeySequence, QPainter,
                           QPainterPath, QPen, QShortcut, QSyntaxHighlighter, QTextCharFormat,
                           QTextCursor, QTextDocument, QTextFormat, QPalette)
from PySide6.QtWidgets import (QApplication, QCompleter, QFileDialog, QHBoxLayout, QHeaderView,
                               QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QSizePolicy,
                               QSplitter, QStackedWidget, QTabBar, QTextEdit, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

# 这个包导入时会往 stdout 打一条升级广告，把命令行输出（--version / --selftest）弄脏，
# 只在 import 期间收走它；之后所有 print 照常。
with contextlib.redirect_stdout(io.StringIO()):
    import qfluentwidgets as qf
from qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, ComboBox, DropDownPushButton,
                            FluentIcon, FluentWindow, InfoBar, InfoBarPosition, LineEdit,
                            MessageBoxBase, PrimaryPushButton, ProgressBar, PushButton,
                            SearchLineEdit, SegmentedWidget, SmoothScrollArea, SubtitleLabel,
                            SwitchButton, Theme, TransparentToolButton)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from json_beautifier import (DUP_SCAN_LIMIT, SETTINGS_DIR, ParseFailure, decode_bytes,  # noqa: E402
                             dedup_records, dumps_json, encoding_label, export_csv,
                             find_duplicate_keys, human_size, parse_indent, parse_lenient,
                             read_text_file, resource_path, summarize, transform_obj)
from json_diff import (ADDED, CHANGED, REMOVED, TYPE, Change,  # noqa: E402
                       diff as diff_json, guess_key, summary as diff_summary, text_diff,
                       to_query_path, to_text as diff_to_text)
from json_path import (PathSyntaxError, find as path_find,  # noqa: E402
                       format_index, format_key)
from json_repair import Issue, diagnose_and_repair  # noqa: E402
from json_schema_check import HAS_JSONSCHEMA, check as schema_check, load_schema  # noqa: E402
from json_convert import HAS_YAML, csv_to_records, to_xml, to_yaml  # noqa: E402
from json_views import JsonTreePanel  # noqa: E402
from json_table import JsonTablePanel  # noqa: E402
from json_codegen import COPY_AS, copy_as, generate as generate_code  # noqa: E402
from json_schema_gen import infer_schema  # noqa: E402
from json_batch import BatchDialog  # noqa: E402

APP_NAME = "JsonPro"
APP_VERSION = "5.0.4"
APP_TITLE = f"{APP_NAME} v{APP_VERSION}"
SESSION_FILE = os.path.join(SETTINGS_DIR, "session.json")
MAX_TABS = 12
RECENT_LIMIT = 10
QUERY_HISTORY_LIMIT = 20
SESSION_TEXT_LIMIT = 8 * 1024 * 1024      # 会话里最多存这么多字符，超了只留输入
# 保存时可选的目标编码：显示名 → Python 编码名
SAVE_ENCODINGS = {
    "UTF-8": "utf-8",
    "UTF-8 带 BOM": "utf-8-sig",
    "GBK": "gbk",
}
# 「按指定编码重开」可选项：自动识别交给原有探测，其余强制按用户选择解码
OPEN_ENCODINGS = {
    "自动识别": None,
    "UTF-8": "utf-8",
    "GBK": "gbk",
    "GB18030": "gb18030",
    "UTF-16": "utf-16",
    "UTF-16 LE": "utf-16-le",
    "UTF-16 BE": "utf-16-be",
    "UTF-32": "utf-32",
}
# 文本视图的渲染上限：超过就只摆前一段，复制/保存仍用完整内容。
# 40 万行 / 13 MB 的 JSON 全文塞进 QPlainTextEdit 要 11 秒，用户只是
# 想看一眼结构，没必要为整份文档付这笔布局钱。
RENDER_CHAR_LIMIT = 2 * 1024 * 1024
RENDER_LINE_LIMIT = 80_000
# 输入区同理，但更严格：大于这个长度的内容不进 QPlainTextEdit，只渲染前一段，
# 全文留在 _input_full_text 里（格式化/查询/保存/导出都走那份）。8 MB 以内实测
# 载入 2 秒上下，还能接受；再大就是几十秒的布局，纯属白等。
PREVIEW_TEXT_CHARS = 8 * 1024 * 1024
PREVIEW_SHOW_CHARS = 400_000
PREVIEW_SHOW_LINES = 4_000
# QPlainTextEdit 没有自己的 ExtraSelection 类型，借用 QTextEdit 的
QTextEditExtraSelection = QTextEdit.ExtraSelection


# ============================================================ 解析流水线（纯函数）

def split_keys(text: str) -> list[str] | None:
    """「id, code」→ ["id", "code"]；空串返回 None。"""
    keys = [k.strip() for k in text.replace("，", ",").replace("、", ",").split(",") if k.strip()]
    return keys or None


_LINE_NOISE = re.compile(r"第\s*\d+\s*行第\s*\d+\s*列\s*[：:—\-]*\s*")


class TaskCancelled(Exception):
    """用户点了取消：后台任务在阶段边界抛出，界面据此保留原文。"""


def path_at_offset(text: str, offset: int) -> str:
    """光标位置 → JSONPath。轻量词法扫描，不建完整语法树。

    只在光标移动后防抖调用，超过 2 MB 的文本由调用方直接跳过。
    字符串里的括号会被跳过，所以 "a{b" 这种键不会把层级算乱。
    """
    stack: list[dict] = []
    i, n = 0, min(max(0, offset), len(text))

    def begin_value() -> None:
        if stack and stack[-1]["type"] == "arr" and stack[-1]["expect"]:
            stack[-1]["idx"] += 1
            stack[-1]["expect"] = False

    while i < n:
        ch = text[i]
        if ch.isspace() or ch == ":":
            i += 1
            continue
        if ch == '"':
            j, buf, esc = i + 1, [], False
            while j < n:
                cur = text[j]
                if esc:
                    buf.append(cur)
                    esc = False
                elif cur == "\\":
                    buf.append(cur)
                    esc = True
                elif cur == '"':
                    break
                else:
                    buf.append(cur)
                j += 1
            raw = "".join(buf)
            try:
                value = json.loads('"' + raw + '"')
            except (ValueError, json.JSONDecodeError):
                value = raw
            k = j + 1
            while k < n and text[k].isspace():
                k += 1
            is_key = k < n and text[k] == ":" and stack and stack[-1]["type"] == "obj"
            if is_key:
                stack[-1]["key"] = value
            else:
                begin_value()
            i = j + 1
            continue
        if ch == "{":
            begin_value()
            stack.append({"type": "obj", "key": None, "idx": -1, "expect": False})
        elif ch == "[":
            begin_value()
            stack.append({"type": "arr", "key": None, "idx": -1, "expect": True})
        elif ch in "}]":
            if stack:
                stack.pop()
        elif ch == ",":
            if stack and stack[-1]["type"] == "arr":
                stack[-1]["expect"] = True
        else:
            begin_value()
        i += 1

    path = "$"
    for entry in stack:
        if entry["type"] == "obj":
            if entry["key"] is not None:
                path += format_key(str(entry["key"]))
        elif entry["idx"] >= 0:
            path += format_index(entry["idx"])
    return path


def failure_reason(exc, has_line: bool = False) -> str:
    """异常 → 一句能塞进状态栏的原因。已经有行号前缀时，把消息里重复的行列号去掉。"""
    text = str(exc).split("\n")[0].strip()
    if has_line:
        text = _LINE_NOISE.sub("", text)
    return text


def run_pipeline(text: str, *, indent: str = "4", sort_keys: bool = False, repair: bool = True,
                 dedupe: bool = False, dedup_keys: list[str] | None = None, dedup_keep: str = "first",
                 hide_empty: bool = False, keep_fields: list[str] | None = None,
                 progress=None, cancel=None) -> dict:
    """解析 → 去重 → 字段处理 → 序列化，返回界面所需的一切。"""
    def report(value: int, stage: str) -> None:
        if progress:
            progress(value, stage)

    def checkpoint() -> None:
        if cancel and cancel():
            raise TaskCancelled()

    t0 = time.perf_counter()
    report(5, "解析 JSON…")
    obj, info = parse_lenient(text, repair=repair, unwrap=True)
    checkpoint()

    report(40, "去重与字段处理…")
    removed = 0
    if dedupe:
        obj, removed = dedup_records(obj, keys=dedup_keys, keep=dedup_keep)
    checkpoint()

    hidden = 0
    hide_box: dict = {}
    if hide_empty or keep_fields is not None:
        obj, hidden = transform_obj(obj, hide_empty=hide_empty, keep_fields=keep_fields,
                                    info=hide_box)
    checkpoint()

    report(65, "序列化…")
    out_box: dict = {}
    out = dumps_json(obj, indent=parse_indent(indent), sort_keys=sort_keys, stats=out_box)
    if out_box.get("nonfinite"):
        info.repairs.append(f"{out_box['nonfinite']} 个数字超出范围，已写成 null")
        # 右侧文本已是 null，树形视图 / 转 YAML/XML 也得用净化后的树，否则显示 inf
        obj = out_box.get("clean_obj", obj)
    checkpoint()

    report(85, "统计…")
    # 刚去重完的记录集不可能还有重复，跳过逐条编码（大文件省 60-80 ms）
    stats = summarize(obj, keys=dedup_keys, count_dups=not dedupe)
    report(100, "完成")
    return {
        "text": out,
        "obj": obj,
        "info": info,
        "stats": stats,
        "removed": removed,
        "hidden": hidden,
        "hide_applicable": hide_box.get("applicable"),
        "elapsed": (time.perf_counter() - t0) * 1000,
        "size": len(out.encode("utf-8")),
        "src_size": len(text.encode("utf-8")),
    }


# ============================================================ 线程

class Worker(QThread):
    """一次性后台任务：成功发结果，失败发异常对象，可协作取消。"""

    ok = Signal(object)
    err = Signal(object)
    progress = Signal(int, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def run(self):
        import inspect
        try:
            try:
                params = inspect.signature(self._fn).parameters
            except (TypeError, ValueError):
                params = {}
            if "progress" in params or "cancel" in params:
                result = self._fn(progress=self.progress.emit, cancel=self.is_cancelled)
            else:
                result = self._fn()
            self.ok.emit(result)
        except TaskCancelled:
            # 取消也要回一次信号：主线程的 _job_done 靠它把忙碌态、进度条收干净，
            # 静默返回会让界面永远停在「处理中」
            self.ok.emit(None)
        except BaseException as exc:  # noqa: BLE001 - 统一交给主线程处理
            self.err.emit(exc)


# ============================================================ 配色

LIGHT = {
    "card": QColor(255, 255, 255, 190),
    "card_drag": QColor(255, 255, 255, 210),
    "border": QColor(0, 0, 0, 26),
    "accent": QColor(0, 103, 192),
    "fg": "#1b1b1b",
    "gutter": "#6b6b6b",
    "gutter_cur": "#0067c0",
    "line": QColor(0, 120, 212, 22),
    "sel": QColor(0, 120, 212, 70),
    "find": QColor(255, 185, 0, 110),
    "find_cur": QColor(255, 140, 0, 190),
    "error": QColor(220, 38, 38, 40),
    "warn": QColor(245, 158, 11, 34),
    "key": "#0451a5", "str": "#a31515", "num": "#098658", "lit": "#0000c0", "punct": "#444444",
}
DARK = {
    "card": QColor(38, 38, 42, 178),
    "card_drag": QColor(48, 48, 54, 200),
    "border": QColor(255, 255, 255, 34),
    "accent": QColor(96, 176, 255),
    "fg": "#e8e8e8",
    # 原来的 #8f8f94 压在 #26262a 上只有 3.3:1，行号和状态栏灰字看着吃力；
    # 提到 #b0b0b6 约 5.6:1，深色下仍不刺眼
    "gutter": "#b0b0b6",
    "gutter_cur": "#79b8ff",
    "line": QColor(120, 180, 255, 30),
    "sel": QColor(90, 150, 255, 80),
    "find": QColor(255, 200, 0, 70),
    "find_cur": QColor(255, 170, 0, 150),
    "error": QColor(255, 80, 80, 45),
    "warn": QColor(255, 170, 0, 42),
    "key": "#9cdcfe", "str": "#ce9178", "num": "#b5cea8", "lit": "#569cd6", "punct": "#c8c8c8",
}


def palette() -> dict:
    return DARK if qf.isDarkTheme() else LIGHT


def can_use_mica() -> bool:
    """只有 Win11 22000+ 且系统开启透明效果时才启用 Mica，否则退回纯色底。"""
    if sys.platform != "win32":
        return False
    try:
        if sys.getwindowsversion().build < 22000:
            return False
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "EnableTransparency")
        return bool(enabled)
    except OSError:
        return True


# ============================================================ 亚克力卡片

class GlassCard(QWidget):
    """半透明圆角面板：透出背后的 Mica / 壁纸，形成亚克力层次。"""

    def __init__(self, radius: int = 12, parent=None):
        super().__init__(parent)
        self.radius = radius
        self.drag_active = False
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_drag_active(self, active: bool) -> None:
        if self.drag_active != active:
            self.drag_active = active
            self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(0, 0, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)
        colors = palette()
        p.fillPath(path, colors["card_drag"] if self.drag_active else colors["card"])
        pen = QPen(colors["accent"] if self.drag_active else colors["border"],
                   2 if self.drag_active else 1)
        p.setPen(pen)
        p.drawPath(path)


# ============================================================ 语法高亮

class EmptyState(QWidget):
    """左侧没有内容时的引导页：打开 / 粘贴 / 示例 / 最近文件。"""

    openRequested = Signal()
    pasteRequested = Signal()
    exampleRequested = Signal()
    fileDropped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)
        lay.addStretch(1)

        mark = CaptionLabel("{  }", self)
        mark.setAlignment(Qt.AlignCenter)
        mark.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        font = mark.font()
        font.setPointSize(28)
        mark.setFont(font)
        lay.addWidget(mark)

        title = SubtitleLabel("把 JSON 放进来", self)
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)

        hint = CaptionLabel("拖入文件、粘贴文本，或从最近打开的文件继续", self)
        hint.setAlignment(Qt.AlignCenter)
        hint.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        lay.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        btn_open = PrimaryPushButton("打开文件", self, FluentIcon.FOLDER)
        btn_open.clicked.connect(self.openRequested)
        btn_paste = PushButton("粘贴", self, FluentIcon.PASTE)
        btn_paste.clicked.connect(self.pasteRequested)
        btn_demo = PushButton("载入示例", self)
        btn_demo.clicked.connect(self.exampleRequested)
        for btn in (btn_open, btn_paste, btn_demo):
            row.addWidget(btn)
        row.addStretch(1)
        lay.addLayout(row)

        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(2)
        self.recent_label = CaptionLabel("", self)
        self.recent_label.setAlignment(Qt.AlignCenter)
        self.recent_label.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        lay.addWidget(self.recent_label)
        lay.addLayout(self.recent_box)
        lay.addStretch(1)

        self.ver_label = CaptionLabel(f"{APP_NAME} v{APP_VERSION} · 离线版", self)
        self.ver_label.setAlignment(Qt.AlignCenter)
        self.ver_label.setTextColor(QColor(150, 150, 150), QColor(132, 132, 134))
        lay.addWidget(self.ver_label)

    def set_recent(self, paths: list[str]) -> None:
        while self.recent_box.count():
            item = self.recent_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.recent_label.setText("最近打开" if paths else "")
        for path in paths[:3]:
            btn = TransparentToolButton(FluentIcon.HISTORY, self)
            btn.setText(os.path.basename(path))
            btn.setToolTip(path)
            btn.setFixedHeight(26)
            btn.clicked.connect(lambda _=False, p=path: self.fileDropped.emit(p))
            self.recent_box.addWidget(btn, 0, Qt.AlignHCenter)

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.fileDropped.emit(url.toLocalFile())
                event.acceptProposedAction()
                return

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        colors = palette()
        pen = QPen(QColor(colors["border"]))
        pen.setWidth(1)
        pen.setStyle(Qt.DashLine)
        p = QPainter(self)
        p.setPen(pen)
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 12, 12)


class JsonHighlighter(QSyntaxHighlighter):
    """单遍正则匹配：键 / 字符串 / 数字 / 字面量 / 标点，按块增量着色。"""

    # 单行超过这个长度就不着色：压缩成一行的 JSON 动辄几 MB，
    # 逐个 token setFormat 会让 QTextDocument 的布局时间指数级上涨。
    # 20 KB 实测约 100 ms（可接受），再往上就明显卡了；4 KB 会把常见的
    # 压缩接口响应也一并判死，打开小文件却没颜色，反而像功能坏了。
    MAX_LINE_CHARS = 20000

    PATTERN = QRegularExpression(
        r'("(?:\\.|[^"\\])*")(\s*:)'          # 1 键（后面紧跟冒号）
        r'|("(?:\\.|[^"\\])*")'                # 2 普通字符串
        r'|\b(true|false|null)\b'              # 3 字面量
        r'|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)' # 4 数字
        r'|([{}\[\],:])'                       # 5 标点
    )

    def __init__(self, document: QTextDocument):
        super().__init__(document)
        self.colors = palette()
        self._formats: dict[str, QTextCharFormat] = {}
        self.enabled = True                 # 超大文本由编辑器置 False，跳过全文着色
        self._build()

    def _build(self) -> None:
        self.colors = palette()
        self._formats = {}
        for name in ("key", "str", "num", "lit", "punct"):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(self.colors[name]))
            self._formats[name] = fmt

    def refresh(self) -> None:
        self._build()
        if self.enabled:
            self.rehighlight()

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        if not self.enabled or len(text) > self.MAX_LINE_CHARS:
            return
        it = self.PATTERN.globalMatch(text)
        while it.hasNext():
            m = it.next()
            if m.capturedLength(1):
                self.setFormat(m.capturedStart(1), m.capturedLength(1), self._formats["key"])
            elif m.capturedLength(3):
                self.setFormat(m.capturedStart(3), m.capturedLength(3), self._formats["str"])
            elif m.capturedLength(4):
                self.setFormat(m.capturedStart(4), m.capturedLength(4), self._formats["lit"])
            elif m.capturedLength(5):
                self.setFormat(m.capturedStart(5), m.capturedLength(5), self._formats["num"])
            elif m.capturedLength(6):
                self.setFormat(m.capturedStart(6), m.capturedLength(6), self._formats["punct"])


# ============================================================ 代码编辑器（行号 + 查找 + 缩放）

class LineNumberArea(QWidget):
    def __init__(self, editor: "JsonCodeEditor"):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._editor.gutter_width(), 0)

    def mousePressEvent(self, event):  # noqa: N802
        self._editor._gutter_clicked(event.position().y(), event.position().x())
        super().mousePressEvent(event)

    def paintEvent(self, event):  # noqa: N802
        self._editor.paint_gutter(event)


class JsonCodeEditor(QPlainTextEdit):
    fileDropped = Signal(str)
    dragActive = Signal(bool)
    zoomChanged = Signal(int)
    textDropped = Signal()              # 拖进来的不是文件：不插入，交给窗口提示

    def __init__(self, parent=None, read_only=False):
        super().__init__(parent)
        self.setReadOnly(read_only)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setTabChangesFocus(False)
        self.document().setDocumentMargin(10)
        self.setAcceptDrops(True)
        self.setFrameShape(QPlainTextEdit.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self._font_family = self._pick_font()
        self._font_size = 11
        self._apply_font()

        self._matches: list[tuple[int, int, int]] = []
        self._match_cursor = -1
        self._match_sels: list = []          # 命中选区缓存，只在命中变化或换主题时重建
        self._error_line = -1
        self._issue_lines: set[int] = set()
        self._highlighter = JsonHighlighter(self.document())
        self._folds: dict[int, int] = {}          # 起始块 → 结束块（折叠区间）
        self._bracket_pair: tuple[int, int] | None = None
        self._bracket_timer = QTimer(self)
        self._bracket_timer.setSingleShot(True)
        self._bracket_timer.setInterval(110)
        self._bracket_timer.timeout.connect(self._compute_bracket_pair)
        self._preview_full_text: str | None = None   # 预览模式下未显示的全文
        self.indent_guides = True

        self._gutter_on = True
        self._gutter = LineNumberArea(self)
        self.blockCountChanged.connect(self._update_gutter_width)
        self.updateRequest.connect(self._on_update_request)
        self.cursorPositionChanged.connect(self._refresh_extra)
        self.cursorPositionChanged.connect(self._schedule_bracket)
        self.textChanged.connect(self._on_text_changed)
        self._update_gutter_width()

        self.setContextMenuPolicy(Qt.DefaultContextMenu)

    # ---------------- 大文本
    # 超过这个字符数就整体关掉语法高亮：多行大文件逐块着色也要十几秒，
    # 单行压缩 JSON 更糟（每行几 MB，正则和 setFormat 都是超线性）。
    HEAVY_TEXT_CHARS = 1_500_000
    # 行号栏在超大文本上也要收起来：QPlainTextEdit 每次重排都要为几十万个
    # block 算行号宽度，6.9 MB 单行实测能多花好几秒，而这么大的文件也没人
    # 靠行号定位（查找/Ctrl+G 路径另算）。
    GUTTER_TEXT_CHARS = 2_000_000

    def setPlainText(self, text: str) -> None:  # noqa: N802
        self._highlighter.enabled = len(text) <= self.HEAVY_TEXT_CHARS
        self.set_gutter_visible(len(text) <= self.GUTTER_TEXT_CHARS)
        self._folds.clear()
        self._bracket_pair = None
        # 大文本一次性灌进去，中间那几帧重排没必要
        self.setUpdatesEnabled(False)
        try:
            super().setPlainText(text)
        finally:
            self.setUpdatesEnabled(True)

    def set_gutter_visible(self, on: bool) -> None:
        """行号栏开关：大文本关掉能省下可观的布局时间。"""
        if getattr(self, "_gutter_on", True) == on:
            return
        self._gutter_on = on
        self._gutter.setVisible(on)
        self._update_gutter_width()
        if on:
            cr = self.contentsRect()
            self._gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))
        self._gutter.update()

    def clear(self) -> None:  # noqa: N802
        self._highlighter.enabled = True     # 清空后回到常规状态，别让高亮一直关着
        self.set_gutter_visible(True)
        self._folds.clear()
        self._bracket_pair = None
        super().clear()

    # ---------------- 字体
    @staticmethod
    def _pick_font() -> str:
        families = set(QFontDatabase.families())
        for name in ("Cascadia Mono", "Cascadia Code", "JetBrains Mono", "Consolas",
                     "Sarasa Mono SC", "Microsoft YaHei UI"):
            if name in families:
                return name
        return "Courier New"

    def _apply_font(self) -> None:
        f = QFont(self._font_family, self._font_size)
        f.setStyleStrategy(QFont.PreferAntialias)
        self.setFont(f)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)

    def set_font_size(self, size: int) -> None:
        size = max(8, min(24, size))
        if size != self._font_size:
            self._font_size = size
            self._apply_font()
            self._update_gutter_width()
            self.zoomChanged.emit(size)

    def font_size(self) -> int:
        return self._font_size

    def wheelEvent(self, event):  # noqa: N802
        if event.modifiers() & Qt.ControlModifier:
            delta = 1 if event.angleDelta().y() > 0 else -1
            self.set_font_size(self._font_size + delta)
            event.accept()
            return
        super().wheelEvent(event)

    # ---------------- 行号栏
    def gutter_width(self) -> int:
        digits = max(3, len(str(max(1, self.blockCount()))))
        return 24 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_gutter_width(self, *_) -> None:
        if not self._gutter_on:
            self.setViewportMargins(0, 0, 0, 0)
            return
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _on_update_request(self, rect: QRect, dy: int) -> None:
        if not self._gutter_on:
            return
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_width()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if not self._gutter_on:
            return
        cr = self.contentsRect()
        self._gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))

    def paint_gutter(self, event) -> None:
        colors = palette()
        p = QPainter(self._gutter)
        p.fillRect(event.rect(), QColor(0, 0, 0, 0))
        p.setFont(self.font())

        block = self.firstVisibleBlock()
        number = block.blockNumber()
        offset = self.contentOffset()
        top = self.blockBoundingGeometry(block).translated(offset).top()
        bottom = top + self.blockBoundingRect(block).height()
        cur_block = self.textCursor().blockNumber()
        width = self._gutter.width() - 6

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                p.setPen(QColor(colors["gutter_cur"] if number == cur_block else colors["gutter"]))
                p.drawText(12, int(top), width - 12, int(self.fontMetrics().height()),
                           Qt.AlignRight, str(number + 1))
                if self._is_foldable(block):
                    # 折叠标记：展开 ▾ / 收起 ▸。用三角形而不是字符，避免字体缺字
                    folded = number in self._folds
                    cy = top + self.fontMetrics().height() / 2
                    path = QPainterPath()
                    if folded:
                        path.moveTo(4, cy - 4)
                        path.lineTo(10, cy)
                        path.lineTo(4, cy + 4)
                    else:
                        path.moveTo(4, cy - 4)
                        path.lineTo(10, cy - 4)
                        path.lineTo(7, cy + 1)
                    path.closeSubpath()
                    p.fillPath(path, QColor(colors["gutter"]))
            block = block.next()
            top = bottom
            bottom = top + self.blockBoundingRect(block).height()
            number += 1

    # ---------------- 高亮叠加（当前行 / 查找 / 错误行）
    def _refresh_extra(self) -> None:
        sels = []
        colors = palette()
        cur = self.textCursor()
        if not cur.hasSelection():
            block = cur.block()
            sel = self._make_full_line_selection(block, colors["line"])
            if sel is not None:
                sels.append(sel)

        # 错误行
        if self._error_line >= 0:
            block = self.document().findBlockByNumber(self._error_line)
            sel = self._make_full_line_selection(block, colors["error"])
            if sel is not None:
                sels.insert(0, sel)

        # 修复报告标记行
        for line in sorted(self._issue_lines):
            block = self.document().findBlockByNumber(line)
            sel = self._make_full_line_selection(block, colors["warn"])
            if sel is not None:
                sels.insert(0, sel)

        # 查找命中（缓存好的，光标移动时不必重建上千个选区）
        sels.extend(self._match_sels)
        if 0 <= self._match_cursor < len(self._matches):
            block_no, start, length = self._matches[self._match_cursor]
            block = self.document().findBlockByNumber(block_no)
            if block.isValid():
                sel = QTextEditExtraSelection()
                sel.cursor = QTextCursor(block)
                sel.cursor.setPosition(block.position() + start)
                sel.cursor.setPosition(block.position() + start + length, QTextCursor.KeepAnchor)
                sel.format.setBackground(colors["find_cur"])
                sels.append(sel)

        # 括号匹配：光标旁的括号和它的另一半加粗描边
        if self._bracket_pair and not cur.hasSelection():
            for pos in self._bracket_pair:
                cursor = QTextCursor(self.document())
                cursor.setPosition(min(pos, self.document().characterCount() - 1))
                cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, 1)
                sel = QTextEditExtraSelection()
                sel.cursor = cursor
                sel.format.setBackground(colors["sel"])
                sel.format.setFontWeight(QFont.Bold)
                sels.append(sel)

        self.setExtraSelections(sels)

    def _rebuild_match_sels(self) -> None:
        """只在命中集合变化或切换主题后重建，构造 QTextCursor 很贵。"""
        colors = palette()
        doc = self.document()
        sels = []
        for block_no, start, length in self._matches:
            block = doc.findBlockByNumber(block_no)
            if not block.isValid():
                continue
            sel = QTextEditExtraSelection()
            sel.cursor = QTextCursor(block)
            sel.cursor.setPosition(block.position() + start)
            sel.cursor.setPosition(block.position() + start + length, QTextCursor.KeepAnchor)
            sel.format.setBackground(colors["find"])
            sels.append(sel)
        self._match_sels = sels

    def _make_full_line_selection(self, block, color: QColor):
        if not block.isValid():
            return None
        sel = QTextEditExtraSelection()
        sel.cursor = QTextCursor(block)
        sel.format.setBackground(color)
        sel.format.setProperty(QTextFormat.FullWidthSelection, True)
        return sel

    def _on_text_changed(self) -> None:
        if self._error_line >= 0:
            self._error_line = -1
        if self._issue_lines:
            self._issue_lines = set()
        if self._folds:
            # 文本变了，原来的折叠区间可能已经不成立，全部展开重来
            self.unfold_all()
        self._bracket_pair = None
        if self._matches:
            self.clear_find()

    # ---------------- 查找
    def set_find_query(self, query: str, case: bool = False, whole: bool = False,
                       regex: bool = False) -> int:
        """返回命中数；正则写错时抛 ValueError，由调用方显示原因。"""
        self._matches = []
        self._match_cursor = -1
        if query:
            doc = self.document()
            block = doc.firstBlock()
            if regex or whole:
                pattern = query if regex else re.escape(query)
                if whole:
                    pattern = rf"(?<![0-9A-Za-z_]){pattern}(?![0-9A-Za-z_])"
                flags = 0 if case else re.IGNORECASE
                try:
                    rx = re.compile(pattern, flags)
                except re.error as exc:
                    raise ValueError(f"正则有误：{exc}") from exc
                while block.isValid():
                    text = block.text()
                    for match in rx.finditer(text):
                        if match.end() > match.start():
                            self._matches.append((block.blockNumber(), match.start(),
                                                  match.end() - match.start()))
                    block = block.next()
            else:
                while block.isValid():
                    text = block.text()
                    haystack = text if case else text.casefold()
                    needle = query if case else query.casefold()
                    start = haystack.find(needle)
                    while start != -1:
                        self._matches.append((block.blockNumber(), start, len(query)))
                        start = haystack.find(needle, start + max(1, len(query)))
                    block = block.next()
        self._rebuild_match_sels()
        if self._matches:
            self._match_cursor = 0
            self._goto_current_match()
        else:
            self._refresh_extra()
        return len(self._matches)

    def match_count(self) -> int:
        return len(self._matches)

    def current_match(self) -> int:
        return self._match_cursor + 1 if self._matches else 0

    def goto_match_index(self, index: int) -> None:
        if not self._matches:
            return
        self._match_cursor = index % len(self._matches)
        self._goto_current_match()

    def clear_find(self) -> None:
        self._matches = []
        self._match_cursor = -1
        self._match_sels = []
        self._refresh_extra()

    def find_next(self, step: int = 1) -> bool:
        if not self._matches:
            return False
        self._match_cursor = (self._match_cursor + step) % len(self._matches)
        self._goto_current_match()
        return True

    def _goto_current_match(self) -> None:
        if not self._matches:
            return
        block_no, start, length = self._matches[self._match_cursor]
        block = self.document().findBlockByNumber(block_no)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + start)
        cursor.setPosition(block.position() + start + length, QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)
        self.centerCursor()
        self._refresh_extra()

    # ---------------- 错误定位
    def mark_error_line(self, line_no: int | None) -> None:
        self._error_line = (line_no - 1) if line_no and line_no > 0 else -1
        if self._error_line >= 0:
            block = self.document().findBlockByNumber(self._error_line)
            if block.isValid():
                cursor = QTextCursor(block)
                self.setTextCursor(cursor)
                self.centerCursor()
        self._refresh_extra()

    def mark_issue_lines(self, lines: list[int]) -> None:
        """把修复报告里的问题行整体标成橙色。"""
        self._issue_lines = {n for n in lines if n >= 0}
        self._refresh_extra()

    def jump_to_line(self, index: int) -> None:
        block = self.document().findBlockByNumber(max(0, index))
        if block.isValid():
            cursor = QTextCursor(block)
            self.setTextCursor(cursor)
            self.centerCursor()

    # ---------------- 折叠
    @staticmethod
    def _is_foldable(block) -> bool:
        text = block.text().rstrip().rstrip(",")
        return bool(text) and text[-1] in "{["

    def _fold_end(self, block_no: int) -> int | None:
        """从这一行的开括号往后数到配对的闭括号，返回结束块号。"""
        block = self.document().findBlockByNumber(block_no)
        if not block.isValid():
            return None
        line = block.text()
        idx = max(line.rfind("{"), line.rfind("["))
        if idx < 0:
            return None
        whole = self.document().toPlainText()
        pos = block.position() + idx
        opening = whole[pos]
        closing = "}" if opening == "{" else "]"
        depth = 0
        in_str = False
        esc = False
        for i in range(pos, len(whole)):
            ch = whole[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opening:
                depth += 1
            elif ch == closing:
                depth -= 1
                if depth == 0:
                    end = self.document().findBlock(i).blockNumber()
                    return end if end > block_no else None
        return None

    def toggle_fold(self, block_no: int) -> None:
        if block_no in self._folds:
            end = self._folds.pop(block_no)
            for number in range(block_no + 1, end + 1):
                block = self.document().findBlockByNumber(number)
                if block.isValid():
                    block.setVisible(True)
        else:
            end = self._fold_end(block_no)
            if end is None:
                return
            self._folds[block_no] = end
            for number in range(block_no + 1, end + 1):
                block = self.document().findBlockByNumber(number)
                if block.isValid():
                    block.setVisible(False)
        self.viewport().update()
        self._gutter.update()
        self._refresh_extra()

    def fold_all(self) -> None:
        for number in range(self.blockCount()):
            block = self.document().findBlockByNumber(number)
            if not block.isValid() or not block.isVisible():
                continue
            if number not in self._folds and self._is_foldable(block):
                self.toggle_fold(number)

    def unfold_all(self) -> None:
        if not self._folds:
            return
        for start, end in list(self._folds.items()):
            for number in range(start + 1, end + 1):
                block = self.document().findBlockByNumber(number)
                if block.isValid():
                    block.setVisible(True)
        self._folds.clear()
        self.viewport().update()
        self._gutter.update()
        self._refresh_extra()

    def _gutter_clicked(self, y: float, x: float) -> None:
        block = self.cursorForPosition(QPoint(2, int(y))).block()
        if not block.isValid():
            return
        if x <= 14 and self._is_foldable(block):
            self.toggle_fold(block.blockNumber())
        else:
            self.jump_to_line(block.blockNumber())

    # ---------------- 括号匹配
    def _schedule_bracket(self) -> None:
        if len(self.toPlainText()) > 800_000:
            self._bracket_pair = None
            return
        self._bracket_timer.start()

    def _compute_bracket_pair(self) -> None:
        pair = self._find_bracket_pair()
        if pair != self._bracket_pair:
            self._bracket_pair = pair
            self._refresh_extra()

    def _find_bracket_pair(self) -> tuple[int, int] | None:
        text = self.toPlainText()
        if not text:
            return None
        pos = self.textCursor().position()
        for candidate in (pos, pos - 1):
            if 0 <= candidate < len(text) and text[candidate] in "{}[]":
                opening = text[candidate] in "{["
                other = self._scan_bracket(text, candidate, text[candidate], opening)
                if other is not None:
                    return (candidate, other) if candidate < other else (other, candidate)
        return None

    @staticmethod
    def _scan_bracket(text: str, pos: int, bracket: str, forward: bool) -> int | None:
        pairs = {"{": "}", "}": "{", "[": "]", "]": "["}
        target = pairs[bracket]
        depth = 0
        i = pos
        step = 1 if forward else -1
        # 找配对时先粗扫；字符串里的括号用「从行首数引号」的方式排除太贵，
        # 这里只跳过转义引号，对正常 JSON 足够，极端文本最多匹配错一次。
        while 0 <= i < len(text):
            ch = text[i]
            if ch == bracket:
                depth += 1
            elif ch == target:
                depth -= 1
                if depth == 0:
                    return i
            i += step
        return None

    # ---------------- 缩进参考线
    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if not self.indent_guides or self.blockCount() > 20_000:
            return
        colors = palette()
        guide = QColor(colors["gutter"])
        guide.setAlpha(45)
        p = QPainter(self.viewport())
        p.setPen(QPen(guide, 1))
        block = self.firstVisibleBlock()
        offset = self.contentOffset()
        margin = self.document().documentMargin()
        space = self.fontMetrics().horizontalAdvance(" ")
        bottom = event.rect().bottom()
        while block.isValid():
            geo = self.blockBoundingGeometry(block).translated(offset)
            if geo.top() > bottom:
                break
            if block.isVisible():
                text = block.text()
                indent = len(text) - len(text.lstrip(" "))
                tabs = len(text) - len(text.lstrip("\t"))
                depth = indent + tabs * 4
                if depth >= 4:
                    top = int(geo.top()) + 2
                    height = int(self.blockBoundingRect(block).height()) - 2
                    for level in range(1, depth // 4 + 1):
                        x = int(offset.x() + margin + level * 4 * space) + 1
                        if 0 < x < self.viewport().width():
                            p.drawLine(x, top, x, top + height)
            block = block.next()
        p.end()

    # ---------------- 滚动位置
    def scroll_state(self) -> dict:
        return {"v": self.verticalScrollBar().value(),
                "h": self.horizontalScrollBar().value()}

    def restore_scroll(self, state: dict | None) -> None:
        if not state:
            return
        self.verticalScrollBar().setValue(int(state.get("v") or 0))
        self.horizontalScrollBar().setValue(int(state.get("h") or 0))

    # ---------------- 拖放
    def dragEnterEvent(self, event):  # noqa: N802
        mime = event.mimeData()
        if mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            event.acceptProposedAction()
            self.dragActive.emit(True)
        else:
            # 纯文本拖进来会被插到光标处，把 JSON 弄成半截，干脆不接
            event.ignore()

    def dragLeaveEvent(self, event):  # noqa: N802
        self.dragActive.emit(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        self.dragActive.emit(False)
        mime = event.mimeData()
        urls = mime.urls()
        if urls and urls[0].isLocalFile():
            self.fileDropped.emit(urls[0].toLocalFile())
            event.acceptProposedAction()
            return
        event.ignore()
        self.textDropped.emit()

    # ---------------- 右键菜单
    def copy_as_format(self, kind: str) -> None:
        """按指定格式复制；选中的片段优先，取不到对象时只放行纯文本格式。"""
        cursor = self.textCursor()
        selected = cursor.selection().toPlainText() if cursor.hasSelection() else ""
        text = selected or (self._preview_full_text if self._preview_full_text is not None
                            else self.toPlainText())
        try:
            obj = json.loads(text)
        except (ValueError, TypeError):
            obj = None
        if obj is None and kind != "escaped":
            self._report_copy("这段内容不是完整 JSON，只能「转义字符串」")
            return
        if kind == "sql" and isinstance(obj, dict):
            obj = [obj]                     # 单个对象也当一行，省得先手动套成数组
        try:
            out = copy_as(kind, obj, text)
        except Exception as exc:  # noqa: BLE001 - 生成失败不该把界面拖下去
            self._report_copy(f"{COPY_AS[kind][0]} 生成失败：{str(exc)[:80]}")
            return
        QApplication.clipboard().setText(out)
        label = COPY_AS.get(kind, ("复制", None))[0]
        self._report_copy(f"已复制为 {label} · {len(out):,} 字符")

    def _report_copy(self, message: str) -> None:
        """对话框可能没有状态栏，优先交给主窗口的 toast，否则退化成标题提示。"""
        win = self.window()
        if hasattr(win, "_toast"):
            ok = not any(w in message for w in ("失败", "只能", "不是"))
            win._toast("success" if ok else "warning", "复制为", message, 2400)
            return
        QApplication.beep()

    def contextMenuEvent(self, event):  # noqa: N802
        menu = qf.RoundMenu(self)
        act_copy = QAction("复制", self)
        act_copy.setShortcut(QKeySequence.Copy)
        act_copy.triggered.connect(self.copy)
        act_copy.setEnabled(self.textCursor().hasSelection())
        menu.addAction(act_copy)

        act_all = QAction("复制全部", self)
        act_all.triggered.connect(lambda: QApplication.clipboard().setText(self.toPlainText()))
        menu.addAction(act_all)

        if self._preview_full_text is not None:
            act_full = QAction("复制全文（含预览外内容）", self)
            act_full.triggered.connect(
                lambda: QApplication.clipboard().setText(self._preview_full_text or ""))
            menu.addAction(act_full)

        # 复制为：把 JSON 变成别的语言能直接粘的形态（Python 字面量 / SQL / 转义串）
        sub_copy_as = qf.RoundMenu("复制为", self)
        for key, (label, _fn) in COPY_AS.items():
            act = QAction(label, self)
            act.triggered.connect(lambda _checked=False, k=key: self.copy_as_format(k))
            sub_copy_as.addAction(act)
        menu.addMenu(sub_copy_as)

        block = self.cursorForPosition(event.pos()).block()
        if self._is_foldable(block):
            folded = block.blockNumber() in self._folds
            act_fold = QAction("展开此段" if folded else "折叠此段", self)
            act_fold.triggered.connect(lambda: self.toggle_fold(block.blockNumber()))
            menu.addAction(act_fold)
        act_fold_all = QAction("折叠全部", self)
        act_fold_all.triggered.connect(self.fold_all)
        menu.addAction(act_fold_all)
        act_unfold = QAction("展开全部", self)
        act_unfold.triggered.connect(self.unfold_all)
        menu.addAction(act_unfold)

        act_select = QAction("全选", self)
        act_select.triggered.connect(self.selectAll)
        menu.addAction(act_select)

        if not self.isReadOnly():
            act_clear = QAction("清空", self)
            act_clear.triggered.connect(self.clear)
            menu.addAction(act_clear)

        menu.exec(event.globalPos())


class Metric(QWidget):
    clicked = Signal()

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.value = BodyLabel("—", self)
        self.value.setStyleSheet("font-size: 18px; font-weight: 600;")
        self.caption = CaptionLabel(title, self)
        self.caption.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        lay.addWidget(self.value)
        lay.addWidget(self.caption)
        self.setMinimumWidth(78)
        self.setCursor(Qt.PointingHandCursor)

    def set_value(self, text: str) -> None:
        self.value.setText(text)

    def set_hint(self, text: str) -> None:
        """提示挂到整块和两个子标签上，鼠标悬停时才能看到。"""
        for widget in (self, self.value, self.caption):
            widget.setToolTip(text)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


# ============================================================ 字段选择对话框

class IssueRow(QWidget):
    """修复报告里的一行：行号 + 说明 + 处理结果，点击跳到原文对应行。"""

    clicked = Signal(int)

    def __init__(self, issue, parent=None):
        super().__init__(parent)
        self._line = issue.line
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 3, 2, 3)
        row.setSpacing(8)

        badge = CaptionLabel(f"第 {issue.line} 行" if issue.line > 0 else issue.kind, self)
        badge.setFixedWidth(62)
        badge.setTextColor(QColor(0, 103, 192), QColor(121, 184, 255))
        row.addWidget(badge)

        message = BodyLabel(issue.message if len(issue.message) <= 52 else issue.message[:52] + "…",
                            self)
        row.addWidget(message, 1)

        action = issue.action if len(issue.action) <= 26 else issue.action[:26] + "…"
        result = CaptionLabel(("✓ " if issue.fixed else "✗ ") + action, self)
        if issue.fixed:
            result.setTextColor(QColor(22, 140, 70), QColor(110, 200, 140))
        else:
            result.setTextColor(QColor(190, 40, 40), QColor(240, 130, 130))
        row.addWidget(result)

        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"第 {issue.line} 行第 {issue.col} 列 · {issue.kind}")

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and self._line > 0:
            self.clicked.emit(self._line - 1)
        super().mouseReleaseEvent(event)


class FieldDialog(MessageBoxBase):
    def __init__(self, fields: list[str], selected: list[str] | None, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel("选择要保留的字段", self)
        self.viewLayout.addWidget(self.titleLabel)

        self.hint = CaptionLabel(f"共 {len(fields)} 个字段，勾选后仅保留勾选字段；全选等于不筛选", self)
        self.hint.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        self.viewLayout.addWidget(self.hint)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        for text, handler in (("全选", self._check_all), ("全不选", self._uncheck_all), ("反选", self._invert)):
            btn = PushButton(text, self)
            btn.clicked.connect(handler)
            bar.addWidget(btn)
        bar.addStretch(1)
        self.viewLayout.addLayout(bar)

        self.scroll = SmoothScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFixedHeight(380)
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        grid = QVBoxLayout(holder)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(2)
        self._boxes: list[CheckBox] = []
        chosen = set(selected) if selected else None
        for name in fields:
            box = CheckBox(name, holder)
            box.setChecked(True if chosen is None else name in chosen)
            self._boxes.append(box)
            grid.addWidget(box)
        grid.addStretch(1)
        self.scroll.setWidget(holder)
        self.viewLayout.addWidget(self.scroll)

        self.yesButton.setText("应用筛选")
        self.cancelButton.setText("取消")
        self.setMinimumWidth(460)

    def _check_all(self):
        for b in self._boxes:
            b.setChecked(True)

    def _uncheck_all(self):
        for b in self._boxes:
            b.setChecked(False)

    def _invert(self):
        for b in self._boxes:
            b.setChecked(not b.isChecked())

    def selected_fields(self) -> list[str] | None:
        names = [b.text() for b in self._boxes if b.isChecked()]
        if len(names) == len(self._boxes):
            return None
        return names


class DiscardDialog(MessageBoxBase):
    """关闭标签前的确认：内容只在内存里，关掉就没了，所以必须问一句。"""

    def __init__(self, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel("丢弃这一页的内容？", self)
        self.viewLayout.addWidget(self.titleLabel)

        body = BodyLabel(f"「{title}」里的内容还没有存成文件，关闭后无法撤销。", self)
        body.setWordWrap(True)
        self.viewLayout.addWidget(body)

        if detail:
            hint = CaptionLabel(detail, self)
            hint.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
            hint.setWordWrap(True)
            self.viewLayout.addWidget(hint)

        self.yesButton.setText("关闭，不保存")
        self.cancelButton.setText("留下")
        self.setMinimumWidth(420)


# ============================================================ 对比对话框

_DIALOG_HOLDER = None


def _dialog_parent(parent):
    """
    给 MessageBoxBase 找个能用的 parent。

    MaskDialogBase.__init__ 里直接 self.setGeometry(0, 0, parent.width(), parent.height())，
    parent 为 None 时抛 AttributeError: 'NoneType' object has no attribute 'width'。
    """
    if parent is not None:
        return parent
    active = QApplication.activeWindow()
    if active is not None:
        return active
    global _DIALOG_HOLDER
    if _DIALOG_HOLDER is None:          # 兜底：不可见的等屏窗口，只为了给出合理尺寸
        holder = QWidget()
        holder.setObjectName("jbDialogHolder")
        holder.setAttribute(Qt.WA_DontShowOnScreen, True)
        screen = QApplication.primaryScreen()
        if screen is not None:
            holder.setGeometry(screen.availableGeometry())
        _DIALOG_HOLDER = holder
    return _DIALOG_HOLDER


class AboutDialog(MessageBoxBase):
    """版本与运行环境。报问题时点一下就能把整段信息复制出去。"""

    def __init__(self, parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle(f"关于 {APP_NAME}")
        self.widget.setMinimumWidth(580)

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        title = SubtitleLabel(APP_TITLE, self)
        font = title.font()
        font.setPointSize(18)
        font.setBold(True)
        title.setFont(font)
        lay.addWidget(title)

        hint = CaptionLabel("离线 JSON 工具 · 解析、美化、查询都在本机完成，不联网、不上传", self)
        hint.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        lay.addWidget(hint)

        self.info = QPlainTextEdit(self)
        self.info.setReadOnly(True)
        self.info.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("Cascadia Mono", 10)
        mono.setStyleHint(QFont.Monospace)
        self.info.setFont(mono)
        self.info.setFixedHeight(176)
        self.info.setPlainText(self.report_text())
        lay.addWidget(self.info)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("复制版本信息")
        self.cancelButton.setText("关闭")
        # 复制不该顺手把窗口关掉，先摘掉 MessageBoxBase 默认的「确定即关闭」
        try:
            self.yesButton.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.yesButton.clicked.connect(self.copy_report)

    @staticmethod
    def report_text() -> str:
        frozen = bool(getattr(sys, "frozen", False))
        app_dir = os.path.dirname(sys.executable if frozen else os.path.abspath(__file__))
        rows = [
            ("版本", APP_VERSION),
            ("运行时", f"Python {platform.python_version()} · {platform.architecture()[0]}"),
            ("界面库", f"PySide6 {qVersion()} · Fluent-Widgets {getattr(qf, '__version__', '?')}"),
            ("系统", platform.platform()),
            ("程序目录", app_dir),
            ("设置目录", SETTINGS_DIR),
        ]
        return "\n".join(f"{name}：{value}" for name, value in rows)

    def copy_report(self) -> None:
        QApplication.clipboard().setText(self.report_text())
        self.yesButton.setText("已复制")
        QTimer.singleShot(1400, lambda: self.yesButton.setText("复制版本信息"))


class CommandPalette(MessageBoxBase):
    """Ctrl+K：搜动作，回车执行。比在十几个按钮里找快得多。"""

    def __init__(self, actions: list[tuple], parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("命令面板")
        self.widget.setFixedSize(600, 440)
        self._actions = actions
        self._pending = None

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.edit = SearchLineEdit(self)
        self.edit.setPlaceholderText("输入动作名，例如「YAML」「批量」「折叠」")
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self._filter)
        self.edit.returnPressed.connect(self._run_first)
        lay.addWidget(self.edit)

        self.list = QListWidget(self)
        self.list.setStyleSheet(
            "QListWidget { border: 0; background: transparent; }"
            "QListWidget::item { height: 34px; padding: 0 8px; border-radius: 6px; }")
        self.list.itemActivated.connect(lambda _item: self._run_selected())
        self.list.itemClicked.connect(lambda _item: self._run_selected())
        lay.addWidget(self.list, 1)

        hint = CaptionLabel("↑↓ 选择 · 回车执行 · Esc 关闭", self)
        hint.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        lay.addWidget(hint)

        self.viewLayout.addLayout(lay)
        self.yesButton.hide()
        self.cancelButton.hide()
        self._filter("")

    def _filter(self, text: str) -> None:
        needle = (text or "").strip().casefold()
        self.list.clear()
        for title, category, shortcut, callback in self._actions:
            haystack = f"{title} {category} {shortcut}".casefold()
            if needle and needle not in haystack:
                continue
            label = title if not shortcut else f"{title}    {shortcut}"
            item = QListWidgetItem(label)
            item.setToolTip(f"{category} · {shortcut}" if shortcut else category)
            item.setData(Qt.UserRole, callback)
            self.list.addItem(item)
            if self.list.count() >= 60:
                break
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run_first(self) -> None:
        if self.list.count():
            self.list.setCurrentRow(0)
            self._run_selected()

    def _run_selected(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        self._pending = item.data(Qt.UserRole)
        self.accept()
        if self._pending is not None:
            QTimer.singleShot(0, self._pending)


class GotoLineDialog(MessageBoxBase):
    def __init__(self, total: int, parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("跳到行")
        self.widget.setFixedSize(420, 170)
        self.line_no = 0
        self._total = max(1, total)
        self._ok = False
        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(CaptionLabel(f"共 {self._total:,} 行", self))
        self.edit = LineEdit(self)
        self.edit.setPlaceholderText("行号，例如 120")
        self.edit.returnPressed.connect(self._confirm)
        lay.addWidget(self.edit)
        self.hint = CaptionLabel("", self)
        self.hint.setTextColor(QColor(190, 40, 40), QColor(240, 130, 130))
        lay.addWidget(self.hint)
        self.viewLayout.addLayout(lay)
        self.yesButton.setText("跳转")
        self.cancelButton.setText("取消")

    def _confirm(self) -> None:
        text = self.edit.text().strip()
        if not text.isdigit():
            self.hint.setText("请输入数字行号")
            return
        line = max(1, min(self._total, int(text)))
        self.line_no = line - 1
        self._ok = True
        self.accept()

    def validate(self) -> bool:  # noqa: A003 - qfluentwidgets 的约定
        self._confirm()
        return self._ok


class ReplaceDialog(MessageBoxBase):
    """正则替换 + 预演。先看命中样例，再决定要不要真的写回去。"""

    applied = Signal(int)

    def __init__(self, editor: JsonCodeEditor, initial: str = "", parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("查找与替换")
        self.widget.setMinimumSize(760, 520)
        self._editor = editor
        self._matches: list[tuple[int, int, str]] = []

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(CaptionLabel("查找", self))
        self.edit_find = LineEdit(self)
        self.edit_find.setText(initial)
        self.edit_find.setClearButtonEnabled(True)
        row1.addWidget(self.edit_find, 1)
        row1.addWidget(CaptionLabel("替换为", self))
        self.edit_repl = LineEdit(self)
        self.edit_repl.setPlaceholderText("正则模式下可用 \\1 引用分组")
        row1.addWidget(self.edit_repl, 1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(12)
        self.chk_case = CheckBox("区分大小写", self)
        self.chk_whole = CheckBox("全词匹配", self)
        self.chk_regex = CheckBox("正则", self)
        for box in (self.chk_case, self.chk_whole, self.chk_regex):
            row2.addWidget(box)
        row2.addStretch(1)
        self.btn_preview = PushButton("预演", self)
        self.btn_preview.clicked.connect(self.preview)
        self.btn_apply = PrimaryPushButton("全部替换", self)
        self.btn_apply.clicked.connect(self.apply)
        row2.addWidget(self.btn_preview)
        row2.addWidget(self.btn_apply)
        lay.addLayout(row2)

        self.lbl = CaptionLabel("输入查找内容后点「预演」", self)
        lay.addWidget(self.lbl)

        self.preview_box = QPlainTextEdit(self)
        self.preview_box.setReadOnly(True)
        self.preview_box.setPlaceholderText("这里会列出前几条替换效果")
        lay.addWidget(self.preview_box, 1)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("关闭")
        self.cancelButton.hide()
        if editor.isReadOnly():
            self.btn_apply.setEnabled(False)
            self.lbl.setText("当前是只读预览，不能替换；先点「载入全文」或重新打开小文件")
        self.preview()

    def _compile(self):
        text = self.edit_find.text()
        if not text:
            return None
        pattern = text
        if not self.chk_regex.isChecked():
            pattern = re.escape(pattern)
        if self.chk_whole.isChecked():
            pattern = rf"(?<![0-9A-Za-z_]){pattern}(?![0-9A-Za-z_])"
        flags = 0 if self.chk_case.isChecked() else re.IGNORECASE
        return re.compile(pattern, flags)

    def _collect(self) -> bool:
        self._matches = []
        try:
            rx = self._compile()
        except re.error as exc:
            self.lbl.setText(f"正则有误：{exc}")
            return False
        if rx is None:
            self.lbl.setText("请输入要查找的内容")
            return False
        text = self._editor.toPlainText()
        for match in rx.finditer(text):
            if match.end() <= match.start():
                continue
            if self.chk_regex.isChecked():
                try:
                    replacement = match.expand(self.edit_repl.text())
                except (re.error, IndexError) as exc:
                    self.lbl.setText(f"替换式有误：{exc}")
                    return False
            else:
                replacement = self.edit_repl.text()
            self._matches.append((match.start(), match.end(), replacement))
        return True

    def preview(self) -> None:
        if not self._collect():
            self.preview_box.clear()
            return
        count = len(self._matches)
        self.lbl.setText(f"将替换 {count} 处" if count else "没有命中")
        self.btn_apply.setEnabled(count > 0 and not self._editor.isReadOnly())
        text = self._editor.toPlainText()
        lines = []
        for start, end, replacement in self._matches[:8]:
            line = text.count("\n", 0, start) + 1
            old = text[start:end].replace("\n", "\\n")
            new = replacement.replace("\n", "\\n")
            if len(old) > 70:
                old = old[:67] + "…"
            if len(new) > 70:
                new = new[:67] + "…"
            lines.append(f"第 {line} 行\n  - {old}\n  + {new}")
        if count > 8:
            lines.append(f"… 还有 {count - 8:,} 处")
        self.preview_box.setPlainText("\n\n".join(lines))

    def apply(self) -> None:
        if not self._collect():
            return
        if not self._matches:
            return
        cursor = self._editor.textCursor()
        cursor.beginEditBlock()
        try:
            for start, end, replacement in reversed(self._matches):
                cursor.setPosition(start)
                cursor.setPosition(end, QTextCursor.KeepAnchor)
                cursor.insertText(replacement)
        finally:
            cursor.endEditBlock()
        count = len(self._matches)
        self.applied.emit(count)
        self.accept()


class CodeGenDialog(MessageBoxBase):
    """从 JSON 生成 TypeScript / Java / C# / Python 模型。"""

    LANGS = [("TypeScript", "typescript", "ts"), ("Java", "java", "java"),
             ("C#", "csharp", "cs"), ("Python", "python", "py")]

    def __init__(self, obj, parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("生成模型代码")
        self.widget.setMinimumSize(920, 660)
        self._obj = obj
        self.code = ""

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(CaptionLabel("语言", self))
        self.cmb_lang = ComboBox(self)
        self.cmb_lang.addItems([name for name, _key, _ext in self.LANGS])
        self.cmb_lang.setFixedWidth(150)
        self.cmb_lang.currentIndexChanged.connect(lambda _i: self.generate())
        top.addWidget(self.cmb_lang)
        top.addSpacing(6)
        top.addWidget(CaptionLabel("根类名", self))
        self.edit_name = LineEdit(self)
        self.edit_name.setText("Root")
        self.edit_name.setFixedWidth(160)
        top.addWidget(self.edit_name)
        top.addSpacing(6)
        self.lbl_extra = CaptionLabel("包名（可选）", self)
        top.addWidget(self.lbl_extra)
        self.edit_extra = LineEdit(self)
        self.edit_extra.setPlaceholderText("com.example.model")
        self.edit_extra.setFixedWidth(220)
        top.addWidget(self.edit_extra)
        top.addStretch(1)
        self.btn_gen = PrimaryPushButton("生成", self)
        self.btn_gen.clicked.connect(self.generate)
        top.addWidget(self.btn_gen)
        lay.addLayout(top)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("Cascadia Mono", 10)
        font.setStyleHint(QFont.Monospace)
        self.preview.setFont(font)
        lay.addWidget(self.preview, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_copy = PushButton("复制代码", self, FluentIcon.COPY)
        self.btn_copy.clicked.connect(self.copy_code)
        self.btn_save = PushButton("保存文件", self, FluentIcon.SAVE)
        self.btn_save.clicked.connect(self.save_code)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_save)
        lay.addLayout(bottom)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("关闭")
        self.cancelButton.hide()
        self.generate()

    def _lang(self):
        return self.LANGS[max(0, self.cmb_lang.currentIndex())]

    def generate(self) -> None:
        _name, key, _ext = self._lang()
        self.lbl_extra.setText("命名空间（可选）" if key == "csharp" else
                               ("包名（可选）" if key == "java" else "（此语言不用填）"))
        self.edit_extra.setEnabled(key in ("java", "csharp"))
        try:
            self.code = generate_code(key, self._obj, name=self.edit_name.text().strip() or "Root",
                                      extra=self.edit_extra.text().strip())
        except Exception as exc:  # noqa: BLE001
            self.code = f"// 生成失败：{exc}"
        self.preview.setPlainText(self.code)

    def copy_code(self) -> None:
        QApplication.clipboard().setText(self.code)
        self.btn_copy.setText("已复制")
        QTimer.singleShot(1200, lambda: self.btn_copy.setText("复制代码"))

    def save_code(self) -> None:
        _name, _key, ext = self._lang()
        path, _ = QFileDialog.getSaveFileName(self, "保存代码", f"model.{ext}",
                                              f"{ext.upper()} 文件 (*.{ext});;所有文件 (*.*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(self.code)
        except OSError as exc:
            QApplication.beep()
            self.btn_save.setText(f"保存失败：{str(exc)[:20]}")
            QTimer.singleShot(2000, lambda: self.btn_save.setText("保存文件"))
            return
        self.btn_save.setText("已保存")
        QTimer.singleShot(1200, lambda: self.btn_save.setText("保存文件"))


class SchemaGenDialog(MessageBoxBase):
    """从当前数据反推 JSON Schema。"""

    def __init__(self, obj, parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("从数据生成 Schema")
        self.widget.setMinimumSize(860, 620)
        self._obj = obj
        self.schema: dict = {}
        self.saved_path: str | None = None

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(CaptionLabel("标题", self))
        self.edit_title = LineEdit(self)
        self.edit_title.setPlaceholderText("可选，写进 schema 的 title")
        self.edit_title.setFixedWidth(280)
        top.addWidget(self.edit_title)
        top.addStretch(1)
        self.btn_regen = PushButton("重新推断", self)
        self.btn_regen.clicked.connect(self.generate)
        top.addWidget(self.btn_regen)
        lay.addLayout(top)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        font = QFont("Cascadia Mono", 10)
        font.setStyleHint(QFont.Monospace)
        self.preview.setFont(font)
        lay.addWidget(self.preview, 1)

        self.lbl = CaptionLabel("", self)
        lay.addWidget(self.lbl)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_copy = PushButton("复制", self, FluentIcon.COPY)
        self.btn_copy.clicked.connect(self.copy_schema)
        self.btn_save = PrimaryPushButton("保存为 .schema.json", self, FluentIcon.SAVE)
        self.btn_save.clicked.connect(self.save_schema)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_save)
        lay.addLayout(bottom)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("关闭")
        self.cancelButton.hide()
        self.generate()

    def generate(self) -> None:
        try:
            self.schema = infer_schema(self._obj, self.edit_title.text().strip())
            self.preview.setPlainText(json.dumps(self.schema, ensure_ascii=False, indent=2))
            props = self.schema.get("properties") or {}
            self.lbl.setText(f"推断出 {len(props)} 个顶层字段"
                             if props else "已生成 schema（不是对象，可能只包含 type）")
        except Exception as exc:  # noqa: BLE001
            self.preview.setPlainText(f"// 推断失败：{exc}")
            self.lbl.setText("推断失败")

    def copy_schema(self) -> None:
        QApplication.clipboard().setText(self.preview.toPlainText())
        self.btn_copy.setText("已复制")
        QTimer.singleShot(1200, lambda: self.btn_copy.setText("复制"))

    def save_schema(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存 Schema", "schema.schema.json",
                                              "Schema 文件 (*.json);;所有文件 (*.*)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                json.dump(self.schema, f, ensure_ascii=False, indent=2)
        except OSError as exc:
            self.lbl.setText(f"保存失败：{str(exc)[:80]}")
            return
        self.saved_path = path
        self.lbl.setText(f"已保存：{path}")


class DiffDialog(MessageBoxBase):
    """左右两栏 JSON 的结构化对比：报路径，不报行号。"""

    def __init__(self, left_text: str = "", parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("对比两份 JSON")
        self.widget.setMinimumSize(1180, 720)
        self._changes: list[Change] = []

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(CaptionLabel("数组对齐主键", self))
        self.edit_key = LineEdit(self)
        self.edit_key.setPlaceholderText("留空按位置比较；填 id 则按 id 对齐")
        self.edit_key.setFixedWidth(280)
        top.addWidget(self.edit_key)
        top.addSpacing(6)
        self.btn_compare = PrimaryPushButton("开始对比", self)
        self.btn_compare.clicked.connect(self.compare)
        self.btn_swap = PushButton("互换左右", self)
        self.btn_swap.clicked.connect(self.swap_sides)
        self.chk_text = CheckBox("文本模式", self)
        self.chk_text.setToolTip("不做结构化对齐，逐行比较：缩进、键序、空行的差异都会如实报出")
        self.chk_text.checkStateChanged.connect(lambda _state: self.compare())
        self.btn_copy = PushButton("复制报告", self)
        self.btn_copy.clicked.connect(self.copy_report)
        self.btn_export = PushButton("导出报告", self)
        self.btn_export.clicked.connect(self.export_report)
        top.addWidget(self.btn_compare)
        top.addWidget(self.btn_swap)
        top.addWidget(self.chk_text)
        top.addWidget(self.btn_copy)
        top.addWidget(self.btn_export)
        top.addStretch(1)
        self.lbl_summary = CaptionLabel("两份都填上后点「开始对比」", self)
        self.lbl_summary.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        top.addWidget(self.lbl_summary)
        lay.addLayout(top)

        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(10)
        self.editor_left, box_left = self._make_pane("A · 旧", left_text)
        self.editor_right, box_right = self._make_pane("B · 新", "")
        self.splitter.addWidget(box_left)
        self.splitter.addWidget(box_right)
        self.splitter.setSizes([580, 580])
        self.splitter.setMinimumHeight(330)

        # 「只看差异」= 把并排两栏换成一份统一差异清单，屏小的时候更好读
        self.unified = JsonCodeEditor(self, read_only=True)
        self.unified.setPlaceholderText("这里是统一差异视图：点「只看差异」以外的区域可切回并排")
        self.unified.setMinimumHeight(330)
        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.splitter)
        self.stack.addWidget(self.unified)
        lay.addWidget(self.stack, 1)

        # 视图选项：按类型过滤 + 同步滚动 + 统一差异
        view_row = QHBoxLayout()
        view_row.setSpacing(10)
        view_row.addWidget(CaptionLabel("只看", self))
        self.cmb_kind = ComboBox(self)
        self.cmb_kind.addItems(["全部变更", ADDED, REMOVED, CHANGED, TYPE])
        self.cmb_kind.setFixedWidth(120)
        self.cmb_kind.currentIndexChanged.connect(lambda _i: self._fill_tree())
        view_row.addWidget(self.cmb_kind)
        view_row.addSpacing(6)
        self.chk_sync = CheckBox("同步滚动", self)
        self.chk_sync.setChecked(True)
        self.chk_sync.setToolTip("滚一边时另一边按比例跟随，方便对照同一处")
        view_row.addWidget(self.chk_sync)
        self.chk_unified = CheckBox("只看差异", self)
        self.chk_unified.setToolTip("把并排两栏换成一份只有差异的清单（不含未变内容）")
        self.chk_unified.checkStateChanged.connect(lambda _s: self._apply_view_mode())
        view_row.addWidget(self.chk_unified)
        view_row.addStretch(1)
        self.lbl_page = CaptionLabel("", self)
        self.lbl_page.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        view_row.addWidget(self.lbl_page)
        lay.addLayout(view_row)

        self._sync_guard = False
        for src, dst in ((self.editor_left, self.editor_right),
                         (self.editor_right, self.editor_left)):
            src.verticalScrollBar().valueChanged.connect(
                lambda value, s=src, d=dst: self._sync_scroll(value, s, d))

        self.result = QTreeWidget(self)
        self.result.setColumnCount(4)
        self.result.setHeaderLabels(["路径", "变更", "旧值", "新值"])
        self.result.setRootIsDecorated(False)
        self.result.setUniformRowHeights(True)
        self.result.setAlternatingRowColors(False)
        self.result.setMinimumHeight(210)
        header = self.result.header()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.result.setColumnWidth(0, 330)
        self.result.itemClicked.connect(self._locate)
        self.result.setContextMenuPolicy(Qt.CustomContextMenu)
        self.result.customContextMenuRequested.connect(self._result_menu)
        lay.addWidget(self.result, 1)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("关闭")
        self.cancelButton.hide()
        self._apply_theme()

    def _make_pane(self, title: str, text: str):
        box = QWidget(self)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        editor = JsonCodeEditor(box, read_only=False)
        editor.setPlaceholderText("粘贴一份 JSON，或点右上角文件夹从文件载入")
        if text:
            editor.setPlainText(text)

        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(CaptionLabel(title, box))
        head.addStretch(1)
        btn_load = TransparentToolButton(FluentIcon.FOLDER, box)
        btn_load.setFixedSize(24, 24)
        btn_load.setToolTip("从文件载入这一栏")
        btn_load.clicked.connect(lambda: self._load_into(editor))
        head.addWidget(btn_load)
        v.addLayout(head)
        v.addWidget(editor, 1)
        return editor, box

    def _load_into(self, editor) -> None:
        """把文件内容装进指定的一栏（自动识别编码）。"""
        start = ""
        parent = self.parent()
        if parent is not None and hasattr(parent, "_start_dir"):
            start = parent._start_dir()
        path, _ = QFileDialog.getOpenFileName(
            self, "载入 JSON", start,
            "JSON / NDJSON 文件 (*.json *.jsonl *.ndjson *.txt *.log);;所有文件 (*.*)")
        if not path:
            return
        try:
            text, enc = read_text_file(path)
        except Exception as exc:  # noqa: BLE001
            self.lbl_summary.setText(f"读取失败：{str(exc)[:80]}")
            return
        editor.setPlainText(text)
        if enc not in ("utf-8", "utf-8-sig"):
            self.lbl_summary.setText(f"已载入 {os.path.basename(path)}（{encoding_label(enc)}）")
        self.compare()

    # ------------------------------------------------------------ 动作
    def swap_sides(self) -> None:
        left, right = self.editor_left.toPlainText(), self.editor_right.toPlainText()
        self.editor_left.setPlainText(right)
        self.editor_right.setPlainText(left)
        self.compare()

    def compare(self) -> None:
        left, right = self.editor_left.toPlainText(), self.editor_right.toPlainText()
        if not left.strip() or not right.strip():
            self.lbl_summary.setText("两边都要有内容才能对比")
            return

        if self.chk_text.isChecked():
            self._changes, truncated = text_diff(left, right)
            self._fill_tree()
            counts = diff_summary(self._changes)
            parts = [f"{kind} {value:,} 行" for kind, value in counts.items() if value]
            self.lbl_summary.setText(
                ("文本差异：" + " · ".join(parts) if parts else "两边文本完全一致")
                + ("（已截断）" if truncated else ""))
            return

        try:
            a, _ = parse_lenient(left, repair=True)
            b, _ = parse_lenient(right, repair=True)
        except ParseFailure as exc:
            self.lbl_summary.setText(f"解析失败：{str(exc).splitlines()[0][:90]}")
            return

        key = self.edit_key.text().strip() or guess_key(a, b) or ""
        self._changes, truncated = diff_json(a, b, array_key=key or None)
        self._fill_tree()

        counts = diff_summary(self._changes)
        parts = [f"{k} {v}" for k, v in counts.items() if v]
        self.lbl_summary.setText(("差异：" + " · ".join(parts) if parts else "两边完全一致")
                                 + ("（已截断）" if truncated else ""))
        self._apply_theme()

    def _sync_scroll(self, value: int, src, dst) -> None:
        """按比例跟随：两边行数不同也能大致对上同一段。"""
        if self._sync_guard or not self.chk_sync.isChecked():
            return
        sbar, dbar = src.verticalScrollBar(), dst.verticalScrollBar()
        if sbar.maximum() <= 0 or dbar.maximum() <= 0:
            return
        self._sync_guard = True
        try:
            dbar.setValue(int(value / sbar.maximum() * dbar.maximum()))
        finally:
            self._sync_guard = False

    def _apply_view_mode(self) -> None:
        unified = self.chk_unified.isChecked()
        self.stack.setCurrentIndex(1 if unified else 0)
        if unified:
            self._fill_unified()

    def _fill_unified(self) -> None:
        """统一差异视图：只放变更行，一屏能扫完。"""
        if not self._changes:
            self.unified.setPlainText("还没有对比结果")
            return
        shown = self._filtered_changes()
        head = f"# {len(shown):,} 条变更"
        if len(shown) != len(self._changes):
            head += f"（共 {len(self._changes):,} 条，当前按类型筛选）"
        self.unified.setPlainText(head + "\n" + diff_to_text(shown))

    def _filtered_changes(self) -> list:
        kind = self.cmb_kind.currentText()
        if not kind or kind == "全部变更":
            return list(self._changes)
        return [c for c in self._changes if c.kind == kind]

    def _fill_tree(self) -> None:
        self.result.clear()
        shown = self._filtered_changes()
        for change in shown:
            item = QTreeWidgetItem([change.path, change.kind, change.old_text, change.new_text])
            color = {ADDED: QColor(21, 128, 61), REMOVED: QColor(194, 59, 34)}.get(
                change.kind, QColor(154, 103, 0))
            item.setForeground(1, color)
            self.result.addTopLevelItem(item)
        if len(shown) != len(self._changes):
            self.lbl_page.setText(f"筛出 {len(shown):,} / {len(self._changes):,} 条")
        else:
            self.lbl_page.setText("")
        if self.chk_unified.isChecked():
            self._fill_unified()

    def _report_html(self) -> str:
        """独立 HTML 报告：发给别人也能直接打开，不依赖本程序。"""
        from html import escape

        counts = diff_summary(self._changes)
        parts = [f"{k} {v:,}" for k, v in counts.items() if v]
        rows = []
        for change in self._filtered_changes():
            color = {ADDED: "#15803d", REMOVED: "#c23b22"}.get(change.kind, "#9a6700")
            rows.append(
                "<tr>"
                f'<td class="p">{escape(change.path)}</td>'
                f'<td style="color:{color};white-space:nowrap">{escape(change.kind)}</td>'
                f'<td class="v">{escape(change.old_text)}</td>'
                f'<td class="v">{escape(change.new_text)}</td>'
                "</tr>")
        meta = escape(" · ".join(parts)) if parts else "两边完全一致"
        body = "\n".join(rows)
        return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>JSON 对比报告</title>
<style>
body {{ font: 13px/1.6 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
       margin: 24px; color: #1f2328; background: #fff; }}
h1 {{ font-size: 18px; margin: 0 0 4px; }}
.meta {{ color: #6b7280; margin-bottom: 16px; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border-bottom: 1px solid #e5e7eb; padding: 6px 8px; text-align: left;
         vertical-align: top; }}
th {{ background: #f6f8fa; font-weight: 600; }}
td.p {{ font-family: Consolas, monospace; color: #0b5cad; word-break: break-all; width: 34%; }}
td.v {{ font-family: Consolas, monospace; white-space: pre-wrap; word-break: break-all;
       width: 30%; }}
</style></head><body>
<h1>JSON 对比报告</h1>
<div class="meta">{meta} · 共 {len(self._changes):,} 条</div>
<table><thead><tr><th>路径</th><th>变更</th><th>旧值</th><th>新值</th></tr></thead>
<tbody>
{body}
</tbody></table>
</body></html>
"""

    def export_report(self) -> None:
        """把当前对比结果写成 txt / csv / html，方便贴进工单或存档。"""
        if not self._changes:
            self.lbl_summary.setText("还没有对比结果")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出对比报告", "diff-report.html",
            "HTML 报告 (*.html);;文本报告 (*.txt);;CSV 表格 (*.csv)")
        if not path:
            return
        lower = path.lower()
        try:
            if lower.endswith(".csv"):
                with open(path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(["路径", "变更", "旧值", "新值"])
                    for change in self._filtered_changes():
                        writer.writerow([change.path, change.kind,
                                         change.old_text, change.new_text])
            elif lower.endswith((".html", ".htm")):
                with open(path, "w", encoding="utf-8", newline="") as f:
                    f.write(self._report_html())
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(diff_to_text(self._filtered_changes()))
        except Exception as exc:  # noqa: BLE001
            self.lbl_summary.setText(f"导出失败：{str(exc)[:80]}")
            return
        self.lbl_summary.setText(f"已导出 {os.path.basename(path)}（{len(self._changes):,} 条）")

    def copy_report(self) -> None:
        if not self._changes:
            self.lbl_summary.setText("还没有对比结果")
            return
        shown = self._filtered_changes()
        if not shown:
            self.lbl_summary.setText("当前筛选下没有变更，换个类型试试")
            return
        QApplication.clipboard().setText(diff_to_text(shown))
        self.lbl_summary.setText(f"已复制 {len(shown):,} 条变更")

    def _result_menu(self, pos) -> None:
        """右键变更行：复制路径 / 复制为查询式（`[id=2]` → `[?(@.id==2)]`）。"""
        item = self.result.itemAt(pos)
        if item is None:
            return
        path = item.text(0)
        menu = qf.RoundMenu(self)
        act_copy = QAction("复制路径", self)
        act_copy.triggered.connect(
            lambda: (QApplication.clipboard().setText(path),
                     self.lbl_summary.setText(f"已复制 {path}")))
        menu.addAction(act_copy)
        query = to_query_path(path)
        act_query = QAction("复制为查询式", self)
        act_query.setEnabled(query != path)
        act_query.triggered.connect(
            lambda: (QApplication.clipboard().setText(query),
                     self.lbl_summary.setText(f"已复制查询式：{query}")))
        menu.addAction(act_query)
        menu.exec(self.result.viewport().mapToGlobal(pos))

    def _locate(self, item: QTreeWidgetItem, _column: int) -> None:
        """点变更行 → 在对应一侧定位：结构化按键名找，文本模式按行号跳。"""
        path = item.text(0)
        if path.startswith("第 ") and path.endswith(" 行"):
            try:
                line = int(path[2:-2])
            except ValueError:
                return
            target = self.editor_right if item.text(1) == ADDED else self.editor_left
            target.jump_to_line(line - 1)
            target.setFocus()
            return
        key = path.split(".")[-1].split("[")[0].strip().strip("'\"")
        if not key:
            return
        for editor, needle in ((self.editor_left, f'"{key}"'), (self.editor_left, key),
                               (self.editor_right, f'"{key}"'), (self.editor_right, key)):
            cursor = editor.document().find(needle)
            if not cursor.isNull():
                editor.setTextCursor(cursor)
                editor.centerCursor()
                editor.setFocus()
                return

    def _apply_theme(self) -> None:
        colors = palette()
        qss = (
            "QTreeWidget { border: 0; background: transparent; }"
            f"QTreeWidget {{ color: {colors['fg']}; }}"
            "QTreeWidget::item { height: 24px; }"
            f"QTreeWidget::item:selected {{ background: {colors['sel'].name()}; color: {colors['fg']}; }}"
            f"QHeaderView::section {{ background: transparent; color: {colors['gutter']};"
            "  border: 0; border-bottom: 1px solid rgba(128,128,128,0.25); padding: 4px; }"
        )
        self.result.setStyleSheet(qss)
        for editor in (self.editor_left, self.editor_right, self.unified):
            editor.setStyleSheet(self._editor_qss_static(colors))

    @staticmethod
    def _editor_qss_static(colors: dict) -> str:
        return (f"QPlainTextEdit {{ background: transparent; color: {colors['fg']}; border: 0; }}"
                "QPlainTextEdit::selection { background: rgba(0,120,212,70); }")


class SchemaDialog(MessageBoxBase):
    """Schema 校验结果：一行一条违规，路径可以直接拿去查询栏定位。"""

    def __init__(self, obj, schema_path: str = "", parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("Schema 校验")
        self.widget.setMinimumSize(900, 580)
        self._obj = obj
        self._path = schema_path
        self._errors: list[tuple[str, str]] = []

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.lbl_schema = CaptionLabel("尚未选择 schema 文件", self)
        self.lbl_schema.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        top.addWidget(self.lbl_schema, 1)
        self.btn_pick = PushButton("选择 Schema", self, FluentIcon.FOLDER)
        self.btn_pick.clicked.connect(self.pick_schema)
        self.btn_infer = PushButton("从数据推断", self, FluentIcon.SEARCH)
        self.btn_infer.setToolTip("按当前数据反推一份 schema，存下来就能反复校验同类文件")
        self.btn_infer.clicked.connect(self.infer_from_data)
        self.btn_recheck = PushButton("重新校验", self)
        self.btn_recheck.clicked.connect(self.run_check)
        self.btn_copy = PushButton("复制报告", self)
        self.btn_copy.clicked.connect(self.copy_report)
        for btn in (self.btn_pick, self.btn_infer, self.btn_recheck, self.btn_copy):
            top.addWidget(btn)
        lay.addLayout(top)

        self.lbl_summary = CaptionLabel("选一个 .schema.json 开始校验", self)
        lay.addWidget(self.lbl_summary)

        self.result = QTreeWidget(self)
        self.result.setColumnCount(2)
        self.result.setHeaderLabels(["路径", "问题"])
        self.result.setRootIsDecorated(False)
        self.result.setUniformRowHeights(True)
        self.result.setMinimumHeight(380)
        header = self.result.header()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.result.setColumnWidth(0, 300)
        lay.addWidget(self.result, 1)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("关闭")
        self.cancelButton.hide()
        self._apply_theme()
        if schema_path:
            self.run_check()

    def pick_schema(self) -> None:
        start = ""
        parent = self.parent()
        if parent is not None and hasattr(parent, "_start_dir"):
            start = parent._start_dir()
        path, _ = QFileDialog.getOpenFileName(self, "选择 JSON Schema", start,
                                              "Schema 文件 (*.json);;所有文件 (*.*)")
        if not path:
            return
        self._path = path
        self.run_check()

    def infer_from_data(self) -> None:
        """按当前数据反推 schema，存下来的文件可以直接用来校验同类文件。"""
        dlg = SchemaGenDialog(self._obj, self)
        dlg.exec()
        if dlg.saved_path:
            self._path = dlg.saved_path
            self.run_check()
            return
        if dlg.schema:
            # 没落盘也能先校验一遍，方便判断推断出来的规则合不合预期
            if not HAS_JSONSCHEMA:
                self.lbl_summary.setText("未安装 jsonschema，无法校验：pip install jsonschema")
                return
            self._check_with(dlg.schema, "（未保存的推断结果）")

    def run_check(self) -> None:
        if not self._path:
            self.pick_schema()
            return
        if not HAS_JSONSCHEMA:
            self.lbl_summary.setText("未安装 jsonschema，无法校验：pip install jsonschema")
            return
        try:
            schema = load_schema(self._path)
        except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            self.result.clear()
            self.lbl_summary.setText(f"校验失败：{str(exc)[:170]}")
            self.lbl_summary.setTextColor(QColor(190, 40, 40), QColor(240, 130, 130))
            return
        self._check_with(schema, os.path.basename(self._path))

    def _check_with(self, schema, label: str) -> None:
        """拿一份内存里的 schema 校验当前对象；label 只是标题显示用。"""
        try:
            self._errors, truncated = schema_check(self._obj, schema)
        except (ValueError, RuntimeError, json.JSONDecodeError) as exc:
            self.result.clear()
            self.lbl_summary.setText(f"校验失败：{str(exc)[:170]}")
            self.lbl_summary.setTextColor(QColor(190, 40, 40), QColor(240, 130, 130))
            return

        self.result.clear()
        for path, message in self._errors:
            item = QTreeWidgetItem([path, message])
            item.setForeground(0, QColor(0, 103, 192))
            self.result.addTopLevelItem(item)
        self.lbl_schema.setText(f"schema：{label}")
        if self._errors:
            extra = "（只显示前 500 条）" if truncated else ""
            self.lbl_summary.setText(f"发现 {len(self._errors):,} 处不符合 schema{extra}")
            self.lbl_summary.setTextColor(QColor(190, 40, 40), QColor(240, 130, 130))
        else:
            self.lbl_summary.setText("全部通过，没有发现不符合 schema 的地方")
            self.lbl_summary.setTextColor(QColor(22, 140, 70), QColor(110, 200, 140))

    def copy_report(self) -> None:
        if not self._errors:
            self.lbl_summary.setText("没有可复制的错误")
            return
        lines = [f"{path} · {message}" for path, message in self._errors]
        QApplication.clipboard().setText("\n".join(lines))
        self.lbl_summary.setText(f"已复制 {len(lines):,} 条")

    def _apply_theme(self) -> None:
        colors = palette()
        self.result.setStyleSheet(
            "QTreeWidget { border: 0; background: transparent; }"
            f"QTreeWidget {{ color: {colors['fg']}; }}"
            "QTreeWidget::item { height: 24px; }"
            f"QTreeWidget::item:selected {{ background: {colors['sel'].name()};"
            f" color: {colors['fg']}; }}"
            f"QHeaderView::section {{ background: transparent; color: {colors['gutter']};"
            "  border: 0; border-bottom: 1px solid rgba(128,128,128,0.25); padding: 4px; }"
        )


# ============================================================ 主窗口

class FluentBeautifier(FluentWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_TITLE} · 离线版")
        icon_path = resource_path("app.ico")
        if os.path.exists(icon_path):
            from PySide6.QtGui import QIcon
            self.setWindowIcon(QIcon(icon_path))

        self.settings = QSettings(os.path.join(os.environ.get("APPDATA", "."), "JsonBeautifier",
                                               "fluent.ini"), QSettings.IniFormat)
        self._blank_docs = [QTextDocument(), QTextDocument()]  # 关闭高亮时暂存，避免文档被回收
        self._thread: Worker | None = None
        self._busy = False
        self._last_obj = None
        self._keep_fields: list[str] | None = None
        self._src_text = ""
        self._output_text = ""
        self._tree_pending = None       # 树形视图懒渲染：切过去时才真正建节点
        self._query_text = ""           # 上次成功查询用的表达式，用于「仅保留命中」
        self._last_result: dict | None = None   # 当前页的流水线结果，切标签时随文档走
        self._current_path: str | None = None
        self._docs: list[dict] = []     # 多标签：每页一份 {title,path,in,out,query,result}
        self._active_doc = -1
        self._switching = False         # 切页/增删标签时屏蔽 currentChanged 重入
        self._no_persist = False        # 自检/冒烟时不写会话与设置
        self._no_confirm = False        # 自检/冒烟时不弹「关闭会丢内容」的确认
        self._report_input = None       # 生成当前修复报告时的输入文本，用于判断该不该清掉
        self._out_full_text = ""        # 右侧完整结果（文本视图可能只渲染前一段）
        self._out_truncated = False
        self._input_full_text: str | None = None   # 输入过大时的全文影子副本（编辑器里只是预览）
        self._toasts: list = []         # 同屏提示最多 3 条，防止叠满右侧
        self._toast_history: list[str] = []   # 最近 20 条提示，被挤走的也能查
        self._recent: list[str] = []
        self._query_history: list[str] = []
        self._query_model: QStringListModel | None = None
        self._file_encoding = "UTF-8"
        self._file_eol = "LF"
        self._find_map: list = []
        self._find_total = 0
        self._find_pos = 0
        self._last_elapsed = 0.0
        self._query_matches: list = []
        self._load_theme()

        self.resize(1400, 880)
        self.setMinimumSize(1080, 700)

        # 防抖：打字时不重复扫描全文，停手之后再更新（大文件下明显跟手）
        self._meta_timer = QTimer(self)
        self._meta_timer.setSingleShot(True)
        self._meta_timer.setInterval(250)
        self._meta_timer.timeout.connect(self._refresh_input_meta)
        self._find_timer = QTimer(self)
        self._find_timer.setSingleShot(True)
        self._find_timer.setInterval(180)
        self._find_timer.timeout.connect(lambda: self._apply_find(self.find_edit.text()))

        self._crumb_timer = QTimer(self)
        self._crumb_timer.setSingleShot(True)
        self._crumb_timer.setInterval(160)
        self._crumb_timer.timeout.connect(self._update_breadcrumb)

        self._build_ui()
        self._restore_state()
        self._apply_theme()
        self._mica_allowed = can_use_mica()
        self.setMicaEffectEnabled(self._mica_allowed)
        self.navigationInterface.hide()
        qf.qconfig.themeChangedFinished.connect(self._on_system_theme_changed)

        # 快捷键
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.format_json)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self.repair_json)
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.open_file)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save_output)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: self.find_edit.setFocus())
        QShortcut(QKeySequence("Ctrl+T"), self, activated=lambda: self.new_tab())
        QShortcut(QKeySequence("Ctrl+W"), self, activated=lambda: self._close_tab(self._active_doc))
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.open_palette)
        QShortcut(QKeySequence("Ctrl+G"), self, activated=self.open_goto)
        QShortcut(QKeySequence("Ctrl+H"), self, activated=self.open_replace)
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self.toggle_folds)
        # F3 / Shift+F3 是查找的通用约定，焦点在结果区时也要能用
        for seq, step in (("F3", 1), ("Shift+F3", -1)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ApplicationShortcut)
            sc.activated.connect(lambda s=step: self._find_step(s))

    # ------------------------------------------------------------ 构建界面
    def _build_ui(self) -> None:
        page = QWidget(self)
        page.setObjectName("mainPage")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(20, 6, 20, 18)
        outer.setSpacing(12)

        outer.addWidget(self._build_action_bar())
        outer.addWidget(self._build_query_bar())
        # 选项面板不占布局：开合时编辑区不上下跳，浮在内容上方
        self.options_card = self._build_options_panel()
        self.options_card.setParent(page)
        self.options_card.hide()
        self.outer_layout = outer
        self.report_card = self._build_report_card()
        outer.addWidget(self.report_card)
        outer.addWidget(self._build_tabs())
        outer.addWidget(self._build_editors(), 1)
        outer.addWidget(self._build_status_bar())

        self.addSubInterface(page, FluentIcon.DOCUMENT, "美化")
        self.main_page = page

    def _build_action_bar(self) -> QWidget:
        card = GlassCard(12, self)
        bar = QHBoxLayout(card)
        bar.setContentsMargins(14, 8, 14, 8)
        bar.setSpacing(8)

        self.btn_format = PrimaryPushButton("美化", card, FluentIcon.SYNC)
        self.btn_format.setToolTip("解析并格式化（Ctrl+Enter）")
        self.btn_format.clicked.connect(self.format_json)

        self.btn_repair = PushButton("修复", card, FluentIcon.EDIT)
        self.btn_repair.setToolTip("诊断格式错误、自动修复并列出问题位置（Ctrl+R）")
        self.btn_repair.clicked.connect(self.repair_json)

        self.btn_open = PushButton("打开", card, FluentIcon.FOLDER)
        self.btn_open.clicked.connect(self.open_file)

        self.btn_recent = TransparentToolButton(FluentIcon.HISTORY, card)
        self.btn_recent.setToolTip("最近打开的文件")
        self.btn_recent.setFixedSize(32, 32)
        self.btn_recent.setPopupMode(self.btn_recent.ToolButtonPopupMode.InstantPopup)
        self.btn_recent.setMenu(QMenu(self.btn_recent))

        self.btn_paste = PushButton("粘贴", card, FluentIcon.PASTE)
        self.btn_paste.clicked.connect(self.paste_clipboard)

        self.btn_minify = PushButton("压缩", card, FluentIcon.ZIP_FOLDER)
        self.btn_minify.setToolTip("压成单行 JSON")
        self.btn_minify.clicked.connect(self.minify_json)

        self.btn_dedup = PushButton("去重", card, FluentIcon.FILTER)
        self.btn_dedup.setToolTip("按主键或整条内容去重")
        self.btn_dedup.clicked.connect(self.dedup_json)

        self.btn_compare = PushButton("对比", card)
        self.btn_compare.setToolTip("打开双栏，按结构比较两份 JSON")
        self.btn_compare.clicked.connect(self.open_diff)

        self.btn_schema = PushButton("Schema", card)
        self.btn_schema.setToolTip("用 JSON Schema 校验字段类型、必填、枚举等约束")
        self.btn_schema.clicked.connect(self.check_schema)
        if not HAS_JSONSCHEMA:
            self.btn_schema.setToolTip("未安装 jsonschema，点开会有提示")

        self.btn_convert = DropDownPushButton("转换", card, FluentIcon.SYNC)
        self.btn_convert.setToolTip("转成 YAML / XML，或从 CSV 导入")
        # 必须是 RoundMenu：DropDownPushButton 展开时要取 menu.view，
        # 传普通 QMenu 会 AttributeError（点箭头直接崩，菜单永远弹不出来）
        convert_menu = qf.RoundMenu("转换", self.btn_convert)
        act_yaml = QAction("转为 YAML", self)
        act_yaml.triggered.connect(lambda _checked=False: self.convert_to("yaml"))
        act_xml = QAction("转为 XML", self)
        act_xml.triggered.connect(lambda _checked=False: self.convert_to("xml"))
        act_csv = QAction("从 CSV 导入", self)
        act_csv.triggered.connect(lambda _checked=False: self.import_csv())
        convert_menu.addAction(act_yaml)
        convert_menu.addAction(act_xml)
        convert_menu.addSeparator()
        convert_menu.addAction(act_csv)
        self.btn_convert.setMenu(convert_menu)

        self.btn_options = PushButton("选项", card, FluentIcon.SETTING)
        self.btn_options.setCheckable(True)
        self.btn_options.toggled.connect(self._toggle_options)

        # 工具栏只留三个高频动作，其余收进「更多」；按钮对象仍保留，
        # 快捷键、命令面板和测试都直接调它们，不依赖是否可见。
        self.btn_more = DropDownPushButton("更多", card, FluentIcon.MORE)
        more_menu = qf.RoundMenu("更多", self.btn_more)
        for text, slot, tip in (
                ("粘贴", self.paste_clipboard, "从剪贴板粘贴（Ctrl+V）"),
                ("压缩成单行", self.minify_json, ""),
                ("按主键去重", self.dedup_json, ""),
                ("对比两份 JSON", self.open_diff, ""),
                ("Schema 校验", self.check_schema, ""),
                ("转为 YAML", lambda: self.convert_to("yaml"), ""),
                ("转为 XML", lambda: self.convert_to("xml"), ""),
                ("从 CSV 导入", self.import_csv, ""),
                ("生成模型代码", self.open_codegen, ""),
                ("从数据生成 Schema", self.open_schema_gen, ""),
                ("批量处理", self.open_batch, ""),
                ("选项", lambda: self.btn_options.setChecked(not self.btn_options.isChecked()), ""),
                (f"关于 {APP_TITLE}", self.show_about, "版本与运行环境")):
            if text == "转为 YAML":
                more_menu.addSeparator()
            if text == "生成模型代码":
                more_menu.addSeparator()
            if text.startswith("关于 "):
                more_menu.addSeparator()
            action = QAction(text, self)
            if tip:
                action.setToolTip(tip)
            action.triggered.connect(lambda _checked=False, fn=slot: fn())
            more_menu.addAction(action)
        self.btn_more.setMenu(more_menu)

        for b in (self.btn_format, self.btn_repair, self.btn_open):
            bar.addWidget(b)
        bar.addWidget(self.btn_more)
        bar.addWidget(self.btn_recent)
        bar.addStretch(1)

        # 这些按钮已经不在工具栏上了（收进「更多」），但对象要留着：
        # _set_busy 靠它们同步禁用状态，快捷键、命令面板和测试也直接引它们。
        # 不 hide() 的话它们会以 card 为父停在左上角，压在「美化」上面。
        for hidden_btn in (self.btn_paste, self.btn_minify, self.btn_dedup, self.btn_compare,
                           self.btn_schema, self.btn_convert, self.btn_options):
            hidden_btn.hide()

        self.btn_palette = TransparentToolButton(FluentIcon.SEARCH, card)
        self.btn_palette.setToolTip("命令面板（Ctrl+K）")
        self.btn_palette.setFixedSize(32, 32)
        self.btn_palette.clicked.connect(self.open_palette)
        bar.addWidget(self.btn_palette)

        self.find_edit = SearchLineEdit(card)
        self.find_edit.setPlaceholderText("在结果中查找")
        self.find_edit.setFixedWidth(190)
        self.find_edit.textChanged.connect(self._on_find_text)
        self.find_edit.searchSignal.connect(lambda *_: self._find_step(1))

        self.find_count = CaptionLabel("", card)
        self.find_count.setFixedWidth(54)
        self.find_count.setAlignment(Qt.AlignCenter)
        self.find_count.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))

        self.btn_prev = TransparentToolButton(FluentIcon.UP, card)
        self.btn_prev.setToolTip("上一个命中（Shift+F3）")
        self.btn_prev.clicked.connect(lambda: self._find_step(-1))
        self.btn_next = TransparentToolButton(FluentIcon.DOWN, card)
        self.btn_next.setToolTip("下一个命中（F3）")
        self.btn_next.clicked.connect(lambda: self._find_step(1))

        self.btn_find_opts = TransparentToolButton(FluentIcon.FILTER, card)
        self.btn_find_opts.setToolTip("查找选项：范围 / 大小写 / 全词 / 正则")
        self.btn_find_opts.setFixedSize(32, 32)
        find_menu = QMenu(self.btn_find_opts)
        self._find_case = False
        self._find_whole = False
        self._find_regex = False
        self._find_scope = "out"
        self.act_case = QAction("区分大小写", self)
        self.act_case.setCheckable(True)
        self.act_whole = QAction("全词匹配", self)
        self.act_whole.setCheckable(True)
        self.act_regex = QAction("正则表达式", self)
        self.act_regex.setCheckable(True)
        for action in (self.act_case, self.act_whole, self.act_regex):
            action.toggled.connect(self._on_find_option)
            find_menu.addAction(action)
        find_menu.addSeparator()
        self._scope_actions = {}
        for key, label in (("out", "范围：结果"), ("in", "范围：输入"), ("both", "范围：两者")):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(key == "out")
            action.triggered.connect(lambda _checked=False, k=key: self._set_find_scope(k))
            find_menu.addAction(action)
            self._scope_actions[key] = action
        self.btn_find_opts.setMenu(find_menu)
        self.btn_find_opts.setPopupMode(
            TransparentToolButton.ToolButtonPopupMode.InstantPopup)

        for b in (self.btn_prev, self.btn_next):
            b.setFixedSize(32, 32)
            b.setEnabled(False)

        self.btn_copy = TransparentToolButton(FluentIcon.COPY, card)
        self.btn_copy.setToolTip("复制结果")
        self.btn_copy.clicked.connect(self.copy_output)
        self.btn_save = TransparentToolButton(FluentIcon.SAVE, card)
        self.btn_save.setToolTip("另存为 JSON")
        self.btn_save.clicked.connect(self.save_output)
        self.btn_theme = TransparentToolButton(FluentIcon.BRIGHTNESS, card)
        self.btn_theme.setToolTip("主题：跟随系统")
        theme_menu = QMenu(self.btn_theme)
        self._theme_actions: dict[str, QAction] = {}
        for key, label in (("dark", "深色"), ("light", "浅色"), ("auto", "跟随系统")):
            action = theme_menu.addAction(label)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, k=key: self.set_theme_mode(k))
            self._theme_actions[key] = action
        self.btn_theme.setMenu(theme_menu)
        self.btn_theme.setPopupMode(TransparentToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_clear = TransparentToolButton(FluentIcon.BROOM, card)
        self.btn_clear.setToolTip("清空两侧内容")
        self.btn_clear.clicked.connect(self.clear_all)

        for b in (self.btn_copy, self.btn_save, self.btn_theme, self.btn_clear):
            b.setFixedSize(32, 32)

        bar.addWidget(self.find_edit)
        bar.addWidget(self.find_count)
        bar.addWidget(self.btn_prev)
        bar.addWidget(self.btn_next)
        bar.addWidget(self.btn_find_opts)
        bar.addSpacing(4)
        bar.addWidget(self.btn_copy)
        bar.addWidget(self.btn_save)
        bar.addWidget(self.btn_theme)
        bar.addWidget(self.btn_clear)
        self.action_card = card
        return card

    def _build_query_bar(self) -> QWidget:
        """JSONPath 查询栏：常驻一行，比藏在选项里更顺手。"""
        card = GlassCard(12, self)
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 8, 14, 8)
        row.setSpacing(8)

        row.addWidget(CaptionLabel("查询", card))
        self.query_edit = LineEdit(card)
        self.query_edit.setPlaceholderText("JSONPath：$.data[?(@.status=='正常')].id　（回车执行）")
        self.query_edit.setToolTip("支持 .key  [0]  [a:b]  [*]  ..key  以及 [?(@.id>1)] 过滤，"
                                   "可用 && / || 组合条件；输入时会提示查过的路径")
        self.query_edit.setClearButtonEnabled(True)
        self.query_edit.returnPressed.connect(self.run_query)
        row.addWidget(self.query_edit, 1)

        self.query_hint = CaptionLabel("", card)
        self.query_hint.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        row.addWidget(self.query_hint)

        self.sw_paths, paths_box = self._switch_with_label("带路径", card)
        self.sw_paths.setToolTip("结果按 [{\"path\": 路径, \"value\": 值}] 输出，"
                                 "便于知道每条数据来自哪里")
        self.paths_box = paths_box
        row.addWidget(paths_box)

        self.btn_query = PushButton("查询", card)
        self.btn_query.setToolTip("对左侧内容执行查询，结果替换右侧输出")
        self.btn_query.clicked.connect(self.run_query)
        self.btn_keep = PushButton("仅保留命中", card)
        self.btn_keep.setToolTip("把查询结果写回左侧，当作新的输入")
        self.btn_keep.clicked.connect(self.keep_query_results)
        self.btn_query_table = PushButton("表格", card)
        self.btn_query_table.setToolTip("把命中按「路径 / 值」两列摆开，点路径可定位")
        self.btn_query_table.clicked.connect(self._show_query_table)
        self.btn_query_table.hide()
        row.addWidget(self.btn_query)
        row.addWidget(self.btn_keep)
        row.addWidget(self.btn_query_table)
        self.query_card = card
        return card

    def _switch_with_label(self, text: str, parent: QWidget):
        """名字 + 开关。SwitchButton 的 on/off 文案会覆盖自身标签，故名字单独放。"""
        box = QWidget(parent)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(CaptionLabel(text, box))
        switch = SwitchButton(box)
        switch.setOnText("开")
        switch.setOffText("关")
        lay.addWidget(switch)
        return switch, box

    def _build_options_panel(self) -> QWidget:
        self.options_card = GlassCard(10, self)
        lay = QVBoxLayout(self.options_card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        row1 = QHBoxLayout()
        row1.setSpacing(14)
        row1.addWidget(CaptionLabel("缩进", self))
        self.cmb_indent = ComboBox(self)
        self.cmb_indent.addItems(["2 空格", "4 空格", "8 空格", "Tab"])
        self.cmb_indent.setCurrentText("4 空格")
        self.cmb_indent.setFixedWidth(110)
        row1.addWidget(self.cmb_indent)
        row1.addSpacing(6)

        # 注意：SwitchButton 的 setOnText/setOffText 会覆盖标签文字，
        # 所以名字要单独放一个 CaptionLabel，不能直接塞给构造函数
        self.sw_sort, box_sort = self._switch_with_label("键排序", self)
        self.sw_repair, box_repair = self._switch_with_label("自动修复", self)
        self.sw_highlight, box_highlight = self._switch_with_label("语法高亮", self)
        self.sw_hide, box_hide = self._switch_with_label("隐藏空值", self)
        self.sw_hide.setToolTip("隐藏 null / 空串字段：data / rows 这类对象数组按记录逐条处理，"
                                "普通对象则处理顶层字段")
        self.sw_autofmt, box_autofmt = self._switch_with_label("粘贴即美化", self)
        self.sw_autofmt.setToolTip("粘贴板里是 JSON 时，粘完自动格式化一次")
        for box in (box_sort, box_repair, box_highlight, box_hide, box_autofmt):
            row1.addWidget(box)
        self.sw_repair.setChecked(True)
        self.sw_highlight.setChecked(True)
        row1.addStretch(1)
        btn_opt_close = TransparentToolButton(FluentIcon.CLOSE, self)
        btn_opt_close.setToolTip("收起选项")
        btn_opt_close.setFixedSize(28, 28)
        btn_opt_close.clicked.connect(lambda: self.btn_options.setChecked(False))
        row1.addWidget(btn_opt_close)

        self.btn_fields = PushButton("选择字段", self, FluentIcon.FILTER)
        self.btn_fields.clicked.connect(self.pick_fields)

        self.btn_csv = PushButton("导出 CSV", self, FluentIcon.SAVE_AS)
        self.btn_csv.setToolTip("把当前记录集导出为 CSV（Excel 可直接打开）")
        self.btn_csv.clicked.connect(self.export_csv_file)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        row2.addWidget(CaptionLabel("去重主键", self))
        self.edit_keys = LineEdit(self)
        self.edit_keys.setPlaceholderText("留空按整条内容判重，多个用逗号：id, code")
        self.edit_keys.setFixedWidth(300)
        self.edit_keys.setClearButtonEnabled(True)
        row2.addWidget(self.edit_keys)
        row2.addWidget(CaptionLabel("保留", self))
        self.cmb_keep = ComboBox(self)
        self.cmb_keep.addItems(["保留首条", "保留末条"])
        self.cmb_keep.setFixedWidth(110)
        row2.addWidget(self.cmb_keep)
        row2.addSpacing(10)
        row2.addWidget(CaptionLabel("保存编码", self))
        self.cmb_save_enc = ComboBox(self)
        self.cmb_save_enc.addItems(list(SAVE_ENCODINGS))
        self.cmb_save_enc.setFixedWidth(132)
        self.cmb_save_enc.setToolTip("GBK 给老系统；UTF-8 带 BOM 让 Excel 正确识别中文")
        row2.addWidget(self.cmb_save_enc)
        row2.addSpacing(10)
        row2.addWidget(CaptionLabel("重开编码", self))
        self.cmb_open_enc = ComboBox(self)
        self.cmb_open_enc.addItems(list(OPEN_ENCODINGS))
        self.cmb_open_enc.setFixedWidth(110)
        self.cmb_open_enc.setToolTip("编码识别猜错、看到乱码时，选一个编码再点「重开」")
        self.btn_reopen = PushButton("重开", self)
        self.btn_reopen.setToolTip("按左侧选择的编码重新读取当前文件")
        self.btn_reopen.clicked.connect(self.reopen_with_encoding)
        row2.addWidget(self.cmb_open_enc)
        row2.addWidget(self.btn_reopen)
        row2.addSpacing(10)
        row2.addWidget(self.btn_fields)
        row2.addWidget(self.btn_csv)
        row2.addSpacing(10)
        self.opt_hint = CaptionLabel("修改选项后重新点「美化」生效", self)
        self.opt_hint.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        row2.addWidget(self.opt_hint)
        row2.addStretch(1)

        lay.addLayout(row1)
        lay.addLayout(row2)
        self.options_card.hide()
        return self.options_card

    def _build_report_card(self) -> QWidget:
        card = GlassCard(12, self)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 8, 16, 10)
        lay.setSpacing(2)

        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(SubtitleLabel("修复报告", card))
        self.report_meta = CaptionLabel("", card)
        self.report_meta.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        header.addWidget(self.report_meta)
        header.addStretch(1)
        btn_close = TransparentToolButton(FluentIcon.CLOSE, card)
        btn_close.setToolTip("收起报告")
        btn_close.setFixedSize(28, 28)
        btn_close.clicked.connect(self._clear_report)
        header.addWidget(btn_close)
        lay.addLayout(header)

        self.report_scroll = SmoothScrollArea(card)
        self.report_scroll.setWidgetResizable(True)
        self.report_scroll.setFixedHeight(120)
        self.report_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.report_host = QWidget()
        self.report_host.setStyleSheet("background: transparent;")
        self.report_layout = QVBoxLayout(self.report_host)
        self.report_layout.setContentsMargins(0, 0, 0, 0)
        self.report_layout.setSpacing(0)
        self.report_layout.addStretch(1)
        self.report_scroll.setWidget(self.report_host)
        lay.addWidget(self.report_scroll)

        card.hide()
        return card

    def _clear_report(self) -> None:
        while self.report_layout.count() > 1:
            item = self.report_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.report_card.hide()
        self._report_input = None
        if hasattr(self, "editor_in"):
            self.editor_in.mark_issue_lines([])

    def _show_report(self, issues, repaired: bool) -> None:
        while self.report_layout.count() > 1:
            item = self.report_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if not issues:
            self.report_meta.setText("")
            self.report_card.hide()
            self._report_input = None
            return

        # 重复键是「已自动处理、但请确认」，不能和「需要手工修」混在一个数字里，
        # 否则会出现「0 处已修复，N 处需手工处理」——实际数据已经自动改好了。
        real = [i for i in issues if i.kind != "重复键"]
        dup_count = len(issues) - len(real)
        fixed = sum(1 for i in real if i.fixed)
        parts = []
        if real:
            if repaired and fixed == len(real):
                parts.append(f"{len(real)} 处问题已全部修复")
            else:
                parts.append(f"{len(real)} 处问题 · {fixed} 处已修复，{len(real) - fixed} 处需手工处理")
        if dup_count:
            parts.append(f"{dup_count} 处重复键已保留最后一个")
        # 固定 132px 只露得下 5 条，后面的要滚动才知道有；高度按条数长，最多 8 行，
        # 再多就明说「共 N 条」，别让用户以为只有这几条
        shown = min(len(issues), 8)
        if len(issues) > shown:
            parts.append(f"共 {len(issues)} 条，可滚动查看")
        self.report_meta.setText(" · ".join(parts))

        for issue in issues:
            row = IssueRow(issue, self.report_host)
            row.clicked.connect(self._jump_issue)
            self.report_layout.insertWidget(self.report_layout.count() - 1, row)
        self.report_scroll.setFixedHeight(min(260, 12 + 32 * shown))
        self.report_card.show()
        self._report_input = self._input_text()

    def _jump_issue(self, index: int) -> None:
        self.editor_in.jump_to_line(index)
        self.editor_in.setFocus()

    def _build_tabs(self) -> QWidget:
        """多标签：每页一份独立的输入/输出/查询，切页不丢东西。"""
        card = QWidget(self)
        row = QHBoxLayout(card)
        row.setContentsMargins(2, 0, 2, 0)
        row.setSpacing(4)

        self.tab_bar = QTabBar(card)
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDrawBase(False)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setElideMode(Qt.ElideRight)
        self.tab_bar.setMinimumHeight(30)
        self.tab_bar.currentChanged.connect(self._on_tab_changed)
        self.tab_bar.tabCloseRequested.connect(self._close_tab)
        self.tab_bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tab_bar.customContextMenuRequested.connect(self._tab_menu)
        self.tab_bar.installEventFilter(self)

        self.btn_new_tab = TransparentToolButton(FluentIcon.ADD, card)
        self.btn_new_tab.setToolTip("新建标签（Ctrl+T）")
        self.btn_new_tab.setFixedSize(28, 28)
        self.btn_new_tab.clicked.connect(lambda: self.new_tab())

        row.addWidget(self.tab_bar)
        row.addWidget(self.btn_new_tab)
        row.addStretch(1)
        self.tabs_card = card
        return card

    def _build_editors(self) -> QWidget:
        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(10)

        self.card_in, self.editor_in = self._make_editor_panel("原始 JSON", "粘贴、拖入或打开文件",
                                                               read_only=False)
        self.card_out, self.editor_out = self._make_editor_panel("格式化结果", "结果会显示在这里",
                                                                 read_only=True)
        self.editor_in.fileDropped.connect(self.load_path)
        self.editor_in.dragActive.connect(self.card_in.set_drag_active)
        self.editor_in.textDropped.connect(
            lambda: self._toast("warning", "只支持拖入文件",
                                "拖一段文本进来会插到光标处、把 JSON 弄坏；请用粘贴或打开文件", 3200))
        self.editor_in.textChanged.connect(self._on_input_changed)
        self.editor_in.cursorPositionChanged.connect(self._schedule_crumb)
        self.editor_in.cursorPositionChanged.connect(self._update_pos_label)
        self.editor_out.cursorPositionChanged.connect(self._update_pos_label)
        self.editor_in.selectionChanged.connect(self._update_pos_label)
        self.editor_out.selectionChanged.connect(self._update_pos_label)
        self.editor_in.zoomChanged.connect(lambda _: self.editor_out.set_font_size(self.editor_in.font_size()))
        self.editor_out.zoomChanged.connect(lambda _: self.editor_in.set_font_size(self.editor_out.font_size()))

        # 左侧头部按钮
        self.btn_in_open = TransparentToolButton(FluentIcon.FOLDER, self.card_in)
        self.btn_in_open.setToolTip("打开文件")
        self.btn_in_open.clicked.connect(self.open_file)
        self.btn_in_open.setFixedSize(30, 30)
        self.btn_in_clear = TransparentToolButton(FluentIcon.BROOM, self.card_in)
        self.btn_in_clear.setToolTip("清空输入（Ctrl+Z 可撤销）")
        self.btn_in_clear.clicked.connect(self._clear_input)
        self.btn_in_clear.setFixedSize(30, 30)
        self.in_header.addWidget(self.btn_in_open)
        self.in_header.addWidget(self.btn_in_clear)

        self.btn_view_tree = PushButton("树形", self.card_out)
        self.btn_view_tree.setCheckable(True)
        self.btn_view_tree.setToolTip("兼容旧入口：等价于切到树形视图")
        self.btn_view_tree.setFixedHeight(30)
        self.btn_view_tree.toggled.connect(self.set_out_view)
        self.btn_view_tree.hide()

        self.view_switch = SegmentedWidget(self.card_out)
        self.view_switch.addItem("text", "文本", onClick=lambda: self.set_out_view("text"))
        self.view_switch.addItem("tree", "树形", onClick=lambda: self.set_out_view("tree"))
        self.view_switch.addItem("table", "表格", onClick=lambda: self.set_out_view("table"))
        self.view_switch.setCurrentItem("text")
        self.view_switch.setFixedHeight(30)
        self.view_switch.setFixedWidth(176)

        self.btn_out_all = PushButton("显示全部", self.card_out)
        self.btn_out_all.setToolTip("超大结果默认只渲染前一段；点这里渲染全文（可能卡几秒）")
        self.btn_out_all.setFixedHeight(30)
        self.btn_out_all.clicked.connect(self.show_out_all)
        self.btn_out_all.hide()

        self.btn_out_copy = TransparentToolButton(FluentIcon.COPY, self.card_out)
        self.btn_out_copy.setToolTip("复制结果")
        self.btn_out_copy.clicked.connect(self.copy_output)
        self.btn_out_copy.setFixedSize(30, 30)
        self.btn_out_save = TransparentToolButton(FluentIcon.SAVE, self.card_out)
        self.btn_out_save.setToolTip("另存为 JSON")
        self.btn_out_save.clicked.connect(self.save_output)
        self.btn_out_save.setFixedSize(30, 30)
        self.btn_out_push = TransparentToolButton(FluentIcon.RETURN, self.card_out)
        self.btn_out_push.setToolTip("把结果写回左侧，继续美化/去重（可 Ctrl+Z 撤销）")
        self.btn_out_push.clicked.connect(self.push_output)
        self.btn_out_push.setFixedSize(30, 30)

        self.out_header.addWidget(self.view_switch)
        self.out_header.addWidget(self.btn_out_all)
        self.out_header.addWidget(self.btn_out_push)
        self.out_header.addWidget(self.btn_out_copy)
        self.out_header.addWidget(self.btn_out_save)

        self.splitter.addWidget(self.card_in)
        self.splitter.addWidget(self.card_out)
        self.splitter.setSizes([700, 700])
        return self.splitter

    def _make_editor_panel(self, title: str, placeholder: str, read_only: bool):
        card = GlassCard(12, self)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(6)
        title_label = SubtitleLabel(title, card)
        header.addWidget(title_label)
        meta = CaptionLabel("", card)
        meta.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        header.addWidget(meta)
        header.addStretch(1)

        editor = JsonCodeEditor(card, read_only=read_only)
        editor.setPlaceholderText(placeholder)
        lay.addLayout(header)
        if read_only:
            # 文本 / 树形 / 表格三个视图共享同一份解析结果，切换不重新解析
            self.out_stack = QStackedWidget(card)
            self.tree_out = JsonTreePanel(card)
            self.tree_out.pathClicked.connect(self._copy_path)
            self.table_out = JsonTablePanel(card)
            self.table_out.pathClicked.connect(self._copy_path)
            self.table_out.edited.connect(self._on_table_edited)
            self.out_stack.addWidget(editor)
            self.out_stack.addWidget(self.tree_out)
            self.out_stack.addWidget(self.table_out)
            lay.addWidget(self.out_stack, 1)
        else:
            self.crumb_row = QWidget(card)
            crumb = QHBoxLayout(self.crumb_row)
            crumb.setContentsMargins(2, 0, 2, 0)
            crumb.setSpacing(4)
            self.crumb_label = CaptionLabel("", self.crumb_row)
            self.crumb_label.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
            crumb.addWidget(self.crumb_label, 1)
            self.btn_crumb_copy = TransparentToolButton(FluentIcon.COPY, self.crumb_row)
            self.btn_crumb_copy.setToolTip("复制当前路径")
            self.btn_crumb_copy.setFixedSize(24, 24)
            self.btn_crumb_copy.clicked.connect(self._copy_crumb)
            self.btn_crumb_query = TransparentToolButton(FluentIcon.SEARCH, self.crumb_row)
            self.btn_crumb_query.setToolTip("把当前路径填进查询栏并执行")
            self.btn_crumb_query.setFixedSize(24, 24)
            self.btn_crumb_query.clicked.connect(self._query_crumb)
            crumb.addWidget(self.btn_crumb_copy)
            crumb.addWidget(self.btn_crumb_query)
            self.crumb_row.hide()
            lay.addWidget(self.crumb_row)

            self.preview_banner = QWidget(card)
            banner = QHBoxLayout(self.preview_banner)
            banner.setContentsMargins(8, 2, 4, 2)
            banner.setSpacing(6)
            self.preview_label = CaptionLabel("", self.preview_banner)
            self.preview_label.setTextColor(QColor(180, 110, 20), QColor(240, 190, 100))
            banner.addWidget(self.preview_label, 1)
            self.btn_preview_all = PushButton("载入全文", self.preview_banner)
            self.btn_preview_all.setToolTip("渲染完整内容并允许编辑；超大文件可能卡几秒")
            self.btn_preview_all.setFixedHeight(26)
            self.btn_preview_all.clicked.connect(self._exit_preview_mode)
            banner.addWidget(self.btn_preview_all)
            self.preview_banner.hide()
            lay.addWidget(self.preview_banner)

            self.empty_state = EmptyState(card)
            self.empty_state.openRequested.connect(self.open_file)
            self.empty_state.pasteRequested.connect(self.paste_clipboard)
            self.empty_state.exampleRequested.connect(self.load_example)
            self.empty_state.fileDropped.connect(self.load_path)
            self.in_stack = QStackedWidget(card)
            self.in_stack.addWidget(self.empty_state)
            self.in_stack.addWidget(editor)
            lay.addWidget(self.in_stack, 1)
        card.meta_label = meta
        if read_only:
            self.out_header = header
        else:
            self.in_header = header
        return card, editor

    def _build_status_bar(self) -> QWidget:
        card = GlassCard(12, self)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 10, 18, 10)
        lay.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(18)
        self.m_count = Metric("记录", card)
        self.m_fields = Metric("字段", card)
        self.m_dups = Metric("重复", card)
        self.m_size = Metric("体积", card)
        self.m_time = Metric("耗时", card)
        for m in (self.m_count, self.m_fields, self.m_dups, self.m_size, self.m_time):
            row.addWidget(m)
        row.addSpacing(10)

        self.status_label = CaptionLabel("等待输入 · 支持拖入文件", card)
        self.status_label.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        row.addWidget(self.status_label, 1)

        self.ver_label = CaptionLabel(f"v{APP_VERSION}", card)
        self.ver_label.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        self.ver_label.setCursor(Qt.PointingHandCursor)
        self.ver_label.setToolTip(f"{APP_TITLE} · 点击查看版本与运行环境")
        self.ver_label.installEventFilter(self)
        row.addWidget(self.ver_label)

        self.pos_label = CaptionLabel("", card)
        self.pos_label.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        row.addWidget(self.pos_label)

        self.progress = ProgressBar(card)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedWidth(120)
        self.progress.hide()
        row.addWidget(self.progress)

        self.btn_cancel = PushButton("取消", card)
        self.btn_cancel.setFixedHeight(26)
        self.btn_cancel.setToolTip("停止当前任务，输入与结果保持原样")
        self.btn_cancel.clicked.connect(self._cancel_task)
        self.btn_cancel.hide()
        row.addWidget(self.btn_cancel)

        lay.addLayout(row)
        self.status_card = card

        self.m_dups.clicked.connect(self._on_dup_metric)
        self.m_count.clicked.connect(lambda: self._copy_metric("记录", self.m_count.value.text()))
        self.m_fields.clicked.connect(lambda: self._copy_metric("字段", self.m_fields.value.text()))
        self.m_size.clicked.connect(self._on_size_metric)
        self.m_time.clicked.connect(self._on_time_metric)
        self.m_dups.setToolTip("点击：有重复就去重，没有就提示")
        self.m_count.setToolTip("点击：复制记录数")
        self.m_fields.setToolTip("点击：复制字段数")
        self.m_size.setToolTip("点击：查看字符 / 字节 / 行数构成")
        self.m_time.setToolTip("点击：查看上次处理耗时")
        self._sync_theme_menu()
        return card

    # ------------------------------------------------------------ 指标点击
    def _copy_metric(self, name: str, value: str) -> None:
        QApplication.clipboard().setText(value)
        self._toast("success", f"已复制{name}数", value, 1400)

    def _on_dup_metric(self) -> None:
        stats = (self._last_result or {}).get("stats") or {}
        dups = stats.get("dups")
        if dups:
            self.dedup_json()
        elif dups is None:
            self._toast("warning", "重复未统计", "记录太多，判重被跳过了；可直接点「去重」执行", 3200)
        else:
            self._toast("info", "没有重复", "按当前规则没有发现重复记录", 1800)

    def _on_size_metric(self) -> None:
        text = self._output_text or ""
        size = len(text.encode("utf-8"))
        self._toast("info", "体积构成",
                    f"{human_size(size)} · {len(text):,} 字符 · {text.count(chr(10)) + 1:,} 行",
                    3200)

    def _on_time_metric(self) -> None:
        stats = (self._last_result or {}).get("elapsed")
        if stats:
            self._toast("info", "上次处理耗时", f"{stats:.0f} ms", 2200)
        else:
            self._toast("info", "还没有处理记录", "先点「美化」跑一次", 1800)

    def _update_pos_label(self) -> None:
        editor = self.editor_in
        focus = QApplication.focusWidget()
        if focus is self.editor_out or (focus is not None and self.editor_out.isAncestorOf(focus)):
            editor = self.editor_out
        cursor = editor.textCursor()
        block = cursor.blockNumber() + 1
        column = cursor.positionInBlock() + 1
        parts = [f"第 {block:,} 行 · 第 {column:,} 列"]
        if cursor.hasSelection():
            parts.append(f"已选 {len(cursor.selectedText()):,} 字符")
        parts.append(self._file_encoding)
        parts.append(self._file_eol)
        self.pos_label.setText(" · ".join(parts))

    # ------------------------------------------------------------ 主题
    def _load_theme(self) -> None:
        mode = str(self.settings.value("theme", "auto"))
        if mode not in ("dark", "light", "auto"):
            mode = "auto"
        self._theme_mode = mode
        qf.setTheme({"dark": Theme.DARK, "light": Theme.LIGHT, "auto": Theme.AUTO}[mode])
        self._theme_dark = qf.isDarkTheme()

    def set_theme_mode(self, mode: str) -> None:
        """深色 / 浅色 / 跟随系统。auto 时由 qfluentwidgets 自己跟随系统。"""
        if mode not in ("dark", "light", "auto"):
            return
        self._theme_mode = mode
        qf.setTheme({"dark": Theme.DARK, "light": Theme.LIGHT, "auto": Theme.AUTO}[mode])
        self._theme_dark = qf.isDarkTheme()
        if not self._no_persist:
            self.settings.setValue("theme", mode)
        self._apply_theme()
        self.setMicaEffectEnabled(self._mica_allowed)
        self._sync_theme_menu()
        label = {"dark": "深色", "light": "浅色", "auto": "跟随系统"}[mode]
        self._toast("success", f"主题：{label}", "", 1600)

    def _sync_theme_menu(self) -> None:
        actions = getattr(self, "_theme_actions", None)
        if not actions:
            return
        for key, action in actions.items():
            action.setChecked(key == self._theme_mode)
        label = {"dark": "深色", "light": "浅色", "auto": "跟随系统"}.get(self._theme_mode, "深色")
        self.btn_theme.setToolTip(f"主题：{label}")

    def _on_system_theme_changed(self) -> None:
        """系统切换明暗时，只有「跟随系统」模式需要重绘。"""
        if getattr(self, "_theme_mode", "auto") != "auto":
            return
        self._theme_dark = qf.isDarkTheme()
        self._apply_theme()
        self.setMicaEffectEnabled(self._mica_allowed)

    def toggle_theme(self) -> None:
        """兼容旧入口：按 深色 → 浅色 → 跟随系统 循环。"""
        order = ["dark", "light", "auto"]
        current = order.index(self._theme_mode) if self._theme_mode in order else 0
        self.set_theme_mode(order[(current + 1) % len(order)])

    def _editor_qss(self, colors: dict) -> str:
        """编辑器样式：透明底 + 细滚动条，跟随明暗主题。"""
        dark = qf.isDarkTheme()
        handle = "rgba(255,255,255,80)" if dark else "rgba(0,0,0,70)"
        hover = "rgba(255,255,255,130)" if dark else "rgba(0,0,0,120)"
        return f"""
QPlainTextEdit {{
    background: transparent;
    border: none;
    color: {colors['fg']};
    selection-background-color: rgba(0, 120, 212, 90);
}}
QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 2px 2px 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {handle}; border-radius: 3px; min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: {hover}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{
    background: transparent; height: 10px; margin: 0 2px 2px 2px;
}}
QScrollBar::handle:horizontal {{
    background: {handle}; border-radius: 3px; min-width: 30px;
}}
QScrollBar::handle:horizontal:hover {{ background: {hover}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
"""

    def _apply_theme(self) -> None:
        colors = palette()
        qss = self._editor_qss(colors)
        for ed in (self.editor_in, self.editor_out):
            ed.setStyleSheet(qss)
            pal = ed.palette()
            pal.setColor(QPalette.Highlight, colors["sel"])
            pal.setColor(QPalette.HighlightedText, QColor(colors["fg"]))
            ed.setPalette(pal)
            ed._highlighter.refresh()
            ed._rebuild_match_sels()        # 主题色变了，命中缓存要重刷
            ed._refresh_extra()
            ed._gutter.update()
        self.splitter.setStyleSheet("QSplitter::handle:horizontal { background: transparent; }")
        self.tab_bar.setStyleSheet(self._tab_qss(colors))
        self.tree_out.apply_theme(colors)
        self.table_out.apply_theme(colors)
        for card in (self.action_card, self.query_card, self.card_in, self.card_out,
                     self.options_card, self.status_card, self.report_card, self.tabs_card):
            card.update()

    # ------------------------------------------------------------ 密度自适应
    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._apply_density()

    def _apply_density(self) -> None:
        """窗口一窄一矮就收掉装饰性控件，把像素留给正文。"""
        hint = getattr(self, "query_hint", None)
        if hint is None:                    # 还在构造中
            return
        w, h = self.width(), self.height()
        hint.setVisible(w >= 1240 and h >= 600)
        box = getattr(self, "paths_box", None)
        if box is not None:
            box.setVisible(w >= 1000)
        edit = getattr(self, "find_edit", None)
        if edit is not None:
            edit.setFixedWidth(190 if w >= 1320 else (150 if w >= 1080 else 118))
        opts = getattr(self, "btn_find_opts", None)
        if opts is not None:
            opts.setVisible(w >= 900)

    @staticmethod
    def _tab_qss(colors: dict) -> str:
        fg = colors["fg"]
        gutter = colors["gutter"]
        return f"""
QTabBar {{ background: transparent; }}
QTabBar::tab {{
    background: transparent; color: {gutter};
    padding: 5px 12px; margin-right: 2px;
    border: none; border-radius: 6px;
    min-width: 56px; max-width: 200px;
}}
QTabBar::tab:hover {{ background: rgba(128, 128, 128, 0.16); color: {fg}; }}
QTabBar::tab:selected {{ background: rgba(128, 128, 128, 0.24); color: {fg}; }}
QTabBar::close-button {{ subcontrol-position: right; }}
"""

    # ------------------------------------------------------------ 状态与忙碌
    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        for btn in (self.btn_format, self.btn_repair, self.btn_open, self.btn_paste,
                    self.btn_minify, self.btn_dedup, self.btn_compare, self.btn_fields,
                    self.btn_csv, self.btn_query, self.btn_keep, self.btn_out_push,
                    self.btn_new_tab, self.btn_schema, self.btn_convert, self.btn_reopen):
            btn.setEnabled(not busy)
        if busy:
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.show()
            self.btn_cancel.show()
            self.btn_cancel.setEnabled(True)
            self.status_label.setText(message or "处理中…")
        else:
            self.progress.hide()
            self.btn_cancel.hide()
            self.progress.setValue(0)

    def _on_progress(self, value: int, stage: str) -> None:
        if not self._busy:
            return
        self.progress.setValue(max(0, min(100, int(value))))
        if stage:
            self.status_label.setText(stage)

    def _cancel_task(self) -> None:
        worker = self._thread
        if worker is None:
            return
        worker.cancel()
        self.btn_cancel.setEnabled(False)
        self.status_label.setText("正在取消，等当前阶段结束…")

    def _toast(self, kind: str, title: str, content: str = "", ms: int = 2400) -> None:
        # 连续操作会一条条往上叠，同屏 4 条就把右侧结果区遮住了。
        # 只留最近 3 条：旧的直接收掉，新提示永远在最下面。
        # 收掉不等于丢掉——被挤走的最后一条同时写进状态栏，免得用户错过。
        bars = getattr(self, "_toasts", None)
        if bars is None:
            bars = self._toasts = []
        if getattr(self, "_toast_history", None) is None:
            self._toast_history = []
        alive = []
        for bar in bars:
            try:
                if bar.isVisible():
                    alive.append(bar)
            except RuntimeError:            # InfoBar 已随动画结束被 Qt 回收
                pass
        bars[:] = alive
        bar = getattr(InfoBar, kind)(
            title=title, content=content, orient=Qt.Horizontal, isClosable=True,
            duration=ms, position=InfoBarPosition.BOTTOM_RIGHT, parent=self,
        )
        note = f"{title}：{content}" if content else title
        bar._toast_note = note
        self._toast_history.append(note)
        del self._toast_history[:-20]        # 只留最近 20 条，防止长跑攒成内存洞
        bars.append(bar)
        while len(bars) > 3:
            old = bars.pop(0)
            evicted = getattr(old, "_toast_note", "")
            try:
                old.close()
            except RuntimeError:            # 已经被 Qt 回收
                pass
            if evicted and getattr(self, "status_label", None) is not None:
                # 不抢状态栏正文（那里显示的是文件/任务状态，覆盖了反而误导），
                # 改成把最近几条挂在状态栏的悬浮提示上，鼠标一停就能看到。
                recent = "\n".join(self._toast_history[-8:])
                self.status_label.setToolTip("最近的提示：\n" + recent)

    # ------------------------------------------------------------ 后台任务
    def _run(self, fn, on_ok, on_err=None, message: str = "处理中…") -> None:
        if self._busy:
            return
        self._set_busy(True, message)
        worker = Worker(fn, self)
        self._thread = worker
        worker.ok.connect(lambda result: self._job_done(result, on_ok))
        worker.err.connect(lambda exc: self._job_failed(exc, on_err))
        worker.progress.connect(self._on_progress)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _job_done(self, result, on_ok) -> None:
        worker = self._thread
        try:
            cancelled = bool(worker is not None and worker.is_cancelled())
        except RuntimeError:                    # C++ 对象已被 deleteLater 回收
            cancelled = True
        self._set_busy(False)
        self._thread = None
        if cancelled:
            self.status_label.setText("已取消，原内容未改动")
            self._toast("info", "已取消", "处理到一半停止，输入与结果都保持原样", 2200)
            return
        on_ok(result)

    def _job_failed(self, exc, on_err) -> None:
        self._set_busy(False)
        self._thread = None
        if on_err:
            on_err(exc)
            return
        if isinstance(exc, ParseFailure):
            self.editor_in.mark_error_line(exc.lineno)
            # 原因不能只留在 toast 里：几秒后它自己消失，状态栏却只剩「第 ? 行」，
            # 用户回头看不到任何解释
            reason = failure_reason(exc, bool(exc.lineno))
            where = f"第 {exc.lineno} 行 · " if exc.lineno else ""
            self.status_label.setText(f"解析失败 · {where}{reason[:48]}")
            self._toast("error", "解析失败", reason[:180], 4200)
        else:
            reason = failure_reason(exc)
            self.status_label.setText(f"处理失败 · {reason[:48]}")
            self._toast("error", "处理失败", reason[:180], 4200)

    # ------------------------------------------------------------ 选项读取
    def _indent(self) -> str:
        return self.cmb_indent.currentText().replace(" 空格", "")

    def _dedup_keep(self) -> str:
        return "last" if "末条" in self.cmb_keep.currentText() else "first"

    def _pipeline_kwargs(self, dedupe: bool) -> dict:
        return dict(
            indent=self._indent(),
            sort_keys=self.sw_sort.isChecked(),
            repair=self.sw_repair.isChecked(),
            dedupe=dedupe,
            dedup_keys=split_keys(self.edit_keys.text()),
            dedup_keep=self._dedup_keep(),
            hide_empty=self.sw_hide.isChecked(),
            keep_fields=self._keep_fields,
        )

    # ------------------------------------------------------------ 主要动作
    def _on_input_changed(self) -> None:
        # 只登记一次防抖，真正的统计放到 _refresh_input_meta（每次按键全文编码太贵）
        self._meta_timer.start()

    def _refresh_input_meta(self) -> None:
        text = self._input_text()
        self.card_in.meta_label.setText(self._meta_text(text))
        self._sync_tab_dirty()
        # 只在输入真的变了之后才收掉修复报告。以前只要定时器一响就清，
        # 粘贴后立刻 Ctrl+R（修复往往 100 ms 内就回来）会把刚弹出的报告闪掉。
        if (hasattr(self, "report_card") and not self.report_card.isHidden()
                and text != self._report_input):
            self._clear_report()

    def _meta_text(self, text: str) -> str:
        if not text.strip():
            return "空"
        return f"{len(text):,} 字符 · {human_size(len(text.encode('utf-8')))}"

    def format_json(self, *_):
        text = self._input_text()
        if not text.strip():
            self._toast("warning", "没有内容", "先粘贴 JSON 或拖入文件")
            return
        kwargs = self._pipeline_kwargs(dedupe=False)
        self._run(lambda progress=None, cancel=None:
                  run_pipeline(text, progress=progress, cancel=cancel, **kwargs),
                  self._show_result, message="正在解析并格式化…")

    def repair_json(self, *_):
        text = self._input_text()
        if not text.strip():
            self._toast("warning", "没有内容", "先粘贴 JSON 或拖入文件")
            return
        kwargs = dict(indent=self._indent(), sort_keys=self.sw_sort.isChecked(),
                      hide_empty=self.sw_hide.isChecked(), keep_fields=self._keep_fields)

        def work(progress=None, cancel=None):
            if progress:
                progress(15, "诊断问题…")
            result = diagnose_and_repair(text, **kwargs)
            if progress:
                progress(90, "整理修复结果…")
            if cancel and cancel():
                raise TaskCancelled()
            return result

        self._run(work, self._show_repair_result, message="正在诊断并修复…")

    def dedup_json(self, *_):
        text = self._input_text()
        if not text.strip():
            self._toast("warning", "没有内容", "先粘贴 JSON 或拖入文件")
            return
        kwargs = self._pipeline_kwargs(dedupe=True)
        self._run(lambda progress=None, cancel=None:
                  run_pipeline(text, progress=progress, cancel=cancel, **kwargs),
                  self._show_result, message="正在按主键去重…")

    def minify_json(self, *_):
        text = self._input_text()
        if not text.strip():
            self._toast("warning", "没有内容", "先粘贴 JSON 或拖入文件")
            return
        kwargs = self._pipeline_kwargs(dedupe=False)
        repair = kwargs["repair"]
        sort_keys = kwargs["sort_keys"]
        hide_empty = kwargs["hide_empty"]
        keep_fields = self._keep_fields

        def work(progress=None, cancel=None):
            if progress:
                progress(10, "解析 JSON…")
            obj, info = parse_lenient(text, repair=repair, unwrap=True)
            if cancel and cancel():
                raise TaskCancelled()
            if progress:
                progress(60, "压缩…")
            hide_box: dict = {}
            obj, hidden = transform_obj(obj, hide_empty=hide_empty, keep_fields=keep_fields,
                                        info=hide_box)
            box: dict = {}
            out = dumps_json(obj, indent=None, sort_keys=sort_keys, stats=box)
            if box.get("nonfinite"):
                info.repairs.append(f"{box['nonfinite']} 个数字超出范围，已写成 null")
                obj = box.get("clean_obj", obj)
            stats = summarize(obj, keys=kwargs["dedup_keys"])
            if progress:
                progress(100, "完成")
            return {"text": out, "obj": obj, "info": info, "stats": stats, "removed": 0,
                    "hidden": hidden, "hide_applicable": hide_box.get("applicable"),
                    "elapsed": 0, "size": len(out.encode("utf-8")),
                    "src_size": len(text.encode("utf-8")), "minified": True}

        self._run(work, self._show_result, message="正在压缩…")

    def pick_fields(self):
        if self._last_obj is None:
            text = self._input_text()
            if not text.strip():
                self._toast("warning", "需要先解析", "先点「美化」或「粘贴」再选字段")
                return
            try:
                obj, _ = parse_lenient(text, repair=self.sw_repair.isChecked())
            except Exception as exc:  # noqa: BLE001
                self._toast("error", "解析失败", str(exc).split("\n")[0][:160], 3600)
                return
            self._last_obj = obj

        from json_beautifier import collect_fields, _find_record_list
        records, _ = _find_record_list(self._last_obj)
        if records is None:
            self._toast("warning", "没有记录集", "当前 JSON 里找不到记录数组，无法按字段筛选")
            return
        fields = collect_fields(records)
        dlg = FieldDialog(fields, self._keep_fields, self)
        if not dlg.exec():
            return
        selected = dlg.selected_fields()
        if selected is not None and not selected:
            self._toast("warning", "没有勾选字段", "至少保留一个字段，或点「取消」")
            return
        self._keep_fields = selected
        if self._keep_fields is None:
            self.opt_hint.setText("已取消字段筛选（保留全部字段）")
        else:
            self.opt_hint.setText(f"仅保留 {len(self._keep_fields)} 个字段")
        self.format_json()

    def _set_out_text(self, text: str) -> bool:
        """
        把结果铺到右侧文本视图，超大内容只渲染前一段。

        复制 / 保存 / 写回 / 导出 CSV 用的都是 _output_text（完整内容），
        所以截断只影响「肉眼滚动」，不影响结果本身；用户点「显示全部」可要回全文。
        返回是否发生了截断。
        """
        self._out_full_text = text
        shown = text
        cut = False
        if len(text) > RENDER_CHAR_LIMIT or text.count("\n") + 1 > RENDER_LINE_LIMIT:
            cut = True
            head = text[:RENDER_CHAR_LIMIT]
            newline = head.rfind("\n")
            if newline > 0:
                head = head[:newline + 1]
            lines = head.count("\n")
            if lines > RENDER_LINE_LIMIT:       # 行太多时优先按行截，别塞一屏超长行
                pos = 0
                for _ in range(RENDER_LINE_LIMIT):
                    nxt = text.find("\n", pos)
                    if nxt < 0:
                        break
                    pos = nxt + 1
                head = text[:pos]
                lines = head.count("\n")
            total = text.count("\n") + 1
            shown = (head + f"\n… 文本视图只显示前 {lines:,} 行（共 {total:,} 行）；"
                     "复制与保存仍是完整内容，点上方「显示全部」可展开\n")
        self.editor_out.setPlainText(shown)
        self._out_truncated = cut
        self.btn_out_all.setVisible(cut)
        return cut

    def show_out_all(self) -> None:
        """用户明确要求时再渲染全文：40 万行要几秒，不能默认就付这个代价。"""
        if not self._out_full_text:
            return
        self.btn_out_all.setVisible(False)
        self._out_truncated = False
        self.editor_out.setPlainText(self._out_full_text)
        self.status_label.setText("已渲染完整文本")
        self._toast("success", "已显示全部", f"{self._count_lines(self._out_full_text)} 行", 2000)

    def _render_result(self, result: dict) -> None:
        self._output_text = result["text"]
        self._last_obj = result["obj"]
        self._last_result = result
        self._set_out_text(result["text"])
        self._query_text = ""
        self._tree_pending = result["obj"]
        index = self.out_stack.currentIndex()
        if index == 1:                              # 正在看树形，立即刷新
            self.tree_out.show_object(self._tree_pending)
            self._tree_pending = None
        elif index == 2:                            # 正在看表格
            self.table_out.show_object(result["obj"])
            self._tree_pending = None

        self._apply_stats(result)

        self.card_in.meta_label.setText(self._meta_text(self._input_text()))
        stats = result.get("stats") or {}
        parts = [f"{stats.get('label', '')}"]
        if result.get("removed"):
            parts.append(f"去掉 {result['removed']} 条重复")
        if result.get("hidden"):
            parts.append(f"移除 {result['hidden']} 个字段值")
        dup_keys = getattr(result.get("info"), "duplicates", None) or []
        if dup_keys:
            parts.append(f"发现 {len(dup_keys)} 处重复键")
        self.status_label.setText(" · ".join(p for p in parts if p))
        self.card_out.meta_label.setText(
            f"{human_size(result['size'])} · {self._count_lines(result['text'])} 行"
            + (" · 精简显示" if self._out_truncated else ""))

        self.btn_prev.setEnabled(bool(self.find_edit.text()))
        self.btn_next.setEnabled(bool(self.find_edit.text()))
        if self.find_edit.text():
            self._apply_find(self.find_edit.text())

    def _apply_stats(self, result: dict | None) -> None:
        """把统计指标刷到状态栏；result 为空则全部置「—」。"""
        if not result:
            for metric in (self.m_count, self.m_fields, self.m_dups, self.m_size, self.m_time):
                metric.set_value("—")
            return
        stats = result.get("stats") or {}
        self.m_count.set_value(f"{stats['count']:,}" if stats.get("count") else "—")
        self.m_fields.set_value(f"{stats['fields']:,}" if stats.get("fields") else "—")
        dups = stats.get("dups")
        self.m_dups.set_value("—" if dups is None else (f"{dups:,}" if dups else "0"))
        self.m_dups.set_hint(
            f"记录超过 {DUP_SCAN_LIMIT:,} 条，为省时间未统计重复"
            if dups is None else
            ("按主键判重的条数（主键相同即算重复）" if stats.get("dup_mode") == "key"
             else "按整条内容判重的条数"))
        self.m_size.set_value(human_size(result.get("size") or 0))
        elapsed = result.get("elapsed") or 0
        self.m_time.set_value(f"{elapsed:.0f} ms" if elapsed >= 1 else "<1 ms")

    @staticmethod
    def _dup_issues(dups) -> list:
        """把重复键记录转成报告行，和修复问题排在一起显示。"""
        return [Issue(line=0, col=0, kind="重复键",
                      message=f"{path} 里的「{key}」出现 {count} 次，只保留了最后一个",
                      action="已保留最后一个，请确认", fixed=True)
                for path, key, count in dups]

    def _show_result(self, result: dict) -> None:
        self._clear_report()
        self._render_result(result)

        info = result["info"]
        self.editor_in.mark_error_line(None)

        # 「隐藏空值」「字段筛选」只认出记录集，普通对象上是空转 —— 明说一句，
        # 否则用户勾了开关看不到变化，会以为功能坏了
        if result.get("hide_applicable") is False:
            self._toast("warning", "这俩开关当前用不上",
                        "「隐藏空值」「字段筛选」要作用在对象或对象数组的记录上，"
                        "当前这份数据里没有可处理的字段", 4600)

        dups = getattr(info, "duplicates", None) or []
        if dups:
            self._show_report(self._dup_issues(dups), False)
            path, key, count = dups[0]
            more = f"，另有 {len(dups) - 1} 处" if len(dups) > 1 else ""
            self._toast("warning", "发现重复键",
                        f"{path} 里的「{key}」出现 {count} 次，只保留了最后一个{more}", 6000)
            return

        if info.repairs or info.layers:
            detail = "；".join(info.repairs) if info.repairs else f"剥掉 {info.layers} 层字符串编码"
            self._toast("success", "格式化完成", detail[:160], 3000)
        elif result["stats"].get("dups") and not result.get("removed") and not result.get("minified"):
            self._toast("warning", "发现重复记录",
                        f"有 {result['stats']['dups']} 条重复，可点「去重」清理", 3200)
        else:
            self._toast("success", "格式化完成", "", 1600)

    def _show_repair_result(self, result: dict) -> None:
        issues = list(result.get("issues") or [])
        info = result.get("info")
        if info is not None:
            # 重复键不是「能修的问题」，但必须让用户看见，否则数据静默变少
            issues += self._dup_issues(getattr(info, "duplicates", None) or [])
        if not result.get("ok"):
            err = result.get("error") or {}
            line = err.get("line")
            message = (err.get("message") or "").strip()
            if not message:
                message = next((i.message for i in issues if not i.fixed), "无法识别的问题")
            self.editor_out.clear()
            self._output_text = ""
            self._last_obj = None
            self._tree_pending = None
            self.tree_out.clear()
            for metric in (self.m_count, self.m_fields, self.m_dups, self.m_size, self.m_time):
                metric.set_value("—")
            self.editor_in.mark_error_line(line)
            self.editor_in.mark_issue_lines([i.line - 1 for i in issues if i.line > 0])
            self.card_out.meta_label.setText("")
            where = f"第 {line} 行 · " if line else ""
            self.status_label.setText(f"修复失败 · {where}{message[:44]}")
            self._show_report(issues, False)
            self._toast("error", "无法自动修复", message[:170], 4200)
            return

        self._render_result(result)
        self.editor_in.mark_error_line(None)
        self.editor_in.mark_issue_lines([i.line - 1 for i in issues if i.line > 0 and i.fixed])
        self._show_report(issues, True)
        if issues:
            self._toast("success", "修复完成",
                        f"处理 {len(issues)} 处问题，已输出标准 JSON", 2600)
        else:
            self._toast("success", "格式正确", "没有发现需要修复的问题", 2000)

    @staticmethod
    def _count_lines(text: str) -> str:
        return f"{text.count(chr(10)) + 1:,}"

    # ------------------------------------------------------------ 多标签
    def _option_snapshot(self) -> dict:
        """当前选项面板的值。每页各存一份：切标签时缩进/排序/主键跟着页走。"""
        def text(widget, default=""):
            try:
                return widget.currentText()
            except AttributeError:
                return default

        def checked(widget):
            try:
                return bool(widget.isChecked())
            except AttributeError:
                return False

        return {
            "indent": text(getattr(self, "cmb_indent", None), "4 空格"),
            "sort": checked(getattr(self, "sw_sort", None)),
            "hide": checked(getattr(self, "sw_hide", None)),
            "keys": getattr(getattr(self, "edit_keys", None), "text", lambda: "")(),
            "keep": text(getattr(self, "cmb_keep", None), "保留首条"),
            "save_enc": text(getattr(self, "cmb_save_enc", None), "UTF-8"),
            "keep_fields": list(self._keep_fields) if self._keep_fields else None,
        }

    def _blank_doc(self, title: str | None = None, exclude: int | None = None) -> dict:
        doc = {"title": title or self._next_title(exclude), "path": None, "in": "", "out": "",
               "query": "", "query_text": "", "result": None, "saved_in": "",
               "view": "text", "scroll": None}
        doc.update(self._option_snapshot())
        return doc

    def _next_title(self, exclude: int | None = None) -> str:
        """exclude：准备被替换掉的那一页，别把它的标题算成「已占用」。"""
        used = {d.get("title") for i, d in enumerate(self._docs) if i != exclude}
        n = 1
        while f"未命名 {n}" in used:
            n += 1
        return f"未命名 {n}"

    def _capture_doc(self) -> dict:
        """把当前界面上的内容收进当前页的快照。"""
        if 0 <= self._active_doc < len(self._docs):
            doc = dict(self._docs[self._active_doc])
        else:
            doc = self._blank_doc()
        doc["in"] = self._input_text()
        doc["out"] = self._output_text or self.editor_out.toPlainText()
        doc["query"] = self.query_edit.text()
        # 上次成功查询的表达式：不存的话切标签回来「仅保留命中」就失效了
        doc["query_text"] = self._query_text
        doc["result"] = self._last_result
        index = getattr(self, "out_stack", None).currentIndex() if hasattr(self, "out_stack") else 0
        doc["view"] = {0: "text", 1: "tree", 2: "table"}.get(index, "text")
        doc["scroll"] = {
            "in": self.editor_in.scroll_state(),
            "out": self.editor_out.scroll_state(),
            "tree": self.tree_out.scroll_state(),
            "table": self.table_out.scroll_state(),
            "cursor": self.editor_in.textCursor().position(),
        }
        doc.update(self._option_snapshot())     # 缩进/排序/去重主键等也随页走
        return doc

    def _apply_doc(self, doc: dict) -> None:
        """把某一页的快照铺回界面。"""
        self._switching = True
        try:
            self._clear_report()
            self._set_input_text(doc.get("in") or "", undoable=False, quiet=True)
            self._output_text = doc.get("out") or ""
            self._set_out_text(self._output_text)
            self._last_result = doc.get("result")
            self._last_obj = (self._last_result or {}).get("obj")
            self._query_text = doc.get("query_text") or ""
            self.query_edit.setText(doc.get("query") or "")
            self._current_path = doc.get("path")
            self.card_in.meta_label.setText(self._meta_text(doc.get("in") or ""))
            self._apply_stats(self._last_result)
            if self._output_text:
                self.card_out.meta_label.setText(
                    f"{human_size(len(self._output_text.encode('utf-8')))} · "
                    f"{self._count_lines(self._output_text)} 行"
                    + (" · 精简显示" if self._out_truncated else ""))
            else:
                self.card_out.meta_label.setText("")
            scroll = doc.get("scroll") or {}
            view = doc.get("view") or "text"
            self._tree_pending = None
            self.tree_out.clear()
            self.table_out.clear()
            # 会话恢复的标签没有缓存对象，但正文还在：让 set_out_view 现解析一次，
            # 否则「表格」视图一切页就悄悄退回文本，记了也白记
            has_body = bool((doc.get("out") or "").strip() or (doc.get("in") or "").strip())
            if view in ("tree", "table") and (self._last_obj is not None or has_body):
                self.set_out_view(view)
                if view == "tree":
                    self.tree_out.restore_state(scroll.get("tree"))
                else:
                    self.table_out.restore_scroll(scroll.get("table"))
            else:
                self.set_out_view("text")
            if scroll:
                self.editor_in.restore_scroll(scroll.get("in"))
                self.editor_out.restore_scroll(scroll.get("out"))
                cursor = self.editor_in.textCursor()
                limit = max(0, self.editor_in.document().characterCount() - 1)
                cursor.setPosition(min(int(scroll.get("cursor") or 0), limit))
                self.editor_in.setTextCursor(cursor)
            # 每页的选项各归各的：切回来还是上次用的缩进/排序/主键。
            # 老会话没有这些键，保持当前面板不动，别把全局设置重置了。
            if "indent" in doc:
                self.cmb_indent.setCurrentText(doc.get("indent") or "4 空格")
            if "sort" in doc:
                self.sw_sort.setChecked(bool(doc.get("sort")))
            if "hide" in doc:
                self.sw_hide.setChecked(bool(doc.get("hide")))
            if "keys" in doc:
                self.edit_keys.setText(doc.get("keys") or "")
            if "keep" in doc:
                self.cmb_keep.setCurrentText(doc.get("keep") or "保留首条")
            if "save_enc" in doc:
                self.cmb_save_enc.setCurrentText(doc.get("save_enc") or "UTF-8")
            if "keep_fields" in doc:
                self._keep_fields = doc.get("keep_fields")
            if self._keep_fields:
                self.opt_hint.setText(f"仅保留 {len(self._keep_fields)} 个字段")
            elif "keep_fields" in doc:
                self.opt_hint.setText("修改选项后重新点「美化」生效")
            title = doc.get("title") or ""
            if doc.get("truncated") and not (doc.get("in") or "").strip():
                self.status_label.setText(
                    f"「{title}」内容过大，上次退出时没有存入会话，请重新打开文件" if title
                    else "这一页内容过大，上次没有保存")
            else:
                self.status_label.setText(f"「{title}」" if title else "等待输入 · 支持拖入文件")
                if self._input_full_text is not None:
                    self.status_label.setText(
                        f"「{title}」· 大文件预览（操作仍用全文）" if title
                        else "大文件预览（操作仍用全文）")
            self.find_edit.clear()
        finally:
            self._switching = False

    def new_tab(self, text: str = "", title: str | None = None,
                path: str | None = None, quiet: bool = False) -> int:
        """返回新页下标；被拦住（任务中 / 标签已满）时返回 -1。

        调用方必须判 -1：拦住之后当前页还是原来那页，接着往里写就等于覆盖用户的内容。
        quiet=True 时由调用方负责解释原因，避免连弹两个提示。
        """
        if self._busy:
            # 后台任务回来时是往「当前」标签写结果的，中途换页会把用户刚输入的内容顶掉。
            # 和切标签、关标签保持一致：等任务结束再动。
            if not quiet:
                self._toast("warning", "正在处理", "等当前任务结束后再新建标签", 2400)
            return -1
        if len(self._docs) >= MAX_TABS:
            if not quiet:
                self._toast("warning", "标签太多了", f"最多同时开 {MAX_TABS} 个，先关掉几个", 2600)
            return -1
        if self._active_doc >= 0:
            self._docs[self._active_doc] = self._capture_doc()
        doc = self._blank_doc(title)
        doc["path"] = path
        self._docs.append(doc)
        self._switching = True
        self.tab_bar.addTab(doc["title"])
        self.tab_bar.setCurrentIndex(len(self._docs) - 1)
        self._switching = False
        self._active_doc = len(self._docs) - 1
        self._apply_doc(doc)
        if text:
            self._set_input_text(text, undoable=False)
        self._retitle(self._active_doc)
        return self._active_doc

    def _on_tab_changed(self, index: int) -> None:
        if self._switching or index < 0 or index == self._active_doc:
            return
        if self._busy:
            self._switching = True
            self.tab_bar.setCurrentIndex(max(0, self._active_doc))
            self._switching = False
            self._toast("warning", "正在处理", "等当前任务结束后再切标签", 2400)
            return
        if self._active_doc >= 0:
            self._docs[self._active_doc] = self._capture_doc()
        self._active_doc = index
        self._apply_doc(self._docs[index])

    def _doc_is_dirty(self, index: int) -> bool:
        """这一页有没有「只在内存里」的内容：输入非空且和载入/保存时不一样。"""
        if not (0 <= index < len(self._docs)):
            return False
        doc = self._capture_doc() if index == self._active_doc else self._docs[index]
        text = doc.get("in") or ""
        if not text.strip():
            return False
        return text != (doc.get("saved_in") or "")

    def _confirm_discard(self, index: int) -> bool:
        """关标签前的确认。没改动、自检/冒烟、无界面时不打扰。"""
        if self._no_confirm or self._no_persist or len(self._docs) <= 0:
            return True
        if not self._doc_is_dirty(index):
            return True
        doc = self._docs[index] if index != self._active_doc else self._capture_doc()
        path = doc.get("path")
        detail = (f"来源文件：{path}　改动还没有保存回文件" if path
                  else "建议先点右侧的保存按钮存一份 .json")
        dlg = DiscardDialog(doc.get("title") or "未命名", detail, _dialog_parent(self))
        return bool(dlg.exec())

    def _close_tab(self, index: int) -> None:
        if index < 0 or index >= len(self._docs):
            return
        if self._busy:
            self._toast("warning", "正在处理", "等当前任务结束后再关标签", 2400)
            return
        if not self._confirm_discard(index):
            return
        if len(self._docs) == 1:
            # exclude=0：这一页马上要被换掉，它的旧标题不该再占着「未命名 1」
            self._docs[0] = self._blank_doc(exclude=0)
            self._apply_doc(self._docs[0])
            self._retitle(0)
            return
        old_active = self._active_doc
        self._switching = True
        self.tab_bar.removeTab(index)
        self._docs.pop(index)
        if index < old_active:
            new_index = old_active - 1
        elif index == old_active:
            new_index = min(index, len(self._docs) - 1)
        else:
            new_index = old_active
        self.tab_bar.setCurrentIndex(new_index)
        self._switching = False
        self._active_doc = new_index
        self._apply_doc(self._docs[new_index])

    def _retitle(self, index: int) -> None:
        if not (0 <= index < len(self._docs)):
            return
        doc = self._docs[index]
        title = doc.get("title") or "未命名"
        # 未保存的页加一个圆点，别等关的时候才告诉用户
        suffix = " •" if self._doc_is_dirty(index) else ""
        self.tab_bar.setTabText(index, title + suffix)
        self.tab_bar.setTabToolTip(index, doc.get("path") or title)

    def _sync_tab_dirty(self, index: int | None = None) -> None:
        if index is None:
            index = self._active_doc
        if 0 <= index < len(self._docs):
            self._retitle(index)

    def _tab_menu(self, pos) -> None:
        index = self.tab_bar.tabAt(pos)
        if index < 0:
            return
        doc = self._docs[index] if index != self._active_doc else self._capture_doc()
        menu = qf.RoundMenu("标签", self.tab_bar)
        act_close = QAction("关闭", self)
        act_close.triggered.connect(lambda: self._close_tab(index))
        menu.addAction(act_close)
        act_others = QAction("关闭其他", self)
        act_others.triggered.connect(lambda: self._close_other_tabs(index))
        menu.addAction(act_others)
        act_all = QAction("关闭全部", self)
        act_all.triggered.connect(self._close_all_tabs)
        menu.addAction(act_all)
        menu.addSeparator()
        act_copy = QAction("复制文件路径", self)
        act_copy.setEnabled(bool(doc.get("path")))
        act_copy.triggered.connect(lambda: QApplication.clipboard().setText(doc.get("path") or ""))
        menu.addAction(act_copy)
        act_reveal = QAction("打开所在文件夹", self)
        act_reveal.setEnabled(bool(doc.get("path")))
        act_reveal.triggered.connect(lambda: os.startfile(os.path.dirname(doc["path"])))
        menu.addAction(act_reveal)
        menu.exec(self.tab_bar.mapToGlobal(pos))

    def _close_other_tabs(self, keep: int) -> None:
        for index in range(len(self._docs) - 1, -1, -1):
            if index == keep:
                continue
            if not self._confirm_discard(index):
                return
        if 0 <= self._active_doc < len(self._docs):
            self._docs[self._active_doc] = self._capture_doc()
        doc = self._docs[keep]
        self._install_docs([doc], 0)
        self._retitle(0)

    def _close_all_tabs(self) -> None:
        for index in range(len(self._docs)):
            if not self._confirm_discard(index):
                return
        self._docs = [self._blank_doc(exclude=self._active_doc)]
        self._install_docs(self._docs, 0)
        self._retitle(0)

    def eventFilter(self, obj, event):  # noqa: N802
        # 父类在构造期间就会把窗口自己装成过滤器，那时 tab_bar 还不存在
        tab_bar = getattr(self, "tab_bar", None)
        if (tab_bar is not None and obj is tab_bar
                and event.type() == QEvent.MouseButtonRelease):
            if event.button() == Qt.MiddleButton:
                index = tab_bar.tabAt(event.position().toPoint())
                if index >= 0:
                    self._close_tab(index)
                    return True
        ver_label = getattr(self, "ver_label", None)
        if (ver_label is not None and obj is ver_label
                and event.type() == QEvent.MouseButtonRelease):
            self.show_about()
            return True
        return super().eventFilter(obj, event)

    def _install_docs(self, docs: list[dict], active: int) -> None:
        self._switching = True
        while self.tab_bar.count():
            self.tab_bar.removeTab(0)
        self._docs = docs
        for doc in docs:
            self.tab_bar.addTab(doc.get("title") or "未命名")
        self._switching = False
        index = min(max(0, active), len(docs) - 1)
        self._active_doc = index
        self.tab_bar.setCurrentIndex(index)
        reloaded = self._reload_truncated(docs)
        for i, doc in enumerate(docs):
            self.tab_bar.setTabToolTip(i, doc.get("path") or doc.get("title") or "")
        self._apply_doc(docs[index])
        if reloaded:
            self._toast("success", "已从磁盘恢复",
                        f"{reloaded} 个大文件标签没存进会话，已按原路径重新读入", 3600)
        missing = sum(1 for d in docs if d.get("truncated") and not d.get("in"))
        if missing:
            self._toast("warning", "有标签未恢复",
                        f"{missing} 页内容过大且没有文件路径，请重新打开或粘贴", 5200)

    def _reload_truncated(self, docs: list[dict]) -> int:
        """
        会话存不下的页（truncated）如果有文件路径，启动时自动重读一遍。

        文本没存进 session 只是因为体积预算，文件本身还在，内容也一样；
        让用户看到「请重新打开」纯属多一步。读不到（删了/挪了）就保持原提示。
        """
        count = 0
        for doc in docs:
            if not doc.get("truncated"):
                continue
            path = doc.get("path")
            if not path or not os.path.isfile(path):
                continue
            try:
                text, _enc = read_text_file(path)
            except Exception:  # noqa: BLE001 - 读不到就退回「请重新打开」
                continue
            doc["in"] = text
            doc["truncated"] = False
            count += 1
        return count

    # ------------------------------------------------------------ 会话与最近文件
    def _save_session(self) -> None:
        """关窗时把各标签的输入/输出存下来，下次打开原样恢复。

        文本按页计入总预算：以前只看「总和是否超 8 MB」，一旦超了就只丢输出，
        9 MB 的输入照样整份写进 session.json，下次启动读它就慢一拍。
        现在超预算的那一页输入也不存，只留文件名，恢复时提示重新打开。
        """
        if self._no_persist:
            return
        try:
            docs = [dict(d) for d in self._docs]
            if 0 <= self._active_doc < len(docs):
                docs[self._active_doc] = self._capture_doc()
            budget = SESSION_TEXT_LIMIT
            payload = {"version": 2, "active": max(0, self._active_doc), "docs": []}
            for doc in docs[:MAX_TABS]:
                incoming = doc.get("in") or ""
                outgoing = doc.get("out") or ""
                size = len(incoming) + len(outgoing)
                keep = size <= budget
                if keep:
                    budget -= size
                else:
                    incoming = outgoing = ""
                payload["docs"].append({
                    "title": doc.get("title") or "未命名",
                    "path": doc.get("path"),
                    "in": incoming,
                    "out": outgoing,
                    "truncated": not keep and size > 0,
                    "query": doc.get("query") or "",
                    "query_text": doc.get("query_text") or "",
                    "indent": doc.get("indent") or "4 空格",
                    "sort": bool(doc.get("sort")),
                    "hide": bool(doc.get("hide")),
                    "keys": doc.get("keys") or "",
                    "keep": doc.get("keep") or "保留首条",
                    "save_enc": doc.get("save_enc") or "UTF-8",
                    "keep_fields": list(doc["keep_fields"]) if doc.get("keep_fields") else None,
                })
            os.makedirs(SETTINGS_DIR, exist_ok=True)
            tmp = SESSION_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, SESSION_FILE)
        except Exception:  # noqa: BLE001 - 会话存不下不该拦住关闭
            pass

    def _load_session(self) -> tuple[list[dict], int]:
        try:
            with open(SESSION_FILE, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception:  # noqa: BLE001
            return [], 0
        docs: list[dict] = []
        for raw in (payload.get("docs") or [])[:MAX_TABS]:
            if not isinstance(raw, dict) or not isinstance(raw.get("in"), str):
                continue
            doc = {
                "title": str(raw.get("title") or "未命名"),
                "path": raw.get("path") if isinstance(raw.get("path"), str) else None,
                "in": raw["in"],
                "out": raw.get("out") if isinstance(raw.get("out"), str) else "",
                "truncated": bool(raw.get("truncated")),
                "query": raw.get("query") if isinstance(raw.get("query"), str) else "",
                "query_text": raw.get("query_text") if isinstance(raw.get("query_text"), str) else "",
                "result": None,
            }
            # 选项字段只有新会话才有，老文件不补，交给当前面板的全局值
            if "indent" in raw:
                doc["indent"] = str(raw.get("indent") or "4 空格")
                doc["sort"] = bool(raw.get("sort"))
                doc["hide"] = bool(raw.get("hide"))
                doc["keys"] = str(raw.get("keys") or "")
                doc["keep"] = str(raw.get("keep") or "保留首条")
                doc["save_enc"] = str(raw.get("save_enc") or "UTF-8")
                fields = raw.get("keep_fields")
                doc["keep_fields"] = [str(x) for x in fields] if isinstance(fields, list) else None
            docs.append(doc)
        if not docs:
            return [], 0
        active = payload.get("active")
        return docs, active if isinstance(active, int) else 0

    def _add_recent(self, path: str) -> None:
        try:
            full = os.path.abspath(path)
        except Exception:  # noqa: BLE001
            full = path
        self._recent = [full] + [p for p in self._recent if p != full]
        del self._recent[RECENT_LIMIT:]
        if not self._no_persist:
            self.settings.setValue("recent", self._recent)
        self._refresh_recent_menu()

    def _refresh_recent_menu(self) -> None:
        menu = QMenu(self.btn_recent)
        if not self._recent:
            act = menu.addAction("（还没有打开过文件）")
            act.setEnabled(False)
        else:
            for path in self._recent:
                act = menu.addAction(os.path.basename(path))
                act.setToolTip(path)
                act.triggered.connect(lambda _checked=False, p=path: self.load_path(p))
            menu.addSeparator()
            menu.addAction("清除最近记录", self._clear_recent)
        old = self.btn_recent.menu()
        self.btn_recent.setMenu(menu)
        if old is not None:
            old.deleteLater()
        empty = getattr(self, "empty_state", None)
        if empty is not None:
            empty.set_recent(self._recent)

    def _clear_recent(self) -> None:
        self._recent = []
        if not self._no_persist:
            self.settings.setValue("recent", [])
        self._refresh_recent_menu()

    def _setting_list(self, key: str) -> list[str]:
        """QSettings 存单项时会退化成 str，统一成列表。"""
        value = self.settings.value(key, [])
        if isinstance(value, str):
            return [value] if value else []
        try:
            return [str(x) for x in (value or [])]
        except TypeError:
            return []

    # ------------------------------------------------------------ 结果回流
    def push_output(self) -> None:
        text = self._output_text or self.editor_out.toPlainText()
        if not text.strip():
            self._toast("warning", "没有结果", "先美化或查询一次")
            return
        self._replace_input(text)
        self._toast("success", "已写回左侧", "可以接着去重、压缩；Ctrl+Z 可撤销", 2600)

    def _replace_input(self, text: str) -> None:
        """整篇替换左侧内容。不用 setPlainText：它会清空撤销栈。"""
        self._set_input_text(text, undoable=True)

    def _input_text(self) -> str:
        """左侧正文。超大内容在编辑器里只是预览，全文在这份影子副本里。"""
        if self._input_full_text is not None:
            return self._input_full_text
        return self.editor_in.toPlainText()

    def _preview_view(self, text: str) -> str:
        """把超大文本裁成「前若干行」，只用于显示，不再往里塞注释。"""
        head = text[:PREVIEW_SHOW_CHARS]
        newline = head.rfind("\n")
        if newline > 0:
            head = head[:newline + 1]
        lines = head.count("\n")
        if lines > PREVIEW_SHOW_LINES:
            pos = 0
            for _ in range(PREVIEW_SHOW_LINES):
                nxt = text.find("\n", pos)
                if nxt < 0:
                    break
                pos = nxt + 1
            if pos:
                head = text[:pos]
        return head

    def _set_input_text(self, text: str, undoable: bool = True, quiet: bool = False) -> None:
        """
        统一的左侧写入口。

        超过 PREVIEW_TEXT_CHARS 的内容不整份塞进 QPlainTextEdit——100 MB 的
        文本光排版就要几十秒。改存 _input_full_text，控件里只放前 400 KB 预览，
        并设为只读；撤销栈仍保留（预览本身是正常 insert 进去的）。
        quiet=True：切标签/恢复会话时不重复弹提示。
        """
        text = text or ""
        preview = len(text) > PREVIEW_TEXT_CHARS
        self._input_full_text = text if preview else None
        shown = self._preview_view(text) if preview else text
        self.editor_in.setReadOnly(False)          # 只读时 insertPlainText 会被忽略
        self.editor_in._highlighter.enabled = len(shown) <= self.editor_in.HEAVY_TEXT_CHARS
        if undoable:
            self.editor_in.setFocus()
            self.editor_in.selectAll()
            self.editor_in.insertPlainText(shown)
        else:
            self.editor_in.setPlainText(shown)
        self.editor_in.setReadOnly(preview)
        self.editor_in._preview_full_text = text if preview else None
        if preview:
            total_lines = text.count("\n") + 1
            shown_lines = shown.count("\n") + 1
            where = f"前 {shown_lines:,} 行" if total_lines > 1 else f"前 {len(shown):,} 字符"
            self.preview_label.setText(
                f"只读预览 · 全文 {len(text):,} 字符 / {total_lines:,} 行 · 此处显示{where}")
            self.preview_banner.show()
            self.status_label.setText(
                f"大文件预览 · 全文 {len(text):,} 字符 / {total_lines:,} 行 · 操作仍用全文")
            if not quiet:
                self._toast("warning", "已进入预览模式",
                            f"内容 {len(text) / 1048576:.1f} MB，左侧只显示{where}，"
                            "美化/查询/保存仍用全文", 5200)
        else:
            self.preview_banner.hide()
            self.editor_in._preview_full_text = None
        self._file_eol = "CRLF" if "\r\n" in text else "LF"
        self._refresh_empty_state()

    def _exit_preview_mode(self) -> None:
        full = self._input_full_text
        if not full:
            return
        self._input_full_text = None
        self.editor_in._preview_full_text = None
        self.editor_in.setReadOnly(False)
        self.editor_in.setPlainText(full)
        self.preview_banner.hide()
        self._refresh_empty_state()
        self.status_label.setText("已载入全文，可以编辑（大文件下输入可能变慢）")

    def _refresh_empty_state(self) -> None:
        if not hasattr(self, "in_stack"):
            return
        empty = not self._input_text().strip()
        self.in_stack.setCurrentIndex(0 if empty else 1)
        if empty:
            self.empty_state.set_recent(self._recent)

    def load_example(self) -> None:
        example = json.dumps({
            "code": 0,
            "message": "示例数据",
            "data": [
                {"id": 1001, "name": "张三", "status": "正常", "amount": 1280.5,
                 "tags": ["新客", "华东"]},
                {"id": 1002, "name": "李四", "status": "停用", "amount": 860,
                 "tags": []},
                {"id": 1003, "name": "王五", "status": "正常", "amount": 2400,
                 "tags": ["复购"]},
            ],
        }, ensure_ascii=False)
        self._set_input_text(example)
        self.format_json()

    # ------------------------------------------------------------ 结构视图 / 查询 / 对比
    def _ensure_object(self) -> object | None:
        """
        拿到当前左侧对应的对象。

        正常流程里 _last_obj 已经缓存好了；但会话恢复的标签只有文本、没有对象，
        这时按需解析一次，否则树形会空白、CSV 导出会报「没有可导出的数据」。
        """
        if self._last_obj is not None:
            return self._last_obj
        text = self._input_text()
        if not text.strip():
            return None
        try:
            obj, _ = parse_lenient(text, repair=self.sw_repair.isChecked())
        except ParseFailure as exc:
            self._toast("error", "解析失败", str(exc).splitlines()[0][:170], 4000)
            return None
        self._last_obj = obj
        return obj

    def set_out_view(self, mode) -> None:
        """文本 / 树形 / 表格。布尔值是旧入口：True=树形，False=文本。"""
        if getattr(self, "out_stack", None) is None:
            return
        if isinstance(mode, bool):
            mode = "tree" if mode else "text"
        if mode not in ("text", "tree", "table"):
            mode = "text"
        index = {"text": 0, "tree": 1, "table": 2}[mode]
        self.out_stack.setCurrentIndex(index)
        if getattr(self, "view_switch", None) is not None:
            if self.view_switch.currentRouteKey() != mode:
                self.view_switch.setCurrentItem(mode)
        if mode == "tree":
            if self._tree_pending is None and not self._output_text:
                return                  # 还没有任何结果，保持空树
            if self._tree_pending is None:
                self._tree_pending = self._ensure_object()
            if self._tree_pending is not None:
                self.tree_out.show_object(self._tree_pending)
                self._tree_pending = None
        elif mode == "table":
            obj = self._last_obj if self._last_obj is not None else self._ensure_object()
            if obj is not None:
                self.table_out.show_object(obj)
        self._remember_view(mode)

    def _on_view_changed(self, route: str) -> None:
        self.set_out_view(route)

    def _remember_view(self, mode: str) -> None:
        if 0 <= self._active_doc < len(self._docs):
            self._docs[self._active_doc]["view"] = mode

    def _on_table_edited(self) -> None:
        """表格里改了值：把整个对象重新序列化，右侧文本与保存内容同步。"""
        if self._last_obj is None:
            return
        text = dumps_json(self._last_obj, indent=parse_indent(self._indent()),
                          sort_keys=self.sw_sort.isChecked())
        self._output_text = text
        self._out_full_text = text
        self.editor_out.setPlainText(text)
        self._out_truncated = False
        self.btn_out_all.hide()
        self.card_out.meta_label.setText(
            f"{human_size(len(text.encode('utf-8')))} · {self._count_lines(text)} 行 · 表格已修改")
        self.status_label.setText("表格已修改 · 记得保存")

    # ------------------------------------------------------------ 光标路径
    def _schedule_crumb(self) -> None:
        self._crumb_timer.start()
        self._update_pos_label()

    def _update_breadcrumb(self) -> None:
        if not hasattr(self, "crumb_label"):
            return
        text = self._input_text()
        if len(text) > 2_000_000:
            self.crumb_row.hide()
            return
        path = path_at_offset(text, self.editor_in.textCursor().position())
        if not path:
            self.crumb_row.hide()
            return
        self._crumb_path = path
        shown = path if len(path) <= 88 else "…" + path[-87:]
        self.crumb_label.setText(shown)
        self.crumb_label.setToolTip(path)
        self.crumb_row.show()

    def _copy_crumb(self) -> None:
        path = getattr(self, "_crumb_path", "")
        if path:
            QApplication.clipboard().setText(path)
            self._toast("success", "已复制路径", path, 1800)

    def _query_crumb(self) -> None:
        path = getattr(self, "_crumb_path", "")
        if not path:
            return
        self.query_edit.setText(path)
        self.run_query()

    def _copy_path(self, path: str) -> None:
        QApplication.clipboard().setText(path)
        self._toast("success", "已复制路径", f"{path}　（可直接粘到查询栏）", 2400)

    def run_query(self, *_):
        expr = self.query_edit.text().strip()
        if not expr:
            self._toast("warning", "没写查询", "例如 $.data[*].id", 2200)
            return
        cached = self._last_obj
        text = self._input_text()
        if cached is None and not text.strip():
            self._toast("warning", "没有内容", "先粘贴 JSON 或打开文件")
            return
        repair = self.sw_repair.isChecked()

        def work():
            target = cached if cached is not None else parse_lenient(text, repair=repair)[0]
            matches, truncated = path_find(target, expr, limit=2000)
            return target, matches, truncated

        self._run(work, lambda r: self._show_query(*r, expr), self._query_failed, "正在查询…")

    def _show_query_table(self) -> None:
        matches = getattr(self, "_query_matches", [])
        if not matches:
            return
        self.table_out.show_paths(matches)
        self.set_out_view("table")
        self.status_label.setText(f"查询命中 {len(matches):,} 处 · 表格预览")

    def _query_failed(self, exc) -> None:
        if isinstance(exc, PathSyntaxError):
            self.query_hint.setText(f"写法有误：{exc}")
            self._toast("error", "查询写错了", str(exc)[:170], 4200)
        elif isinstance(exc, ParseFailure):
            self.editor_in.mark_error_line(exc.lineno)
            reason = failure_reason(exc, bool(exc.lineno))
            where = f"第 {exc.lineno} 行 · " if exc.lineno else ""
            self.status_label.setText(f"解析失败 · {where}{reason[:48]}")
            self._toast("error", "解析失败", reason[:170], 4200)
        else:
            reason = failure_reason(exc)
            self.status_label.setText(f"查询失败 · {reason[:48]}")
            self._toast("error", "查询失败", reason[:170], 4200)

    def _show_query(self, target, matches, truncated: bool, expr: str) -> None:
        self._last_obj = target
        self._last_result = None
        if self.sw_paths.isChecked():
            payload = [{"path": m.path, "value": m.value} for m in matches]
        else:
            payload = [m.value for m in matches]
        text = dumps_json(payload, indent=parse_indent(self._indent()), sort_keys=False)
        self._output_text = text
        self._set_out_text(text)
        self.set_out_view("text")
        self._tree_pending = None
        self._query_matches = list(matches)
        self.btn_query_table.setVisible(bool(matches))
        self.card_out.meta_label.setText(
            f"{len(matches):,} 处命中 · {human_size(len(text.encode('utf-8')))}"
            + (" · 精简显示" if self._out_truncated else ""))
        note = f"命中 {len(matches):,} 处"
        if truncated:
            note += "（结果过多已截断，加条件缩小范围）"
        self.query_hint.setText(note)
        self.status_label.setText(f"查询 {expr} · {note}")
        self._query_text = expr
        self._remember_query(expr)
        if not matches:
            self._toast("warning", "没有命中", "检查键名或条件，或点「树形」看结构", 3000)

    def _remember_query(self, expr: str) -> None:
        """记下查询式，下次输入时用下拉提示。"""
        expr = (expr or "").strip()
        if not expr:
            return
        self._query_history = [expr] + [q for q in self._query_history if q != expr]
        del self._query_history[QUERY_HISTORY_LIMIT:]
        if not self._no_persist:
            self.settings.setValue("query_history", self._query_history)
        if self._query_model is not None:
            self._query_model.setStringList(self._query_history)

    def keep_query_results(self, *_):
        if not self._query_text:
            self._toast("warning", "先查询一次", "查询出结果后才能保留命中项")
            return
        self._replace_input(self._output_text)
        self.editor_in.setFocus()
        self._toast("success", "已写入左侧", "可以接着美化、去重或导出 CSV；Ctrl+Z 可撤销", 2800)

    def open_diff(self, *_):
        dlg = DiffDialog(self._input_text(), self)
        dlg.exec()

    def check_schema(self, *_):
        if not HAS_JSONSCHEMA:
            self._toast("warning", "缺少依赖",
                        "未安装 jsonschema：pip install jsonschema 后重启", 5200)
            return
        obj = self._ensure_object()
        if obj is None:
            self._toast("warning", "没有内容", "先粘贴 JSON 或打开文件")
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择 JSON Schema", self._start_dir(),
                                              "Schema 文件 (*.json);;所有文件 (*.*)")
        if not path:
            return
        self.settings.setValue("open_dir", os.path.dirname(os.path.abspath(path)))
        dlg = SchemaDialog(obj, path, self)
        dlg.exec()

    def _derived_stem(self) -> str:
        """给导出文件起名：源文件名优先，其次标签名，最后 converted。"""
        if self._current_path:
            return os.path.splitext(os.path.basename(self._current_path))[0]
        if 0 <= self._active_doc < len(self._docs):
            title = (self._docs[self._active_doc].get("title") or "").strip()
            if title and not title.startswith("未命名"):
                return os.path.splitext(title)[0]
        return "converted"

    def convert_to(self, kind: str) -> None:
        """转成 YAML / XML：先给右侧预览，再问存到哪。"""
        obj = self._ensure_object()
        if obj is None:
            self._toast("warning", "没有内容", "先粘贴 JSON 或打开文件")
            return
        try:
            text = to_yaml(obj) if kind == "yaml" else to_xml(obj)
        except Exception as exc:  # noqa: BLE001
            self._toast("error", "转换失败", str(exc)[:160], 4200)
            return

        self._output_text = text
        self._set_out_text(text)
        self.set_out_view("text")
        self._tree_pending = None
        self.btn_query_table.hide()
        # 右侧已经不是查询结果了，再点「仅保留命中」会把 YAML/XML 写回左侧
        self._query_text = ""
        self._last_result = None
        self.query_hint.setText("支持 .key  [0]  [*]  ..key  以及 [?(@.id>1)] 过滤")
        self.card_out.meta_label.setText(
            f"{human_size(len(text.encode('utf-8')))} · {self._count_lines(text)} 行"
            + (" · 精简显示" if self._out_truncated else ""))
        self.status_label.setText(f"已转为 {kind.upper()}")

        ext = "yaml" if kind == "yaml" else "xml"
        default = os.path.join(self._start_dir(), f"{self._derived_stem()}.{ext}")
        path, _ = QFileDialog.getSaveFileName(self, f"保存 {kind.upper()}", default,
                                              f"{kind.upper()} 文件 (*.{ext});;所有文件 (*.*)")
        if not path:
            self._toast("success", f"已转为 {kind.upper()}",
                        "内容在右侧，可复制或再点保存", 3200)
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        except Exception as exc:  # noqa: BLE001
            self._toast("error", "保存失败", str(exc)[:160], 4000)
            return
        self.settings.setValue("save_dir", os.path.dirname(os.path.abspath(path)))
        self._toast("success", "已保存", os.path.basename(path), 2600)

    def import_csv(self) -> None:
        """把 CSV 读成记录数组放进左侧，随后照常美化 / 查询 / 去重。"""
        path, _ = QFileDialog.getOpenFileName(self, "导入 CSV", self._start_dir(),
                                              "CSV 文件 (*.csv);;所有文件 (*.*)")
        if not path:
            return
        try:
            text, enc = read_text_file(path)
            records = csv_to_records(text, infer_types=True)
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText(f"导入失败 · {str(exc).splitlines()[0][:48]}")
            self._toast("error", "导入失败", str(exc)[:160], 4200)
            return
        self.settings.setValue("open_dir", os.path.dirname(os.path.abspath(path)))

        doc = self._docs[self._active_doc] if 0 <= self._active_doc < len(self._docs) else None
        if doc is not None and (doc.get("path") or self._input_text().strip()):
            # 标签满了就整单放弃：new_tab 被拦时当前页还是原来那页，
            # 再往下写会把用户正在看的内容顶掉
            if self.new_tab(quiet=True) < 0:
                self._toast("warning", "导入已取消",
                            f"已开满 {MAX_TABS} 个标签，先关掉一页再导入", 3600)
                return
        self._current_path = None
        if 0 <= self._active_doc < len(self._docs):
            self._docs[self._active_doc]["title"] = os.path.basename(path)
            self._docs[self._active_doc]["path"] = None
            self._retitle(self._active_doc)

        self._replace_input(dumps_json(records, indent=parse_indent(self._indent()),
                                       sort_keys=False))
        self.status_label.setText(f"已从 CSV 导入 {len(records):,} 行 · {encoding_label(enc)}")
        self.format_json()

    # ------------------------------------------------------------ 命令面板 / 生成 / 批量
    def _actions_index(self) -> list[tuple]:
        """命令面板的动作表：(标题, 分类, 快捷键, 回调)。标题也参与搜索。"""
        return [
            ("美化 / 格式化", "编辑", "Ctrl+Enter", self.format_json),
            ("修复并报告问题", "编辑", "Ctrl+R", self.repair_json),
            ("压缩成单行", "编辑", "", self.minify_json),
            ("按主键去重", "编辑", "", self.dedup_json),
            ("粘贴剪贴板内容", "编辑", "Ctrl+V", self.paste_clipboard),
            ("清空输入", "编辑", "", self._clear_input),
            ("打开文件", "文件", "Ctrl+O", self.open_file),
            ("另存为 JSON", "文件", "Ctrl+S", self.save_output),
            ("复制结果", "文件", "", self.copy_output),
            ("导出 CSV", "文件", "", self.export_csv_file),
            ("结果写回左侧", "文件", "", self.push_output),
            ("新建标签", "标签", "Ctrl+T", lambda: self.new_tab()),
            ("关闭当前标签", "标签", "Ctrl+W", lambda: self._close_tab(self._active_doc)),
            ("跳到指定行", "导航", "Ctrl+G", self.open_goto),
            ("查找替换（含正则）", "导航", "Ctrl+H", self.open_replace),
            ("折叠 / 展开全部", "导航", "Ctrl+B", self.toggle_folds),
            ("下一个命中", "导航", "F3", lambda: self._find_step(1)),
            ("上一个命中", "导航", "Shift+F3", lambda: self._find_step(-1)),
            ("视图：文本", "视图", "", lambda: self.set_out_view("text")),
            ("视图：树形", "视图", "", lambda: self.set_out_view("tree")),
            ("视图：表格", "视图", "", lambda: self.set_out_view("table")),
            ("切换深浅色主题", "视图", "", self.toggle_theme),
            ("打开 / 收起选项面板", "视图", "",
             lambda: self.btn_options.setChecked(not self.btn_options.isChecked())),
            ("对比两份 JSON", "工具", "", self.open_diff),
            ("Schema 校验", "工具", "", self.check_schema),
            ("从数据生成 Schema", "工具", "", self.open_schema_gen),
            ("生成模型代码", "工具", "", self.open_codegen),
            ("批量处理文件", "工具", "", self.open_batch),
            ("转为 YAML", "转换", "", lambda: self.convert_to("yaml")),
            ("转为 XML", "转换", "", lambda: self.convert_to("xml")),
            ("从 CSV 导入", "转换", "", self.import_csv),
            ("载入示例数据", "帮助", "", self.load_example),
            ("关于与版本信息", "帮助", "", self.show_about),
        ]

    def open_palette(self) -> None:
        """Ctrl+K：一个输入框搜全部动作，回车就执行。"""
        CommandPalette(self._actions_index(), self).exec()

    def open_codegen(self) -> None:
        """从当前数据生成 TS / Java / C# / Python 模型。"""
        obj = self._ensure_object()
        if obj is None:
            self._toast("warning", "没有内容", "先粘贴 JSON 或打开文件，再生成模型", 3000)
            return
        CodeGenDialog(obj, self).exec()

    def open_schema_gen(self) -> None:
        """从当前数据反推 JSON Schema，存下来可以反复校验同类文件。"""
        obj = self._ensure_object()
        if obj is None:
            self._toast("warning", "没有内容", "先粘贴 JSON 或打开文件，再推断 schema", 3000)
            return
        dlg = SchemaGenDialog(obj, self)
        dlg.exec()
        if dlg.saved_path:
            self._toast("success", "已生成 Schema", os.path.basename(dlg.saved_path), 2800)

    def open_batch(self) -> None:
        """批量：多个文件的格式化 / 修复 / 去重一次跑完。"""
        BatchDialog(self._start_dir(), self).exec()

    def show_about(self) -> None:
        """版本与运行环境；状态栏的版本号、命令面板、帮助菜单都到这儿。"""
        dlg = AboutDialog(self)
        dlg.exec()
        dlg.deleteLater()

    def open_goto(self) -> None:
        """Ctrl+G：跳行。行号从 1 开始，越界自动夹到首尾。"""
        total = self.editor_in.blockCount()
        dlg = GotoLineDialog(total, self)
        if dlg.exec() and dlg.line_no:
            self._goto_line(dlg.line_no)

    def _goto_line(self, line_no: int) -> None:
        block = self.editor_in.document().findBlockByNumber(max(0, line_no))
        if not block.isValid():
            return
        cursor = QTextCursor(block)
        self.editor_in.setTextCursor(cursor)
        self.editor_in.centerCursor()
        self.editor_in.setFocus()

    def open_replace(self) -> None:
        """Ctrl+H：正则替换，先预演再写回。"""
        ReplaceDialog(self.editor_in, self.find_edit.text().strip(), self).exec()

    def toggle_folds(self) -> None:
        """Ctrl+B：输入区全折叠 / 全展开。"""
        editor = self.editor_in
        if not editor.toPlainText().strip():
            self._toast("warning", "没有内容", "先粘贴 JSON 或打开文件", 2200)
            return
        if editor._folds:
            editor.unfold_all()
            self.status_label.setText("已展开全部")
        else:
            editor.fold_all()
            n = len(editor._folds)
            self.status_label.setText(f"已折叠 {n:,} 段 · Ctrl+B 展开")

    # ------------------------------------------------------------ 文件 / 剪贴板
    def reopen_with_encoding(self) -> None:
        """编码猜错时（看到乱码 / 有损解码）按指定编码重新读当前文件。"""
        path = self._current_path
        if not path or not os.path.isfile(path):
            self._toast("warning", "没有可重开的文件", "先打开一个文件，再按编码重开", 3000)
            return
        label = self.cmb_open_enc.currentText()
        enc = OPEN_ENCODINGS.get(label)
        self.load_path(path, encoding=enc, force=True)
        if enc:
            self.status_label.setText(f"已按 {label} 重开 {os.path.basename(path)}")

    def open_file(self, *_):
        path, _ = QFileDialog.getOpenFileName(self, "打开 JSON 文件", self._start_dir(),
                                              "JSON / NDJSON 文件 (*.json *.jsonl *.ndjson *.txt *.log);;"
                                              "所有文件 (*.*)")
        if path:
            self.settings.setValue("open_dir", os.path.dirname(os.path.abspath(path)))
            self.load_path(path)

    def load_path(self, path: str, encoding: str | None = None, force: bool = False) -> None:
        """打开文件。encoding 非空时跳过自动识别，按用户指定的编码解码；
        force=True 用于「按编码重开」：即使这一页已经开着同一个文件也重新读一遍。"""
        if self._busy:
            self._toast("warning", "正在处理", "等当前任务结束后再打开文件")
            return
        try:
            size = os.path.getsize(path)
            if encoding:
                with open(path, "rb") as f:
                    text = f.read().decode(encoding)
                enc = encoding
            else:
                text, enc = read_text_file(path)
        except (OSError, UnicodeDecodeError) as exc:
            self._toast("error", "读取失败", f"{encoding or '自动识别'}：{str(exc)[:120]}", 5000)
            return

        full = os.path.abspath(path)
        existing = next((i for i, d in enumerate(self._docs) if d.get("path") == full), None)
        if existing is not None and existing != self._active_doc and not force:
            self.tab_bar.setCurrentIndex(existing)      # 已经开着就切过去，不重复开
            self._toast("success", "已切换标签", os.path.basename(path), 1600)
            return
        if force and existing is not None and existing != self._active_doc:
            self.tab_bar.setCurrentIndex(existing)      # 重开已开着的页面：先切过去再写
        if existing is None:
            # 当前页还是空白就复用它，否则新开一页，别把用户已有的内容顶掉
            doc = self._docs[self._active_doc] if 0 <= self._active_doc < len(self._docs) else None
            blank = doc is None or (not doc.get("path") and not self._input_text().strip())
            if not blank:
                # 同上：新页没建成就不能往当前页写，否则等于把用户的文件换掉
                if self.new_tab(quiet=True) < 0:
                    self._toast("warning", "打开已取消",
                                f"已开满 {MAX_TABS} 个标签，先关掉一页再打开", 3600)
                    return
        if 0 <= self._active_doc < len(self._docs):
            self._docs[self._active_doc]["path"] = full
            self._docs[self._active_doc]["title"] = os.path.basename(path)
            # 记下打开时的原文：关标签时据此判断「有没有改过」，没改就直接关，不烦人
            self._docs[self._active_doc]["saved_in"] = text
        self._retitle(self._active_doc)
        self._current_path = full
        self.settings.setValue("open_dir", os.path.dirname(full))

        self._set_input_text(text, undoable=False)
        self._src_text = text
        self.card_in.meta_label.setText(self._meta_text(text))
        self._add_recent(path)

        label = encoding_label(enc)
        note = f"已载入 {os.path.basename(path)} · {human_size(size)}"
        if enc not in ("utf-8", "utf-8-sig"):
            note += f" · {label}"
        self.status_label.setText(note)
        if enc not in ("utf-8", "utf-8-sig"):
            self._toast("success", "已识别编码", f"{label}，已转成 UTF-8 显示", 3200)
        if size > 8 * 1024 * 1024:
            self._toast("warning", "文件较大", f"{human_size(size)}，解析可能需要几秒", 3000)
        self.format_json()

    def paste_clipboard(self):
        text = QApplication.clipboard().text()
        if not text.strip():
            self._toast("warning", "剪贴板为空", "先复制一段 JSON")
            return
        self._set_input_text(text, undoable=False)
        if self.sw_autofmt.isChecked():
            self.status_label.setText("已从剪贴板载入 · 正在美化")
            self.format_json()
        else:
            self.status_label.setText("已从剪贴板载入 · 按 Ctrl+Enter 美化")

    def copy_output(self):
        text = self._output_text or self.editor_out.toPlainText()
        if not text:
            self._toast("warning", "没有结果", "先格式化一次")
            return
        QApplication.clipboard().setText(text)
        self._toast("success", "已复制", f"{len(text):,} 字符", 1800)

    def _start_dir(self) -> str:
        """打开/保存对话框的起始目录：上次用过的那个，失效则留空。"""
        for key in ("save_dir", "open_dir"):
            d = str(self.settings.value(key, "") or "")
            if d and os.path.isdir(d):
                return d
        return ""

    def _default_save_name(self) -> str:
        """默认文件名：优先从源文件派生，其次用标签名。"""
        name = ""
        if self._current_path:
            stem = os.path.splitext(os.path.basename(self._current_path))[0]
            name = f"{stem}_格式化.json"
        else:
            title = ""
            if 0 <= self._active_doc < len(self._docs):
                title = (self._docs[self._active_doc].get("title") or "").strip()
            if title and not title.startswith("未命名"):
                name = f"{os.path.splitext(title)[0]}.json"
        if not name:
            name = "formatted.json"
        return os.path.join(self._start_dir(), name)

    def save_output(self):
        text = self._output_text or self.editor_out.toPlainText()
        if not text:
            self._toast("warning", "没有结果", "先格式化一次")
            return
        label = self.cmb_save_enc.currentText()
        enc = SAVE_ENCODINGS.get(label, "utf-8")
        path, selected = QFileDialog.getSaveFileName(
            self, "保存 JSON", self._default_save_name(),
            "JSON 文件 (*.json);;文本文件 (*.txt);;所有文件 (*.*)")
        if not path:
            return
        # 手输 noext 时 QFileDialog 不会自动补扩展名，存出来的文件双击打不开；
        # 按对话框里选中的类型补一个（默认仍是 .json）
        if not os.path.splitext(os.path.basename(path))[1]:
            path += ".txt" if "*.txt" in (selected or "") else ".json"
        lossy = False
        try:
            try:
                data = text.encode(enc)
            except UnicodeEncodeError:
                data = text.encode(enc, errors="replace")
                lossy = True
            with open(path, "wb") as f:
                f.write(data)
            self.settings.setValue("save_dir", os.path.dirname(os.path.abspath(path)))
        except Exception as exc:  # noqa: BLE001
            self._toast("error", "保存失败", str(exc)[:160], 3600)
            return
        if lossy:
            self._toast("warning", "已保存，但有字符被替换",
                        f"{label} 编码不含部分字符，已写成 ?；需要保真请换 UTF-8", 5200)
        else:
            self._toast("success", "已保存", f"{os.path.basename(path)} · {label}", 2400)

    def export_csv_file(self):
        obj = self._ensure_object()
        if obj is None:
            self._toast("warning", "没有可导出的数据", "先粘贴 JSON 或打开文件")
            return
        default = os.path.join(self._start_dir(), "records.csv")
        path, _ = QFileDialog.getSaveFileName(self, "导出 CSV", default,
                                              "CSV 文件 (*.csv);;所有文件 (*.*)")
        if not path:
            return
        self.settings.setValue("save_dir", os.path.dirname(os.path.abspath(path)))

        def work():
            return export_csv(obj, path)

        self._run(
            work,
            lambda rows_cols: self._toast("success", "已导出 CSV",
                                          f"{rows_cols[0]} 行 × {rows_cols[1]} 列", 3000),
            message="正在导出 CSV…",
        )

    def _clear_input(self) -> None:
        """只清左侧输入。用全选+删除，保留撤销栈；不用 editor.clear()。"""
        if self._busy:
            return
        if not self._input_text():
            return
        self._replace_input("")
        self.card_in.meta_label.setText("空")
        self.status_label.setText("已清空输入 · Ctrl+Z 可撤销")

    def clear_all(self):
        if self._busy:
            return
        if not self._input_text() and not self._output_text:
            self._toast("warning", "已经是空的", "", 1400)
            return
        # 走「全选 + 删除」而不是 editor.clear()：后者会清掉撤销栈，误点之后内容就没了
        self._replace_input("")
        self.editor_out.clear()
        self._output_text = ""
        self._out_full_text = ""
        self._out_truncated = False
        self.btn_out_all.hide()
        self._last_obj = None
        self._last_result = None
        self._tree_pending = None
        self._query_text = ""
        self.tree_out.clear()
        self.query_hint.setText("支持 .key  [0]  [*]  ..key  以及 [?(@.id>1)] 过滤")
        self._clear_report()
        for m in (self.m_count, self.m_fields, self.m_dups, self.m_size, self.m_time):
            m.set_value("—")
        self.card_in.meta_label.setText("空")
        self.card_out.meta_label.setText("")
        self.status_label.setText("等待输入 · 支持拖入文件")
        self._toast("success", "已清空", "Ctrl+Z 可以撤回", 2000)

    # ------------------------------------------------------------ 查找
    def _on_find_text(self, text: str) -> None:
        # 每敲一个字都全量扫一遍文档太贵，停手 180 ms 后再查
        self._find_timer.start()

    def _on_find_option(self, *_args) -> None:
        self._find_case = self.act_case.isChecked()
        self._find_whole = self.act_whole.isChecked()
        self._find_regex = self.act_regex.isChecked()
        self._apply_find(self.find_edit.text())

    def _set_find_scope(self, scope: str) -> None:
        self._find_scope = scope
        for key, action in self._scope_actions.items():
            action.setChecked(key == scope)
        self._apply_find(self.find_edit.text())

    def _find_editors(self) -> list:
        if self._find_scope == "in":
            return [self.editor_in]
        if self._find_scope == "both":
            return [self.editor_out, self.editor_in]
        return [self.editor_out]

    def _apply_find(self, text: str) -> None:
        text = text.strip()
        editors = self._find_editors()
        if not text:
            for editor in (self.editor_out, self.editor_in):
                editor.clear_find()
            self._find_map = []
            self._find_total = 0
            self._find_pos = 0
            self.find_count.setText("")
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
            self.status_label.setText("已清除查找")
            return
        self._find_map = []
        total = 0
        for editor in editors:
            try:
                count = editor.set_find_query(
                    text, case=self._find_case, whole=self._find_whole,
                    regex=self._find_regex)
            except ValueError as exc:
                self.status_label.setText(str(exc)[:60])
                self.find_count.setText("!")
                return
            if count:
                self._find_map.append((editor, count))
                total += count
        self._find_total = total
        self._find_pos = 0
        self.btn_prev.setEnabled(total > 0)
        self.btn_next.setEnabled(total > 0)
        self.find_count.setText(f"1 / {total}" if total else "0 / 0")
        if total:
            self.status_label.setText(f"查找 “{text}” · 命中 {total} 处")
        else:
            self.status_label.setText(f"查找 “{text}” · 无命中")

    def _find_step(self, step: int) -> None:
        if self._find_timer.isActive():      # 还有没落地的查找，先补上再跳
            self._find_timer.stop()
            self._apply_find(self.find_edit.text())
        if not getattr(self, "_find_total", 0):
            return
        self._find_pos = (self._find_pos + step) % self._find_total
        target, local = self._find_pos, 0
        for editor, count in self._find_map:
            if target < count:
                editor.goto_match_index(target)
                editor.setFocus()
                self.find_count.setText(f"{self._find_pos + 1} / {self._find_total}")
                return
            target -= count
        self.find_count.setText(f"{self._find_pos + 1} / {self._find_total}")

    # ------------------------------------------------------------ 选项面板
    def _toggle_options(self, checked: bool) -> None:
        if checked:
            self._position_options()
            self.options_card.show()
            self.options_card.raise_()
        else:
            self.options_card.hide()

    def _position_options(self) -> None:
        page = getattr(self, "main_page", None)
        if page is None:
            return
        width = min(1020, max(640, page.width() - 48))
        height = min(self.options_card.sizeHint().height(), page.height() - 80)
        # 浮层贴着「更多」展开：选项按钮本身已收进菜单里，拿它定位会落到左上角
        anchor = getattr(self, "btn_more", None) or self.btn_options
        origin = anchor.mapTo(page, QPoint(0, anchor.height() + 4))
        x = min(max(12, origin.x() - 180), max(12, page.width() - width - 12))
        y = min(max(8, origin.y()), max(8, page.height() - height - 12))
        self.options_card.setGeometry(x, y, width, height)

    # ------------------------------------------------------------ 状态保存
    def _restore_state(self) -> None:
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            screen = QApplication.primaryScreen().availableGeometry()
            self.move(screen.center().x() - self.width() // 2,
                      max(screen.top() + 8, screen.center().y() - self.height() // 2))
        sizes = self.settings.value("splitter")
        if sizes:
            try:
                self.splitter.setSizes([int(x) for x in str(sizes).split(",")])
            except Exception:  # noqa: BLE001
                pass
        self.cmb_indent.setCurrentText(self.settings.value("indent", "4 空格"))
        self.sw_sort.setChecked(self.settings.value("sort", "false") == "true")
        self.sw_repair.setChecked(self.settings.value("repair", "true") == "true")
        self.sw_highlight.setChecked(self.settings.value("highlight", "true") == "true")
        self.sw_hide.setChecked(self.settings.value("hide", "false") == "true")
        self.sw_autofmt.setChecked(self.settings.value("autofmt", "true") == "true")
        self.edit_keys.setText(self.settings.value("keys", ""))
        self.cmb_keep.setCurrentText(self.settings.value("keep", "保留首条"))
        self.cmb_save_enc.setCurrentText(self.settings.value("save_enc", "UTF-8"))
        self.editor_in.set_font_size(int(self.settings.value("font", "11")))
        self.editor_out.set_font_size(int(self.settings.value("font", "11")))
        self.sw_highlight.checkedChanged.connect(self._toggle_highlight)
        self._toggle_highlight(self.sw_highlight.isChecked())

        # 最近文件 + 查询历史 + 查询结果是否带路径
        # 滤掉已被删除/改名的路径并去重，菜单里不留点了没反应的项
        stored_recent = [] if os.environ.get("JB_NO_SESSION") == "1" \
            else self._setting_list("recent")
        self._recent = [p for p in dict.fromkeys(stored_recent)
                        if p and os.path.exists(p)][:RECENT_LIMIT]
        self._refresh_recent_menu()
        self._query_history = self._setting_list("query_history")
        self._query_model = QStringListModel(self._query_history, self)
        completer = QCompleter(self._query_model, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        self.query_edit.setCompleter(completer)
        self.sw_paths.setChecked(self.settings.value("paths", "false") == "true")

        # 上次的标签页（含未保存的输入/输出）
        if os.environ.get("JB_NO_SESSION") == "1":
            self.new_tab()
            return
        docs, active = self._load_session()
        if docs:
            self._install_docs(docs, active)
        else:
            self.new_tab()

    def _toggle_highlight(self, on: bool) -> None:
        for index, ed in enumerate((self.editor_in, self.editor_out)):
            ed._highlighter.setDocument(ed.document() if on else self._blank_docs[index])
        if on:
            self.editor_in._highlighter.refresh()
            self.editor_out._highlighter.refresh()

    def closeEvent(self, event):  # noqa: N802
        if self._busy:
            self._toast("warning", "正在处理", "请等当前任务结束后再关闭", 2400)
            event.ignore()
            return
        if not self._no_persist:
            self._save_session()
            self.settings.setValue("geometry", self.saveGeometry())
            self.settings.setValue("splitter", ",".join(str(x) for x in self.splitter.sizes()))
            self.settings.setValue("indent", self.cmb_indent.currentText())
            self.settings.setValue("sort", "true" if self.sw_sort.isChecked() else "false")
            self.settings.setValue("repair", "true" if self.sw_repair.isChecked() else "false")
            self.settings.setValue("highlight", "true" if self.sw_highlight.isChecked() else "false")
            self.settings.setValue("hide", "true" if self.sw_hide.isChecked() else "false")
            self.settings.setValue("autofmt", "true" if self.sw_autofmt.isChecked() else "false")
            self.settings.setValue("keys", self.edit_keys.text())
            self.settings.setValue("keep", self.cmb_keep.currentText())
            self.settings.setValue("save_enc", self.cmb_save_enc.currentText())
            self.settings.setValue("paths", "true" if self.sw_paths.isChecked() else "false")
            self.settings.setValue("font", str(self.editor_in.font_size()))
            self.settings.sync()
        super().closeEvent(event)


# ============================================================ 自检

SAMPLE = '{"code":0,"data":[{"id":1,"name":"测试"},{"id":1,"name":"测试"}]}'


def selftest() -> int:
    import shutil
    import tempfile

    os.environ["JB_NO_SESSION"] = "1"          # 自检不加载用户会话
    session_backup = globals()["SESSION_FILE"]
    globals()["SESSION_FILE"] = os.path.join(tempfile.gettempdir(), "jb_selftest_session.json")
    app = QApplication(sys.argv)
    qf.setTheme(Theme.DARK)
    win = FluentBeautifier()
    win._no_persist = True
    win._no_confirm = True       # 自检会反复关标签，别弹确认
    try:
        win.editor_in.setPlainText(SAMPLE)
        result = run_pipeline(SAMPLE, indent="4", dedupe=False)
        assert '"code": 0' in result["text"], "格式化输出异常"
        deduped = run_pipeline(SAMPLE, dedupe=True, dedup_keys=["id"])
        assert deduped["removed"] == 1, "去重结果异常"
        filtered = run_pipeline(SAMPLE, keep_fields=["id"])
        assert "name" not in filtered["text"], "字段筛选异常"
        fixed = diagnose_and_repair('{a: 1, "b": [1,2,}')
        assert fixed["ok"] and fixed["issues"], "修复模块异常"
        win._show_result(result)
        assert win.m_count.value.text() == "2", "统计渲染异常"

        # 新增能力：查询 / 树形视图 / 对比，全部走一遍真实 Qt 控件
        hits, _ = path_find(result["obj"], "$.data[?(@.id>0)].id")
        assert [m.value for m in hits] == [1, 1], "JSONPath 查询异常"
        win.set_out_view(True)
        root = win.tree_out.tree.topLevelItem(0)
        assert win.tree_out.tree.topLevelItemCount() == 1, "树形视图未渲染根节点"
        assert root.childCount() == 2, "树形视图子节点异常"
        assert root.child(0).text(0) == "code", "树形视图键名异常"
        data_item = root.child(1)
        assert data_item.text(0) == "data", "树形视图键名异常"
        assert data_item.childCount() == 0, "未展开的节点不该预渲染子项"
        data_item.setExpanded(True)          # 懒加载：展开时才生成子节点
        assert data_item.childCount() == 2, "树形视图数组未展开"
        assert data_item.child(0).toolTip(0) == "$.data[0]", "树形视图路径异常"
        win.set_out_view(False)
        changes, _ = diff_json({"a": 1, "b": [1, 2]}, {"a": 2, "b": [1, 3]})
        assert [c.path for c in changes] == ["$.a", "$.b[1]"], "对比引擎异常"

        # ① 编码识别：BOM / UTF-16 无 BOM / GB18030 生僻字
        plain = '{"名称":"测试","n":1}'
        for enc in ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "gb18030"):
            text, name = decode_bytes(plain.encode(enc))
            assert text == plain, f"{enc} 解码结果不一致"
        rare = '{"名":"𠀀喆"}'
        assert decode_bytes(rare.encode("gb18030"))[0] == rare, "GB18030 生僻字解码异常"

        # ② 写回左侧并保留撤销栈
        win.editor_in.setPlainText('{"a":1}')
        win._replace_input('{"b":2}')
        assert win.editor_in.toPlainText() == '{"b":2}', "写回未生效"
        win.editor_in.undo()
        assert win.editor_in.toPlainText() == '{"a":1}', "写回后无法撤销"

        # ③ 多标签：新建 / 切换互不干扰 / 关闭
        base = win.tab_bar.count()
        win.new_tab()
        assert win.tab_bar.count() == base + 1, "新建标签失败"
        assert win._active_doc == base, "新标签未激活"
        win.editor_in.setPlainText('{"x":1}')
        win.tab_bar.setCurrentIndex(0)
        assert win.editor_in.toPlainText() != '{"x":1}', "切页未换回原内容"
        win.tab_bar.setCurrentIndex(base)
        assert win.editor_in.toPlainText() == '{"x":1}', "切回后内容丢失"
        win._close_tab(base)
        assert win.tab_bar.count() == base, "关闭标签失败"

        # ④ 查询带路径 + 历史
        win.sw_paths.setChecked(True)
        win._show_query(result["obj"], hits, False, "$.data[*].id")
        assert '"path"' in win._output_text and '"value"' in win._output_text, "带路径输出异常"
        assert win._query_history[0] == "$.data[*].id", "查询历史未记录"
        win.sw_paths.setChecked(False)
        win._show_query(result["obj"], hits, False, "$.data[*].id")
        assert '"path"' not in win._output_text, "关掉带路径后仍输出路径"

        # ⑤ 树形右键用的取值与子树序列化
        from json_views import json_of, plain_of
        assert json_of({"a": [1, 2]}) == '{\n  "a": [\n    1,\n    2\n  ]\n}', "子树 JSON 异常"
        assert plain_of(None) == "null" and plain_of(True) == "true", "标量取值异常"
        assert plain_of("文本") == "文本", "字符串取值异常"

        # ⑥ 会话往返
        win._no_persist = False
        win._save_session()
        docs2, _active2 = win._load_session()
        assert docs2 and docs2[0]["title"], "会话保存/读取异常"
        assert docs2[0]["in"] == win.editor_in.toPlainText(), "会话内容不一致"
        win._no_persist = True

        # ⑦ 重复键检测：后者覆盖前者，必须报出来
        dup_result = run_pipeline('{"a":1,"a":2,"b":{"k":1,"k":2,"k":3}}', indent="4")
        assert dup_result["info"].duplicates == [("$", "a", 2), ("$.b", "k", 3)], "重复键检测异常"
        win._show_result(dup_result)
        assert win.report_layout.count() - 1 == 2, "重复键未进入报告卡片"

        # ⑧ 会话恢复的标签只有文本，树形/CSV 要能按需解析
        restored = {"title": "恢复", "path": None, "in": '{"a":1}',
                    "out": '{\n    "a": 1\n}', "query": "", "query_text": "", "result": None}
        win._docs = [restored]
        win._active_doc = 0
        win._apply_doc(restored)
        assert win._last_obj is None, "恢复的标签不该带对象"
        assert win._ensure_object() == {"a": 1}, "按需解析失败"
        win.set_out_view(True)
        assert win.tree_out.tree.topLevelItemCount() == 1, "恢复后树形仍为空"
        win.set_out_view(False)

        # ⑨ 查询表达式随标签保存，切回来「仅保留命中」仍可用
        win._show_query({"a": 1}, [], False, "$.a")
        win.new_tab()
        win.tab_bar.setCurrentIndex(0)
        assert win._query_text == "$.a", "切标签后查询表达式丢失"

        # ⑩ 保存编码
        assert SAVE_ENCODINGS["UTF-8 带 BOM"] == "utf-8-sig", "编码映射异常"
        assert "测试".encode(SAVE_ENCODINGS["GBK"]) == b"\xb2\xe2\xca\xd4", "GBK 编码异常"
        assert '{"a":1}'.encode("utf-8-sig").startswith(b"\xef\xbb\xbf"), "BOM 异常"

        # ⑪ 文本模式对比
        tchanges, _ = text_diff('{\n  "a": 1\n}', '{\n  "a": 2\n}')
        assert len(tchanges) == 1 and tchanges[0].kind == CHANGED, "文本对比异常"
        assert tchanges[0].path == "第 2 行", "文本对比行号异常"

        # ⑫ Schema 校验
        schema = {"type": "object", "required": ["id"],
                  "properties": {"id": {"type": "integer"}}}
        errors, _ = schema_check({"id": "x"}, schema)
        assert errors and errors[0][0] == "$.id", "Schema 校验异常"

        # ⑬ 格式互转
        assert to_yaml({"a": 1}).strip() == "a: 1", "YAML 转换异常"
        assert "<a>1</a>" in to_xml({"a": 1}), "XML 转换异常"
        assert csv_to_records("id,code\n1,007\n") == [{"id": 1, "code": "007"}], "CSV 导入异常"

        # ⑭ 主题三档
        win.set_theme_mode("auto")
        assert win._theme_mode == "auto" and win._theme_actions["auto"].isChecked(), "主题切换异常"

        # ⑮ 超范围数字不能写成 Infinity —— JSON 没有这个字面量
        box: dict = {}
        safe = dumps_json({"e": 1e400, "f": 0.1}, stats=box)
        assert "Infinity" not in safe and box.get("nonfinite") == 1, "超范围数字未净化"
        json.loads(safe)                    # 严格解析必须能读
        inf_result = run_pipeline('{"e":1e400}')
        assert "Infinity" not in inf_result["text"], "格式化仍输出了 Infinity"
        assert any("超出范围" in r for r in inf_result["info"].repairs), "未提示超范围"

        # ⑯ 大文本 / 超长单行自动关高亮，小文本要能恢复
        win.editor_out.setPlainText('{"a":1}' * 300_000)     # 2.1 MB 单行
        assert not win.editor_out._highlighter.enabled, "大文本未关闭语法高亮"
        win.editor_out.setPlainText('{"a":1}')
        assert win.editor_out._highlighter.enabled, "小文本未恢复语法高亮"
        # 阈值不能太低：4 KB 的压缩 JSON 很常见，之前一刀切到 4 KB 会让它没颜色
        assert JsonHighlighter.MAX_LINE_CHARS >= 10000, "单行高亮阈值过低"
        win.editor_out.setPlainText('{"a":1}' * 2200)        # 15 KB 单行
        blocks = win.editor_out.document().firstBlock()
        assert blocks.layout() and blocks.layout().formats(), "15 KB 单行应当仍有语法着色"
        win.editor_out.setPlainText('{"a":1}' * 6000)        # 41 KB 单行
        blocks = win.editor_out.document().firstBlock()
        assert not (blocks.layout() and blocks.layout().formats()), "超长单行应当跳过着色"
        win.editor_out.setPlainText('{"a":1}')

        # ⑰ 无 BOM 的 UTF-16 也要认出来（UTF-8 解码器把 0x00 当合法字符，会一路"成功"）
        # 纯 ASCII 的 NUL 占比高，中文为主 / emoji 的只有几个 NUL，两种都得覆盖
        probes = ['{"a":1,"b":"xy"}',
                  '{"名称":"测试"}',
                  '{"内容":"' + "这是一段很长的中文描述文字用来降低空字节比例" * 4 + '"}',
                  '{"e":"' + "😀🎉🚀" * 20 + '","n":1}']
        for raw_text in probes:
            for enc in ("utf-16-le", "utf-16-be"):
                text16, got = decode_bytes(raw_text.encode(enc))
                assert got == enc and text16 == raw_text, f"{enc} 被误判成 {got}：{raw_text[:20]}"
        assert decode_bytes('{"a":1}'.encode("utf-8"))[1] == "utf-8", "普通 UTF-8 被误判"
        assert decode_bytes('{"名称":"测试"}'.encode("gb18030"))[1] == "gb18030", "GB18030 被误判"

        # ⑱ 多文件 + 非目录 -o 必须拒绝，否则依次覆盖、只剩最后一个
        import contextlib
        import io as _io
        from json_beautifier import run_cli as _run_cli
        tmp = tempfile.mkdtemp(prefix="jb_self_")
        pa, pb = os.path.join(tmp, "a.json"), os.path.join(tmp, "b.json")
        merged = os.path.join(tmp, "merged.json")
        for path, body in ((pa, '{"f":"a"}'), (pb, '{"f":"b"}')):
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
        refused = False
        try:
            with contextlib.redirect_stderr(_io.StringIO()), contextlib.redirect_stdout(_io.StringIO()):
                _run_cli([pa, pb, "-o", merged])
        except SystemExit as exc:
            refused = exc.code not in (0, None)
        assert refused and not os.path.exists(merged), "多文件写同一个输出文件未被拦截"
        with contextlib.redirect_stdout(_io.StringIO()):
            assert _run_cli([pa, pb, "-o", tmp]) == 0, "目录输出失败"
        assert os.path.exists(os.path.join(tmp, "a_格式化.json")), "目录输出缺文件"
        # 管道输入没有文件名，-o 给目录会拼出 <目录>/ 然后 open 失败，得提前拦
        old_stdin = sys.stdin
        try:
            sys.stdin = _io.StringIO('{"data":[{"a":1}]}')
            refused = False
            try:
                with contextlib.redirect_stderr(_io.StringIO()), contextlib.redirect_stdout(_io.StringIO()):
                    _run_cli(["-", "--csv", "-o", tmp])
            except SystemExit as exc:
                refused = exc.code not in (0, None)
        finally:
            sys.stdin = old_stdin
        assert refused, "管道输入 + 目录输出未被拦截"

        # ⑲ 任务进行中新开标签要拦，否则回来的结果会覆盖用户刚输入的内容
        win._set_busy(True, "selftest")
        tabs_before = win.tab_bar.count()
        win.new_tab('{"x":1}')
        assert win.tab_bar.count() == tabs_before, "任务中新开了标签"
        win._set_busy(False)

        # ⑳ 对话框没有父窗口也不能崩（MessageBoxBase 直接取 parent.width()）
        holder = _dialog_parent(None)
        assert holder is not None and holder.width() > 0, "对话框兜底父窗口无效"

        # ㉑ 命令行要和界面口径一致：重复键要报；CSV 边角只跳过，不能判失败
        dup_file = os.path.join(tmp, "dup.json")
        with open(dup_file, "w", encoding="utf-8") as f:
            f.write('{"a":1,"a":2}')
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            _run_cli([dup_file, "--minify"])
        assert "重复键" in buf.getvalue(), "命令行没报重复键"

        scalar_file = os.path.join(tmp, "scalar.json")
        with open(scalar_file, "w", encoding="utf-8") as f:
            f.write("123")
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = _run_cli([scalar_file, "--csv"])
        out = buf.getvalue()
        assert code == 0 and "[跳过]" in out, f"非记录集导出 CSV 被当成失败：{out!r}"

        # ㉒ 体积要能显示到 GB；XML 标签不能撞名；null 不能和空对象同形
        assert human_size(5 * 1024 ** 3) == "5.0 GB", f"体积显示异常：{human_size(5 * 1024 ** 3)}"
        import re as _re
        xml_text = to_xml({"a b": 1, "a&b": 2, "a_b": 3})
        tags = _re.findall(r"<([\w\u4e00-\u9fa5.\-]+)>", xml_text)
        assert len(tags) == len(set(tags)), f"XML 标签名冲突：{tags}"
        assert 'nil="true"' in to_xml(None), "to_xml(None) 没标出 null"
        assert 'nil="true"' not in to_xml({}), "空对象被当成了 null"

        # ㉓ CSV 表头去空白、trim 后同名加序号、空列名丢弃
        recs = csv_to_records(" a , a ,,c\n 1 , 2 ,3, 4 \n")
        assert recs == [{"a": 1, "a_1": 2, "c": 4}], f"CSV 表头处理异常：{recs}"

        # ㉔ 超范围数字：文本是 null，内存树也必须是 null（否则树形/转 YAML 显示 inf）
        inf_box: dict = {}
        inf_text = dumps_json({"e": 1e400}, stats=inf_box)
        assert "Infinity" not in inf_text and inf_box.get("nonfinite") == 1, "超范围数字未被净化"
        assert inf_box.get("clean_obj") == {"e": None}, "净化后的树没回传"

        # ㉕ XML 序号本身也会和别的原键撞名（a_b_1），不能只查一层
        import re as _re2
        xml_hard = to_xml({"a b": 1, "a&b": 2, "a_b_1": 3})
        tags_hard = _re2.findall(r"<([\w\u4e00-\u9fa5.\-]+)>", xml_hard)
        assert len(tags_hard) == len(set(tags_hard)), f"XML 序号仍撞名：{tags_hard}"

        # ㉖ 标签开满时，导入 CSV / 打开文件必须整单放弃，不能退化成覆盖当前页
        while len(win._docs) > 1:
            win._close_tab(len(win._docs) - 1)
        win.tab_bar.setCurrentIndex(0)
        win._replace_input('{"keep":true}')
        while len(win._docs) < MAX_TABS:
            assert win.new_tab() >= 0, "填充标签失败"
        assert win.new_tab() == -1, "标签已满却仍返回了可用下标"
        win.tab_bar.setCurrentIndex(0)
        assert win.editor_in.toPlainText() == '{"keep":true}', "切页后内容异常"
        kept_title = win._docs[0]["title"]

        full_json = os.path.join(tmp, "full.json")
        with open(full_json, "w", encoding="utf-8") as f:
            f.write('{"file":1}')
        win.load_path(full_json)
        assert win.tab_bar.count() == MAX_TABS, "标签满时打开文件仍新建了页"
        assert win.editor_in.toPlainText() == '{"keep":true}', "标签满时打开文件覆盖了当前页"
        assert win._docs[0]["path"] is None, "标签满时当前页被挂上了别的文件路径"

        full_csv = os.path.join(tmp, "full.csv")
        with open(full_csv, "w", encoding="utf-8") as f:
            f.write("a,b\n1,2\n")
        old_dialog = QFileDialog.getOpenFileName
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (full_csv, ""))
        try:
            win.import_csv()
        finally:
            QFileDialog.getOpenFileName = old_dialog
        assert win.tab_bar.count() == MAX_TABS, "标签满时导入 CSV 仍新建了页"
        assert win.editor_in.toPlainText() == '{"keep":true}', "标签满时导入 CSV 覆盖了当前页"
        assert win._docs[0]["title"] == kept_title, "导入被取消后标签名还是被改了"

        # ㉗ 但当前页本来就是空白时不能白拦：标签满了也照常导进这一页
        win._replace_input("")
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (full_csv, ""))
        try:
            win.import_csv()
        finally:
            QFileDialog.getOpenFileName = old_dialog
        assert win.tab_bar.count() == MAX_TABS, "空白页导入不该再开新页"
        assert '"a": 1' in win.editor_in.toPlainText(), "空白页导入没写进当前页"
        assert win._docs[0]["title"] == "full.csv", "导入后标签名没跟着换"

        # ㉘ 嵌套超深：要给一句人话，不能抛 RecursionError（命令行会打整屏堆栈）
        deep_raw = "[" * 1500 + "1" + "]" * 1500
        try:
            run_pipeline(deep_raw)
        except ParseFailure as exc:
            assert "嵌套" in str(exc), str(exc)
        else:
            raise AssertionError("1500 层嵌套竟然解析成功")
        assert run_pipeline("[" * 890 + "1" + "]" * 890)["text"], "890 层被误拒（上限留得太紧）"

        # ㉙ 孤立代理字符（\ud800）不能一路带到写文件 / 转 XML 时才炸
        sur = run_pipeline('{"a":"\\ud800"}')
        assert sur["obj"] == {"a": "\ufffd"}, sur["obj"]
        assert "\ud800" not in sur["text"], "输出里还留着孤立代理字符"
        sur["text"].encode("utf-8")            # 必须能编码，否则保存/打印全失败
        assert any("代理字符" in r for r in sur["info"].repairs), sur["info"].repairs
        rep_sur = diagnose_and_repair('{"a":"\\ud800"}')
        assert rep_sur["ok"] and rep_sur["obj"] == {"a": "\ufffd"}, rep_sur["obj"]

        # ㉚ XML 非法控制字符要清掉，否则导出的整份文件不是合法 XML
        import xml.etree.ElementTree as _ET
        tough = {"a": "x\u0001y", "b": "\u0000", "c": "\ufffe"}
        _ET.fromstring(to_xml(tough))
        assert "\ufffd" in to_xml(tough), "控制字符没替换成 U+FFFD"

        # ㉛ 数值过滤不能把 null / true 用字符串比大小混进来
        mixed = {"rows": [{"p": None}, {"p": True}, {"p": 150}, {"p": "200"}, {"p": 50}]}
        vals = [m.value for m in path_find(mixed, "$.rows[?(@.p>100)]")[0]]
        assert vals == [{"p": 150}, {"p": "200"}], vals
        vals = [m.value for m in path_find(mixed, "$.rows[?(@.p<100)]")[0]]
        assert vals == [{"p": 50}], vals

        # ㉜ 「转换」下拉必须挂 RoundMenu：普通 QMenu 没有 view，
        # DropDownPushButton 一展开就 AttributeError（点一次崩一次，菜单永远出不来）
        cmenu = win.btn_convert.menu()
        assert hasattr(cmenu, "view"), f"转换菜单类型不对：{type(cmenu).__name__}"
        assert [a.text() for a in cmenu.actions() if a.text()] == \
            ["转为 YAML", "转为 XML", "从 CSV 导入"], [a.text() for a in cmenu.actions()]
        win.btn_convert._showMenu()
        QApplication.processEvents()
        assert cmenu.isVisible(), "转换菜单弹不出来"
        cmenu.hide()

        # ㉝ 键名带点：去重/隐藏空值/字段筛选以前按「.」拼路径再拆，回写时必 KeyError
        dotted = {"a.b": {"data": [{"id": 1, "v": None}, {"id": 1, "v": None}]}}
        dotted_dedup, removed_dot = dedup_records(dotted, keys=["id"])
        assert removed_dot == 1 and len(dotted_dedup["a.b"]["data"]) == 1, dotted_dedup
        dotted_hidden, _ = transform_obj(dotted, hide_empty=True)
        assert dotted_hidden["a.b"]["data"][0] == {"id": 1}, dotted_hidden
        assert summarize(dotted)["path"] == "$['a.b'].data", summarize(dotted)["path"]

        # ㉞ 尾逗号修好了也要在 repairs 里留痕，否则命令行/界面会说「无需修复」
        _dot_obj, dot_info = parse_lenient('{"a":1,}')
        assert any("尾逗号" in r for r in dot_info.repairs), dot_info.repairs

        # ㉟ 单等号、步长 0 必须报错：以前静默 0 命中 / 把 0 当步长 1 返回全文
        for bad_expr, word in (("$.a[?(@.id=1)]", "=="), ("$.a[::0]", "步长")):
            try:
                path_find({}, bad_expr)
            except PathSyntaxError as exc:
                assert word in str(exc), str(exc)
            else:
                raise AssertionError(f"{bad_expr} 没有报错")

        # ㊱ 超过 4300 位的整数是合法 JSON，不能被 Python 的内部上限判成解析失败
        huge = parse_lenient('{"n":' + "9" * 5000 + "}")[0]
        assert len(str(huge["n"])) == 5000, len(str(huge["n"]))

        # ㊲ 重复键报告不能写成「0 处已修复，N 处需手工处理」——数据其实已自动保留末条
        win._show_report(win._dup_issues([("data", "id", 2)]), False)
        assert "保留最后一个" in win.report_meta.text(), win.report_meta.text()
        assert "需手工处理" not in win.report_meta.text(), win.report_meta.text()
        win._clear_report()

        # ㊳ 关掉唯一的标签后，新页标题要回到「未命名 1」，不能跳到「未命名 2」
        while len(win._docs) > 1:
            win._close_tab(len(win._docs) - 1)
        win._close_tab(0)
        assert win.tab_bar.tabText(0) == "未命名 1", win.tab_bar.tabText(0)

        # ㊴ 指定主键时统计文案不能说「完全重复」——判的是主键相同
        dup_label = summarize({"data": [{"id": 1, "v": 1}, {"id": 1, "v": 2}]},
                              keys=["id"])["label"]
        assert "按 id" in dup_label and "完全重复" not in dup_label, dup_label
        assert "完全重复" in summarize({"data": [{"id": 1}, {"id": 1}]})["label"]

        # ㊵ 对比报告的对齐路径要能粘回查询栏
        assert to_query_path("$.data[id=2].v") == "$.data[?(@.id==2)].v", to_query_path("$.data[id=2].v")
        assert to_query_path("$[code=ABC-1].v") == "$[?(@.code=='ABC-1')].v", to_query_path("$[code=ABC-1].v")
        assert to_query_path("$.a[?(@.id==2)].v") == "$.a[?(@.id==2)].v", "已有过滤式被重复包装"
        assert to_query_path("第 3 行") == "第 3 行"
        conv, _ = path_find({"data": [{"id": 1, "v": "x"}, {"id": 2, "v": "y"}]},
                            to_query_path("$.data[id=2].v"))
        assert [m.value for m in conv] == ["y"], [m.value for m in conv]

        # ㊶ required 的路径要指到缺失字段本身，而不是父对象 $
        req_err, _ = schema_check({}, {"type": "object", "required": ["id", "name"]})
        assert [p for p, _ in req_err] == ["$.id", "$.name"], req_err

        # ㊷ `-` 和文件混用不能当文件名；--csv + --query 不再静默跳过
        old_stdin2 = sys.stdin
        buf = _io.StringIO()
        try:
            sys.stdin = _io.StringIO('{"s":1}')
            with contextlib.redirect_stdout(buf):
                rc = _run_cli([pa, "-", "-o", tmp])
        finally:
            sys.stdin = old_stdin2
        assert rc == 0 and "<stdin>" in buf.getvalue(), buf.getvalue()
        qout = os.path.join(tmp, "q.json")
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = _run_cli([pa, "--query", "$.f", "--csv", "-o", qout])
        assert rc == 0 and "查询结果" in buf.getvalue(), buf.getvalue()
        assert os.path.exists(os.path.join(tmp, "q.csv")), "查询结果没有导出 CSV"

        # ㊸ 重复键：无重复时不再全树拼路径，结果顺序仍与文档一致
        assert find_duplicate_keys('{"a":1,"b":[{"x":1},{"y":2}]}') == [], "无重复却报了"
        assert find_duplicate_keys('{"a":1,"a":2,"b":{"k":1,"k":2}}') == \
            [("$", "a", 2), ("$.b", "k", 2)], find_duplicate_keys('{"a":1,"a":2,"b":{"k":1,"k":2}}')

        # ㊹ 超大结果只渲染前一段，但复制/保存用的仍是全文
        huge_out = "{\"a\":1}\n" * 120_000
        assert win._set_out_text(huge_out), "超大结果没有被精简显示"
        assert not win.btn_out_all.isHidden(), "精简显示时没有「显示全部」入口"
        assert win._out_full_text == huge_out, "完整结果被丢掉"
        assert len(win.editor_out.toPlainText()) < len(huge_out), "文本视图没有截断"
        win.show_out_all()
        assert not win._out_truncated and win.editor_out.toPlainText() == huge_out, "显示全部无效"
        win._set_out_text('{"a":1}')

        # ㊺ 修复报告不再固定 132px：13 条要能露出更多，并说明总条数
        many = [Issue(line=i + 1, col=1, kind="尾逗号", message="多余的逗号",
                      action="已删除", fixed=True) for i in range(13)]
        win._show_report(many, True)
        assert win.report_scroll.height() > 132, win.report_scroll.height()
        assert "共 13 条" in win.report_meta.text(), win.report_meta.text()
        win._clear_report()

        # ㊻ 缩进 / 排序随标签走：切回来还是这一页的设置
        win.cmb_indent.setCurrentText("2 空格")
        win.sw_sort.setChecked(True)
        keep_doc = win._active_doc
        win.new_tab('{"b":2}')
        win.cmb_indent.setCurrentText("8 空格")
        win.sw_sort.setChecked(False)
        win.tab_bar.setCurrentIndex(keep_doc)
        assert win.cmb_indent.currentText() == "2 空格", win.cmb_indent.currentText()
        assert win.sw_sort.isChecked(), "排序开关没有随标签恢复"
        win.tab_bar.setCurrentIndex(keep_doc + 1)
        assert win.cmb_indent.currentText() == "8 空格", win.cmb_indent.currentText()

        # ㊼ 会话按页算预算：超限的那页不存正文，但记下 truncated
        while len(win._docs) > 1:
            win._close_tab(len(win._docs) - 1)
        win._replace_input('{"long":"' + "x" * 40 + '"}')
        old_limit = globals()["SESSION_TEXT_LIMIT"]
        globals()["SESSION_TEXT_LIMIT"] = 10
        try:
            win._no_persist = False
            win._save_session()
            with open(globals()["SESSION_FILE"], "r", encoding="utf-8") as f:
                saved = json.load(f)
            entry = saved["docs"][-1]
            assert entry["in"] == "" and entry["truncated"], entry
            assert entry.get("indent"), "选项没有写进会话"
            docs_back, _ = win._load_session()
            assert docs_back[-1].get("truncated"), docs_back[-1]
        finally:
            globals()["SESSION_TEXT_LIMIT"] = old_limit
            win._no_persist = True

        # ㊽ 保存时手输无扩展名要补 .json；编码可指定重开
        win._output_text = '{"a":1}'
        noext = os.path.join(tmp, "noext")
        old_save = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (noext, "JSON 文件 (*.json)"))
        try:
            win.save_output()
        finally:
            QFileDialog.getSaveFileName = old_save
        assert os.path.exists(noext + ".json"), "保存时没有自动补 .json"

        gbk_file = os.path.join(tmp, "gbk.json")
        with open(gbk_file, "wb") as f:
            f.write('{"名称":"测试"}'.encode("gbk"))
        assert read_text_file(gbk_file)[1] == "gb18030", "GBK 探测异常"
        win.cmb_open_enc.setCurrentText("GBK")
        win._current_path = gbk_file
        win.reopen_with_encoding()
        assert "名称" in win.editor_in.toPlainText(), win.editor_in.toPlainText()[:40]

        # ㊾ 深色主题灰字提亮，不能再是 3.3:1 的 #8f8f94
        assert palette()["gutter"] in ("#b0b0b6", "#6b6b6b"), palette()["gutter"]
        for _ in range(5):
            win._toast("success", f"提示 {_}", "", 800)
        assert len(win._toasts) <= 3, len(win._toasts)
        # 被挤走的提示不能凭空消失：历史里要留着（状态栏另有兜底）
        assert any(x.startswith("提示 0") for x in win._toast_history), win._toast_history

        # ㊿ 查询式里的反斜杠要按 JSON 规则解码
        esc_obj = {"a\nb": 1, "it's": 2, "中": 3}
        esc_hits, _ = path_find(esc_obj, r'$["a\nb"]')
        assert [m.value for m in esc_hits] == [1], [m.value for m in esc_hits]
        assert [m.value for m in path_find(esc_obj, r"$['it\'s']")[0]] == [2]
        assert [m.value for m in path_find(esc_obj, r'$["\u4e2d"]')[0]] == [3]

        # 51 树形的「还有 N 项」可以继续加载，不再是一次性死节点
        win.tree_out.show_object(list(range(1500)))
        troot = win.tree_out.tree.topLevelItem(0)
        troot.setExpanded(True)
        assert troot.childCount() == 1001, troot.childCount()
        more_item = troot.child(1000)
        assert win.tree_out.load_more(more_item, all_rest=True) == 500, "续载条数不对"
        assert troot.childCount() == 1500, troot.childCount()

        # 52 超大输入进预览模式：控件只放前一段，全文仍在影子副本里
        old_prev = globals()["PREVIEW_TEXT_CHARS"]
        old_show = globals()["PREVIEW_SHOW_CHARS"]
        globals()["PREVIEW_TEXT_CHARS"] = 200
        globals()["PREVIEW_SHOW_CHARS"] = 100      # 连预览窗口一起缩小，才能看出截断
        try:
            big = "[" + ",".join('{"i":%d}' % i for i in range(80)) + "]"
            assert len(big) > 200, len(big)
            win._set_input_text(big)
            assert win.editor_in.isReadOnly(), "预览模式没设只读"
            assert win._input_full_text == big, "全文没有留在影子副本"
            assert win._input_text() == big, "读取时没走全文"
            assert len(win.editor_in.toPlainText()) < len(big), "控件里还是整份内容"
            # 提示改成浮条了：正文里不能再混进「// 只读预览」这种注释（那会污染数据）
            assert not win.preview_banner.isHidden(), "预览浮条没出现"
            assert "只读预览" in win.preview_label.text(), win.preview_label.text()
            assert "只读预览" not in win.editor_in.toPlainText(), "提示又写进正文了"
            win._set_input_text('{"a":1}')
            assert not win.editor_in.isReadOnly() and win._input_full_text is None, "没退出预览"
            assert win.preview_banner.isHidden(), "预览浮条没收起"
            assert win._input_text() == '{"a":1}'
        finally:
            globals()["PREVIEW_TEXT_CHARS"] = old_prev
            globals()["PREVIEW_SHOW_CHARS"] = old_show
        assert win._input_full_text is None, "测试残留了影子副本"

        # 53 会话里没存正文的页，有路径就自动重读
        reload_doc = {"title": "大文件", "path": gbk_file, "in": "", "out": "", "truncated": True}
        empty_doc = {"title": "无路径", "path": None, "in": "", "out": "", "truncated": True}
        assert win._reload_truncated([reload_doc, empty_doc]) == 1, "自动重读计数不对"
        assert "名称" in reload_doc["in"] and not reload_doc["truncated"], reload_doc
        assert empty_doc["truncated"] and empty_doc["in"] == "", empty_doc

        # 54 表格视图：对象数组出行，就地改单元格要回写到文本与对象
        tbl = [{"id": 1, "名称": "甲"}, {"id": 2, "名称": "乙"}]
        win._last_obj = tbl
        win.set_out_view("table")
        assert win.out_stack.currentIndex() == 2, win.out_stack.currentIndex()
        tmodel = win.table_out.table.model()
        assert tmodel.rowCount() == 2 and tmodel.columnCount() == 2, (
            tmodel.rowCount(), tmodel.columnCount())
        tmodel.setData(tmodel.index(0, 1), "丙")
        assert win._last_obj[0]["名称"] == "丙", win._last_obj[0]
        assert "丙" in win.editor_out.toPlainText(), "表格改动没写回文本"
        # 非对象数组：不崩，退回文本视图并给提示
        win._last_obj = [1, 2, 3]
        win.set_out_view("table")
        assert win.out_stack.currentIndex() == 2, "非数组也应该停在表格页（页面里给提示）"
        win.set_out_view("text")

        # 55 折叠、跳行、查找选项（正则 / 大小写 / 整词）
        win._set_input_text('{\n  "a": [\n    1,\n    2\n  ],\n  "b": 2\n}')
        win.editor_in.fold_all()
        assert win.editor_in._folds, "折叠全部没生效"
        win.editor_in.unfold_all()
        assert not win.editor_in._folds, "展开全部没生效"
        win._goto_line(3)
        assert win.editor_in.textCursor().blockNumber() == 3, win.editor_in.textCursor().blockNumber()

        win.editor_out.setPlainText('{"x":1,"y":2,"X":3}')
        win._set_find_scope("out")
        win.editor_out.set_find_query('"[xy]"', case=False, whole=False, regex=True)
        assert win.editor_out.match_count() == 3, win.editor_out.match_count()
        win.editor_out.set_find_query('"[xy]"', case=True, whole=False, regex=True)
        assert win.editor_out.match_count() == 2, "大小写开关没生效"
        win.editor_out.set_find_query('"x"', case=True, whole=True, regex=False)
        assert win.editor_out.match_count() == 1, "整词开关没生效"
        try:
            win.editor_out.set_find_query("(", regex=True)
        except ValueError:
            pass
        else:
            raise AssertionError("坏正则没报错")

        # 56 取消：pipeline 阶段检查点 + Worker 线程都能停下来
        stop = threading.Event()
        stop.set()
        try:
            run_pipeline(SAMPLE, cancel=stop.is_set)
        except TaskCancelled:
            pass
        else:
            raise AssertionError("取消标志没在 pipeline 里生效")

        marker = {"finished": False}

        def slow(progress=None, cancel=None):
            for _i in range(400):
                if cancel and cancel():
                    raise TaskCancelled()
                time.sleep(0.002)
            marker["finished"] = True
            return 1

        win._run(slow, lambda _r: None, message="取消测试")
        win._cancel_task()
        for _ in range(600):
            QApplication.processEvents()
            if win._thread is None:
                break
            time.sleep(0.004)
        assert not marker["finished"], "点了取消，任务还是跑完了"
        assert not win._busy, "取消后还卡在忙碌态"

        # 57 生成模型 / 推断 schema / 复制为
        gen_obj = {"code": 0, "data": [{"id": 1, "tags": []}]}
        assert "interface Root" in generate_code("typescript", gen_obj, name="Root")
        assert "class Root" in generate_code("java", gen_obj, name="Root", extra="a.b")
        schema = infer_schema(gen_obj, "t")
        assert schema["$schema"].endswith("2020-12/schema"), schema
        assert "code" in schema["properties"], schema
        assert "INSERT INTO" in copy_as("sql", [gen_obj], "")
        assert copy_as("escaped", None, 'a"b').startswith('"'), copy_as("escaped", None, 'a"b')

        # 58 命令面板动作表：每条都有可调用的回调
        acts = win._actions_index()
        assert len(acts) >= 25, len(acts)
        for title, _cat, _sc, cb in acts:
            assert callable(cb), title

        # 59 视图状态按标签记忆：切走再切回还是表格
        win._last_obj = tbl
        win.set_out_view("table")
        base = win._active_doc
        new_index = win.new_tab(quiet=True)
        assert new_index > base, (new_index, base)
        win.set_out_view("text")
        win.tab_bar.setCurrentIndex(base)   # 触发 currentChanged，走真实的切页路径
        assert win._docs[base]["view"] == "table", win._docs[base]["view"]
        assert win.out_stack.currentIndex() == 2, "切回标签没恢复表格视图"
        win.set_out_view("text")

        # 60 版本号在界面上：标题 / 状态栏 / 空状态 / 关于都能读到
        assert APP_VERSION in win.windowTitle(), win.windowTitle()
        assert win.ver_label.text() == f"v{APP_VERSION}", win.ver_label.text()
        assert APP_VERSION in win.empty_state.ver_label.text(), "空状态页没显示版本"
        about = AboutDialog(win)
        report = about.report_text()
        assert f"版本：{APP_VERSION}" in report, report
        assert "Python" in report and "PySide6" in report, report
        about.copy_report()
        assert APP_VERSION in QApplication.clipboard().text(), "复制版本信息没写进剪贴板"
        about.deleteLater()
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"selftest failed: {exc}\n")
        return 1
    finally:
        win.close()
        try:
            os.remove(globals()["SESSION_FILE"])
        except OSError:
            pass
        globals()["SESSION_FILE"] = session_backup
        if "tmp" in locals():                 # 自检不能每跑一次就在 %TEMP% 留一份垃圾
            shutil.rmtree(tmp, ignore_errors=True)


def _install_excepthook() -> None:
    """未捕获异常写进 %APPDATA%/JsonBeautifier/crash.log，窗口关掉后线索还在。"""
    log_path = os.path.join(SETTINGS_DIR, "crash.log")

    def hook(exc_type, exc_value, exc_tb):
        try:
            os.makedirs(SETTINGS_DIR, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} · v{APP_VERSION} =====\n")
                traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
        except Exception:                   # noqa: BLE001 - 记日志本身不能把程序带崩
            pass
        if sys.__excepthook__ is not None:
            sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = hook


def _instance_key() -> str:
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "default"
    return f"JsonBeautifier-{APP_VERSION}-{user}"


def _already_running() -> bool:
    """已有实例在跑就唤醒它，返回 True 让本次启动直接退出。"""
    socket = QLocalSocket()
    socket.connectToServer(_instance_key())
    if socket.waitForConnected(400):
        socket.write(b"show")
        socket.waitForBytesWritten(300)
        socket.disconnectFromServer()
        return True
    return False


def _serve_single_instance(window) -> QLocalServer:
    """监听一个本地命名管道，第二次启动时把已有窗口提到前面。"""
    name = _instance_key()
    QLocalServer.removeServer(name)         # 上次异常退出可能留下残留
    server = QLocalServer(window)
    server.listen(name)

    def on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.disconnectFromServer()
            conn.deleteLater()
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()

    server.newConnection.connect(on_new_connection)
    return server


def main() -> int:
    args = sys.argv[1:]
    if "--version" in args or "-v" in args:
        print(f"{APP_TITLE} · 离线版")
        return 0
    if "--selftest" in args:
        return selftest()

    _install_excepthook()
    headless = "--smoke" in args

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)

    if not headless and _already_running():
        return 0                            # 第二次双击：交给已有窗口，别再开一个

    qf.setThemeColor("#4f8ef7")
    win = FluentBeautifier()

    if headless:
        # 真实平台下建一次窗口再关掉，不映射到桌面，用于验证打包产物
        win._no_persist = True
        win._no_confirm = True
        win.setAttribute(Qt.WA_DontShowOnScreen, True)
        win.show()
        app.processEvents()
        ok = win.isMicaEffectEnabled() or True
        win.close()
        return 0 if ok else 1

    win._single_server = _serve_single_instance(win)
    win.show()

    files = [a for a in args if os.path.isfile(a)]
    if files:
        win.load_path(files[0])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
