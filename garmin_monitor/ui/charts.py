"""用 QPainter 画的图表。鼠标悬停或用左右方向键都能查看每个点的数值。"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..i18n import date_text, month_name, weekday_name, tr
from . import theme


@dataclass(frozen=True)
class Tip:
    title: str
    rows: list[tuple[str, str, QColor | None]]  # 数值、名称、颜色


def text_width(texts, size: int = 11, bold: bool = False) -> int:
    """最长一条文字的宽度。各种语言长短不同，图表左边要按它留空。"""
    metrics = QFontMetricsF(theme.font(size, bold=bold))
    return math.ceil(max((metrics.horizontalAdvance(t) for t in texts), default=0))


def nice_ticks(low: float, high: float, count: int = 4) -> list[float]:
    span = max(high - low, 1e-9)
    raw = span / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    first = math.floor(low / step + 1e-9)
    last = math.ceil(high / step - 1e-9)
    return [i * step for i in range(first, last + 1)]


class Chart(QWidget):
    """横轴是等距的格子（日期）或 0–1 的位置（时刻），子类负责画数据。"""

    LEFT, RIGHT, TOP, BOTTOM = 40, 14, 10, 24
    hovered = Signal(object)  # 序号或 None

    def __init__(self, name: str, height: int = 150) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.ticks: list[float] = [0, 1]
        self.x_labels: list[tuple[float, str]] = []
        self.y_text: Callable[[float], str] = lambda v: f"{v:g}"
        self.reference: tuple[float, str] | None = None  # 数值、名称
        self.empty_text = tr("没有数据")
        self.hover: int | None = None
        self.mouse_x: float | None = None
        self.mouse_y = 0.0

    def sizeHint(self) -> QSize:
        return QSize(420, self.minimumHeight())

    # ---- 子类实现 ----
    def count(self) -> int:
        return 0

    def x_at(self, index: int) -> float:
        raise NotImplementedError

    def has_value(self, index: int) -> bool:
        raise NotImplementedError

    def tip(self, index: int) -> Tip:
        raise NotImplementedError

    def draw(self, p: QPainter, t: theme.Theme) -> None:
        raise NotImplementedError

    # ---- 坐标 ----
    @property
    def right(self) -> float:
        """有参考线时，右边留出写名称和数值的位置，不压在曲线上。"""
        if not self.reference:
            return self.RIGHT
        return QFontMetricsF(theme.font(11)).horizontalAdvance(self.reference_text()) + 16

    def reference_text(self) -> str:
        value, name = self.reference
        return f"{name} {self.value_text(value)}" if isinstance(self, LineChart) else f"{name} {value:.0f}"

    @property
    def plot(self) -> QRectF:
        return QRectF(self.LEFT, self.TOP, self.width() - self.LEFT - self.right,
                      self.height() - self.TOP - self.BOTTOM)

    def y_at(self, value: float) -> float:
        low, high = self.ticks[0], self.ticks[-1]
        return self.plot.bottom() - (value - low) / (high - low) * self.plot.height()

    # ---- 绘制 ----
    def paintEvent(self, _event) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(theme.font(11))
        plot = self.plot
        if not any(self.has_value(i) for i in range(self.count())):
            p.setPen(t.color("ink2"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        for tick in self.ticks:
            y = round(self.y_at(tick)) + 0.5
            p.setPen(QPen(t.color("axis" if tick == self.ticks[0] else "grid"), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(t.color("ink2"))
            p.drawText(QRectF(0, y - 9, self.LEFT - 8, 18),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self.y_text(tick))
        for x, text in self.x_labels:
            width = QFontMetricsF(p.font()).horizontalAdvance(text)
            left = min(max(x * plot.width() + plot.left() - width / 2, 0), self.width() - width - 2)
            p.drawText(QPointF(left, plot.bottom() + 17), text)
        if self.hover is not None and self.hover < self.count():
            x = self.x_at(self.hover)
            p.setPen(QPen(t.color("axis"), 1))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        if self.reference:
            self._draw_reference(p, t)
        self.draw(p, t)
        if self.hasFocus():
            p.setPen(QPen(t.color("series"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        if self.hover is not None and self.hover < self.count():
            self._draw_tip(p, t)

    def _draw_reference(self, p: QPainter, t: theme.Theme) -> None:
        y, plot = self.y_at(self.reference[0]), self.plot
        pen = QPen(t.color("ink2"), 1.5)
        pen.setDashPattern([4, 2.7])
        p.setPen(pen)
        p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        box = QRectF(plot.right() + 10, y - 9, self.right - 10, 18)
        p.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.reference_text())

    def _draw_tip(self, p: QPainter, t: theme.Theme) -> None:
        tip = self.tip(self.hover)
        small, strong = theme.font(11), theme.font(12, bold=True)
        fs, fb = QFontMetricsF(small), QFontMetricsF(strong)
        value_width = max((fb.horizontalAdvance(v) for v, _, _ in tip.rows), default=0)
        key = 16 if any(c for *_, c in tip.rows) else 0
        width = max([fs.horizontalAdvance(tip.title)]
                    + [key + value_width + 8 + fs.horizontalAdvance(n) for _, n, _ in tip.rows]) + 20
        height = 22 + 18 * len(tip.rows) + 6
        x = self.x_at(self.hover) + 12
        if x + width > self.width() - 2:
            x -= width + 24
        box = QRectF(max(2, x), min(self.TOP + 2, max(1, self.height() - height - 2)), width, height)
        p.setPen(QPen(t.color("axis"), 1))
        p.setBrush(t.color("surface"))
        p.drawRoundedRect(box, 6, 6)
        p.setFont(small)
        p.setPen(t.color("ink2"))
        p.drawText(QPointF(box.left() + 10, box.top() + 16), tip.title)
        for i, (value, name, color) in enumerate(tip.rows):
            base = box.top() + 36 + 18 * i
            left = box.left() + 10
            if color:
                p.setPen(QPen(color, 3, c=Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(left + 1, base - 4), QPointF(left + 9, base - 4))
            p.setFont(strong)
            p.setPen(t.color("ink"))
            p.drawText(QPointF(left + key, base), value)
            p.setFont(small)
            p.setPen(t.color("ink2"))
            p.drawText(QPointF(left + key + value_width + 8, base), name)

    # ---- 交互 ----
    def _set_hover(self, index: int | None) -> None:
        if index != self.hover:
            self.hover = index
            self.hovered.emit(index)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        self.mouse_x, self.mouse_y = event.position().x(), event.position().y()
        self._follow_mouse()

    def _follow_mouse(self) -> None:
        """数据更新后也调用，让提示框一直对着鼠标所在的位置。"""
        if self.mouse_x is None:
            return
        x = self.mouse_x
        candidates = [i for i in range(self.count()) if self.has_value(i)]
        inside = self.plot.left() - 6 <= x <= self.plot.right() + 6
        self._set_hover(min(candidates, key=lambda i: abs(self.x_at(i) - x))
                        if candidates and inside else None)

    def follow(self, index: int | None) -> None:
        """跟着另一张图的位置走，不再往外通知。"""
        self.hover = index if index is not None and index < self.count() and self.has_value(index) else None
        self.update()

    def leaveEvent(self, _event) -> None:
        self.mouse_x = None
        self._set_hover(None)

    def focusOutEvent(self, event) -> None:
        self._set_hover(None)
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        candidates = [i for i in range(self.count()) if self.has_value(i)]
        if step is None or not candidates:
            super().keyPressEvent(event)
            return
        if self.hover not in candidates:
            self._set_hover(candidates[-1])
            return
        place = candidates.index(self.hover) + step
        self._set_hover(candidates[min(max(place, 0), len(candidates) - 1)])


class LineChart(Chart):
    """points 是 (0–1 的横向位置, 数值或 None, 提示标题)；None 处断开。"""

    def __init__(self, name: str, unit: str = "", height: int = 150, area: bool = False) -> None:
        super().__init__(name, height)
        self.unit, self.area = unit, area
        self.value_text: Callable[[float], str] = lambda v: f"{v:,.0f}"
        self.points: list[tuple[float, float | None, str]] = []
        self.bands: list[tuple[float, float, str, str]] = []  # 下限、上限、颜色名、文字，画在曲线后面

    def set_data(self, points, x_labels, reference=None, floor=None, pad=2.0, ticks=None) -> None:
        self.points, self.x_labels, self.reference, self.hover = points, x_labels, reference, None
        values = [v for _, v, _ in points if v is not None]
        if reference:
            values.append(reference[0])
        if values:
            low = min(values) - pad if floor is None else min(floor, min(values))
            self.ticks = ticks or nice_ticks(low, max(values) + pad)
        self._follow_mouse()
        self.update()

    def count(self) -> int:
        return len(self.points)

    def x_at(self, index: int) -> float:
        return self.plot.left() + self.points[index][0] * self.plot.width()

    def has_value(self, index: int) -> bool:
        return self.points[index][1] is not None

    def tip(self, index: int) -> Tip:
        _, value, title = self.points[index]
        rows = [(self.value_text(value), self.unit or self.accessibleName(), None)]
        if self.reference:
            rows.append((self.value_text(self.reference[0]), self.reference[1], None))
        return Tip(title, rows)

    def _draw_bands(self, p: QPainter, t: theme.Theme) -> None:
        for low, high, color, text in self.bands:
            low, high = max(low, self.ticks[0]), min(high, self.ticks[-1])
            if high <= low:
                continue
            box = QRectF(QPointF(self.plot.left(), self.y_at(high)), QPointF(self.plot.right(), self.y_at(low)))
            p.fillRect(box, t.color(color, 0.16))
            if box.height() >= 13:
                p.setPen(t.color("ink2"))
                p.drawText(QRectF(box.right() + 6, box.top(), self.RIGHT - 6, box.height()), Qt.AlignmentFlag.AlignVCenter, text)

    def draw(self, p: QPainter, t: theme.Theme) -> None:
        self._draw_bands(p, t)
        runs, run = [], []
        for i in range(self.count()):
            if self.has_value(i):
                run.append(QPointF(self.x_at(i), self.y_at(self.points[i][1])))
            elif run:
                runs.append(run)
                run = []
        if run:
            runs.append(run)
        pen = QPen(t.color("series"), 2, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin)
        for run in runs:
            if len(run) == 1:
                self._dot(p, t, run[0], 3)
                continue
            path = QPainterPath(run[0])
            for point in run[1:]:
                path.lineTo(point)
            if self.area:
                wash = QPainterPath(path)
                wash.lineTo(run[-1].x(), self.plot.bottom())
                wash.lineTo(run[0].x(), self.plot.bottom())
                p.fillPath(wash, t.color("series", 0.10))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        mark = self.hover
        if mark is None and not self.area:
            mark = max((i for i in range(self.count()) if self.has_value(i)), default=None)
        if mark is not None and self.has_value(mark):
            self._dot(p, t, QPointF(self.x_at(mark), self.y_at(self.points[mark][1])), 4)

    @staticmethod
    def _dot(p: QPainter, t: theme.Theme, at: QPointF, radius: float) -> None:
        p.setPen(QPen(t.color("surface"), 2))
        p.setBrush(t.color("series"))
        p.drawEllipse(at, radius + 1, radius + 1)


class LinesChart(Chart):
    """同一单位的几条曲线，用同一根纵轴。图例由调用者写在标题旁。"""

    def __init__(self, name: str, height: int = 150) -> None:
        super().__init__(name, height)
        self.series: list[tuple[str, str, list[float | None]]] = []  # 名称、颜色名、数值
        self.titles: list[str] = []

    def set_data(self, titles, series, x_labels) -> None:
        self.titles, self.series, self.x_labels, self.hover = titles, series, x_labels, None
        values = [v for *_, points in series for v in points if v is not None]
        if values:
            self.ticks = nice_ticks(min(0, *values), max(values) + 1)
        self._follow_mouse()
        self.update()

    def count(self) -> int:
        return len(self.titles)

    def x_at(self, index: int) -> float:
        return self.plot.left() + index / max(1, len(self.titles) - 1) * self.plot.width()

    def has_value(self, index: int) -> bool:
        return any(points[index] is not None for *_, points in self.series)

    def tip(self, index: int) -> Tip:
        t = theme.current()
        return Tip(self.titles[index], [(self.y_text(round(points[index], 1)), name, t.color(color))
                                        for name, color, points in self.series if points[index] is not None])

    def draw(self, p: QPainter, t: theme.Theme) -> None:
        for _, color, points in self.series:
            path, drawing = QPainterPath(), False
            for i, value in enumerate(points):
                if value is None:
                    drawing = False
                    continue
                at = QPointF(self.x_at(i), self.y_at(value))
                path.lineTo(at) if drawing else path.moveTo(at)
                drawing = True
            p.setPen(QPen(t.color(color), 2, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            if self.hover is not None and points[self.hover] is not None:
                p.setPen(QPen(t.color("surface"), 2))
                p.setBrush(t.color(color))
                p.drawEllipse(QPointF(self.x_at(self.hover), self.y_at(points[self.hover])), 5, 5)


class ColumnChart(Chart):
    """每天一根柱子。每段是 (下端, 上端, 颜色名)，段与段之间留 2 像素。"""

    def __init__(self, name: str, height: int = 150) -> None:
        super().__init__(name, height)
        self.columns: list[tuple[list[tuple[float, float, str]], Tip | None]] = []

    def set_data(self, columns, x_labels, ticks, y_text=None) -> None:
        self.columns, self.x_labels, self.ticks, self.hover = columns, x_labels, ticks, None
        if y_text:
            self.y_text = y_text
        self._follow_mouse()
        self.update()

    def count(self) -> int:
        return len(self.columns)

    def x_at(self, index: int) -> float:
        return self.plot.left() + (index + 0.5) / len(self.columns) * self.plot.width()

    def has_value(self, index: int) -> bool:
        return bool(self.columns[index][0])

    def tip(self, index: int) -> Tip:
        return self.columns[index][1]

    def draw(self, p: QPainter, t: theme.Theme) -> None:
        slot = self.plot.width() / len(self.columns)
        width = max(2.0, min(24.0, slot - 2, slot * 0.62 if slot > 10 else slot - 2))
        p.setPen(Qt.PenStyle.NoPen)
        for i, (segments, _) in enumerate(self.columns):
            left = self.x_at(i) - width / 2
            for n, (low, high, name) in enumerate(segments):
                top, bottom = self.y_at(high), self.y_at(low)
                if n:
                    bottom -= 2 if bottom - top > 3 else 0
                if bottom - top <= 0:
                    continue
                color = t.color(name)
                if i == self.hover:
                    color = color.lighter(115)
                p.setBrush(color)
                floating = segments[0][0] > self.ticks[0]
                last = n == len(segments) - 1
                p.drawPath(_column(QRectF(left, top, width, bottom - top),
                                   4 if last else 0, 4 if floating and n == 0 else 0))


class TrendChart(Chart):
    """每次运动一个淡点，每月的中位数连成线。横轴按日期。"""

    def __init__(self, name: str, unit: str, height: int = 220) -> None:
        super().__init__(name, height)
        self.unit = unit
        self.points: list[tuple[date, float]] = []
        self.months: list[tuple[date, float, int]] = []

    def set_data(self, points: list[tuple[date, float]], months: list[tuple[date, float, int]]) -> None:
        self.points, self.months, self.hover = points, months, None
        if points:
            values = sorted(v for _, v in points)
            self.ticks = nice_ticks(values[0] - 1, values[-1] + 1)
            self.first, self.span = points[0][0], max(1, (points[-1][0] - points[0][0]).days)
            self.x_labels = [((m - self.first).days / self.span, month_name(m.month)) for m in _month_starts(self.first, points[-1][0])]
        self._follow_mouse()
        self.update()

    def _x(self, day: date) -> float:
        return self.plot.left() + min(1, max(0, (day - self.first).days / self.span)) * self.plot.width()

    def count(self) -> int:
        return len(self.points)

    def x_at(self, index: int) -> float:
        return self._x(self.points[index][0])

    def has_value(self, index: int) -> bool:
        return True

    def tip(self, index: int) -> Tip:
        day, value = self.points[index]
        rows = [(f"{value:.0f}", self.unit, None)]
        rows += [(f"{v:.0f}", tr("{month}中位数，{n} 次", month=month_name(m.month), n=n), None) for m, v, n in self.months if (m.year, m.month) == (day.year, day.month)]
        return Tip(date_text(day, year=True), rows)

    def draw(self, p: QPainter, t: theme.Theme) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.color("series", 0.32))
        for day, value in self.points:
            p.drawEllipse(QPointF(self._x(day), self.y_at(value)), 3.5, 3.5)
        spots = [QPointF(self._x(m + timedelta(days=14)), self.y_at(v)) for m, v, _ in self.months]
        if spots:
            path = QPainterPath(spots[0])
            for spot in spots[1:]:
                path.lineTo(spot)
            p.setPen(QPen(t.color("series"), 2.5, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        for spot in spots:
            LineChart._dot(p, t, spot, 4)
        if self.hover is not None:
            day, value = self.points[self.hover]
            p.setPen(QPen(t.color("ink"), 1.5))
            p.setBrush(t.color("series"))
            p.drawEllipse(QPointF(self._x(day), self.y_at(value)), 5, 5)


def _month_starts(first: date, last: date) -> list[date]:
    found, day = [], (first.replace(day=1) + timedelta(days=32)).replace(day=1)
    while day <= last:
        found.append(day)
        day = (day + timedelta(days=32)).replace(day=1)
    return found


class SpanChart(ColumnChart):
    """每晚一根竖条，从入睡到醒来；上面是早的。两条横线是两类日子的睡眠中点。"""

    def __init__(self, name: str, height: int = 260) -> None:
        super().__init__(name, height)
        self.lines: list[tuple[float, str]] = []

    def draw(self, p: QPainter, t: theme.Theme) -> None:
        super().draw(p, t)
        for value, color in self.lines:
            y = self.y_at(value)
            for width, name in ((4, "surface"), (2, color)):
                p.setPen(QPen(t.color(name), width))
                p.drawLine(QPointF(self.plot.left(), y), QPointF(self.plot.right(), y))


class ScatterChart(Chart):
    """两项数据的散点。横线是按横轴从低到高分三档，每档的中位数。"""

    LEFT, BOTTOM = 52, 40

    def __init__(self, name: str, height: int = 320) -> None:
        super().__init__(name, height)
        self.points: list[tuple[date, float, float]] = []
        self.groups: list[tuple[float, float, float]] = []
        self.x_ticks, self.x_name, self.names = [0.0, 1.0], "", ("", "")
        self.texts: tuple[Callable[[float], str], ...] = (str, str)  # 提示框里横轴、纵轴数值的写法

    def set_data(self, points, groups, x_ticks, y_ticks, texts, axis_texts, x_name, y_name) -> None:
        self.points, self.groups, self.hover = sorted(points, key=lambda q: q[1]), groups, None
        self.x_ticks, self.ticks, self.texts, self.y_text = x_ticks, y_ticks, texts, axis_texts[1]
        self.x_name, self.names = x_name, (x_name, y_name)
        low, high = x_ticks[0], x_ticks[-1]
        self.x_labels = [((v - low) / (high - low), axis_texts[0](v)) for v in x_ticks]
        self._follow_mouse()
        self.update()

    def _x(self, value: float) -> float:
        low, high = self.x_ticks[0], self.x_ticks[-1]
        return self.plot.left() + (value - low) / (high - low) * self.plot.width()

    def count(self) -> int:
        return len(self.points)

    def x_at(self, index: int) -> float:
        return self._x(self.points[index][1])

    def has_value(self, index: int) -> bool:
        return True

    def tip(self, index: int) -> Tip:
        day, x, y = self.points[index]
        return Tip(tr("{day}早上醒来", day=date_text(day)), [(self.texts[0](x), self.names[0], None), (self.texts[1](y), self.names[1], None)])

    def _follow_mouse(self) -> None:
        if self.mouse_x is None:
            return
        def far(i: int) -> float:
            return math.hypot(self.x_at(i) - self.mouse_x, self.y_at(self.points[i][2]) - self.mouse_y)
        near = min(range(self.count()), key=far, default=None)
        self._set_hover(near if near is not None and far(near) <= 28 else None)

    def draw(self, p: QPainter, t: theme.Theme) -> None:
        p.setPen(t.color("ink2"))
        p.drawText(QRectF(self.plot.left(), self.height() - 18, self.plot.width(), 16), Qt.AlignmentFlag.AlignCenter, f"{self.x_name} →")
        p.setPen(QPen(t.color("axis"), 1))  # 平时水平
        if self.x_ticks[0] < 0 < self.x_ticks[-1]:
            p.drawLine(QPointF(self._x(0), self.plot.top()), QPointF(self._x(0), self.plot.bottom()))
        if self.ticks[0] < 0 < self.ticks[-1]:
            p.drawLine(QPointF(self.plot.left(), self.y_at(0)), QPointF(self.plot.right(), self.y_at(0)))
        p.setPen(QPen(t.color("surface"), 1))
        p.setBrush(t.color("series", 0.6))
        for _, x, y in self.points:
            p.drawEllipse(QPointF(self._x(x), self.y_at(y)), 4.5, 4.5)
        for low, high, value in self.groups:
            for width, name in ((6, "surface"), (3, "second")):
                p.setPen(QPen(t.color(name), width, c=Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(self._x(low), self.y_at(value)), QPointF(self._x(high), self.y_at(value)))
        if self.hover is not None:
            _, x, y = self.points[self.hover]
            p.setPen(QPen(t.color("ink"), 1.5))
            p.setBrush(t.color("series"))
            p.drawEllipse(QPointF(self._x(x), self.y_at(y)), 6, 6)


class CalendarChart(Chart):
    """一年的日历：一列一周，一格一天，颜色分五档，由浅到深是由低到高。"""

    LEFT, TOP, BOTTOM = 34, 20, 26
    STEPS = ("z1", "z2", "z3", "z4", "z5")

    def __init__(self, name: str, height: int = 184) -> None:
        super().__init__(name, height)
        self.days: list[date] = []
        self.values: dict[date, float] = {}
        self.cuts: list[float] = []
        self.text: Callable[[float], str] = str

    def set_data(self, values: dict[date, float], first: date, last: date, text: Callable[[float], str]) -> None:
        self.start = first - timedelta(days=first.weekday())
        self.days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        self.values, self.text, self.hover = {d: v for d, v in values.items() if first <= d <= last}, text, None
        ordered = sorted(self.values.values())
        self.cuts = [ordered[min(len(ordered) - 1, len(ordered) * i // 5)] for i in range(1, 5)] if ordered else []
        self._follow_mouse()
        self.update()

    @property
    def cell(self) -> float:
        weeks = ((self.days[-1] - self.start).days // 7 + 1) if self.days else 53
        return min((self.width() - self.LEFT - 4) / weeks, (self.height() - self.TOP - self.BOTTOM) / 7)

    def _box(self, day: date) -> QRectF:
        week, size = (day - self.start).days // 7, self.cell
        return QRectF(self.LEFT + week * size, self.TOP + day.weekday() * size, size - 2.5, size - 2.5)

    def step(self, value: float) -> int:
        return sum(value >= c for c in self.cuts)

    def count(self) -> int:
        return len(self.days)

    def x_at(self, index: int) -> float:
        return self._box(self.days[index]).center().x()

    def has_value(self, index: int) -> bool:
        return self.days[index] in self.values

    def tip(self, index: int) -> Tip:
        day = self.days[index]
        return Tip(date_text(day, weekday=True, year=True), [(self.text(self.values[day]), self.accessibleName(), None)])

    def _follow_mouse(self) -> None:
        if self.mouse_x is None or not self.days:
            return
        week, row = int((self.mouse_x - self.LEFT) // self.cell), int((self.mouse_y - self.TOP) // self.cell)
        index = (self.start + timedelta(days=7 * week + row) - self.days[0]).days if 0 <= row < 7 and self.mouse_x >= self.LEFT else -1
        self._set_hover(index if 0 <= index < len(self.days) and self.has_value(index) else None)

    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(theme.font(11))
        p.setPen(t.color("ink2"))
        if not self.values:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        size, free = self.cell, 0.0
        for row, name in ((d, weekday_name(d)) for d in (0, 2, 4, 6)):
            p.drawText(QRectF(0, self.TOP + row * size, self.LEFT - 6, size - 2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, name)
        for day in [self.days[0], *_month_starts(self.days[0], self.days[-1])]:
            left = self._box(day).left()
            text = month_name(day.month)
            if left >= free and left + 26 < self.width():
                p.drawText(QPointF(left, self.TOP - 6), text)
                free = left + QFontMetricsF(p.font()).horizontalAdvance(text) + 6
        for day in self.days:
            box = self._box(day)
            if day in self.values:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.color(self.STEPS[self.step(self.values[day])]))
            else:
                p.setPen(QPen(t.color("grid"), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                box = box.adjusted(0.5, 0.5, -0.5, -0.5)
            p.drawRoundedRect(box, 2.5, 2.5)
        self._draw_scale(p, t, self.TOP + 7 * size + 6)
        if self.hover is not None:
            p.setPen(QPen(t.color("ink"), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(self._box(self.days[self.hover]).adjusted(-1, -1, 1, 1), 3, 3)
        if self.hasFocus():
            p.setPen(QPen(t.color("series"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        if self.hover is not None:
            self._draw_tip(p, t)

    def _draw_scale(self, p: QPainter, t: theme.Theme, top: float) -> None:
        """五档颜色，两头写上最低和最高的数值。"""
        ordered, metrics, left = sorted(self.values.values()), QFontMetricsF(p.font()), float(self.LEFT)
        for text in (self.text(ordered[0]), None, self.text(ordered[-1])):
            if text is None:
                for name in self.STEPS:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(t.color(name))
                    p.drawRoundedRect(QRectF(left, top, 11, 11), 2, 2)
                    left += 14
                left += 4
                continue
            p.setPen(t.color("ink2"))
            p.drawText(QPointF(left, top + 10), text)
            left += metrics.horizontalAdvance(text) + 7
        p.setPen(t.color("ink2"))
        p.drawText(QPointF(left + 8, top + 10), tr("空格子：没有数据"))


class RelationChart(QWidget):
    """每行一对数据：横条从 0 向两边伸，长度是相关系数。点一行，旁边画出散点。"""

    ROW, HEAD = 30, 24
    picked = Signal(int)
    WORDS = {"clear": (tr("较可靠"), 1.0), "hint": (tr("有苗头"), 0.5), "none": (tr("看不出"), 0.0)}

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rows: list[tuple[str, float, str]] = []  # 名称、相关系数、可靠程度
        self.chosen = 0

    def set_data(self, rows: list[tuple[str, float, str]], chosen: int) -> None:
        self.rows, self.chosen = rows, chosen
        self.setFixedHeight(self.HEAD + self.ROW * len(rows) + 4)
        self.setAccessibleDescription(tr("；").join(f"{n} {r:+.2f} {self.WORDS[level][0]}" for n, r, level in rows))
        self.update()

    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        small = theme.font(11)
        p.setFont(small)
        words = max(54, text_width(word for word, _ in self.WORDS.values()))
        right = self.width() - words - 8.0
        longest = text_width((name for name, _, _ in self.rows), 12, bold=True)
        left = max(200.0, self.width() * 0.5, min(longest + 22.0, right - 180))
        middle, half = (left + right) / 2, (right - left) / 2 - 34
        full = max([0.3, *(abs(r) for _, r, _ in self.rows)])
        p.setPen(t.color("ink2"))
        for text, x in ((tr("越高越低 ←"), middle - half), (tr("→ 越高越高"), middle + half)):
            p.drawText(QRectF(x - 45, 0, 90, self.HEAD - 6), Qt.AlignmentFlag.AlignCenter, text)
        bottom = self.HEAD + self.ROW * len(self.rows)
        for i, (name, r, level) in enumerate(self.rows):
            top = self.HEAD + i * self.ROW
            if i == self.chosen:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.color("grid"))
                p.drawRoundedRect(QRectF(0, top, self.width(), self.ROW - 2), 5, 5)
            word, strength = self.WORDS[level]
            flags = Qt.AlignmentFlag.AlignVCenter
            p.setFont(theme.font(12, bold=level == "clear"))
            p.setPen(t.color("ink" if level != "none" else "ink2"))
            shown = QFontMetricsF(p.font()).elidedText(name, Qt.TextElideMode.ElideRight, left - 12)
            p.drawText(QRectF(8, top, left - 12, self.ROW - 2), flags | Qt.AlignmentFlag.AlignLeft, shown)
            p.setFont(small)
            p.drawText(QRectF(right + 4, top, words, self.ROW - 2), flags | Qt.AlignmentFlag.AlignRight, word)
            end = middle + r / full * half
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.color("series", strength) if strength else t.color("axis"))
            p.drawRoundedRect(QRectF(min(middle, end), top + 8, max(2.0, abs(end - middle)), self.ROW - 18), 3, 3)
            p.setPen(t.color("ink2"))
            side = QRectF(end + 5, top, 40, self.ROW - 2) if r >= 0 else QRectF(end - 45, top, 40, self.ROW - 2)
            p.drawText(side, flags | (Qt.AlignmentFlag.AlignLeft if r >= 0 else Qt.AlignmentFlag.AlignRight), f"{r:+.2f}".replace("-", "−"))
        p.setPen(QPen(t.color("axis"), 1))
        p.drawLine(QPointF(middle, self.HEAD), QPointF(middle, bottom))
        if self.hasFocus():
            p.setPen(QPen(t.color("series"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)

    def _choose(self, index: int) -> None:
        if 0 <= index < len(self.rows) and index != self.chosen:
            self.chosen = index
            self.update()
            self.picked.emit(index)

    def mousePressEvent(self, event) -> None:
        self._choose(int((event.position().y() - self.HEAD) // self.ROW) if event.position().y() >= self.HEAD else -1)

    def keyPressEvent(self, event) -> None:
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        self._choose(self.chosen + step) if step else super().keyPressEvent(event)


def _column(box: QRectF, top: float, bottom: float) -> QPainterPath:
    """上端圆角、贴着基线的下端直角。"""
    top = min(top, box.width() / 2, box.height())
    bottom = min(bottom, box.width() / 2, box.height() - top)
    path = QPainterPath(QPointF(box.left(), box.top() + top))
    path.quadTo(box.topLeft(), QPointF(box.left() + top, box.top()))
    path.lineTo(box.right() - top, box.top())
    path.quadTo(box.topRight(), QPointF(box.right(), box.top() + top))
    path.lineTo(box.right(), box.bottom() - bottom)
    path.quadTo(box.bottomRight(), QPointF(box.right() - bottom, box.bottom()))
    path.lineTo(box.left() + bottom, box.bottom())
    path.quadTo(box.bottomLeft(), QPointF(box.left(), box.bottom() - bottom))
    path.closeSubpath()
    return path
