#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 app.ico（Windows 专用，不依赖 Pillow）。

用法：
    python make_icon.py             # 生成 app.ico
    python make_icon.py out.ico     # 指定输出
    python make_icon.py --preview   # 额外导出 256px 的 PNG 便于查看

图形：蓝色渐变圆角方块 + 白色花括号 {}。
花括号用系统字体（Consolas Bold）经 GDI 渲染成灰度蒙版，比手写几何更像真正的字形；
先按 4 倍尺寸绘制再逐级面积平均缩小，边缘平滑无锯齿。
"""
from __future__ import annotations

import ctypes
import os
import struct
import sys
import zlib
from ctypes import wintypes as wt

MASTER = 256                  # 输出最大边长
SS = 4                        # 超采样倍数
N = MASTER * SS               # 绘制分辨率
SIZES = (256, 128, 64, 48, 32, 16)

TOP = (0x7F, 0xB0, 0xFF)      # 渐变起始（浅蓝）
BOTTOM = (0x2B, 0x5F, 0xC7)   # 渐变结束（深蓝）
RADIUS = 0.2                  # 圆角半径（相对边长）
GLYPH = "{}"
FONT = "Consolas"             # 缺失时回退 Segoe UI / Arial
FONT_PX = -0.74               # 字号（相对 N，负值 = 字高）


# ------------------------------------------------------------------ GDI 字形
def glyph_alpha(size: int) -> bytearray:
    """用 GDI 把 GLYPH 画到黑底位图上，返回 size×size 的灰度蒙版（0=无墨）。"""
    if not sys.platform.startswith("win"):
        raise SystemExit("make_icon.py 依赖 Windows GDI，请在 Windows 上运行")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                    ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]

    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    gdi32.SelectObject.restype = wt.HGDIOBJ
    gdi32.CreateFontW.argtypes = [ctypes.c_int] * 13 + [wt.LPCWSTR]
    gdi32.CreateFontW.restype = wt.HFONT
    gdi32.SetTextColor.argtypes = [wt.HDC, wt.DWORD]
    gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.PatBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, wt.DWORD]
    gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wt.HDC]
    user32.GetDC.argtypes = [wt.HWND]
    user32.GetDC.restype = wt.HDC
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int,
                                 ctypes.POINTER(wt.RECT), wt.UINT]

    screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(screen)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = size
    bmi.bmiHeader.biHeight = -size        # 负高度 = 自上而下
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0       # BI_RGB

    bits = ctypes.c_void_p()
    hbmp = gdi32.CreateDIBSection(dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old_bmp = gdi32.SelectObject(dc, hbmp)
    gdi32.PatBlt(dc, 0, 0, size, size, 0x00000042)   # BLACKNESS

    font = None
    for name in (FONT, "Segoe UI", "Arial"):
        font = gdi32.CreateFontW(int(size * FONT_PX), 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, name)
        if font:
            break
    old_font = gdi32.SelectObject(dc, font)
    gdi32.SetTextColor(dc, 0x00FFFFFF)
    gdi32.SetBkMode(dc, 1)                            # TRANSPARENT
    rect = wt.RECT(0, 0, size, size)
    # DT_CENTER | DT_VCENTER | DT_SINGLELINE
    user32.DrawTextW(dc, GLYPH, -1, ctypes.byref(rect), 0x00000001 | 0x00000004 | 0x00000010)

    raw = ctypes.string_at(bits, size * size * 4)
    alpha = bytearray(size * size)
    for i in range(size * size):
        # BGRX：取三分量最大值作为墨量，边缘即天然抗锯齿
        alpha[i] = max(raw[i * 4], raw[i * 4 + 1], raw[i * 4 + 2])

    gdi32.SelectObject(dc, old_font)
    gdi32.SelectObject(dc, old_bmp)
    gdi32.DeleteObject(font)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(dc)
    user32.ReleaseDC(None, screen)
    return alpha


# ------------------------------------------------------------------ 底板
def rounded_mask(size: int) -> bytearray:
    """圆角矩形覆盖度（0/1），按像素中心判定。"""
    mask = bytearray(size * size)
    r = RADIUS
    for py in range(size):
        y = (py + 0.5) / size
        row = py * size
        for px in range(size):
            x = (px + 0.5) / size
            if r <= x <= 1 - r or r <= y <= 1 - r:
                mask[row + px] = 1
                continue
            cx = r if x < r else 1 - r
            cy = r if y < r else 1 - r
            if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                mask[row + px] = 1
    return mask


# ------------------------------------------------------------------ 合成与缩放
def composite(bg: bytearray, glyph: bytearray) -> list[tuple[float, float, float, float]]:
    """合成成 (r, g, b, a) 浮点像素，alpha 归一到 0..1。"""
    pixels = []
    for py in range(N):
        y = py / N
        base = (TOP[0] + (BOTTOM[0] - TOP[0]) * y,
                TOP[1] + (BOTTOM[1] - TOP[1]) * y,
                TOP[2] + (BOTTOM[2] - TOP[2]) * y)
        row = py * N
        for px in range(N):
            idx = row + px
            g = glyph[idx] / 255.0 if bg[idx] else 0.0
            if g:
                r = base[0] + (255 - base[0]) * g
                gg = base[1] + (255 - base[1]) * g
                b = base[2] + (255 - base[2]) * g
            else:
                r, gg, b = base
            pixels.append((r, gg, b, 1.0 if bg[idx] else 0.0))
    return pixels


def downsample(pixels, size: int) -> bytes:
    """面积平均缩放到 size×size，返回 RGBA 字节（按 alpha 加权，边缘不发黑）。"""
    scale = N / size
    out = bytearray()
    for ty in range(size):
        sy0 = ty * scale
        sy1 = sy0 + scale
        iy0, iy1 = int(sy0), min(N, int(sy1 - 1e-9) + 1)
        wy = [min(sy1, i + 1) - max(sy0, i) for i in range(iy0, iy1)]
        for tx in range(size):
            sx0 = tx * scale
            sx1 = sx0 + scale
            ix0, ix1 = int(sx0), min(N, int(sx1 - 1e-9) + 1)
            wx = [min(sx1, i + 1) - max(sx0, i) for i in range(ix0, ix1)]

            a_sum = r_sum = g_sum = b_sum = 0.0
            for j, iy in enumerate(range(iy0, iy1)):
                if wy[j] <= 0:
                    continue
                row = iy * N
                for i, ix in enumerate(range(ix0, ix1)):
                    w = wx[i] * wy[j]
                    if w <= 0:
                        continue
                    pr, pg, pb, pa = pixels[row + ix]
                    if pa <= 0:
                        continue
                    a_sum += w * pa
                    r_sum += pr * w * pa
                    g_sum += pg * w * pa
                    b_sum += pb * w * pa
            total = scale * scale
            alpha = a_sum / total
            if a_sum > 0:
                r_sum /= a_sum
                g_sum /= a_sum
                b_sum /= a_sum
            out += bytes((int(r_sum + 0.5), int(g_sum + 0.5), int(b_sum + 0.5),
                          int(alpha * 255 + 0.5)))
    return bytes(out)


# ------------------------------------------------------------------ 编码
def png_bytes(rgba: bytes, size: int) -> bytes:
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)                      # filter: none
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def build_ico(path: str, preview: bool = False) -> None:
    pixels = composite(rounded_mask(N), glyph_alpha(N))
    images = []
    for size in SIZES:
        rgba = downsample(pixels, size)
        images.append((size, png_bytes(rgba, size)))
        if preview and size == 256:
            png_path = os.path.splitext(path)[0] + "_preview.png"
            with open(png_path, "wb") as fh:
                fh.write(png_bytes(rgba, size))

    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries = b""
    body = b""
    for size, data in images:
        entries += struct.pack("<BBBBHHII",
                               0 if size >= 256 else size,     # 256 记作 0
                               0 if size >= 256 else size,
                               0, 0, 1, 32, len(data), offset)
        offset += len(data)
        body += data
    with open(path, "wb") as fh:
        fh.write(header + entries + body)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = args[0] if args else "app.ico"
    build_ico(out, preview="--preview" in sys.argv)
    print(f"已生成 {out}（{', '.join(str(s) for s in SIZES)}）")
