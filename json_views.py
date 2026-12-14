# -*- coding: utf-8 -*-
"""
树形折叠视图（QTreeWidget 懒加载）
================================================
十万行 JSON 用纯文本滚是没法看结构的，这里按「展开才渲染」处理：
一个节点只有被点开时才生成子项，所以 50 万条的大数组也不会卡在首次显示。

交互：
  · 双击任意行 → 复制它的 JSONPath（可直接拿去查询栏用）
  · 右键 → 复制路径 / 复制值 / 复制子树为 JSON / 展开到第 N 层
  · 顶部搜索 → 平铺展示命中节点（键名或值命中都会列出来）
  · 「展开 3 层」/「折叠」按钮控制整体密度
"""

from __future__ import annotations

import itertools
import json

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QHeaderView, QMenu, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from qfluentwidgets import CaptionLabel, PushButton, SearchLineEdit

from json_path import format_index, format_key, preview

# 单个容器一次最多渲染的子项数：再多用户也翻不动，先给前 1000 个 + 一行提示
CHILD_LIMIT = 1000
# 搜索时最多遍历的节点数，防止 10 万条数据把界面卡住
SEARCH_BUDGET = 60_000
SEARCH_LIMIT = 800
# 「展开到第 N 层」一次最多展开的节点数，避免宽表指数爆炸
EXPAND_BUDGET = 3000

ROLE_VALUE = Qt.UserRole
ROLE_PATH = Qt.UserRole + 1
ROLE_LOADED = Qt.UserRole + 2
# 尾部「还有 N 项」占位行：存下一批的起始下标，双击/右键才继续渲染
ROLE_MORE = Qt.UserRole + 3

# PySide6 各版本对枚举的暴露方式不一致，两种写法都兼容一下
try:                                    # 老版本：枚举成员直接挂在类上
    SHOW_INDICATOR = QTreeWidgetItem.ShowIndicator
    HIDE_INDICATOR = QTreeWidgetItem.DontShowIndicatorWhenChildless
except AttributeError:                  # 新版本：走 ChildIndicatorPolicy
    SHOW_INDICATOR = QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator
    HIDE_INDICATOR = QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless


def type_name(value: object) -> str:
    if isinstance(value, bool):
        return "布尔"
    if isinstance(value, dict):
        return f"对象 · {len(value)} 键"
    if isinstance(value, list):
        return f"数组 · {len(value)} 项"
    if isinstance(value, str):
        return f"字符串 · {len(value)} 字"
    if isinstance(value, (int, float)):
        return "数字"
    if value is None:
        return "null"
    return type(value).__name__


