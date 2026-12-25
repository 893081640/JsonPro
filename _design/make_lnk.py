# -*- coding: utf-8 -*-
"""重新生成桌面快捷方式 JsonPro.lnk（手写 Shell Link 二进制）。

为什么不用 WScript.Shell：当前环境禁用了 COM 实例化。
要点：必须有 LinkTargetIDList，只写 LinkInfo 时 ShellExecute 会报 1155。
"""
import ctypes
import os
import struct
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]      # 仓库根目录，跟着目录搬家
TARGET = str(ROOT / "JsonPro.exe")
WORKDIR = str(ROOT)
ICON = TARGET
NAME = "JsonPro"
DESC = "JsonPro"
LNK = os.path.join(os.path.expanduser("~"), "Desktop", "JsonPro.lnk")

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
shell32.ILCreateFromPathW.restype = ctypes.c_void_p
shell32.ILGetSize.argtypes = [ctypes.c_void_p]
shell32.ILGetSize.restype = wintypes.UINT
shell32.ILFree.argtypes = [ctypes.c_void_p]
shell32.ILFree.restype = None


def idlist(path):
    pidl = shell32.ILCreateFromPathW(path)
    if not pidl:
        raise OSError(f"ILCreateFromPathW 失败: {path}")
    try:
        size = shell32.ILGetSize(pidl)
        return ctypes.string_at(pidl, size)
    finally:
        shell32.ILFree(pidl)


CLSID = bytes.fromhex("0114020000000000C000000000000046")


def header(flags):
    """76 字节 ShellLinkHeader；三个 FILETIME 各 8 字节。"""
    return struct.pack(
        "<I16sII9IHHII",
        0x4C, CLSID, flags,
        0x20,                                  # FILE_ATTRIBUTE_ARCHIVE
        0, 0, 0, 0, 0, 0,                      # 创建 / 访问 / 修改时间
        0,                                     # FileSize
        0,                                     # IconIndex
        1,                                     # SW_SHOWNORMAL
        0, 0,                                  # Reserved1, Reserved2
        0, 0,                                  # Reserved3, Reserved4
    )


def linkinfo(target, workdir):
    def ansi(s):
        return s.encode("mbcs") + b"\x00"
    vol = struct.pack("<IIII", 17, 3, 0, 0x10) + b"\x00"
    base = ansi(target)
    suffix = b"\x00"
    vol_off = 28
    base_off = vol_off + len(vol)
    suffix_off = base_off + len(base)
    size = suffix_off + len(suffix)
    hdr = struct.pack("<IIIIIII", size, 28, 1, vol_off, base_off, 0, suffix_off)
    return hdr + vol + base + suffix


def stringdata(s):
    return struct.pack("<H", len(s)) + s.encode("utf-16-le")


def main():
    flags = 0x01 | 0x02 | 0x04 | 0x10 | 0x40 | 0x80  # IDList/LinkInfo/Name/WorkDir/Icon/Unicode
    il = idlist(TARGET)
    body = header(flags)
    body += struct.pack("<H", len(il)) + il
    body += linkinfo(TARGET, WORKDIR)
    body += stringdata(NAME)
    body += stringdata(WORKDIR)
    body += stringdata(ICON)
    with open(LNK, "wb") as f:
        f.write(body)
    print(f"已写入 {LNK}  ({len(body)} 字节)")
    print(f"  目标: {TARGET}")
    print(f"  起始位置: {WORKDIR}")


if __name__ == "__main__":
    main()
