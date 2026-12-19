"""Aligned CPU and temperature timelines, drawn only when the dashboard is visible."""
from __future__ import annotations

from bisect import bisect_left
from datetime import datetime
from time import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from .diagnostics import Event, GRAPH_SECONDS, Point, nearest

BLUE = "#74baff"
GREEN = "#55debd"
AMBER = "#ffc475"
PURPLE = "#bdabff"
RED = "#ff8591"
TEXT = "#ecf3fc"
MUTED = "#a1b3c8"
GRID = "#2b3a50"
PANEL = "#151f30"


def clock(at: float, seconds=True) -> str:
    return datetime.fromtimestamp(at).strftime("%H:%M:%S" if seconds else "%H:%M")


def metric(value, unit, decimals=0):
    if value is None:
        return "—"
    return f"{value:.{decimals}f}".replace(".", ",") + unit


def event_color(code: str):
    return {"plug": GREEN, "unplug": RED, "thermal": RED, "drain": RED,
            "mark": BLUE, "firmware": PURPLE, "limit": PURPLE}.get(code, AMBER)


class Timeline(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.points: list[Point] = []
        self.events: list[Event] = []
        self.focus = None
        self.span = GRAPH_SECONDS
        self.end = time()
        self._cursor = None
        self._cache = None
        self.setMouseTracking(True)
        self.setMinimumHeight(215)
        self.setAccessibleName("Графики частоты, загрузки, температуры и лимита CPU")

    def set_data(self, points, events, end, span, focus=None):
        self.span, self.end, self.focus = span, end, focus
        i = bisect_left(points, end - span, key=lambda p: p.at)
        self.points = [p for p in points[i:] if p.at <= end]
        self.events = [e for e in events if end - span <= e.at <= end]
        self._cache = None
        self.update()

    @staticmethod
    def segments(data, key):
        result = []
        last, source = None, None
        for p in data:
            field = ("cpu_c" if p.cpu_c is not None else "zone_c") if key == "temp" else key
            value = getattr(p, field)
            if value is None:
                last = None
                continue
            if last is None or p.at - last > 3.5 or source != field:
                result.append([])
            result[-1].append((p.at, value))
            last, source = p.at, field
        return result

    @property
    def plot(self):
        return QRectF(54, 12, self.width() - 102, self.height() - 69)

    def x_at(self, at):
        rect = self.plot
        return rect.right() - rect.width() * (self.end - at) / self.span

    def mouseMoveEvent(self, event):
        self._cursor = event.position().x() if self.plot.contains(event.position()) else None
        self.update()

    def leaveEvent(self, event):
        self._cursor = None
        self.update()

    def resizeEvent(self, event):
        self._cache = None
        super().resizeEvent(event)

    def _background(self, p):
        rect = self.plot
        top = rect.top()
        h = (rect.height() - 25) / 2
        bottom = top + h + 25
        cx = Qt.AlignmentFlag.AlignCenter
        for i in range(7):
            x = rect.left() + i / 6 * rect.width()
            t = self.end - self.span + i * self.span / 6
            p.setPen(QColor(GRID))
            for y in (top, bottom):
                p.drawLine(QPointF(x, y), QPointF(x, y + h))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(x - 36, rect.bottom() + 5, 72, 18), cx, clock(t, self.span <= 300))

        for y, labels, left, right in (
            (top, ["5 ГГц", "2,5", "0"], BLUE, GREEN),
            (bottom, ["110 °C", "65", "20"], AMBER, PURPLE),
        ):
            for i, label in enumerate(labels):
                cy = y + h * i / 2
                p.setPen(QColor(GRID))
                p.drawLine(QPointF(rect.left(), cy), QPointF(rect.right(), cy))
                p.setPen(QColor(left))
                p.drawText(QRectF(0, cy - 10, rect.left() - 8, 20),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
                p.setPen(QColor(right))
                p.drawText(QRectF(rect.right() + 7, cy-10, 42, 20),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{100-i*50}%")

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for ev in self.events:
            x = self.x_at(ev.at)
            color = QColor(event_color(ev.code))
            p.setBrush(color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(x, 5), 3, 3)
            color.setAlpha(125)
            p.setPen(QPen(color, 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, 10), QPointF(x, rect.bottom()))

        left, scale = rect.left(), rect.width() / self.span
        start = self.end - self.span
        for field, y, minimum, extent, color in (
            ("load", top, 0, 100, GREEN), ("mhz", top, 0, 5000, BLUE),
            ("limit", bottom, 0, 100, PURPLE), ("temp", bottom, 20, 90, AMBER),
        ):
            pen = QPen(QColor(color), 1.6 if field != "limit" else 1.3)
            if field == "limit":
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for segment in self.segments(self.points, field):
                line = QPolygonF([QPointF(left + (t-start)*scale,
                                         y + h*(1 - max(0, min(1, (v-minimum)/extent))))
                                  for t, v in segment])
                if line.size() > 1:
                    p.drawPolyline(line)
                else:
                    p.drawEllipse(line[0], 1.5, 1.5)
        if not self.points:
            p.setPen(QColor(MUTED))
            p.drawText(rect, cx, "Нет замеров за этот период" if self.focus else "Ожидание первого замера…")
        elif self.x_at(self.points[0].at) > rect.left() + 250:
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(left + 10, top + 4, 225, 20), cx,
                       "Начало записи в " + clock(self.points[0].at))

    def paintEvent(self, event):
        if self._cache is None or self._cache.devicePixelRatio() != self.devicePixelRatioF():
            scale = self.devicePixelRatioF()
            self._cache = QPixmap(self.size()*scale)
            self._cache.setDevicePixelRatio(scale)
            self._cache.fill(QColor(PANEL))
            q = QPainter(self._cache)
            q.setFont(self.font())
            self._background(q)
            q.end()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._cache)
        rect = self.plot
        selected = self.focus
        if self._cursor is not None:
            selected = self.end - (rect.right() - self._cursor) * self.span / rect.width()
        line = "Наведите курсор на график для просмотра замера. Точки сверху обозначают события."
        if selected is not None:
            x = self.x_at(selected)
            p.setPen(QColor(TEXT))
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            point = nearest(self.points, selected)
            hit = min(self.events, key=lambda e: abs(e.at - selected), default=None)
            parts = [clock(selected)]
            if hit and abs(hit.at-selected) <= max(.5, 4*self.span/rect.width()):
                parts.append(hit.label)
            if point:
                parts.extend([metric(point.mhz, " МГц"), metric(point.load, "%"),
                              ("CPU " + metric(point.cpu_c, " °C") if point.cpu_c is not None
                               else "THM0 " + metric(point.zone_c, " °C")),
                              "лимит " + metric(point.limit, "%")])
                if point.ac is not None:
                    parts.append(("сеть " if point.ac else "батарея ") + metric(point.battery, "%"))
            else:
                parts.append("нет замера")
            line = "   ·   ".join(parts)
        p.setPen(QColor(TEXT if selected is not None else MUTED))
        p.drawText(QRectF(0, self.height()-24, self.width(), 22), Qt.AlignmentFlag.AlignCenter,
                   p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, self.width()-8))
        p.end()