class JsonTreePanel(QWidget):
    """懒加载树形视图。pathClicked 在双击时发出 JSONPath。"""

    pathClicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._obj = None
        self._loading = False
        self._pending_expand: set[str] = set()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.edit_filter = SearchLineEdit(self)
        self.edit_filter.setPlaceholderText("在结构里找键名或值")
        self.edit_filter.setClearButtonEnabled(True)
        self.edit_filter.setFixedHeight(30)
        self.edit_filter.textChanged.connect(self._on_filter_changed)
        self.edit_filter.searchSignal.connect(lambda *_: self.search(self.edit_filter.text()))

        self.btn_expand = PushButton("展开 3 层", self)
        self.btn_expand.clicked.connect(lambda: self.expand_levels(3))
        self.btn_collapse = PushButton("折叠", self)
        self.btn_collapse.clicked.connect(self.collapse_all)
        bar.addWidget(self.edit_filter, 1)
        bar.addWidget(self.btn_expand)
        bar.addWidget(self.btn_collapse)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["键 / 路径", "值", "类型"])
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tree.setColumnWidth(0, 280)
        self.tree.setUniformRowHeights(True)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setAnimated(False)
        self.tree.setIndentation(16)
        self.tree.itemExpanded.connect(self._on_expanded)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)

        self.hint = CaptionLabel("", self)
        # 深色下 150 灰压在 #26262a 上只有 3.9:1，提示字容易看不清
        self.hint.setTextColor(QColor(110, 110, 110), QColor(180, 180, 185))

        lay.addLayout(bar)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.hint)

        # 搜索防抖：边打字边遍历几万节点会明显卡顿
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(260)
        self._timer.timeout.connect(lambda: self.search(self.edit_filter.text()))

    # ------------------------------------------------------------ 外部接口
    def show_object(self, obj: object) -> None:
        """换一份数据。obj 为 None 时清空。"""
        self._obj = obj
        self.tree.clear()
        self.hint.setText("")
        if obj is None:
            return
        root = self._make_item("$", obj, "$")
        self.tree.addTopLevelItem(root)
        root.setExpanded(True)          # 顶层自动展开一层，先给出结构感

    def clear(self) -> None:
        self.show_object(None)

    def apply_theme(self, colors: dict) -> None:
        """跟随明暗主题：透明底 + 前景字色，选中色用强调色。"""
        self.tree.setStyleSheet(
            "QTreeWidget { border: 0; background: transparent; }"
            f"QTreeWidget {{ color: {colors['fg']}; }}"
            "QTreeWidget::item { height: 24px; }"
            f"QTreeWidget::item:selected {{ background: {colors['sel'].name()}; color: {colors['fg']}; }}"
            f"QHeaderView::section {{ background: transparent; color: {colors['gutter']};"
            "  border: 0; border-bottom: 1px solid rgba(128,128,128,0.25); padding: 4px; }"
            "QTreeWidget::branch { background: transparent; }"
        )
        self.hint.setTextColor(QColor(colors["gutter"]), QColor(colors["gutter"]))

    def expand_levels(self, depth: int) -> None:
        self._expand_from(self.tree.invisibleRootItem(), 0, max(1, depth))

    def collapse_all(self) -> None:
        self.tree.collapseAll()

    def search(self, text: str) -> None:
        """平铺列出命中节点（键名、路径或值命中）。"""
        text = (text or "").strip().lower()
        if not text:
            self.show_object(self._obj)
            return
        if self._obj is None:
            return
        self.tree.clear()
        hits = 0
        visited = 0
        truncated = False
        stack: list[tuple[str, object]] = [("$", self._obj)]
        while stack:
            if hits >= SEARCH_LIMIT or visited >= SEARCH_BUDGET:
                truncated = True
                break
            path, node = stack.pop()
            visited += 1
            if text in path.lower() or text in preview(node, 200).lower():
                item = self._make_item(path, node, path)
                item.setText(0, path)
                item.setText(1, preview(node, 90))
                self.tree.addTopLevelItem(item)
                hits += 1
                continue                # 命中后不再深入，避免出来一堆同义子节点
            if isinstance(node, dict):
                for key in reversed(list(node)):
                    stack.append((path + format_key(key), node[key]))
            elif isinstance(node, list):
                for idx in range(len(node) - 1, -1, -1):
                    stack.append((path + format_index(idx), node[idx]))
        note = f"命中 {hits} 处"
        if truncated:
            note += "（已达上限，请用更具体的关键词）"
        elif not hits:
            note = f"没有找到 “{text}”"
        self.hint.setText(note)

    # ------------------------------------------------------------ 状态
    def scroll_state(self) -> dict:
        expanded = []

        def walk(item):
            if item.isExpanded() and item.data(0, ROLE_PATH):
                expanded.append(item.data(0, ROLE_PATH))
            for index in range(item.childCount()):
                child = item.child(index)
                if child.data(0, ROLE_MORE) is None:
                    walk(child)

        root = self.tree.invisibleRootItem()
        for index in range(root.childCount()):
            walk(root.child(index))
        return {"v": self.tree.verticalScrollBar().value(), "expanded": expanded[-300:]}

    def restore_state(self, state: dict | None) -> None:
        if not state:
            return
        self._pending_expand = set(state.get("expanded") or ())
        root = self.tree.invisibleRootItem()
        for index in range(root.childCount()):
            self._restore_expand(root.child(index))
        self.tree.verticalScrollBar().setValue(int(state.get("v") or 0))

    def _restore_expand(self, item: QTreeWidgetItem) -> None:
        path = item.data(0, ROLE_PATH)
        if path in getattr(self, "_pending_expand", set()):
            item.setExpanded(True)            # 触发懒加载，子项随后补齐
        for index in range(item.childCount()):
            child = item.child(index)
            if child.data(0, ROLE_MORE) is None:
                self._restore_expand(child)

    # ------------------------------------------------------------ 内部
    def _on_filter_changed(self, text: str) -> None:
        if not text.strip():
            self._timer.stop()
            self.show_object(self._obj)
            return
        self._timer.start()

    def _make_item(self, label: str, value: object, path: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([label, preview(value, 80), type_name(value)])
        item.setData(0, ROLE_VALUE, value)
        item.setData(0, ROLE_PATH, path)
        item.setToolTip(0, path)
        if isinstance(value, (dict, list)) and value:
            # 先只挂一个「有子节点」的箭头，真展开时再渲染
            item.setChildIndicatorPolicy(SHOW_INDICATOR)
        return item

    def _on_expanded(self, item: QTreeWidgetItem) -> None:
        if item.data(0, ROLE_LOADED) or self._loading:
            return
        value = item.data(0, ROLE_VALUE)
        if not isinstance(value, (dict, list)) or not value:
            return
        self._loading = True
        self.tree.setUpdatesEnabled(False)
        try:
            self._fill(item, value, item.data(0, ROLE_PATH) or "$")
        finally:
            self.tree.setUpdatesEnabled(True)
            self._loading = False
        item.setData(0, ROLE_LOADED, True)
        # 恢复会话时：这一节点当初是展开的，子项刚补出来，继续往下恢复
        if item.data(0, ROLE_PATH) in self._pending_expand:
            for index in range(item.childCount()):
                child = item.child(index)
                if child.data(0, ROLE_MORE) is None:
                    self._restore_expand(child)

    def _fill(self, item: QTreeWidgetItem, value: object, path: str) -> None:
        if isinstance(value, dict):
            entries = list(value.items())
            for key, sub in entries[:CHILD_LIMIT]:
                item.addChild(self._make_item(str(key), sub, path + format_key(str(key))))
        else:
            total = len(value)
            for idx in range(min(total, CHILD_LIMIT)):
                item.addChild(self._make_item(f"[{idx}]", value[idx], path + format_index(idx)))
        self._add_more(item, value, path, min(CHILD_LIMIT, len(value)))
        item.setChildIndicatorPolicy(HIDE_INDICATOR)

    def _add_more(self, parent: QTreeWidgetItem, value: object, path: str, start: int) -> None:
        """在尾部挂「还有 N 项」占位行，双击或右键可继续加载。"""
        rest = len(value) - start
        if rest <= 0:
            return
        more = QTreeWidgetItem([f"… 还有 {rest:,} 项未显示（双击加载下一批）", "", ""])
        more.setForeground(0, QColor(150, 150, 150))
        more.setFlags(Qt.ItemIsEnabled)      # 可选中、可双击，但不让改名
        more.setData(0, ROLE_MORE, start)
        more.setData(0, ROLE_VALUE, value)   # 只存引用，不复制容器
        more.setData(0, ROLE_PATH, path)
        more.setToolTip(0, "双击加载下一批；右键可一次加载全部剩余")
        parent.addChild(more)

    def load_more(self, more: QTreeWidgetItem, all_rest: bool = False) -> int:
        """把「还有 N 项」换成下一批真实子项，返回本次加载条数。"""
        value = more.data(0, ROLE_VALUE)
        parent = more.parent()
        start = more.data(0, ROLE_MORE)
        if parent is None or not isinstance(value, (dict, list)) or start is None:
            return 0
        path = more.data(0, ROLE_PATH) or "$"
        total = len(value)
        end = total if all_rest else min(total, start + CHILD_LIMIT)
        self.tree.setUpdatesEnabled(False)
        try:
            parent.removeChild(more)
            if isinstance(value, dict):
                for key, sub in itertools.islice(value.items(), start, end):
                    parent.addChild(self._make_item(str(key), sub, path + format_key(str(key))))
            else:
                for idx in range(start, end):
                    parent.addChild(self._make_item(f"[{idx}]", value[idx], path + format_index(idx)))
            self._add_more(parent, value, path, end)
        finally:
            self.tree.setUpdatesEnabled(True)
        if all_rest or end >= total:
            self.hint.setText(f"已全部加载（共 {total:,} 项）")
        else:
            self.hint.setText(f"又加载 {end - start:,} 项，还有 {total - end:,} 项")
        return end - start

    def _expand_from(self, parent: QTreeWidgetItem, level: int, depth: int) -> None:
        if level >= depth:
            return
        for idx in range(parent.childCount()):
            child = parent.child(idx)
            if child.data(0, ROLE_MORE) is not None:
                continue                     # 占位行不算一层，别白耗预算
            value = child.data(0, ROLE_VALUE)
            if isinstance(value, (dict, list)) and value:
                child.setExpanded(True)
                self._expand_from(child, level + 1, depth)

    def _on_double_click(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.data(0, ROLE_MORE) is not None:
            self.load_more(item)             # 「还有 N 项」行：双击继续加载
            return
        path = item.data(0, ROLE_PATH)
        if path:
            self.pathClicked.emit(path)

    # ------------------------------------------------------------ 右键菜单
    def _on_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        if item.data(0, ROLE_MORE) is not None:
            menu = QMenu(self)
            act_next = menu.addAction(f"加载下一批（{CHILD_LIMIT:,} 项）")
            act_all = menu.addAction("加载全部剩余")
            chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
            if chosen is act_next:
                self.load_more(item)
            elif chosen is act_all:
                self.load_more(item, all_rest=True)
            return
        path = item.data(0, ROLE_PATH) or "$"
        value = item.data(0, ROLE_VALUE)

        menu = QMenu(self)
        act_path = menu.addAction("复制路径")
        act_value = menu.addAction("复制值")
        act_json = menu.addAction("复制子树为 JSON")
        menu.addSeparator()
        act_expand = menu.addAction("展开此节点")
        act_collapse = menu.addAction("折叠此节点")
        sub = menu.addMenu("展开到第 N 层")
        sub_actions = [(sub.addAction(name), depth) for name, depth in
                       (("2 层", 2), ("3 层", 3), ("5 层", 5), ("全部", 99))]

        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_path:
            self._copy(path, f"已复制路径 {path}")
        elif chosen is act_value:
            self._copy(plain_of(value), "已复制值")
        elif chosen is act_json:
            text = json_of(value)
            self._copy(text, f"已复制子树 · {len(text):,} 字符")
        elif chosen is act_expand:
            n = self.expand_item(item, 99)
            self.hint.setText(f"展开 {n:,} 个节点")
        elif chosen is act_collapse:
            item.setExpanded(False)
        else:
            for action, depth in sub_actions:
                if chosen is action:
                    n = self.expand_item(item, depth)
                    self.hint.setText(f"展开 {n:,} 个节点")
                    break

    def _copy(self, text: str, note: str) -> None:
        QApplication.clipboard().setText(text)
        self.hint.setText(note)

    def expand_item(self, item: QTreeWidgetItem, depth: int = 99) -> int:
        """把某个节点展开到指定层数，返回实际展开的节点数（带预算上限）。"""
        budget = [EXPAND_BUDGET]
        self._expand_node(item, max(1, depth), budget)
        return EXPAND_BUDGET - budget[0]

    def _expand_node(self, item: QTreeWidgetItem, depth: int, budget: list[int]) -> None:
        if depth <= 0 or budget[0] <= 0:
            return
        item.setExpanded(True)              # 触发懒加载填充
        budget[0] -= 1
        for idx in range(item.childCount()):
            if budget[0] <= 0:
                return
            child = item.child(idx)
            if child.data(0, ROLE_MORE) is not None:
                continue
            value = child.data(0, ROLE_VALUE)
            if isinstance(value, (dict, list)) and value:
                self._expand_node(child, depth - 1, budget)


def json_of(value: object, indent: int = 2) -> str:
    """节点值 → 可读 JSON 文本（对象/数组缩进，标量原样）。"""
    try:
        return json.dumps(value, ensure_ascii=False, indent=indent)
    except (TypeError, ValueError):
        return str(value)


def plain_of(value: object) -> str:
    """标量取值原文；容器退化成紧凑 JSON。"""
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(value)
