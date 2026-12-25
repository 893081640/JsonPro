# -*- coding: utf-8 -*-
"""
界面语言（中文 / English）
================================================
不引入 gettext / Qt Linguist：界面里的静态文案本来就是中文写死的，
这里维护一张「中文 → 英文」的对照表，显示时按控件遍历替换文字
（按钮、标签、菜单项、工具提示、占位符、下拉选项、窗口标题）。

· 找不到对照的文案原样保留中文——英文模式是尽力而为，不会出现空按钮；
· 运行中切换语言（设置中心）时按反向表把已翻译的控件换回中文；
· 动态生成的状态栏 / toast 文案不在这张表里（保持中文），下一轮再逐步迁移。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit,
                               QPlainTextEdit, QTextEdit, QWidget)

LANG = "zh"

ZH_EN: dict[str, str] = {
    # ---------------- 工具栏 / 菜单
    "美化": "Format",
    "修复": "Repair",
    "打开": "Open",
    "更多": "More",
    "加工": "Process",
    "粘贴": "Paste",
    "压缩成单行": "Minify",
    "按主键去重": "Dedup",
    "对比两份 JSON": "Compare JSON",
    "Schema 校验": "Schema Check",
    "转为 YAML": "To YAML",
    "转为 XML": "To XML",
    "从 CSV 导入": "Import CSV",
    "生成模型代码": "Generate Models",
    "从数据生成 Schema": "Infer Schema",
    "批量处理": "Batch Process",
    "选项": "Options",
    "扁平化（嵌套 → 点号路径）": "Flatten (nested → dotted keys)",
    "展开（点号路径 → 嵌套）": "Unflatten (dotted keys → nested)",
    "数据脱敏…": "Mask data…",
    "生成 Mock 数据…": "Generate mock data…",
    "解析编码文本…": "Decode text…",
    "应用 JSON Patch…": "Apply JSON Patch…",
    "导出 XLSX…": "Export XLSX…",
    "从 YAML 导入…": "Import YAML…",
    "从 XML 导入…": "Import XML…",
    # ---------------- 查找
    "在结果中查找": "Find in output",
    "区分大小写": "Case sensitive",
    "全词匹配": "Whole word",
    "正则表达式": "Regular expression",
    "范围：结果": "Scope: output",
    "范围：输入": "Scope: input",
    "范围：两者": "Scope: both",
    "最近查找": "Recent searches",
    "清空查找记录": "Clear search history",
    "（还没有查找记录）": "(no recent searches)",
    "查找": "Find",
    "替换为": "Replace with",
    "预演": "Preview",
    "全部替换": "Replace all",
    "查找与替换": "Find & Replace",
    "正则": "Regex",
    "输入查找内容后点「预演」": "Type a search term, then click Preview",
    "这里会列出前几条替换效果": "Replacement preview appears here",
    # ---------------- 主题 / 配色
    "深色": "Dark",
    "浅色": "Light",
    "跟随系统": "Follow system",
    "跟随明暗": "Match theme",
    # ---------------- 查询栏
    "查询": "Query",
    "带路径": "With paths",
    "仅保留命中": "Keep matches",
    "表格": "Table",
    # ---------------- 选项面板
    "缩进": "Indent",
    "2 空格": "2 spaces",
    "4 空格": "4 spaces",
    "8 空格": "8 spaces",
    "Tab": "Tab",
    "键排序": "Sort keys",
    "自动修复": "Auto repair",
    "语法高亮": "Syntax highlight",
    "隐藏空值": "Hide empty",
    "粘贴即美化": "Format on paste",
    "收起选项": "Collapse",
    "选择字段": "Pick fields",
    "导出 CSV": "Export CSV",
    "去重主键": "Dedup keys",
    "保留": "Keep",
    "保留首条": "Keep first",
    "保留末条": "Keep last",
    "保存编码": "Save encoding",
    "重开编码": "Reopen encoding",
    "重开": "Reopen",
    "修改选项后重新点「美化」生效": "Changes apply on the next Format",
    "UTF-8 带 BOM": "UTF-8 with BOM",
    "自动识别": "Auto detect",
    # ---------------- 空状态
    "把 JSON 放进来": "Drop your JSON here",
    "拖入文件、粘贴文本，或从最近打开的文件继续":
        "Drag files in, paste text, or continue from a recent file",
    "打开文件": "Open file",
    "载入示例": "Load sample",
    "最近打开": "Recent",
    # ---------------- 命令面板 / 分类
    "命令面板": "Command palette",
    "输入动作名，例如「YAML」「批量」「折叠」": "Type an action, e.g. YAML, batch, fold",
    "↑↓ 选择 · 回车执行 · Esc 关闭": "↑↓ select · Enter run · Esc close",
    "编辑": "Edit",
    "文件": "File",
    "标签": "Tabs",
    "导航": "Navigate",
    "视图": "View",
    "工具": "Tools",
    "转换": "Convert",
    "帮助": "Help",
    # ---------------- 状态栏指标
    "记录": "Records",
    "字段": "Fields",
    "重复": "Duplicates",
    "体积": "Size",
    "耗时": "Elapsed",
    "等待输入 · 支持拖入文件": "Waiting for input · drop files here",
    # ---------------- 通用按钮
    "确定": "OK",
    "取消": "Cancel",
    "关闭": "Close",
    "完成": "Done",
    "复制": "Copy",
    "复制结果": "Copy result",
    "复制报告": "Copy report",
    "复制代码": "Copy code",
    "已复制": "Copied",
    "全选": "Select all",
    "清空": "Clear",
    "保存": "Save",
    "是": "Yes",
    "否": "No",
    # ---------------- 关于
    "复制版本信息": "Copy version info",
    "检查更新": "Check for updates",
    "打开发布页": "Open release page",
    "离线 JSON 工具 · 解析、美化、查询都在本机完成，不联网、不上传":
        "Offline JSON tool · parsing, formatting and queries stay on this machine",
    "离线可用；点「检查更新」才会访问 GitHub":
        "Fully offline; GitHub is contacted only when you click Check for updates",
    # ---------------- 数据加工对话框
    "数据脱敏": "Mask data",
    "脱敏并替换输入": "Mask & replace input",
    "手机号": "Phone",
    "身份证号": "ID card",
    "银行卡号": "Bank card",
    "邮箱": "Email",
    "姓名也遮": "Mask names too",
    "按内容找：不管字段叫什么，长得像手机号 / 身份证 / 银行卡 / 邮箱的片段都会遮住":
        "By content: phone / ID card / bank card / e-mail patterns are masked regardless of key names",
    "按字段名整值遮盖（password / token / mobile / 身份证…）":
        "Mask whole values by key name (password / token / mobile / idcard…)",
    "生成 Mock 数据": "Generate mock data",
    "生成条数": "Count",
    "随机种子": "Seed",
    "留空 = 每次都不一样": "Empty = different every time",
    "生成并打开新标签": "Generate in new tab",
    "点「预览」先看看，满意后点「生成并打开新标签」":
        "Click Preview first, then Generate in new tab when happy",
    "解析编码文本": "Decode text",
    "在新标签打开": "Open in new tab",
    "粘贴 JWT / Base64 / 带参数的 URL，自动识别并解码（不联网、不验签）":
        "Paste a JWT / Base64 string / URL with query — auto-detected and decoded locally",
    "应用 JSON Patch": "Apply JSON Patch",
    "应用并替换输入": "Apply & replace input",
    "从剪贴板粘贴": "Paste from clipboard",
    # ---------------- 设置中心
    "设置中心": "Settings",
    "外观": "Appearance",
    "主题": "Theme",
    "编辑器配色": "Editor scheme",
    "字号": "Font size",
    "缩进参考线": "Indent guides",
    "编辑器": "Editor",
    "键名 / 字面量自动补全": "Key / literal autocomplete",
    "界面语言": "Language",
    "快捷键（双击一行修改）": "Shortcuts (double-click a row to edit)",
    "动作": "Action",
    "快捷键": "Shortcut",
    "修改按键…": "Change key…",
    "恢复默认": "Reset defaults",
    "系统集成": "System integration",
    "设为默认打开 .json": "Set as default for .json",
    "取消 .json 关联": "Remove .json association",
    "点进下面的输入框，直接按下想要的组合键（如 Ctrl+Shift+K）":
        "Click the field and press the key combo you want (e.g. Ctrl+Shift+K)",
    # ---------------- 其它对话框
    "语言": "Language",
    "根类名": "Root name",
    "包名（可选）": "Package (optional)",
    "命名空间（可选）": "Namespace (optional)",
    "（此语言不用填）": "(not used for this language)",
    "标题": "Title",
    "选择 Schema": "Choose schema",
    "重新校验": "Recheck",
    "从数据推断": "Infer from data",
    "尚未选择 schema 文件": "No schema file selected",
    "选一个 .schema.json 开始校验": "Pick a .schema.json to start checking",
    "数组对齐主键": "Array align key",
    "开始对比": "Compare",
    "互换左右": "Swap sides",
    "文本模式": "Text mode",
    "导出报告": "Export report",
    "导出 Patch": "Export Patch",
    "只看": "Show",
    "全部变更": "All changes",
    "两份都填上后点「开始对比」": "Fill both sides and click Compare",
    "文本": "Text",
    "树形": "Tree",
    "跳到指定行": "Go to line",
    # ---------------- 标签右键菜单
    "关闭其他标签": "Close other tabs",
    "关闭全部标签": "Close all tabs",
    "复制路径": "Copy path",
    "打开所在文件夹": "Open containing folder",
}

EN_ZH: dict[str, str] = {en: zh for zh, en in ZH_EN.items()}


def set_language(lang: str) -> None:
    global LANG
    LANG = "en" if str(lang).lower().startswith("en") else "zh"


def tr_text(text: str) -> str:
    if not text:
        return text
    if LANG == "en":
        return ZH_EN.get(text, text)
    return EN_ZH.get(text, text)


def _translate_text(obj, getter, setter) -> None:
    try:
        current = getter()
    except Exception:  # noqa: BLE001
        return
    if not current:
        return
    target = ZH_EN.get(current) if LANG == "en" else EN_ZH.get(current)
    if target and target != current:
        try:
            setter(target)
        except Exception:  # noqa: BLE001
            pass


def translate_tree(root: QObject, lang: str | None = None) -> None:
    """遍历 root 及其子对象，把能对照上的中文 / 英文文案换掉。"""
    if root is None:
        return
    if lang is not None:
        set_language(lang)
    try:
        if root.property("_i18n_lang") == LANG:
            return
    except Exception:  # noqa: BLE001
        pass
    objects: list[QObject] = [root]
    try:
        objects += root.findChildren(QObject)
    except Exception:  # noqa: BLE001
        pass
    for obj in objects:
        try:
            if obj.property("_i18n_lang") == LANG:
                continue
            obj.setProperty("_i18n_lang", LANG)
        except Exception:  # noqa: BLE001
            pass
        if isinstance(obj, QAction):
            _translate_text(obj, obj.text, obj.setText)
            _translate_text(obj, obj.toolTip, obj.setToolTip)
            continue
        if isinstance(obj, QComboBox):
            try:
                for i in range(obj.count()):
                    text = obj.itemText(i)
                    target = ZH_EN.get(text) if LANG == "en" else EN_ZH.get(text)
                    if target and target != text:
                        obj.setItemText(i, target)
            except Exception:  # noqa: BLE001
                pass
        if isinstance(obj, QGroupBox):
            _translate_text(obj, obj.title, obj.setTitle)
        elif isinstance(obj, (QLabel, QAbstractButton)):
            _translate_text(obj, obj.text, obj.setText)
        if isinstance(obj, QWidget):
            if obj.isWindow():
                _translate_text(obj, obj.windowTitle, obj.setWindowTitle)
            _translate_text(obj, obj.toolTip, obj.setToolTip)
        if isinstance(obj, (QLineEdit, QPlainTextEdit, QTextEdit)):
            _translate_text(obj, obj.placeholderText, obj.setPlaceholderText)


def retranslate_tree(root: QObject, lang: str) -> None:
    """运行中切换语言：无视标记，整棵树重新对照一遍（英文 → 中文走反向表）。"""
    set_language(lang)
    if root is not None:
        try:
            root.setProperty("_i18n_lang", "")
        except Exception:  # noqa: BLE001
            pass
        for child in root.findChildren(QObject):
            try:
                child.setProperty("_i18n_lang", "")
            except Exception:  # noqa: BLE001
                pass
    translate_tree(root, lang)


class _LanguageFilter(QObject):
    """任何窗口 / 菜单第一次显示时顺手翻译一遍——新开的对话框不用逐个改。"""

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.Show and isinstance(obj, QWidget) and LANG == "en":
            try:
                translate_tree(obj, LANG)
            except Exception:  # noqa: BLE001
                pass
        return False


_FILTER: _LanguageFilter | None = None


def install_filter(app: QObject) -> None:
    global _FILTER
    if _FILTER is not None or app is None:
        return
    _FILTER = _LanguageFilter(app)
    app.installEventFilter(_FILTER)
