# -*- coding: utf-8 -*-
"""
.json 文件关联（仅当前用户，不需要管理员权限）
================================================
两件事：
1. 把 `.json` 的默认打开方式指到 JsonPro（HKCU\\Software\\Classes\\.json）；
2. 给 .json 文件的右键菜单加一项「用 JsonPro 打开」。

改动都在 HKCU 下，卸载/取消时逐项删掉并把原来的 `.json` 默认值还回去。
原来没有默认值（或原本就指向别的程序）会先备份到设置目录的 assoc_backup.json，
取消关联时按备份恢复——卸载程序不会把用户别的编辑器顶掉。
"""
from __future__ import annotations

import json
import os
import sys

PROG_ID = "JsonPro.json"
_CONTEXT_KEY = r"Software\Classes\SystemFileAssociations\.json\shell\JsonPro"


def _winreg():
    if sys.platform != "win32":
        raise RuntimeError("文件关联只支持 Windows")
    import winreg
    return winreg


def _backup_path() -> str:
    from json_beautifier import SETTINGS_DIR
    return os.path.join(SETTINGS_DIR, "assoc_backup.json")


def open_command() -> str:
    """资源管理器双击文件时执行的命令。"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"'
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "json_beautifier_fluent.py")
    exe = sys.executable
    # 开发态用 pythonw 避免弹黑框；没有就退回 python
    pythonw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pythonw):
        exe = pythonw
    return f'"{exe}" "{script}" "%1"'


def _read_current_default() -> tuple[str | None, bool]:
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.json") as key:
            value, _kind = winreg.QueryValueEx(key, "")
            return str(value), True
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, False


def is_associated() -> bool:
    if sys.platform != "win32":
        return False
    current, exists = _read_current_default()
    return exists and current == PROG_ID


def register() -> str:
    """设为默认打开 .json；返回给用户看的结果说明。"""
    winreg = _winreg()
    current, exists = _read_current_default()
    backup = _backup_path()
    if not os.path.exists(backup):
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        with open(backup, "w", encoding="utf-8") as f:
            json.dump({"existed": exists, "value": current}, f)

    command = open_command()
    prog_root = rf"Software\Classes\{PROG_ID}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, prog_root) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "JSON 文档")
        winreg.SetValueEx(key, "FriendlyTypeName", 0, winreg.REG_SZ, "JSON 文档")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, prog_root + r"\DefaultIcon") as key:
        icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")
        if getattr(sys, "frozen", False):
            icon = sys.executable
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f"{icon},0")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, prog_root + r"\shell\open\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.json") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, PROG_ID)

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _CONTEXT_KEY) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "用 JsonPro 打开")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _CONTEXT_KEY + r"\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    return "已设为 .json 的默认打开程序"


def unregister() -> str:
    winreg = _winreg()
    for path in (rf"Software\Classes\{PROG_ID}", _CONTEXT_KEY):
        _delete_tree(winreg, path)
    backup_file = _backup_path()
    restored = "已取消关联"
    try:
        with open(backup_file, encoding="utf-8") as f:
            backup = json.load(f)
        prev = backup.get("value")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.json") as key:
            current, exists = _read_current_default()
            if exists and current == PROG_ID:
                if backup.get("existed") and prev and prev != PROG_ID:
                    winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(prev))
                    restored = f"已取消关联，.json 恢复为原来的打开方式（{prev}）"
                else:
                    try:
                        winreg.DeleteValue(key, "")
                    except FileNotFoundError:
                        pass
        os.remove(backup_file)
    except FileNotFoundError:
        current, exists = _read_current_default()
        if exists and current == PROG_ID:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.json", 0,
                                    winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, "")
            except OSError:
                pass
    except OSError:
        pass
    return restored


def _delete_tree(winreg, path: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    child = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(winreg, path + "\\" + child)
    except FileNotFoundError:
        return
    except OSError:
        return
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except OSError:
        pass
