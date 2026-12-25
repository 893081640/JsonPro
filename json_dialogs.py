# -*- coding: utf-8 -*-
"""全部对话框：字段筛选、修复报告、关于/更新、命令面板、跳转、替换、代码生成、
Schema 生成/校验、对比、脱敏、Mock、解码、应用 Patch、快捷键录入、设置中心。

从 json_beautifier_fluent.py 拆出来；主窗口与测试仍通过
`json_beautifier_fluent.<DialogName>` 访问（主模块里重新导入了一遍）。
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

from PySide6.QtCore import Qt, QThread, QTimer, Signal, qVersion
from PySide6.QtGui import QAction, QColor, QFont, QKeySequence, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout,
                               QHeaderView, QKeySequenceEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QSplitter, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

with contextlib.redirect_stdout(io.StringIO()):
    import qfluentwidgets as qf
from qfluentwidgets import (BodyLabel, CaptionLabel, CheckBox, ComboBox, FluentIcon, LineEdit,
                            MessageBoxBase, PrimaryPushButton, PushButton, SearchLineEdit,
                            SmoothScrollArea, SpinBox, SubtitleLabel, SwitchButton,
                            TransparentToolButton)

from json_beautifier import (APP_NAME, APP_TITLE, APP_VERSION, SETTINGS_DIR, ParseFailure,
                             dumps_json, encoding_label, human_size, parse_lenient,
                             read_text_file)
from json_diff import (ADDED, CHANGED, REMOVED, TYPE, Change, diff as diff_json,
                       guess_key, summary as diff_summary, text_diff,
                       to_query_path, to_text as diff_to_text)
from json_editor import JsonCodeEditor
from json_ui_common import SCHEME_LABELS, data_dir, palette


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

        # 检查更新：只有点了才联网，平时保持完全离线
        up_row = QHBoxLayout()
        up_row.setSpacing(8)
        self.btn_update = PushButton("检查更新", self)
        self.btn_update.setToolTip("查询 GitHub 上的最新 Release（仅点击时联网）")
        self.btn_update.clicked.connect(self.check_update)
        self.lbl_update = CaptionLabel("离线可用；点「检查更新」才会访问 GitHub", self)
        self.lbl_update.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        up_row.addWidget(self.btn_update)
        up_row.addWidget(self.lbl_update, 1)
        lay.addLayout(up_row)
        self._update_worker = None
        self._update_url = ""

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("复制版本信息")
        self.cancelButton.setText("关闭")
        # 复制不该顺手把窗口关掉，先摘掉 MessageBoxBase 默认的「确定即关闭」
        try:
            self.yesButton.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.yesButton.clicked.connect(self.copy_report)

    def check_update(self) -> None:
        """点一下才查：GitHub Releases latest，比对版本号。"""
        if self._update_url:                     # 已查过且有新版：按钮变成打开发布页
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(self._update_url))
            return
        import json_update
        self.btn_update.setEnabled(False)
        self.lbl_update.setText("正在查询 GitHub Releases…")

        class _UpdateWorker(QThread):
            done = Signal(dict)
            failed = Signal(str)

            def run(self):
                try:
                    self.done.emit(json_update.check_latest(APP_VERSION))
                except Exception as exc:  # noqa: BLE001
                    self.failed.emit(str(exc))

        worker = _UpdateWorker(self)
        self._update_worker = worker

        def on_done(info: dict) -> None:
            self.btn_update.setEnabled(True)
            if info.get("newer"):
                self._update_url = str(info.get("url") or "")
                self.lbl_update.setText(
                    f"有新版本 v{info['latest']}（当前 v{APP_VERSION}）· 点右侧按钮打开发布页")
                self.btn_update.setText("打开发布页")
            else:
                self._update_url = ""
                self.lbl_update.setText(f"已是最新版本（v{APP_VERSION}）")

        def on_failed(message: str) -> None:
            self.btn_update.setEnabled(True)
            self.lbl_update.setText(f"检查失败：{message[:110]}")

        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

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
            ("设置目录", data_dir(SETTINGS_DIR)),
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
        self.edit_repl.setPlaceholderText("正则模式下用 \\1 或 $1 / ${name} 引用分组，$$ 表示 $")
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

    @staticmethod
    def _template(raw: str) -> str:
        """把 $1 / ${name} 这种常见写法换成 Python 的 \\g<1> / \\g<name>；$$ 是字面 $。"""
        out: list[str] = []
        i = 0
        while i < len(raw):
            ch = raw[i]
            if ch == "\\" and i + 1 < len(raw):
                out.append(raw[i:i + 2])
                i += 2
                continue
            if ch == "$":
                if i + 1 < len(raw) and raw[i + 1] == "$":
                    out.append("$")
                    i += 2
                    continue
                match = re.match(r"\$(\d+)", raw[i:])
                if match:
                    out.append("\\g<" + match.group(1) + ">")
                    i += len(match.group(0))
                    continue
                match = re.match(r"\$\{([A-Za-z_]\w*)\}", raw[i:])
                if match:
                    out.append("\\g<" + match.group(1) + ">")
                    i += len(match.group(0))
                    continue
            out.append(ch)
            i += 1
        return "".join(out)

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
        template = self._template(self.edit_repl.text())
        for match in rx.finditer(text):
            if match.end() <= match.start():
                continue
            if self.chk_regex.isChecked():
                try:
                    replacement = match.expand(template)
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
        from json_codegen import generate as generate_code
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
        from json_schema_gen import infer_schema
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
        self._left_obj = None
        self._right_obj = None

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
        self.btn_patch = PushButton("导出 Patch", self)
        self.btn_patch.setToolTip("把 A → B 的差异导出为 RFC 6902 JSON Patch，可直接 POST 给接口")
        self.btn_patch.clicked.connect(self.export_patch)
        top.addWidget(self.btn_compare)
        top.addWidget(self.btn_swap)
        top.addWidget(self.chk_text)
        top.addWidget(self.btn_copy)
        top.addWidget(self.btn_export)
        top.addWidget(self.btn_patch)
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
            self._left_obj = None
            self._right_obj = None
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

        self._left_obj, self._right_obj = a, b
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

    def export_patch(self) -> None:
        """把 A → B 的结构差异导出成 RFC 6902 JSON Patch。"""
        from json_patch import make_patch, patch_summary
        if self.chk_text.isChecked() or self._left_obj is None or self._right_obj is None:
            self.lbl_summary.setText("Patch 只支持结构化对比：先取消「文本模式」并对比一次")
            return
        try:
            patch = make_patch(self._left_obj, self._right_obj)
        except Exception as exc:  # noqa: BLE001
            self.lbl_summary.setText(f"生成 Patch 失败：{str(exc)[:80]}")
            return
        if not patch:
            self.lbl_summary.setText("两边完全一致，不需要 Patch")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 JSON Patch", "diff.patch.json",
                                              "JSON Patch (*.json);;所有文件 (*.*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(patch, ensure_ascii=False, indent=2))
        except OSError as exc:
            self.lbl_summary.setText(f"导出失败：{str(exc)[:80]}")
            return
        counts = patch_summary(patch)
        parts = [f"{k} {v}" for k, v in counts.items() if v]
        self.lbl_summary.setText(f"已导出 {os.path.basename(path)}：{' · '.join(parts)}")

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
        from json_schema_check import HAS_JSONSCHEMA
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
        from json_schema_check import HAS_JSONSCHEMA, load_schema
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
        from json_schema_check import check as schema_check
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


# ============================================================ 数据加工 / 设置 / 文本输入对话框

class TextPromptDialog(MessageBoxBase):
    """单行输入：收藏查询起名字之类的场合。"""

    def __init__(self, title: str, label: str, text: str = "", placeholder: str = "",
                 parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle(title)
        self.widget.setMinimumWidth(480)
        self._value = ""
        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(CaptionLabel(label, self))
        self.edit = LineEdit(self)
        self.edit.setText(text)
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        lay.addWidget(self.edit)
        self.viewLayout.addLayout(lay)
        self.yesButton.setText("确定")
        self.cancelButton.setText("取消")
        self.yesButton.setEnabled(bool(text.strip()))
        self.edit.textChanged.connect(lambda t: self.yesButton.setEnabled(bool(t.strip())))
        self.edit.returnPressed.connect(self._confirm)
        self.edit.setFocus()

    def _confirm(self) -> None:
        if self.edit.text().strip():
            self.accept()

    def validate(self) -> bool:  # noqa: A003
        self._value = self.edit.text().strip()
        return bool(self._value)

    def value(self) -> str:
        return self._value or self.edit.text().strip()


class MaskDialog(MessageBoxBase):
    """数据脱敏：勾选规则 → 预览 → 替换输入。只遮不改结构。"""

    def __init__(self, obj: object, parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("数据脱敏")
        self.widget.setMinimumSize(700, 560)
        self._obj = obj
        self.result: object = None

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        hint = CaptionLabel("按内容找：不管字段叫什么，长得像手机号 / 身份证 / 银行卡 / 邮箱的片段都会遮住", self)
        hint.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        lay.addWidget(hint)
        row1 = QHBoxLayout()
        row1.setSpacing(14)
        self.boxes: dict[str, CheckBox] = {}
        for kind, text in (("phone", "手机号"), ("idcard", "身份证号"),
                           ("bankcard", "银行卡号"), ("email", "邮箱")):
            box = CheckBox(text, self)
            box.setChecked(True)
            box.checkStateChanged.connect(lambda _s: self._refresh())
            row1.addWidget(box)
            self.boxes[kind] = box
        row1.addStretch(1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(14)
        self.sw_keys = SwitchButton(self)
        self.sw_keys.setOnText("开")
        self.sw_keys.setOffText("关")
        self.sw_keys.setChecked(True)
        self.sw_keys.checkedChanged.connect(lambda _on: self._refresh())
        row2.addWidget(CaptionLabel("按字段名整值遮盖（password / token / mobile / 身份证…）", self))
        row2.addWidget(self.sw_keys)
        self.chk_name = CheckBox("姓名也遮", self)
        self.chk_name.setToolTip("字段名为 name / 姓名 时只留姓，其余打码")
        self.chk_name.checkStateChanged.connect(lambda _s: self._refresh())
        row2.addWidget(self.chk_name)
        row2.addStretch(1)
        lay.addLayout(row2)

        self.lbl_summary = CaptionLabel("", self)
        lay.addWidget(self.lbl_summary)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("Cascadia Mono", 10)
        mono.setStyleHint(QFont.Monospace)
        self.preview.setFont(mono)
        lay.addWidget(self.preview, 1)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("脱敏并替换输入")
        self.cancelButton.setText("取消")
        self._refresh()

    def kinds(self) -> tuple[str, ...]:
        kinds = [k for k, box in self.boxes.items() if box.isChecked()]
        if self.chk_name.isChecked():
            kinds.append("name")
        return tuple(kinds)

    def _refresh(self) -> None:
        import json_mask
        kinds = self.kinds()
        mask_keys = self.sw_keys.isChecked()
        stats = json_mask.count_sensitive(self._obj, kinds=kinds, mask_keys=mask_keys)
        labels = dict(json_mask.KIND_LABELS)
        labels.update({"name": "姓名", "secret": "敏感字段", "text": "文本片段"})
        parts = [f"{labels.get(k, k)} {v}" for k, v in stats.items() if v]
        total = sum(stats.values())
        masked = json_mask.mask_object(self._obj, kinds=kinds, mask_keys=mask_keys)
        self.result = masked
        try:
            text = dumps_json(masked, indent=2, sort_keys=False)
        except Exception as exc:  # noqa: BLE001
            text = f"序列化失败：{exc}"
        clipped = len(text) > 20000
        self.preview.setPlainText(text[:20000] + ("\n…（预览只显示前 20000 字符）" if clipped else ""))
        if total:
            self.lbl_summary.setText(f"预计遮盖 {total} 处：{' · '.join(parts)}")
        else:
            self.lbl_summary.setText("当前规则下没有发现可遮盖的内容，可以直接换个规则或关闭")
        self.yesButton.setEnabled(total > 0)


class MockDialog(MessageBoxBase):
    """按 Schema（或从当前数据推断）生成 Mock 数据。"""

    def __init__(self, obj: object, parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("生成 Mock 数据")
        self.widget.setMinimumSize(700, 520)
        self._obj = obj
        self.result: list | None = None

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        is_schema = isinstance(obj, dict) and any(
            k in obj for k in ("$schema", "properties", "$defs", "definitions", "items"))
        self._is_schema = is_schema
        hint = CaptionLabel(
            "数据源：当前内容就是 JSON Schema，按它生成" if is_schema
            else "数据源：当前内容当作样例数据，先推断 Schema 再生成", self)
        hint.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        lay.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(CaptionLabel("生成条数", self))
        self.spin_count = SpinBox(self)
        self.spin_count.setRange(1, 100)
        self.spin_count.setValue(3)
        self.spin_count.setFixedWidth(110)
        row.addWidget(self.spin_count)
        row.addSpacing(8)
        row.addWidget(CaptionLabel("随机种子", self))
        self.edit_seed = LineEdit(self)
        self.edit_seed.setPlaceholderText("留空 = 每次都不一样")
        self.edit_seed.setFixedWidth(170)
        self.edit_seed.setClearButtonEnabled(True)
        row.addWidget(self.edit_seed)
        self.btn_preview = PushButton("预览", self)
        self.btn_preview.clicked.connect(self._generate)
        row.addWidget(self.btn_preview)
        row.addStretch(1)
        lay.addLayout(row)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("Cascadia Mono", 10)
        mono.setStyleHint(QFont.Monospace)
        self.preview.setFont(mono)
        lay.addWidget(self.preview, 1)

        self.lbl = CaptionLabel("点「预览」先看看，满意后点「生成并打开新标签」", self)
        lay.addWidget(self.lbl)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("生成并打开新标签")
        self.cancelButton.setText("取消")
        self.yesButton.setEnabled(False)

    def _seed(self) -> int | None:
        text = self.edit_seed.text().strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return abs(hash(text)) % (2 ** 31)

    def _generate(self) -> bool:
        import json_mock
        seed = self._seed()
        count = int(self.spin_count.value())
        try:
            if self._is_schema:
                self.result = json_mock.generate_mock(self._obj, count=count, seed=seed)
            else:
                self.result = json_mock.generate_from_example(self._obj, count=count, seed=seed)
        except Exception as exc:  # noqa: BLE001
            self.result = None
            self.lbl.setText(f"生成失败：{str(exc)[:160]}")
            self.yesButton.setEnabled(False)
            return False
        text = dumps_json(self.result, indent=2, sort_keys=False)
        clipped = len(text) > 20000
        self.preview.setPlainText(text[:20000] + ("\n…（预览只显示前 20000 字符）" if clipped else ""))
        self.lbl.setText(f"已生成 {len(self.result)} 条 · {human_size(len(text.encode('utf-8')))}")
        self.yesButton.setEnabled(True)
        return True

    def validate(self) -> bool:  # noqa: A003
        if self.result is None and not self._generate():
            return False
        return True


class DecodeDialog(MessageBoxBase):
    """解析 JWT / Base64 / URL 编码串。结果可以复制或开到新标签里继续看。"""

    def __init__(self, initial: str = "", parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("解析编码文本")
        self.widget.setMinimumSize(760, 520)
        self.result: dict | None = None
        self.open_text: str = ""

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(CaptionLabel("粘贴 JWT / Base64 / 带参数的 URL，自动识别并解码（不联网、不验签）", self))

        self.edit_in = QPlainTextEdit(self)
        self.edit_in.setPlaceholderText("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9....   或   aHR0cHM6...   或   https://x.com/p?a=1")
        self.edit_in.setFixedHeight(84)
        mono = QFont("Cascadia Mono", 10)
        mono.setStyleHint(QFont.Monospace)
        self.edit_in.setFont(mono)
        lay.addWidget(self.edit_in)

        self.lbl = CaptionLabel("", self)
        lay.addWidget(self.lbl)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.preview.setFont(mono)
        lay.addWidget(self.preview, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_copy = PushButton("复制结果", self)
        self.btn_copy.clicked.connect(self._copy)
        row.addWidget(self.btn_copy)
        lay.addLayout(row)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("在新标签打开")
        self.cancelButton.setText("关闭")
        self.edit_in.textChanged.connect(self._decode)
        if initial:
            self.edit_in.setPlainText(initial)
        else:
            self._decode()

    def _decode(self) -> None:
        import json_decode
        text = self.edit_in.toPlainText().strip()
        self.result = None
        self.open_text = ""
        self.yesButton.setEnabled(False)
        self.btn_copy.setEnabled(False)
        if not text:
            self.lbl.setText("粘贴一段编码后的文本")
            self.preview.clear()
            return
        try:
            result = json_decode.decode_encoded(text)
        except ValueError as exc:
            self.lbl.setText(str(exc))
            self.preview.clear()
            return
        self.result = result
        self.lbl.setText(json_decode.describe(result))
        self.preview.setPlainText(dumps_json(result, indent=2, sort_keys=False))
        self.btn_copy.setEnabled(True)
        if result.get("kind") == "base64":
            self.open_text = result["text"]
            self.yesButton.setEnabled(True)
        else:
            self.open_text = dumps_json(result, indent=2, sort_keys=False)
            self.yesButton.setEnabled(True)

    def _copy(self) -> None:
        if self.result is None:
            return
        QApplication.clipboard().setText(self.preview.toPlainText())
        self.lbl.setText("已复制解码结果")


class ApplyPatchDialog(MessageBoxBase):
    """把 RFC 6902 的 Patch 应用到当前数据上。"""

    def __init__(self, obj: object, patch_text: str = "", parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle("应用 JSON Patch")
        self.widget.setMinimumSize(760, 540)
        self._obj = obj
        self.result: object = None

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        hint = CaptionLabel("粘贴 RFC 6902 Patch（[{\"op\": \"replace\", \"path\": \"/a/0/b\", \"value\": 1}, ...]）；"
                            "要生成 Patch 请打开「对比」后点「导出 Patch」", self)
        hint.setWordWrap(True)
        hint.setTextColor(QColor(105, 105, 105), QColor(178, 178, 180))
        lay.addWidget(hint)

        self.edit_patch = QPlainTextEdit(self)
        self.edit_patch.setPlaceholderText('[{"op": "replace", "path": "/name", "value": "新名字"}]')
        mono = QFont("Cascadia Mono", 10)
        mono.setStyleHint(QFont.Monospace)
        self.edit_patch.setFont(mono)
        lay.addWidget(self.edit_patch, 1)
        if patch_text:
            self.edit_patch.setPlainText(patch_text)

        row = QHBoxLayout()
        self.lbl = CaptionLabel("", self)
        row.addWidget(self.lbl)
        row.addStretch(1)
        self.btn_paste = PushButton("从剪贴板粘贴", self)
        self.btn_paste.clicked.connect(self._paste)
        row.addWidget(self.btn_paste)
        lay.addLayout(row)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("应用并替换输入")
        self.cancelButton.setText("取消")
        self.edit_patch.textChanged.connect(self._refresh)
        self._refresh()

    def _paste(self) -> None:
        text = QApplication.clipboard().text()
        if text.strip():
            self.edit_patch.setPlainText(text)

    def _parse(self):
        import json_patch
        text = self.edit_patch.toPlainText().strip()
        if not text:
            raise ValueError("先粘贴一段 Patch")
        try:
            patch = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Patch 不是合法 JSON：{exc.msg}（第 {exc.lineno} 行）") from None
        if not isinstance(patch, list):
            raise ValueError("Patch 必须是 JSON 数组")
        return json_patch, patch

    def _refresh(self) -> None:
        import copy as _copy
        import json_patch
        self.result = None
        self.yesButton.setEnabled(False)
        try:
            _, patch = self._parse()
            counts = json_patch.patch_summary(patch)
            parts = [f"{k} {v}" for k, v in counts.items() if v]
            if not parts:
                raise ValueError("Patch 里没有可识别的操作")
            result = json_patch.apply_patch(_copy.deepcopy(self._obj), patch)
        except Exception as exc:  # noqa: BLE001
            self.lbl.setText(str(exc)[:160])
            return
        self.result = result
        self.lbl.setText("预计执行：" + " · ".join(parts))
        self.yesButton.setEnabled(True)

    def validate(self) -> bool:  # noqa: A003
        self._refresh()
        return self.result is not None


class ShortcutCaptureDialog(MessageBoxBase):
    """按下新组合键。用 QKeySequenceEdit，自带中文键盘提示。"""

    def __init__(self, title: str, current: str = "", parent=None):
        super().__init__(_dialog_parent(parent))
        self.setWindowTitle(title)
        self.widget.setMinimumWidth(420)
        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(CaptionLabel("点进下面的输入框，直接按下想要的组合键（如 Ctrl+Shift+K）", self))
        self.edit = QKeySequenceEdit(self)
        if current:
            self.edit.setKeySequence(QKeySequence(current))
        lay.addWidget(self.edit)
        self.viewLayout.addLayout(lay)
        self.yesButton.setText("确定")
        self.cancelButton.setText("取消")

    def sequence(self) -> str:
        return self.edit.keySequence().toString()

    def validate(self) -> bool:  # noqa: A003
        return True


class SettingsDialog(MessageBoxBase):
    """设置中心：外观 / 编辑器 / 快捷键 / 系统集成，集中一处管理。"""

    def __init__(self, win, parent=None):
        super().__init__(_dialog_parent(parent or win))
        self.setWindowTitle("设置中心")
        self.widget.setMinimumSize(820, 660)
        self._win = win

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        def section(text: str) -> CaptionLabel:
            lbl = CaptionLabel(text, self)
            lbl.setTextColor(QColor(0, 103, 192), QColor(120, 180, 255))
            lay.addWidget(lbl)
            return lbl

        def row(label: str, widget) -> None:
            box = QHBoxLayout()
            box.setSpacing(10)
            cap = CaptionLabel(label, self)
            cap.setFixedWidth(150)
            box.addWidget(cap)
            box.addWidget(widget)
            box.addStretch(1)
            lay.addLayout(box)

        # ---------- 外观
        section("外观")
        self.cmb_theme = ComboBox(self)
        self.cmb_theme.addItems(["深色", "浅色", "跟随系统"])
        self.cmb_theme.setCurrentText({"dark": "深色", "light": "浅色", "auto": "跟随系统"}.get(
            getattr(win, "_theme_mode", "auto"), "跟随系统"))
        self.cmb_theme.setFixedWidth(180)
        self.cmb_theme.currentTextChanged.connect(self._on_theme)
        row("主题", self.cmb_theme)

        self.cmb_scheme = ComboBox(self)
        self._scheme_keys = list(SCHEME_LABELS)
        self.cmb_scheme.addItems([SCHEME_LABELS[k] for k in self._scheme_keys])
        current_scheme = getattr(win, "_color_scheme", "default")
        if current_scheme in self._scheme_keys:
            self.cmb_scheme.setCurrentIndex(self._scheme_keys.index(current_scheme))
        self.cmb_scheme.setFixedWidth(180)
        self.cmb_scheme.currentIndexChanged.connect(
            lambda i: win.apply_color_scheme(self._scheme_keys[i]))
        row("编辑器配色", self.cmb_scheme)

        self.spin_font = SpinBox(self)
        self.spin_font.setRange(8, 24)
        self.spin_font.setValue(win.editor_in.font_size())
        self.spin_font.setFixedWidth(180)
        self.spin_font.valueChanged.connect(lambda v: win.apply_font_size(int(v)))
        row("字号", self.spin_font)

        self.sw_guides = SwitchButton(self)
        self.sw_guides.setOnText("开")
        self.sw_guides.setOffText("关")
        self.sw_guides.setChecked(getattr(win.editor_in, "indent_guides", True))
        self.sw_guides.checkedChanged.connect(lambda on: win.apply_indent_guides(bool(on)))
        row("缩进参考线", self.sw_guides)

        # ---------- 编辑器
        section("编辑器")
        self.sw_complete = SwitchButton(self)
        self.sw_complete.setOnText("开")
        self.sw_complete.setOffText("关")
        self.sw_complete.setChecked(getattr(win.editor_in, "autocomplete", True))
        self.sw_complete.checkedChanged.connect(lambda on: win.apply_autocomplete(bool(on)))
        row("键名 / 字面量自动补全", self.sw_complete)

        self.cmb_lang = ComboBox(self)
        self.cmb_lang.addItems(["中文", "English"])
        self.cmb_lang.setCurrentIndex(1 if getattr(win, "_language", "zh") == "en" else 0)
        self.cmb_lang.setFixedWidth(180)
        self.cmb_lang.setToolTip("界面语言（英文为尽力翻译，动态提示仍可能保留中文）")
        self.cmb_lang.currentIndexChanged.connect(
            lambda i: win.apply_language("en" if i == 1 else "zh"))
        row("界面语言", self.cmb_lang)

        # ---------- 快捷键
        section("快捷键（双击一行修改）")
        self.tbl = QTableWidget(0, 2, self)
        self.tbl.setHorizontalHeaderLabels(["动作", "快捷键"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setFixedHeight(190)
        self.tbl.cellDoubleClicked.connect(lambda r, _c: self._edit_shortcut(r))
        lay.addWidget(self.tbl)

        srow = QHBoxLayout()
        self.btn_sc_edit = PushButton("修改按键…", self)
        self.btn_sc_edit.clicked.connect(self._edit_selected)
        self.btn_sc_reset = PushButton("恢复默认", self)
        self.btn_sc_reset.clicked.connect(self._reset_shortcuts)
        srow.addWidget(self.btn_sc_edit)
        srow.addWidget(self.btn_sc_reset)
        self.lbl_sc = CaptionLabel("", self)
        srow.addWidget(self.lbl_sc)
        srow.addStretch(1)
        lay.addLayout(srow)
        self._refresh_shortcuts()

        # ---------- 系统集成
        section("系统集成")
        arow = QHBoxLayout()
        self.btn_assoc = PushButton("", self)
        self.btn_assoc.setFixedWidth(190)
        self.btn_assoc.clicked.connect(self._toggle_assoc)
        arow.addWidget(self.btn_assoc)
        self.lbl_assoc = CaptionLabel("", self)
        arow.addWidget(self.lbl_assoc)
        arow.addStretch(1)
        lay.addLayout(arow)
        self._refresh_assoc()

        info = CaptionLabel(f"配置文件：{win.settings.fileName()}", self)
        info.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        info.setWordWrap(True)
        lay.addWidget(info)
        port = CaptionLabel("便携模式：在程序同目录放一个空的 portable.flag 文件，配置改存程序旁的 JsonPro.ini，不写 AppData。", self)
        port.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        port.setWordWrap(True)
        lay.addWidget(port)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("完成")
        self.cancelButton.hide()

    # ---------------- 外观
    def _on_theme(self, text: str) -> None:
        mode = {"深色": "dark", "浅色": "light", "跟随系统": "auto"}.get(text, "auto")
        self._win.set_theme_mode(mode)

    # ---------------- 快捷键
    def _refresh_shortcuts(self) -> None:
        rows = self._win._shortcut_rows()
        self.tbl.setRowCount(len(rows))
        for r, (_sid, label, seq) in enumerate(rows):
            self.tbl.setItem(r, 0, QTableWidgetItem(label))
            self.tbl.setItem(r, 1, QTableWidgetItem(seq or "—"))
        if rows and self.tbl.currentRow() < 0:
            self.tbl.selectRow(0)

    def _edit_selected(self) -> None:
        row = self.tbl.currentRow()
        if row < 0:
            self.lbl_sc.setText("先选中一行")
            return
        self._edit_shortcut(row)

    def _edit_shortcut(self, row: int) -> None:
        rows = self._win._shortcut_rows()
        if not (0 <= row < len(rows)):
            return
        sid, label, seq = rows[row]
        dlg = ShortcutCaptureDialog(f"修改快捷键 · {label}", seq, self)
        if not dlg.exec():
            dlg.deleteLater()
            return
        new_seq = dlg.sequence()
        dlg.deleteLater()
        if not new_seq:
            self.lbl_sc.setText("没有录入按键，保持不变")
            return
        problem = self._win.set_shortcut(sid, new_seq)
        if problem:
            self.lbl_sc.setText(problem)
            return
        self.lbl_sc.setText(f"「{label}」已改为 {new_seq}")
        self._refresh_shortcuts()

    def _reset_shortcuts(self) -> None:
        self._win.reset_shortcuts()
        self._refresh_shortcuts()
        self.lbl_sc.setText("已恢复默认快捷键")

    # ---------------- 文件关联
    def _refresh_assoc(self) -> None:
        import json_assoc
        try:
            on = json_assoc.is_associated()
        except Exception:  # noqa: BLE001
            on = False
        self.btn_assoc.setText("取消 .json 关联" if on else "设为默认打开 .json")
        self.lbl_assoc.setText("当前：已关联（双击 .json 用 JsonPro 打开）" if on else "当前：未关联")

    def _toggle_assoc(self) -> None:
        import json_assoc
        try:
            if json_assoc.is_associated():
                msg = json_assoc.unregister()
            else:
                msg = json_assoc.register()
        except Exception as exc:  # noqa: BLE001
            self.lbl_assoc.setText(f"操作失败：{str(exc)[:120]}")
            return
        self.lbl_assoc.setText(msg)
        self._refresh_assoc()
        self.lbl_assoc.setText(msg)
