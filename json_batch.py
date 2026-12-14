# -*- coding: utf-8 -*-
"""
JsonPro · 批量处理
=========================================================
一次拖进一叠 JSON，按同一套选项洗一遍并写到输出目录：
修复 → 去重 → 排序/缩进 → 落盘。每行都有结果，失败不影响后面的文件。
"""
from __future__ import annotations

import json
import os
import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from qfluentwidgets import (CaptionLabel, CheckBox, ComboBox, LineEdit, MessageBoxBase,
                            PrimaryPushButton, ProgressBar, PushButton, TransparentToolButton,
                            FluentIcon)

from json_beautifier import (ParseFailure, dedup_records, dumps_json, human_size,
                             parse_lenient, parse_indent, read_text_file)
from json_repair import diagnose_and_repair

FILE_FILTER = "JSON / 文本文件 (*.json *.jsonl *.ndjson *.txt *.log);;所有文件 (*.*)"


class BatchWorker(QThread):
    row = Signal(int, str, str, str)       # 序号、状态、大小、说明
    progress = Signal(int, int, str)       # 已完成、总数、当前文件
    done = Signal(int, int)                # 成功、失败

    def __init__(self, files: list[str], out_dir: str, options: dict, parent=None):
        super().__init__(parent)
        self._files = files
        self._out_dir = out_dir
        self._opt = options
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        ok = fail = 0
        for index, path in enumerate(self._files):
            if self._cancel.is_set():
                break
            self.progress.emit(index, len(self._files), os.path.basename(path))
            try:
                target, size, note = self._process(path)
                ok += 1
                self.row.emit(index, "成功", human_size(size), note or os.path.basename(target))
            except Exception as exc:  # noqa: BLE001 - 单个文件失败不该终止整批
                fail += 1
                reason = str(exc).splitlines()[0][:120]
                self.row.emit(index, "失败", "—", reason)
        self.done.emit(ok, fail)

    def _process(self, path: str) -> tuple[str, int, str]:
        text, _enc = read_text_file(path)
        if self._opt["repair"]:
            result = diagnose_and_repair(text, indent=self._opt["indent"] or 4,
                                         sort_keys=self._opt["sort"])
            if not result.get("ok"):
                error = result.get("error") or {}
                message = error.get("message") or "无法自动修复"
                if error.get("line"):
                    message = f"第 {error['line']} 行：{message}"
                raise ValueError(message)
            obj = result.get("obj")
        else:
            obj, _info = parse_lenient(text, repair=False, unwrap=True)
        removed = 0
        if self._opt["dedupe"]:
            obj, removed = dedup_records(obj, keys=None, keep="first")
        out = dumps_json(obj, indent=None if self._opt["minify"] else self._opt["indent"],
                         sort_keys=self._opt["sort"])
        if len(out) > 60 * 1024 * 1024:
            raise ValueError("结果超过 60 MB，已跳过（避免一次写爆磁盘）")
        os.makedirs(self._out_dir or os.path.dirname(path), exist_ok=True)
        stem = os.path.splitext(os.path.basename(path))[0]
        out_dir = self._out_dir or os.path.dirname(path)
        target = os.path.join(out_dir, f"{stem}_格式化.json")
        n = 2
        while os.path.exists(target):
            try:
                with open(target, "r", encoding="utf-8") as f:
                    if f.read() == out:
                        return target, len(out.encode("utf-8")), "内容相同，已跳过"
            except OSError:
                pass
            target = os.path.join(out_dir, f"{stem}_{n}_格式化.json")
            n += 1
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(out)
        note = f"去掉 {removed} 条重复" if removed else ""
        return target, len(out.encode("utf-8")), note


