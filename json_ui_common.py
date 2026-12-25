# -*- coding: utf-8 -*-
"""界面公共定义：深浅配色、编辑器配色方案、快捷键表、配置路径、Mica 判断。

不依赖主窗口与编辑器控件，json_editor.py / json_dialogs.py / json_beautifier_fluent.py
都从这里取，避免循环导入。
"""
from __future__ import annotations

import contextlib
import io
import os
import sys

from PySide6.QtGui import QColor

# 这个包导入时会往 stdout 打一条升级广告，收走它；之后所有 print 照常
with contextlib.redirect_stdout(io.StringIO()):
    import qfluentwidgets as qf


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


# 可选编辑器配色：只覆盖语法着色（键 / 字符串 / 数字 / 字面量 / 标点），
# 背景仍用卡片透出来的底色，深浅主题各自有一套，保证对比度。
SCHEME_LABELS = {
    "default": "跟随明暗",
    "github": "GitHub",
    "vscode": "VS Code Dark+",
    "monokai": "Monokai",
    "solarized": "Solarized",
}
SCHEMES = {
    "github": {
        "light": {"key": "#0550ae", "str": "#0a3069", "num": "#0550ae", "lit": "#cf222e", "punct": "#57606a"},
        "dark": {"key": "#79c0ff", "str": "#a5d6ff", "num": "#79c0ff", "lit": "#ff7b72", "punct": "#c9d1d9"},
    },
    "vscode": {
        "light": {"key": "#0451a5", "str": "#a31515", "num": "#098658", "lit": "#0000ff", "punct": "#383838"},
        "dark": {"key": "#9cdcfe", "str": "#ce9178", "num": "#b5cea8", "lit": "#569cd6", "punct": "#d4d4d4"},
    },
    "monokai": {
        "light": {"key": "#0077aa", "str": "#c41a16", "num": "#8f3fbf", "lit": "#005cc5", "punct": "#3b3b3b"},
        "dark": {"key": "#f92672", "str": "#e6db74", "num": "#ae81ff", "lit": "#66d9ef", "punct": "#f8f8f2"},
    },
    "solarized": {
        "light": {"key": "#268bd2", "str": "#2aa198", "num": "#d33682", "lit": "#859900", "punct": "#586e75"},
        "dark": {"key": "#268bd2", "str": "#2aa198", "num": "#d33682", "lit": "#b58900", "punct": "#93a1a1"},
    },
}
_CURRENT_SCHEME = "default"


def set_color_scheme(name: str) -> None:
    global _CURRENT_SCHEME
    _CURRENT_SCHEME = name if name in SCHEME_LABELS else "default"


def current_color_scheme() -> str:
    """当前生效的配色键（default / github / vscode / monokai / solarized）。"""
    return _CURRENT_SCHEME


def palette() -> dict:
    base = dict(DARK if qf.isDarkTheme() else LIGHT)
    overlay = SCHEMES.get(_CURRENT_SCHEME, {}).get("dark" if qf.isDarkTheme() else "light")
    if overlay:
        base.update(overlay)
    return base


# 可改键位的动作：(内部 id, 显示名, 默认键位)；空字符串表示默认不绑定
SHORTCUT_DEFS = [
    ("format", "美化 / 格式化", "Ctrl+Return"),
    ("repair", "诊断修复", "Ctrl+R"),
    ("open", "打开文件", "Ctrl+O"),
    ("save", "另存为 JSON", "Ctrl+S"),
    ("find", "查找（有选中文本时自动填入）", "Ctrl+F"),
    ("new_tab", "新建标签", "Ctrl+T"),
    ("close_tab", "关闭标签", "Ctrl+W"),
    ("palette", "命令面板", "Ctrl+K"),
    ("goto", "跳到指定行", "Ctrl+G"),
    ("replace", "查找与替换", "Ctrl+H"),
    ("folds", "折叠 / 展开全部", "Ctrl+B"),
    ("find_next", "下一个命中", "F3"),
    ("find_prev", "上一个命中", "Shift+F3"),
    ("settings", "设置中心", "Ctrl+,"),
]


def app_base_dir() -> str:
    """程序所在目录：打包后是 exe 目录，源码运行时是本文件目录。"""
    frozen = bool(getattr(sys, "frozen", False))
    return os.path.dirname(sys.executable if frozen else os.path.abspath(__file__))


def portable_mode() -> bool:
    """程序同目录放一个空的 portable.flag 即启用便携模式。"""
    return os.path.exists(os.path.join(app_base_dir(), "portable.flag"))


def settings_path() -> str:
    """配置文件位置：便携模式下在程序旁，否则在 %APPDATA%\\JsonBeautifier。"""
    if portable_mode():
        return os.path.join(app_base_dir(), "JsonPro.ini")
    return os.path.join(os.environ.get("APPDATA", "."), "JsonBeautifier", "fluent.ini")


def data_dir(default: str) -> str:
    """会话 / 崩溃日志等数据目录：便携模式下用程序目录，否则用传入的默认目录。"""
    return app_base_dir() if portable_mode() else default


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

