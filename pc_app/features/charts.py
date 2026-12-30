"""Small painted charts: stacked columns, a weekday-hour heatmap and ranked bars.

Same look, colours and rules as frontend/js/features/charts.js.
"""

from __future__ import annotations

import math
from typing import NamedTuple, Sequence

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QHelpEvent, QPainter, QPainterPath, QPaintEvent
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from pc_app.theme import BORDER_SUBTLE, TEXT_MAIN, TEXT_SUB

SERIES_COLORS = ("#0090AD", "#E8652A")
HEAT_COLORS = ("#F1F5F9", "#A9D6DF", "#72BAC8", "#3C9CB1", "#17748A", "#0C4554")
_GRID = "#E8EDF3"


class Point(NamedTuple):
    label: str  # tooltip title
    axis: str  # text below the column, or ""
    values: tuple[int, ...]


class Bar(NamedTuple):
    name: str
    value: int
    tip: str


def nice_step(maximum: float, ticks: int) -> int:
    """Next round axis step: 1, 2 or 5 times a power of ten."""
    raw = max(1.0, maximum / ticks)
    power = 10 ** math.floor(math.log10(raw))
    return next(int(m * power) for m in (1, 2, 5, 10) if m * power >= raw)


class _Chart(QWidget):
    """Collects the hover areas while painting and shows their text as a tooltip."""

    def __init__(self, height: int, description: str) -> None:
        super().__init__()
        self._areas: list[tuple[QRectF, str]] = []
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(description)
        self.setMouseTracking(True)

    def tip_at(self, pos: QPointF) -> str:
        return next((text for rect, text in self._areas if rect.contains(pos)), "")

    def mouseMoveEvent(self, event) -> None:
        QToolTip.showText(event.globalPosition().toPoint(), self.tip_at(event.position()), self)

    def event(self, event: QEvent) -> bool:
        if isinstance(event, QHelpEvent):
            return True  # shown on mouse move already
        return super().event(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        self._areas.clear()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        self.draw(p)
        p.end()

    def draw(self, p: QPainter) -> None:
        raise NotImplementedError


class StackedColumns(_Chart):
    def __init__(self, points: Sequence[Point], names: Sequence[str], description: str) -> None:
        super().__init__(230, description)
        self.points = points
        self.names = names

    def draw(self, p: QPainter) -> None:
        left, right, top, bottom = 46.0, 6.0, 28.0, 24.0
        plot_w = self.width() - left - right
        plot_h = self.height() - top - bottom
        x = 0.0
        for name, color in zip(self.names, SERIES_COLORS):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, 3, 10, 10), 3, 3)
            p.setPen(QColor(TEXT_SUB))
            p.drawText(QPointF(x + 15, 12), name)
            x += 15 + p.fontMetrics().horizontalAdvance(name) + 14

        peak = max([sum(pt.values) for pt in self.points] + [1])
        step = nice_step(peak, 4)
        maximum = step * math.ceil(peak / step)

        def y_of(value: float) -> float:
            return top + plot_h - value / maximum * plot_h

        for value in range(0, maximum + 1, step):
            y = round(y_of(value)) + 0.5
            p.setPen(QColor(_GRID if value else BORDER_SUBTLE))
            p.drawLine(QPointF(left, y), QPointF(self.width() - right, y))
            p.setPen(QColor(TEXT_SUB))
            p.drawText(
                QRectF(0, y - 8, left - 7, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{value:,}",
            )

        band = plot_w / max(1, len(self.points))
        width = min(24.0, max(1.5, band - 2))
        for i, point in enumerate(self.points):
            x = left + band * i + (band - width) / 2
            top_part = max((k for k, v in enumerate(point.values) if v), default=-1)
            base = 0
            p.setPen(Qt.PenStyle.NoPen)
            for k, value in enumerate(point.values):
                if not value:
                    continue
                start, end = y_of(base), y_of(base + value)
                gap = 2 if base and start - end > 3 else 0  # surface gap between touching parts
                self._column(p, x, end, width, max(0.5, start - end - gap), k == top_part, SERIES_COLORS[k])
                base += value
            counts = " / ".join(f"{n} {v:,}" for n, v in zip(self.names, point.values))
            self._areas.append((QRectF(left + band * i, top, band, plot_h), f"{point.label}\n{counts}"))
            if point.axis:
                w = p.fontMetrics().horizontalAdvance(point.axis)
                at = min(max(left, left + band * (i + 0.5) - w / 2), self.width() - right - w)
                p.setPen(QColor(TEXT_SUB))
                p.drawText(QPointF(at, self.height() - 7), point.axis)

    @staticmethod
    def _column(p: QPainter, x: float, y: float, w: float, h: float, rounded: bool, color: str) -> None:
        r = min(4.0, w / 2, h) if rounded else 0.0
        path = QPainterPath(QPointF(x, y + h))
        path.lineTo(x, y + r)
        path.quadTo(x, y, x + r, y)
        path.lineTo(x + w - r, y)
        path.quadTo(x + w, y, x + w, y + r)
        path.lineTo(x + w, y + h)
        path.closeSubpath()
        p.fillPath(path, QColor(color))


class HeatMap(_Chart):
    def __init__(self, rows: Sequence[Sequence[int]], days: Sequence[str], description: str) -> None:
        super().__init__(7 * 22 + 46, description)
        self.rows = rows
        self.days = days

    def draw(self, p: QPainter) -> None:
        left, cell_h = 24.0, 20.0
        cell_w = (self.width() - left) / 24
        peak = max([v for row in self.rows for v in row] + [1])

        def cell(rect: QRectF, level: int) -> None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(HEAT_COLORS[level]))
            p.drawRoundedRect(rect, 3, 3)

        for d, row in enumerate(self.rows):
            y = d * (cell_h + 2)
            p.setPen(QColor(TEXT_SUB))
            p.drawText(QRectF(0, y, left, cell_h), Qt.AlignmentFlag.AlignVCenter, self.days[d])
            for hour, value in enumerate(row):
                rect = QRectF(left + hour * cell_w, y, cell_w, cell_h)
                cell(rect.adjusted(0, 0, -2, 0), min(5, math.ceil(value / peak * 5)))
                self._areas.append((rect, f"{self.days[d]}曜 {hour}時台\n{value:,} 吹き出し"))
        y = 7 * (cell_h + 2)
        p.setPen(QColor(TEXT_SUB))
        for hour in range(0, 24, 6):
            p.drawText(QPointF(left + hour * cell_w, y + 12), f"{hour}時")
        y += 24
        p.drawText(QPointF(0, y + 11), "少ない")
        x = p.fontMetrics().horizontalAdvance("少ない") + 6.0
        for level in range(6):
            cell(QRectF(x, y, 14, 12), level)
            x += 16
        p.setPen(QColor(TEXT_SUB))
        p.drawText(QPointF(x + 4, y + 11), f"多い（最大 {peak:,}）")