class BatchDialog(MessageBoxBase):
    """批量处理面板：文件列表 + 选项 + 逐项结果。"""

    def __init__(self, start_dir: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("批量处理")
        self.widget.setMinimumSize(900, 620)
        self._files: list[str] = []
        self._worker: BatchWorker | None = None
        self._start_dir = start_dir or os.getcwd()
        self._close_pending = False

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.btn_add = PushButton("添加文件", self, FluentIcon.ADD)
        self.btn_add.clicked.connect(self.add_files)
        self.btn_dir = PushButton("添加文件夹", self, FluentIcon.FOLDER)
        self.btn_dir.clicked.connect(self.add_folder)
        self.btn_remove = PushButton("移除选中", self)
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear = PushButton("清空", self)
        self.btn_clear.clicked.connect(self.clear_files)
        for btn in (self.btn_add, self.btn_dir, self.btn_remove, self.btn_clear):
            top.addWidget(btn)
        top.addStretch(1)
        self.lbl_count = CaptionLabel("还没有文件", self)
        top.addWidget(self.lbl_count)
        lay.addLayout(top)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["文件", "状态", "大小", "说明 / 输出"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setMinimumHeight(230)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.tree.setColumnWidth(0, 300)
        lay.addWidget(self.tree, 1)

        opt = QHBoxLayout()
        opt.setSpacing(10)
        opt.addWidget(CaptionLabel("缩进", self))
        self.cmb_indent = ComboBox(self)
        self.cmb_indent.addItems(["2 空格", "4 空格", "8 空格", "Tab"])
        self.cmb_indent.setCurrentText("4 空格")
        self.cmb_indent.setFixedWidth(100)
        opt.addWidget(self.cmb_indent)
        self.chk_sort = CheckBox("键排序", self)
        self.chk_repair = CheckBox("自动修复", self)
        self.chk_repair.setChecked(True)
        self.chk_dedupe = CheckBox("整条去重", self)
        self.chk_minify = CheckBox("压缩成单行", self)
        for box in (self.chk_sort, self.chk_repair, self.chk_dedupe, self.chk_minify):
            opt.addWidget(box)
        opt.addStretch(1)
        lay.addLayout(opt)

        out = QHBoxLayout()
        out.setSpacing(8)
        out.addWidget(CaptionLabel("输出目录", self))
        self.edit_out = LineEdit(self)
        self.edit_out.setPlaceholderText("留空则输出到每个文件所在目录")
        out.addWidget(self.edit_out, 1)
        self.btn_pick_out = TransparentToolButton(FluentIcon.FOLDER, self)
        self.btn_pick_out.setToolTip("选择输出目录")
        self.btn_pick_out.clicked.connect(self.pick_output)
        out.addWidget(self.btn_pick_out)
        self.btn_open_out = PushButton("打开目录", self)
        self.btn_open_out.clicked.connect(self.open_output)
        out.addWidget(self.btn_open_out)
        lay.addLayout(out)

        run = QHBoxLayout()
        run.setSpacing(10)
        self.btn_run = PrimaryPushButton("开始处理", self, FluentIcon.PLAY)
        self.btn_run.clicked.connect(self.start)
        self.btn_cancel = PushButton("取消", self)
        self.btn_cancel.clicked.connect(self.cancel)
        self.btn_cancel.setEnabled(False)
        self.progress = ProgressBar(self)
        self.progress.setValue(0)
        self.progress.hide()
        self.lbl_status = CaptionLabel("", self)
        run.addWidget(self.btn_run)
        run.addWidget(self.btn_cancel)
        run.addWidget(self.progress, 1)
        run.addWidget(self.lbl_status)
        lay.addLayout(run)

        self.viewLayout.addLayout(lay)
        self.yesButton.setText("关闭")
        self.cancelButton.hide()
        self._apply_theme()

    # ---------------- 文件列表
    def add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "添加 JSON 文件", self._start_dir,
                                                FILE_FILTER)
        self._add(paths)

    def add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "添加文件夹", self._start_dir)
        if not folder:
            return
        paths = []
        for root, _dirs, names in os.walk(folder):
            for name in names:
                if name.lower().endswith((".json", ".jsonl", ".ndjson", ".txt", ".log")):
                    paths.append(os.path.join(root, name))
        paths.sort()
        self._add(paths[:2000])
        if len(paths) > 2000:
            self.lbl_status.setText(f"文件夹里文件太多，只加了前 2000 个（共 {len(paths):,}）")

    def _add(self, paths) -> None:
        known = set(self._files)
        added = 0
        for path in paths:
            full = os.path.abspath(path)
            if full in known:
                continue
            known.add(full)
            self._files.append(full)
            item = QTreeWidgetItem([os.path.basename(full), "待处理", "—", full])
            item.setToolTip(0, full)
            self.tree.addTopLevelItem(item)
            added += 1
        self._refresh_count()
        if added:
            self.lbl_status.setText(f"新增 {added} 个文件")

    def remove_selected(self) -> None:
        if self._worker is not None:
            return
        rows = sorted({self.tree.indexOfTopLevelItem(item)
                       for item in self.tree.selectedItems()}, reverse=True)
        for row in rows:
            self.tree.takeTopLevelItem(row)
            self._files.pop(row)
        self._refresh_count()

    def clear_files(self) -> None:
        if self._worker is not None:
            return
        self.tree.clear()
        self._files.clear()
        self._refresh_count()

    def _refresh_count(self) -> None:
        total = len(self._files)
        self.lbl_count.setText(f"{total:,} 个文件" if total else "还没有文件")
        self.btn_run.setEnabled(bool(total) and self._worker is None)

    # ---------------- 输出
    def pick_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", self._start_dir)
        if folder:
            self.edit_out.setText(folder)

    def open_output(self) -> None:
        folder = self.edit_out.text().strip() or self._start_dir
        if os.path.isdir(folder):
            os.startfile(folder)  # noqa: S606 - Windows 打开资源管理器
        else:
            self.lbl_status.setText("输出目录还不存在")

    # ---------------- 运行
    def start(self) -> None:
        if self._worker is not None or not self._files:
            return
        if self.chk_minify.isChecked():
            indent = None
        else:
            indent = parse_indent(self.cmb_indent.currentText().replace(" 空格", ""))
        options = {"indent": indent, "sort": self.chk_sort.isChecked(),
                   "repair": self.chk_repair.isChecked(),
                   "dedupe": self.chk_dedupe.isChecked(),
                   "minify": self.chk_minify.isChecked()}
        # 留空 → 每个文件写回自己所在目录
        out_dir = self.edit_out.text().strip()
        worker = BatchWorker(self._files, out_dir, options, self)

        self._worker = worker
        worker.row.connect(self._on_row)
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_done)
        worker.finished.connect(self._on_thread_finished)
        self.progress.setRange(0, len(self._files))
        self.progress.setValue(0)
        self.progress.show()
        self.btn_run.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.btn_add.setEnabled(False)
        self.btn_dir.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.lbl_status.setText("开始处理…")
        worker.start()

    def cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.lbl_status.setText("正在取消…")

    def _on_progress(self, done: int, total: int, name: str) -> None:
        self.progress.setValue(done)
        self.lbl_status.setText(f"{done} / {total} · {name}")

    def _on_row(self, index: int, status: str, size: str, note: str) -> None:
        item = self.tree.topLevelItem(index)
        if item is None:
            return
        item.setText(1, status)
        item.setText(2, size)
        item.setText(3, note)
        item.setToolTip(3, note)
        if status == "失败":
            item.setForeground(1, Qt.red)

    def _on_done(self, ok: int, fail: int) -> None:
        self.progress.setValue(self.progress.maximum())
        self.lbl_status.setText(f"完成：成功 {ok} 个" + (f"，失败 {fail} 个" if fail else ""))
        self.btn_cancel.setEnabled(False)
        self.btn_add.setEnabled(True)
        self.btn_dir.setEnabled(True)
        self.btn_clear.setEnabled(True)

    def _on_thread_finished(self) -> None:
        self._worker = None
        self.btn_run.setEnabled(bool(self._files))
        self.progress.hide()
        if self._close_pending:
            self._close_pending = False
            super().reject()

    def reject(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self._close_pending = True
            self.btn_cancel.setEnabled(False)
            self.lbl_status.setText("正在取消，完成后自动关闭…")
            return
        super().reject()

    def _apply_theme(self) -> None:
        self.tree.setStyleSheet(
            "QTreeWidget { border: 0; background: transparent; }"
            "QTreeWidget::item { height: 24px; }"
            "QHeaderView::section { background: transparent; border: 0;"
            " border-bottom: 1px solid rgba(128,128,128,0.25); padding: 4px; }"
        )
