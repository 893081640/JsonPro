# -*- coding: utf-8 -*-
"""ins 风图标草图：柔和渐变 + 圆角 + 玻璃高光 + 柔和投影，输出 512px PNG 与对照表。"""
import os
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QGuiApplication, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPolygonF)

_app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])

M = 512
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)


def blur(img: QImage, factor: int = 10) -> QImage:
    w, h = img.width(), img.height()
    small = img.scaled(max(1, w // factor), max(1, h // factor),
                       Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def body(start: str, end: str) -> QImage:
    img = QImage(M, M, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)

    shadow = QImage(M, M, QImage.Format_ARGB32_Premultiplied)
    shadow.fill(Qt.transparent)
    ps = QPainter(shadow)
    ps.setRenderHint(QPainter.Antialiasing, True)
    ps.setPen(Qt.NoPen)
    ps.setBrush(QColor(84, 96, 116, 40))
    ps.drawRoundedRect(QRectF(30, 44, 452, 452), 112, 112)
    ps.end()
    p.drawImage(0, 0, blur(blur(shadow, 9), 9))

    path = QPainterPath()
    path.addRoundedRect(QRectF(26, 26, 460, 460), 112, 112)
    grad = QLinearGradient(26, 26, 486, 500)
    grad.setColorAt(0.0, QColor(start))
    grad.setColorAt(1.0, QColor(end))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    p.drawPath(path)

    p.save()
    p.setClipPath(path)
    gloss = QLinearGradient(0, 26, 0, 330)
    gloss.setColorAt(0.0, QColor(255, 255, 255, 120))
    gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(QBrush(gloss))
    p.drawRect(QRectF(0, 0, M, M))
    p.restore()

    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 88), 2.6))
    p.drawRoundedRect(QRectF(28.6, 28.6, 454.8, 454.8), 109, 109)
    p.end()
    return img


def ink(p: QPainter, color: str, width: float, alpha: int = 255) -> None:
    c = QColor(color)
    c.setAlpha(alpha)
    pen = QPen(c)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)


def mark_brace(p: QPainter, deep: str) -> None:
    ink(p, "#FFFFFF", 36)
    left = QPainterPath()
    left.moveTo(222, 140)
    left.cubicTo(192, 140, 186, 158, 186, 196)
    left.lineTo(186, 230)
    left.cubicTo(186, 245, 173, 256, 148, 256)
    left.cubicTo(173, 256, 186, 267, 186, 282)
    left.lineTo(186, 316)
    left.cubicTo(186, 354, 192, 372, 222, 372)
    p.drawPath(left)
    right = QPainterPath()
    right.moveTo(290, 140)
    right.cubicTo(320, 140, 326, 158, 326, 196)
    right.lineTo(326, 230)
    right.cubicTo(326, 245, 339, 256, 364, 256)
    right.cubicTo(339, 256, 326, 267, 326, 282)
    right.lineTo(326, 316)
    right.cubicTo(326, 354, 320, 372, 290, 372)
    p.drawPath(right)


def mark_prism(p: QPainter, deep: str) -> None:
    tri = QPolygonF([QPointF(256, 124), QPointF(366, 378), QPointF(146, 378)])
    p.setBrush(QColor(255, 255, 255, 62))
    ink(p, "#FFFFFF", 28)
    p.drawPolygon(tri)
    ink(p, "#FFFFFF", 24)
    p.drawLine(QPointF(84, 251), QPointF(188, 251))
    ink(p, deep, 21, 245)
    for end_y in (178, 251, 324):
        p.drawLine(QPointF(326, 251), QPointF(438, end_y))


def mark_indent(p: QPainter, deep: str) -> None:
    stairs = QPainterPath()
    stairs.moveTo(146, 370)
    stairs.lineTo(146, 302)
    stairs.lineTo(230, 302)
    stairs.lineTo(230, 232)
    stairs.lineTo(314, 232)
    stairs.lineTo(314, 162)
    stairs.lineTo(398, 162)
    stairs.lineTo(398, 370)
    stairs.closeSubpath()
    p.setBrush(QColor(255, 255, 255, 255))
    ink(p, "#FFFFFF", 26)
    p.drawPath(stairs)


