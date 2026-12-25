# -*- coding: utf-8 -*-
"""
JsonPro · 表格视图
=========================================================
把「对象数组」按行按列摆开：排序、筛选、隐藏列、双击改值，
改完由主窗口把对象重新序列化回 JSON。

这里刻意只做顶层字段：嵌套对象/数组原样显示成紧凑 JSON，
要钻进去改就切回树形或查询——表格里塞多层表头反而更难用。
"""
from __future__ import annotations

import json
import math

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QTableView, QVBoxLayout, QWidget

from qfluentwidgets import (CaptionLabel, DropDownPushButton, FluentIcon, PushButton,
                            RoundMenu, SearchLineEdit)

from json_beautifier import collect_fields

MAX_COLUMNS = 80
PAGE_SIZE = 500                     # 超过这么多行就分页：一次往 QTableView 塞几万行会卡住
_NUM = None


def _is_number(text: str) -> bool:
    global _NUM
    if _NUM is None:
        import re
        _NUM = re.compile(r"^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$")
    return bool(_NUM.match(text.strip()))


def _display(value) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _edit_text(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _parse_cell(text: str, old):
    """单元格文本 → Python 值。旧的嵌套结构尽量按 JSON 解析，失败就当字符串。"""
    text = text.strip()
    if text == "":
        return "" if isinstance(old, str) or old is None else text
    if text == "null":
        return None
    if text == "true":
        return True
    if text == "false":
        return False
    if isinstance(old, (dict, list)):
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return text
    if _is_number(text):
        try:
            return int(text) if "." not in text and "e" not in text.lower() else float(text)
        except ValueError:
            pass
    return text


def find_records(obj) -> list[dict]:
    """对象数组，或常见包装键里的对象数组。找不到返回空列表。"""
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        for key in ("data", "rows", "items", "list", "records", "result", "results"):
            value = obj.get(key)
            if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
                return value
        for value in obj.values():
            if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
                return value
    return []


class RecordModel(QAbstractTableModel):
    edited = Signal()

    def __init__(self, records: list[dict], columns: list[str], editable: bool = True,
                 parent=None):
        super().__init__(parent)
        self._records = records
        self._columns = columns[:MAX_COLUMNS]
        self._editable = editable

    # ---------------- Qt 接口
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._records)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role == Qt.DisplayRole:
            if orientation == Qt.Horizontal:
                return self._columns[section] if section < len(self._columns) else ""
            return str(section + 1)
        if role == Qt.ToolTipRole and orientation == Qt.Horizontal:
            return self._columns[section] if section < len(self._columns) else ""
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._records[index.row()]
        key = self._columns[index.column()]
        value = row.get(key)
        if role == Qt.DisplayRole:
            return _display(value)
        if role == Qt.EditRole:
            return _edit_text(value)
        if role == Qt.TextAlignmentRole:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and value is None:
            return QColor(140, 140, 140)
        if role == Qt.ToolTipRole:
            text = _display(value)
            return text if len(text) > 40 else None
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if self._editable:
            flags |= Qt.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.EditRole) -> bool:  # noqa: N802
        if role != Qt.EditRole or not index.isValid() or not self._editable:
            return False
        row = self._records[index.row()]
        key = self._columns[index.column()]
        row[key] = _parse_cell(str(value), row.get(key))
        self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        self.edited.emit()
        return True

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        if not (0 <= column < len(self._columns)):
            return
        key = self._columns[column]

        def sort_key(record):
            value = record.get(key)
            if value is None:
                return (2, "")
            if isinstance(value, bool):
                return (0, int(value))
            if isinstance(value, (int, float)):
                return (0, value)
            return (1, _display(value).casefold())

        self.layoutAboutToBeChanged.emit()
        self._records.sort(key=sort_key, reverse=order == Qt.DescendingOrder)
        self.layoutChanged.emit()

    def records(self) -> list[dict]:
        return self._records

    def columns(self) -> list[str]:
        return list(self._columns)


