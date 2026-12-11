# -*- coding: utf-8 -*-
"""生成 JsonPro 应用图标：蓝底 + 白色外角标 + 琥珀内角标 + 中心圆点。

用法：
    python make_icon_pro.py              # 生成 app.ico + 预览 PNG
    python make_icon_pro.py out.ico
"""
from __future__ import annotations

import os
import struct
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen

from make_icon import png_bytes

M = 512                 # 设计稿尺寸
SS = 4                  # 超采样
N = M * SS
SIZES = (256, 128, 64, 48, 32, 16)

BG = "#378ADD"
AMBER = "#BA7517"
WHITE = "#FFFFFF"
RADIUS = 112.0

WHITE_STROKE = 44.0
WHITE_ARM = 120.0
AMBER_STROKE = 36.0
AMBER_ARM = 43.0
DOT_R = 18.0

_app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])


def bracket(p: QPainter, cx: float, cy: float, sx: int, sy: int,
            arm: float, stroke: float, color: str) -> None:
    pen = QPen(QColor(color))
    pen.setWidthF(stroke)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPolyline([QPointF(cx + sx * arm, cy), QPointF(cx, cy), QPointF(cx, cy + sy * arm)])


def render(boost: float = 1.0) -> QImage:
    img = QImage(N, N, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(N / M, N / M)

    body = QPainterPath()
    body.addRoundedRect(QRectF(0, 0, M, M), RADIUS, RADIUS)
    p.fillPath(body, QColor(BG))

    ws, wa = WHITE_STROKE * boost, WHITE_ARM * (1 - (boost - 1) * 0.5)
    a_s, a_a = AMBER_STROKE * boost, AMBER_ARM * (1 - (boost - 1) * 0.5)
    bracket(p, 98, 98, 1, 1, wa, ws, WHITE)
    bracket(p, 414, 414, -1, -1, wa, ws, WHITE)
    bracket(p, 192, 192, 1, 1, a_a, a_s, AMBER)
    bracket(p, 314, 314, -1, -1, a_a, a_s, AMBER)

    p.setPen(Qt.NoPen)
    p.setBrush(QColor(WHITE))
    p.drawEllipse(QPointF(256, 256), DOT_R * (1 + (boost - 1) * 0.4), DOT_R * (1 + (boost - 1) * 0.4))
    p.end()
    return img


def scaled(img: QImage, size: int) -> QImage:
    out = img
    while out.width() > size * 2:
        out = out.scaled(out.width() // 2, out.height() // 2,
                         Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return out.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def rgba_bytes(img: QImage) -> bytes:
    conv = img.convertToFormat(QImage.Format_RGBA8888)
    ptr = conv.constBits()
    stride = conv.bytesPerLine()
    data = bytes(ptr)[:stride * conv.height()]
    if stride == conv.width() * 4:
        return data
    rows = [data[y * stride:y * stride + conv.width() * 4] for y in range(conv.height())]
    return b"".join(rows)


def build(path: str, preview_dir: str | None = None) -> None:
    master = render()
    bold = render(1.28)
    entries = []
    for size in SIZES:
        small = scaled(master if size > 24 else bold, size)
        entries.append((size, png_bytes(rgba_bytes(small), size)))
        if preview_dir:
            small.save(os.path.join(preview_dir, f"app_{size}.png"), "PNG")

    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = len(header) + 16 * len(entries)
    table = b""
    body = b""
    for size, data in entries:
        table += struct.pack("<BBBBHHII", 0 if size >= 256 else size,
                             0 if size >= 256 else size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        body += data
    with open(path, "wb") as fh:
        fh.write(header + table + body)
    if preview_dir:
        master.scaled(M, M, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(
            os.path.join(preview_dir, "app_512.png"), "PNG")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")
    preview = os.path.dirname(os.path.abspath(out)) if "--preview" in sys.argv or not args else None
    build(out, preview_dir=preview)
    print(f"已生成 {out}（{', '.join(str(s) for s in SIZES)}）")