class RankedBars(_Chart):
    _ROW = 30

    def __init__(self, bars: Sequence[Bar], description: str) -> None:
        super().__init__(self._ROW * len(bars), description)
        self.bars = bars

    def draw(self, p: QPainter) -> None:
        name_w, value_w = 130.0, 56.0
        track = self.width() - name_w - value_w
        peak = max([b.value for b in self.bars] + [1])
        for i, bar in enumerate(self.bars):
            y = i * self._ROW
            middle = Qt.AlignmentFlag.AlignVCenter
            p.setPen(QColor(TEXT_MAIN))
            name = p.fontMetrics().elidedText(bar.name, Qt.TextElideMode.ElideRight, int(name_w - 12))
            p.drawText(QRectF(0, y, name_w, self._ROW), middle, name)
            p.drawText(
                QRectF(self.width() - value_w, y, value_w, self._ROW),
                middle | Qt.AlignmentFlag.AlignRight,
                f"{bar.value:,}",
            )
            w = max(2.0, bar.value / peak * track)
            r = min(4.0, w / 2)
            top = y + (self._ROW - 12) / 2
            path = QPainterPath(QPointF(name_w, top))
            path.lineTo(name_w + w - r, top)
            path.quadTo(name_w + w, top, name_w + w, top + r)
            path.lineTo(name_w + w, top + 12 - r)
            path.quadTo(name_w + w, top + 12, name_w + w - r, top + 12)
            path.lineTo(name_w, top + 12)
            path.closeSubpath()
            p.fillPath(path, QColor(SERIES_COLORS[1]))
            self._areas.append((QRectF(0, y, self.width(), self._ROW), bar.tip))