class RecordFilter(QSortFilterProxyModel):
    """跨所有列的子串筛选；没输入筛选词时按页只放行 [offset, offset+limit) 的行。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._needle = ""
        self._offset = 0
        self._limit: int | None = None

    def set_needle(self, text: str) -> None:
        self._needle = (text or "").strip().casefold()
        self.invalidateFilter()

    def set_page(self, offset: int, limit: int | None) -> None:
        self._offset = offset
        self._limit = limit
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent) -> bool:  # noqa: N802
        if not self._needle:
            # 筛选时跨全部分页找；平时只露出当前页
            return self._limit is None or self._offset <= row < self._offset + self._limit
        model = self.sourceModel()
        for column in range(model.columnCount()):
            value = model.data(model.index(row, column), Qt.DisplayRole)
            if value is not None and self._needle in str(value).casefold():
                return True
        return False


class JsonTablePanel(QWidget):
    """表格视图：header 工具条 + QTableView。"""

    edited = Signal()
    pathClicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._obj = None
        self._columns: list[str] = []
        self._records: list[dict] = []
        self._editable = True
        self._path_column = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.edit_filter = SearchLineEdit(self)
        self.edit_filter.setPlaceholderText("筛选表格内容（任意列）")
        self.edit_filter.setClearButtonEnabled(True)
        self.edit_filter.setFixedHeight(30)
        self.edit_filter.textChanged.connect(self._on_filter)
        self.btn_columns = DropDownPushButton("列", self, FluentIcon.FILTER)
        self.btn_columns.setFixedHeight(30)
        self.btn_columns.setToolTip("显示 / 隐藏列")
        self.btn_columns.setMenu(RoundMenu("列", self.btn_columns))
        bar.addWidget(self.edit_filter, 1)
        bar.addWidget(self.btn_columns)

        self.table = QTableView(self)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QTableView.SelectItems)
        self.table.setEditTriggers(QTableView.DoubleClicked | QTableView.EditKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.verticalHeader().setMinimumWidth(38)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.horizontalHeader().customContextMenuRequested.connect(self._header_menu)
        self.table.doubleClicked.connect(self._on_double_click)

        self.hint = CaptionLabel("", self)
        self.hint.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))

        # 分页条：超过 PAGE_SIZE 行才出现；筛选时跨全部分页找，不受分页限制
        self.page_bar = QWidget(self)
        page_lay = QHBoxLayout(self.page_bar)
        page_lay.setContentsMargins(0, 0, 0, 0)
        page_lay.setSpacing(6)
        self.btn_prev_page = PushButton("上一页", self.page_bar)
        self.btn_prev_page.setFixedHeight(28)
        self.btn_next_page = PushButton("下一页", self.page_bar)
        self.btn_next_page.setFixedHeight(28)
        self.btn_prev_page.clicked.connect(lambda: self._turn_page(-1))
        self.btn_next_page.clicked.connect(lambda: self._turn_page(1))
        self.lbl_page = CaptionLabel("", self.page_bar)
        self.lbl_page.setTextColor(QColor(110, 110, 110), QColor(180, 180, 182))
        page_lay.addWidget(self.btn_prev_page)
        page_lay.addWidget(self.btn_next_page)
        page_lay.addWidget(self.lbl_page)
        page_lay.addStretch(1)
        self.page_bar.hide()

        lay.addLayout(bar)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.page_bar)
        lay.addWidget(self.hint)

        self._model: RecordModel | None = None
        self._proxy: RecordFilter | None = None
        self._color_fg = None
        self._page = 0
        self._page_size = PAGE_SIZE

    # ---------------- 数据
    def show_object(self, obj) -> bool:
        records = find_records(obj)
        if not records:
            self.show_message("当前数据不是对象数组，表格视图用不上")
            return False
        columns = collect_fields(records)[:MAX_COLUMNS]
        self._show(records, columns, editable=True, path_column=False)
        self._obj = obj
        return True

    def show_paths(self, matches: list) -> None:
        """查询命中：路径 + 值，两列只读，双击路径可定位。"""
        records = [{"path": m.path, "value": getattr(m, "value", None)} for m in matches]
        self._show(records, ["path", "value"], editable=False, path_column=True)
        self._obj = None

    def clear(self) -> None:
        self.show_message("")

    def show_message(self, text: str) -> None:
        self._obj = None
        self._records = []
        self._columns = []
        self._model = None
        self._proxy = None
        self._page = 0
        self.table.setModel(None)
        self.btn_columns.menu().clear()
        self.page_bar.hide()
        self.hint.setText(text)
        self.edit_filter.setEnabled(bool(text) and "不是" not in text)

    def _show(self, records: list[dict], columns: list[str], editable: bool,
              path_column: bool) -> None:
        self._records = records
        self._columns = columns
        self._editable = editable
        self._path_column = path_column
        self._page = 0
        self._model = RecordModel(records, columns, editable=editable, parent=self)
        self._proxy = RecordFilter(self)
        self._proxy.setSourceModel(self._model)
        self.table.setModel(self._proxy)
        self._model.edited.connect(self.edited)
        self.table.setSortingEnabled(False)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.table.setSortingEnabled(True)     # 打开排序但先不按任何列排，保持原始顺序
        self.table.setColumnWidth(0, 240 if path_column else 110)
        for index in range(1, len(columns)):
            self.table.setColumnWidth(index, 150)
        self.edit_filter.setEnabled(True)
        self.edit_filter.blockSignals(True)
        self.edit_filter.clear()
        self.edit_filter.blockSignals(False)
        self.btn_columns.setVisible(bool(columns))
        self._rebuild_column_menu()
        self._apply_page()

    def _apply_page(self) -> None:
        if self._proxy is None:
            return
        total = len(self._records)
        pages = max(1, math.ceil(total / self._page_size)) if total else 1
        self._page = max(0, min(self._page, pages - 1))
        if total > self._page_size:
            self._proxy.set_page(self._page * self._page_size, self._page_size)
        else:
            self._proxy.set_page(0, None)
        self._refresh_page_bar()
        self._update_hint()

    def _refresh_page_bar(self) -> None:
        if self._proxy is None:
            self.page_bar.hide()
            return
        total = len(self._records)
        filtering = bool(self._proxy._needle)
        if total <= self._page_size and not filtering:
            self.page_bar.hide()
            return
        self.page_bar.show()
        if filtering:
            self.lbl_page.setText(f"筛选命中 {self._proxy.rowCount():,} 行（跨全部分页）")
            self.btn_prev_page.setEnabled(False)
            self.btn_next_page.setEnabled(False)
            return
        pages = max(1, math.ceil(total / self._page_size))
        self.lbl_page.setText(
            f"第 {self._page + 1} / {pages} 页 · 每页 {self._page_size} 行 · 共 {total:,} 行")
        self.btn_prev_page.setEnabled(self._page > 0)
        self.btn_next_page.setEnabled(self._page < pages - 1)

    def _turn_page(self, step: int) -> None:
        if self._proxy is None:
            return
        pages = max(1, math.ceil(len(self._records) / self._page_size))
        self._page = max(0, min(self._page + step, pages - 1))
        self._apply_page()

    def _update_hint(self) -> None:
        if self._proxy is None:
            return
        total = len(self._records)
        if self._proxy._needle:
            self.hint.setText(
                f"筛选命中 {self._proxy.rowCount():,} / {total:,} 行 × {len(self._columns)} 列")
            return
        if total == 0:
            self.hint.setText("没有记录")
            return
        suffix = " · 双击路径定位" if getattr(self, "_path_column", False) else " · 右键列头可隐藏"
        if total > self._page_size:
            pages = math.ceil(total / self._page_size)
            self.hint.setText(
                f"{total:,} 行 × {len(self._columns)} 列 · 第 {self._page + 1}/{pages} 页"
                + "（排序 / 编辑只作用于当前页）")
        else:
            self.hint.setText(
                f"{total:,} 行 × {len(self._columns)} 列 · 双击单元格编辑" + suffix)

    def _on_filter(self, text: str) -> None:
        if self._proxy is not None:
            # 换了筛选词就回到第 1 页：否则筛完再清空会停在原来的末页，看着像只剩几条
            self._page = 0
            self._proxy.set_needle(text)
            self._apply_page()

    def _on_double_click(self, index) -> None:
        if index.isValid() and index.column() == 0 and not self._editable:
            value = index.data(Qt.DisplayRole)
            if value:
                self.pathClicked.emit(str(value))

    # ---------------- 列显隐
    def _rebuild_column_menu(self) -> None:
        menu = self.btn_columns.menu()
        menu.clear()
        for index, name in enumerate(self._columns):
            action = QAction(name or f"列 {index + 1}", self)
            action.setCheckable(True)
            action.setChecked(not self.table.isColumnHidden(index))
            action.triggered.connect(
                lambda checked, i=index: self._set_column_visible(i, checked))
            menu.addAction(action)
        if self._columns:
            menu.addSeparator()
            act_all = QAction("显示全部列", self)
            act_all.triggered.connect(lambda: [self._set_column_visible(i, True)
                                               for i in range(len(self._columns))])
            menu.addAction(act_all)

    def _set_column_visible(self, index: int, visible: bool) -> None:
        # 不允许把列全藏起来：留一列，不然只剩行号
        if not visible and sum(not self.table.isColumnHidden(i)
                               for i in range(len(self._columns))) <= 1:
            return
        self.table.setColumnHidden(index, not visible)

    def _header_menu(self, pos) -> None:
        header = self.table.horizontalHeader()
        index = header.logicalIndexAt(pos)
        if index < 0:
            return
        menu = RoundMenu(self)
        act_hide = QAction(f"隐藏「{self._columns[index]}」", self)
        act_hide.triggered.connect(lambda: self._set_column_visible(index, False))
        menu.addAction(act_hide)
        act_all = QAction("显示全部列", self)
        act_all.triggered.connect(lambda: [self._set_column_visible(i, True)
                                           for i in range(len(self._columns))])
        menu.addAction(act_all)
        menu.exec(header.mapToGlobal(pos))

    # ---------------- 主题 / 状态
    def apply_theme(self, colors: dict) -> None:
        self._color_fg = colors["fg"]
        self.table.setStyleSheet(
            "QTableView { border: 0; background: transparent;"
            f" color: {colors['fg']}; gridline-color: rgba(128,128,128,0.20); }}"
            "QTableView::item { padding: 2px 6px; }"
            f"QTableView::item:selected {{ background: {colors['sel'].name()};"
            f" color: {colors['fg']}; }}"
            f"QHeaderView::section {{ background: transparent; color: {colors['gutter']};"
            " border: 0; border-bottom: 1px solid rgba(128,128,128,0.25);"
            " border-right: 1px solid rgba(128,128,128,0.12); padding: 4px 6px; }"
            "QTableCornerButton::section { background: transparent; border: 0; }"
        )
        self.hint.setTextColor(QColor(colors["gutter"]), QColor(colors["gutter"]))

    def scroll_state(self) -> dict:
        return {"v": self.table.verticalScrollBar().value(),
                "h": self.table.horizontalScrollBar().value()}

    def restore_scroll(self, state: dict | None) -> None:
        if not state:
            return
        self.table.verticalScrollBar().setValue(int(state.get("v") or 0))
        self.table.horizontalScrollBar().setValue(int(state.get("h") or 0))

    def has_data(self) -> bool:
        return self._model is not None
