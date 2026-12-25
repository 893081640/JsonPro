# -*- coding: utf-8 -*-
"""编辑器与周边控件：亚克力卡片、空状态页、语法高亮、行号栏、代码编辑器、指标卡。

从 json_beautifier_fluent.py 拆出来，供主窗口与对话框共用。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re

from PySide6.QtCore import (QPoint, QRegularExpression, QRect, QSize, QStringListModel, Qt,
                            QTimer, Signal)
from PySide6.QtGui import (QAction, QColor, QFont, QFontDatabase, QKeySequence, QPainter,
                           QPainterPath, QPen, QSyntaxHighlighter, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextFormat)
from PySide6.QtWidgets import (QApplication, QCompleter, QHBoxLayout, QPlainTextEdit,
                               QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

with contextlib.redirect_stdout(io.StringIO()):
    import qfluentwidgets as qf
from qfluentwidgets import (BodyLabel, CaptionLabel, FluentIcon, PrimaryPushButton, PushButton,
                            SubtitleLabel, TransparentToolButton)

from json_beautifier import APP_NAME, APP_VERSION
from json_ui_common import palette

# QPlainTextEdit 没有自己的 ExtraSelection 类型，借用 QTextEdit 的
QTextEditExtraSelection = QTextEdit.ExtraSelection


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
        self.autocomplete = True
        self._completer: QCompleter | None = None
        self._comp_start = -1
        self._completion_mode = ""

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
        from json_codegen import COPY_AS, copy_as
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
        from json_codegen import COPY_AS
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

    # ---------------- 自动补全（键名 / true·false·null）
    _KEY_RE = re.compile(r'"((?:\\.|[^"\\])*)"\s*:')
    _LITERALS = {"t": ["true"], "f": ["false"], "n": ["null"]}

    def _ensure_completer(self) -> QCompleter:
        if self._completer is None:
            completer = QCompleter(self)
            completer.setWidget(self)
            completer.setCompletionMode(QCompleter.PopupCompletion)
            completer.setCaseSensitivity(Qt.CaseSensitive)
            completer.setModel(QStringListModel([], completer))
            completer.activated.connect(self._insert_completion)
            self._completer = completer
        return self._completer

    def keyPressEvent(self, event):  # noqa: N802
        completer = self._completer
        if completer is not None and completer.popup().isVisible():
            if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Tab):
                current = completer.currentCompletion()
                completer.popup().hide()
                if current:
                    self._insert_completion(current)
                return
            if event.key() == Qt.Key_Escape:
                completer.popup().hide()
                return
        super().keyPressEvent(event)
        if self.isReadOnly() or not getattr(self, "autocomplete", True):
            return
        text = event.text()
        if completer is not None and completer.popup().isVisible():
            if event.key() in (Qt.Key_Backspace, Qt.Key_Delete) or (text and text.isprintable()):
                self._update_completion_prefix()
            return
        if text == '"':
            self._maybe_complete_key()
        elif text in self._LITERALS and not (
                event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)):
            self._maybe_complete_literal(text)

    def _sibling_keys(self) -> list[str]:
        text = self.toPlainText()[:self.textCursor().position()]
        if len(text) > 2_000_000:
            return []
        seen: dict[str, None] = {}
        for match in self._KEY_RE.finditer(text):
            seen.setdefault(match.group(1), None)
            if len(seen) >= 400:
                break
        return list(seen)

    def _show_completions(self, prefix: str, candidates: list[str]) -> None:
        completer = self._ensure_completer()
        model = completer.model()
        model.setStringList(candidates)
        completer.setCompletionPrefix(prefix)
        if completer.completionCount() == 0:
            completer.popup().hide()
            return
        longest = max((len(c) for c in candidates), default=8)
        rect = self.cursorRect()
        rect.setWidth(max(160, min(440, 16 + 9 * longest)))
        completer.complete(rect)
        # 某些平台（离屏等）popup 的可见性是延迟生效的，选中首项不依赖它
        if completer.completionCount() > 0:
            completer.popup().setCurrentIndex(completer.completionModel().index(0, 0))

    def _maybe_complete_key(self) -> None:
        if self.isReadOnly() or len(self.toPlainText()) > 2_000_000:
            return
        text = self.toPlainText()
        pos = self.textCursor().position()
        quote = pos - 1
        if quote < 0 or quote >= len(text) or text[quote] != '"':
            return
        # 开引号前面（跳过空白）是 { 或 , 才是在写键名；否则是字符串值，不弹
        idx = quote - 1
        while idx >= 0 and text[idx] in " \t\r\n":
            idx -= 1
        if idx >= 0 and text[idx] not in "{,":
            return
        keys = self._sibling_keys()
        if not keys:
            return
        self._comp_start = pos
        self._completion_mode = "key"
        self._show_completions("", keys)

    def _maybe_complete_literal(self, first: str) -> None:
        text = self.toPlainText()
        pos = self.textCursor().position()
        if pos < 2:
            return
        j = pos - 2
        while j >= 0 and text[j] in " \t":
            j -= 1
        if j < 0 or text[j] != ":":
            return
        self._comp_start = pos - 1
        self._completion_mode = "literal"
        self._show_completions(first, self._LITERALS[first])

    def _update_completion_prefix(self) -> None:
        completer = self._completer
        if completer is None or self._comp_start < 0:
            return
        text = self.toPlainText()
        pos = self.textCursor().position()
        if pos < self._comp_start or pos > len(text):
            completer.popup().hide()
            return
        prefix = text[self._comp_start:pos]
        if self._completion_mode == "key" and any(ch in prefix for ch in '":\n\r'):
            completer.popup().hide()
            return
        if len(prefix) > 60:
            completer.popup().hide()
            return
        completer.setCompletionPrefix(prefix)
        if completer.completionCount() == 0:
            completer.popup().hide()
            return
        popup = completer.popup()
        popup.setCurrentIndex(completer.completionModel().index(0, 0))

    def _insert_completion(self, completion: str) -> None:
        if not completion or self._comp_start < 0:
            return
        if self._completer is not None:
            self._completer.popup().hide()
        cursor = self.textCursor()
        pos = cursor.position()
        if pos < self._comp_start:
            return
        cursor.setPosition(self._comp_start)
        cursor.setPosition(pos, QTextCursor.KeepAnchor)
        if self._completion_mode == "key":
            cursor.insertText(completion + '": ')
        else:
            cursor.insertText(completion)
        self.setTextCursor(cursor)
        self._comp_start = -1
        self._completion_mode = ""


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
