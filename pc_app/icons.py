"""Antialiased QPainter vector icons for OrcaTalk desktop widgets."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def make_pixmap(name: str, color: str = "#FFFFFF", size: int = 18) -> QPixmap:
    """Render a crisp vector icon into a transparent QPixmap."""
    scale = 2  # Supersample 2x for crisp edges across DPI settings
    px = max(12, int(size)) * scale
    pix = QPixmap(px, px)
    pix.fill(Qt.GlobalColor.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(px / 24.0, px / 24.0)

    col = QColor(color)
    pen = QPen(col, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name == "search":
        p.drawEllipse(QRectF(4, 4, 12, 12))
        p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))

    elif name == "plus":
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.drawLine(QPointF(5, 12), QPointF(19, 12))

    elif name == "send":
        path = QPainterPath()
        path.moveTo(21, 3)
        path.lineTo(14.5, 21)
        path.lineTo(11, 13)
        path.lineTo(3, 9.5)
        path.closeSubpath()
        p.setBrush(col)
        p.drawPath(path)

    elif name == "flame":
        path = QPainterPath()
        path.moveTo(12.5, 2.5)
        path.cubicTo(16.5, 6.5, 18.5, 10, 18.5, 14)
        path.cubicTo(18.5, 18, 15.6, 21, 12, 21)
        path.cubicTo(8.4, 21, 5.5, 18, 5.5, 14)
        path.cubicTo(5.5, 11.2, 7.2, 8.7, 9, 7.2)
        path.cubicTo(9, 9.5, 10.2, 10.6, 11.2, 11)
        path.cubicTo(11, 8, 11.6, 5, 12.5, 2.5)
        p.drawPath(path)

    elif name == "bolt":
        path = QPainterPath()
        path.moveTo(13.5, 2.5)
        path.lineTo(5.5, 13.5)
        path.lineTo(12, 13.5)
        path.lineTo(10.5, 21.5)
        path.lineTo(18.5, 10.5)
        path.lineTo(12, 10.5)
        path.closeSubpath()
        p.drawPath(path)

    elif name in ("bell", "bell_off"):
        path = QPainterPath()
        path.moveTo(18, 15)
        path.lineTo(18, 10)
        path.cubicTo(18, 6.7, 15.3, 4, 12, 4)
        path.cubicTo(8.7, 4, 6, 6.7, 6, 10)
        path.lineTo(6, 15)
        path.lineTo(4, 17.5)
        path.lineTo(20, 17.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawArc(QRectF(9.5, 18.5, 5, 3), 180 * 16, 180 * 16)
        if name == "bell_off":
            p.drawLine(QPointF(3.5, 3.5), QPointF(20.5, 20.5))

    elif name == "settings":
        p.drawEllipse(QRectF(9, 9, 6, 6))
        for deg in range(0, 360, 45):
            p.save()
            p.translate(12, 12)
            p.rotate(deg)
            p.drawLine(QPointF(0, -6.4), QPointF(0, -9.3))
            p.restore()

    elif name == "more":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        for cx in (5.5, 12.0, 18.5):
            p.drawEllipse(QPointF(cx, 12.0), 1.8, 1.8)

    elif name == "phone":
        p.drawRoundedRect(QRectF(6.5, 2.5, 11, 19), 2.3, 2.3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QPointF(12, 18.2), 1.1, 1.1)

    elif name == "wifi":
        p.drawArc(QRectF(3.5, 6, 17, 15), 40 * 16, 100 * 16)
        p.drawArc(QRectF(7, 10, 10, 10), 40 * 16, 100 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QPointF(12, 18.5), 1.5, 1.5)

    elif name == "globe":
        p.drawEllipse(QRectF(3.5, 3.5, 17, 17))
        p.drawEllipse(QRectF(7.8, 3.5, 8.4, 17))
        p.drawLine(QPointF(4, 12), QPointF(20, 12))

    elif name in ("star", "star_outline"):
        import math

        path = QPainterPath()
        for i in range(10):
            angle = math.radians(-90 + i * 36)
            r = 9.2 if i % 2 == 0 else 4.2
            pt = QPointF(12 + r * math.cos(angle), 12.5 + r * math.sin(angle))
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        if name == "star":
            p.setBrush(col)
        p.drawPath(path)

    elif name in ("mute", "speaker"):
        path = QPainterPath()
        path.moveTo(4, 9.5)
        path.lineTo(8, 9.5)
        path.lineTo(13, 5)
        path.lineTo(13, 19)
        path.lineTo(8, 14.5)
        path.lineTo(4, 14.5)
        path.closeSubpath()
        p.drawPath(path)
        if name == "mute":
            p.drawLine(QPointF(16.5, 9), QPointF(21, 15))
            p.drawLine(QPointF(21, 9), QPointF(16.5, 15))
        else:
            p.drawArc(QRectF(13, 8.5, 5, 7), -70 * 16, 140 * 16)
            p.drawArc(QRectF(13, 5.5, 9, 13), -65 * 16, 130 * 16)

    elif name == "stop":
        p.setBrush(col)
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 2, 2)

    elif name == "trash":
        p.drawLine(QPointF(4.5, 6.5), QPointF(19.5, 6.5))
        p.drawLine(QPointF(9.5, 4), QPointF(14.5, 4))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 13.5), 1.8, 1.8)
        p.drawLine(QPointF(10, 10.5), QPointF(10, 16.5))
        p.drawLine(QPointF(14, 10.5), QPointF(14, 16.5))

    elif name == "bookmark":
        path = QPainterPath()
        path.moveTo(6.5, 4)
        path.lineTo(17.5, 4)
        path.lineTo(17.5, 20.5)
        path.lineTo(12, 16)
        path.lineTo(6.5, 20.5)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "copy":
        p.drawRoundedRect(QRectF(8.5, 8.5, 11.5, 12), 2, 2)
        path = QPainterPath()
        path.moveTo(5.5, 15.5)
        path.lineTo(4.5, 15.5)
        path.lineTo(4.5, 4.5)
        path.lineTo(15.5, 4.5)
        path.lineTo(15.5, 6)
        p.drawPath(path)

    elif name == "users":
        p.drawEllipse(QRectF(6, 5, 5.5, 5.5))
        p.drawArc(QRectF(3.5, 13.5, 10.5, 8), 15 * 16, 150 * 16)
        p.drawEllipse(QRectF(13.5, 6, 4.5, 4.5))
        p.drawArc(QRectF(12.5, 14, 8, 7), 15 * 16, 130 * 16)

    elif name == "refresh":
        p.drawArc(QRectF(4.5, 4.5, 15, 15), 35 * 16, 285 * 16)
        p.drawLine(QPointF(16.5, 4), QPointF(19.5, 7.5))
        p.drawLine(QPointF(19.5, 7.5), QPointF(15.2, 8.8))

    elif name == "file":
        path = QPainterPath()
        path.moveTo(6, 3.5)
        path.lineTo(14.5, 3.5)
        path.lineTo(18.5, 7.5)
        path.lineTo(18.5, 20.5)
        path.lineTo(6, 20.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(14.5, 3.5), QPointF(14.5, 7.5))
        p.drawLine(QPointF(14.5, 7.5), QPointF(18.5, 7.5))

    elif name == "download":
        p.drawLine(QPointF(12, 4), QPointF(12, 15.5))
        p.drawLine(QPointF(7.5, 11.5), QPointF(12, 16))
        p.drawLine(QPointF(16.5, 11.5), QPointF(12, 16))
        p.drawLine(QPointF(5, 19.5), QPointF(19, 19.5))

    elif name == "arrow_down":
        p.drawLine(QPointF(12, 5), QPointF(12, 18))
        p.drawLine(QPointF(6.5, 13), QPointF(12, 18.5))
        p.drawLine(QPointF(17.5, 13), QPointF(12, 18.5))

    p.end()
    pix.setDevicePixelRatio(scale)
    return pix


def make_icon(name: str, color: str = "#FFFFFF", size: int = 18) -> QIcon:
    """Create a QIcon from an antialiased vector glyph."""
    return QIcon(make_pixmap(name, color=color, size=size))