def mark_nest(p: QPainter, deep: str) -> None:
    p.setPen(Qt.NoPen)
    ink(p, "#FFFFFF", 26)
    p.drawRoundedRect(QRectF(122, 122, 268, 268), 74, 74)
    ink(p, deep, 24, 235)
    p.drawRoundedRect(QRectF(178, 178, 156, 156), 44, 44)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 255))
    p.drawRoundedRect(QRectF(226, 226, 60, 60), 18, 18)


def mark_tessera(p: QPainter, deep: str) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 255))
    for x, y in ((98, 98), (262, 98), (98, 262)):
        p.drawRoundedRect(QRectF(x, y, 150, 150), 44, 44)
    p.setBrush(QColor(deep))
    p.drawEllipse(QPointF(337, 337), 75, 75)


def mark_gewu(p: QPainter, deep: str) -> None:
    ink(p, "#FFFFFF", 28)
    p.drawRoundedRect(QRectF(118, 118, 276, 276), 62, 62)
    p.drawLine(QPointF(256, 118), QPointF(256, 394))
    p.drawLine(QPointF(118, 256), QPointF(394, 256))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(deep))
    p.drawRoundedRect(QRectF(272, 132, 110, 110), 26, 26)


SPECS = [
    ("brace", "Brace · 括", "雾蓝 #F2F7FC → #9EC3DE", "#F2F7FC", "#9EC3DE", "#5C86A6", mark_brace),
    ("prism", "Prism · 棱", "蜜桃 #FFF1E8 → #FFB59B", "#FFF1E8", "#FFB59B", "#C26848", mark_prism),
    ("indent", "Indent · 阶", "薄荷 #F0F8EF → #A9D8B8", "#F0F8EF", "#A9D8B8", "#5E9474", mark_indent),
    ("nest", "Nest · 叠", "藕紫 #F6F1FC → #BFAAE4", "#F6F1FC", "#BFAAE4", "#7E63AE", mark_nest),
    ("tessera", "Tessera · 拾格", "杏奶 #FFF9EC → #FFD08F", "#FFF9EC", "#FFD08F", "#C08F42", mark_tessera),
    ("gewu", "Gewu · 格物", "灰粉 #FDF2F4 → #F3B7C4", "#FDF2F4", "#F3B7C4", "#BE7189", mark_gewu),
]


ZOOM = {"brace": 1.2, "prism": 1.16, "indent": 1.16, "nest": 1.18,
        "tessera": 1.0, "gewu": 1.0}


def render(slug, start, end, deep, fn):
    img = body(start, end)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    k = ZOOM[slug]
    p.translate(256, 256)
    p.scale(k, k)
    p.translate(-256, -256)
    fn(p, deep)
    p.end()
    img.save(os.path.join(OUT, f"{slug}_512.png"), "PNG")
    img.scaled(256, 256, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(
        os.path.join(OUT, f"{slug}_256.png"), "PNG")
    for small in (16, 32, 48):
        img.scaled(small, small, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(
            os.path.join(OUT, f"{slug}_{small}.png"), "PNG")
    return img


def sheet(images):
    W, H = 1240, 1012
    canvas = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    canvas.fill(QColor("#F6F5F3"))
    p = QPainter(canvas)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    for i, (img, spec) in enumerate(zip(images, SPECS)):
        col, row = i % 3, i // 3
        x, y = 40 + col * 400, 40 + row * 480
        p.setPen(QPen(QColor("#E8E5E0"), 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(x, y, 380, 460), 22, 22)
        p.drawImage(QRectF(x + 70, y + 42, 240, 240), img)

        p.setPen(QColor("#1E1E20"))
        f = QFont("Microsoft YaHei", 15)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.drawText(QRectF(x, y + 306, 380, 34), Qt.AlignHCenter, spec[1])

        p.setPen(QColor("#8A8880"))
        f2 = QFont("Microsoft YaHei", 10)
        p.setFont(f2)
        p.drawText(QRectF(x, y + 342, 380, 28), Qt.AlignHCenter, spec[2])

        for j, s in enumerate((48, 32, 16)):
            sx = x + 148 + j * 46
            sy = y + 392
            small = img.scaled(s, s, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            p.drawImage(QPointF(sx, sy + (48 - s) / 2), small)

    p.end()
    canvas.save(os.path.join(OUT, "sheet.png"), "PNG")


def main():
    images = []
    for slug, name, desc, start, end, deep, fn in SPECS:
        images.append(render(slug, start, end, deep, fn))
    sheet(images)
    print("rendered:", ", ".join(s[0] for s in SPECS))


if __name__ == "__main__":
    main()
