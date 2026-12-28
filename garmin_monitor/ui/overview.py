"""总览类的图：一天的时间轴、多项指标的色带、日期和小时的热力图。

做法参考了 garmin-grafana 的面板（https://github.com/arpanghosh8453/garmin-grafana ，BSD-3-Clause），代码是重新写的。
改动：几条曲线共用一根时间轴和一个提示框；颜色表示和自己平时比，不用固定的红绿界限。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFontMetricsF, QPainter, QPainterPath, QPen

from .. import day as days
from ..i18n import date_text, tr
from . import theme
from .charts import Chart, Tip, nice_ticks, text_width

SLOTS = 288  # 提示框按 5 分钟一格
BREAK = 12 / 1440  # 相隔超过 12 分钟就断开，不连成直线
LEVELS = {-2: ("second", 1.0), -1: ("second", 0.4), 0: ("grid", 1.0), 1: ("series", 0.4), 2: ("series", 1.0)}


def change(value: int) -> str:
    return f"{value:+d}".replace("-", "−") if value else "0"


@dataclass
class Lane:
    name: str
    unit: str
    points: list[days.Point]
    height: int
    ticks: list[float]
    joined: bool = False  # 只有几个转折点，中间按直线连
    reference: tuple[float, str] | None = None
    slots: list[float | None] = field(default_factory=list)

    def fill(self) -> None:
        if self.joined:
            self.slots = [self._between((i + 0.5) / SLOTS) for i in range(SLOTS)]
            return
        groups: list[list[float]] = [[] for _ in range(SLOTS)]
        for place, value in self.points:
            groups[min(SLOTS - 1, int(place * SLOTS))].append(value)
        self.slots = [sum(g) / len(g) if g else None for g in groups]

    def _between(self, place: float) -> float | None:
        for (a, low), (b, high) in zip(self.points, self.points[1:]):
            if a <= place <= b:
                return low + (high - low) * (place - a) / (b - a) if b > a else high
        return None


class DayChart(Chart):
    """上面几条曲线，下面是睡眠、运动、压力、放松的时段，共用 0 点到 24 点。"""

    LEFT, RIGHT, BOTTOM = 40, 62, 24
    TITLE, ROW = 20, 20

    def __init__(self, name: str) -> None:
        super().__init__(name, 180)
        self.LEFT = max(40, text_width(days.ROWS) + 12)
        self.lanes: list[Lane] = []
        self.spans: list[days.Span] = []
        self.empty_text = tr("这一天没有数据")

    def set_data(self, found: days.Timeline, resting: float | None) -> None:
        self.spans, self.hover = found.spans, None
        self.lanes = []
        if found.heart:
            beats = [v for _, v in found.heart] + ([resting] if resting else [])
            self.lanes.append(Lane(tr("心率"), tr("次/分"), found.heart, 130, nice_ticks(min(beats) - 5, max(beats) + 5),
                                   reference=(resting, tr("静息")) if resting else None))
        if found.battery:
            self.lanes.append(Lane(tr("身体电量"), "", found.battery, 62, [0, 50, 100], joined=True))
        if found.hrv:
            values = [v for _, v in found.hrv]
            self.lanes.append(Lane(tr("夜间 HRV"), tr("毫秒"), found.hrv, 62, nice_ticks(min(values) - 5, max(values) + 5, 2)))
        for lane in self.lanes:
            lane.fill()
        height = sum(lane.height + self.TITLE for lane in self.lanes) + (self.TITLE // 2 + self.ROW * len(days.ROWS) if self.spans else 0) + self.BOTTOM
        self.setMinimumHeight(max(180, height))
        self.updateGeometry()
        self._follow_mouse()
        self.update()

    # ---- 位置 ----
    def count(self) -> int:
        return SLOTS

    def x_at(self, index: int) -> float:
        return self._x((index + 0.5) / SLOTS)

    def _x(self, place: float) -> float:
        return self.plot.left() + place * self.plot.width()

    def has_value(self, index: int) -> bool:
        return any(lane.slots[index] is not None for lane in self.lanes) or bool(self._spans_at(index))

    def _spans_at(self, index: int) -> list[days.Span]:
        place = (index + 0.5) / SLOTS
        return [s for s in self.spans if s.start <= place <= s.end]

    def _areas(self) -> tuple[list[QRectF], float]:
        """每条曲线的区域，以及时段部分的上边。窗口更高时，多出来的都给曲线。"""
        fixed = self.TITLE * len(self.lanes) + (self.TITLE // 2 + self.ROW * len(days.ROWS) if self.spans else 0) + self.BOTTOM
        scale = max(1.0, (self.height() - fixed) / max(1, sum(lane.height for lane in self.lanes)))
        top, found = 0.0, []
        for lane in self.lanes:
            top += self.TITLE
            found.append(QRectF(self.plot.left(), top, self.plot.width(), lane.height * scale))
            top += lane.height * scale
        return found, top + self.TITLE // 2

    # ---- 提示 ----
    def tip(self, index: int) -> Tip:
        minutes, rows = round((index + 0.5) / SLOTS * 1440 - 2.5), []
        for lane in self.lanes:
            if (value := lane.slots[index]) is not None:
                rows.append((f"{tr('约 ') if lane.joined else ''}{value:.0f}", f"{lane.name} {lane.unit}".strip(), None))
        for span in self._spans_at(index):
            rows.append((span.name, span.hours + ("" if span.impact is None else tr("，电量 {impact}", impact=change(span.impact))), None))
        return Tip(f"{minutes // 60:02d}:{minutes % 60:02d}", rows)

    # ---- 绘制 ----
    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(theme.font(11))
        if not self.lanes and not self.spans:
            p.setPen(t.color("ink2"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        areas, below = self._areas()
        top = self.TITLE if self.lanes else below
        bottom = below + self.ROW * len(days.ROWS) if self.spans else areas[-1].bottom()
        for span in self.spans:  # 睡眠和运动的时段贯穿所有曲线，方便对照
            if span.row in (tr("睡眠"), tr("运动")):
                box = QRectF(self._x(span.start), top, max(1.5, self._x(span.end) - self._x(span.start)), bottom - top)
                p.fillRect(box, t.color("series" if span.row == tr("睡眠") else "second", 0.08 if span.row == tr("睡眠") else 0.20))
        for hour in range(0, 25, 4):
            x, text = self._x(hour / 24), f"{hour:02d}:00"
            p.setPen(QPen(t.color("grid"), 1))
            p.drawLine(QPointF(x, top), QPointF(x, bottom))
            p.setPen(t.color("ink2"))
            width = QFontMetricsF(p.font()).horizontalAdvance(text)
            p.drawText(QPointF(x - width / 2, bottom + 17), text)
        for lane, area in zip(self.lanes, areas):
            self._draw_lane(p, t, lane, area)
        if self.spans:
            self._draw_spans(p, t, below)
        if self.hover is not None:
            x = self.x_at(self.hover)
            p.setPen(QPen(t.color("ink2"), 1))
            p.drawLine(QPointF(x, top), QPointF(x, bottom))
            for lane, area in zip(self.lanes, areas):
                if (value := lane.slots[self.hover]) is not None:
                    p.setPen(QPen(t.color("surface"), 2))
                    p.setBrush(t.color("series"))
                    p.drawEllipse(QPointF(x, self._y(lane, area, value)), 5, 5)
        if self.hasFocus():
            p.setPen(QPen(t.color("series"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        if self.hover is not None:
            self._draw_tip(p, t)

    @staticmethod
    def _y(lane: Lane, area: QRectF, value: float) -> float:
        low, high = lane.ticks[0], lane.ticks[-1]
        return area.bottom() - (value - low) / (high - low) * area.height()

    def _draw_lane(self, p: QPainter, t: theme.Theme, lane: Lane, area: QRectF) -> None:
        p.setPen(t.color("ink"))
        p.drawText(QPointF(area.left() + 2, area.top() - 6), tr("{name}（{unit}）", name=lane.name, unit=lane.unit) if lane.unit else lane.name)
        for tick in lane.ticks:
            y = round(self._y(lane, area, tick)) + 0.5
            p.setPen(QPen(t.color("axis" if tick == lane.ticks[0] else "grid"), 1))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(t.color("ink2"))
            p.drawText(QRectF(0, y - 9, self.LEFT - 8, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{tick:g}")
        if lane.reference:
            value, name = lane.reference
            y, pen = self._y(lane, area, value), QPen(t.color("ink2"), 1.5)
            pen.setDashPattern([4, 2.7])
            p.setPen(pen)
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.drawText(QRectF(area.right() + 8, y - 9, self.RIGHT - 8, 18), Qt.AlignmentFlag.AlignVCenter, f"{name} {value:.0f}")
        line, last = QPainterPath(), None
        for place, value in lane.points:
            at = QPointF(self._x(place), self._y(lane, area, value))
            if last is not None and (lane.joined or place - last <= BREAK):
                line.lineTo(at)
            else:
                line.moveTo(at)
            last = place
        p.setPen(QPen(t.color("series"), 2, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        if lane.joined and len(lane.points) <= 24:  # 只有这些点是佳明给的
            p.setPen(QPen(t.color("surface"), 1.5))
            p.setBrush(t.color("series"))
            for place, value in lane.points:
                p.drawEllipse(QPointF(self._x(place), self._y(lane, area, value)), 4, 4)

    def _draw_spans(self, p: QPainter, t: theme.Theme, top: float) -> None:
        metrics = QFontMetricsF(p.font())
        for i, name in enumerate(days.ROWS):
            middle, free = top + self.ROW * (i + 0.5), 0.0
            p.setPen(t.color("ink2"))
            p.drawText(QRectF(0, middle - 9, self.LEFT - 8, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, name)
            for span in (s for s in self.spans if s.row == name):
                left, right = self._x(span.start), self._x(span.end)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.color("second" if name == tr("运动") else "series"))
                p.drawRoundedRect(QRectF(left, middle - 5, max(3.0, right - left), 10), 3, 3)
                text = "" if span.impact is None else change(span.impact)
                start = max(right + 5, left + 8)
                following = min((self._x(s.start) for s in self.spans if s.row == name and s.start > span.start), default=self.width())
                if text and start >= free and start + metrics.horizontalAdvance(text) < following - 3:
                    p.setPen(t.color("ink2"))
                    p.drawText(QPointF(start, middle + 4), text)
                    free = start + metrics.horizontalAdvance(text) + 4


class StripChart(Chart):
    """一项指标一行，一天一格：橙色比平时差，蓝色比平时好。最下面是当天的运动用力分。"""

    LEFT, RIGHT, TOP, BOTTOM = 104, 4, 2, 24
    ROW, BARS = 24, 36

    def __init__(self, name: str) -> None:
        super().__init__(name, self.TOP + self.ROW * len(days.GLANCE) + self.BARS + self.BOTTOM)
        self.LEFT = max(104, text_width([*(m.label for m in days.GLANCE), tr("运动用力分")]) + 14)
        self.lines: list[tuple[days.Metric, list[days.Standing | None]]] = []
        self.efforts: list[float] = []
        self.today = date.min
        self.text: Callable[[days.Metric, float], str] = lambda m, v: str(v)

    def set_data(self, lines, efforts: list[float], today: date, text: Callable[[days.Metric, float], str]) -> None:
        self.lines, self.efforts, self.today, self.text, self.hover = lines, efforts, today, text, None
        self._follow_mouse()
        self.update()

    def day(self, index: int) -> date:
        return self.today - timedelta(days=self.count() - 1 - index)

    def count(self) -> int:
        return len(self.efforts)

    def x_at(self, index: int) -> float:
        return self.plot.left() + (index + 0.5) / self.count() * self.plot.width()

    def has_value(self, index: int) -> bool:
        return self.efforts[index] > 0 or any(line[index] for _, line in self.lines)

    def tip(self, index: int) -> Tip:
        t, day = theme.current(), self.day(index)
        rows = []
        for metric, line in self.lines:
            if found := line[index]:
                color, alpha = LEVELS[found.level]
                rows.append((self.text(metric, found.value), tr("{label}，平时 {metric}", label=metric.label, metric=self.text(metric, found.usual)), t.color("ink2" if not found.level else color, alpha)))
        if self.efforts[index]:
            rows.append((f"{self.efforts[index]:.0f}", tr("运动用力分"), None))
        return Tip(date_text(day, weekday=True), rows)

    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(theme.font(11))
        if not any(self.has_value(i) for i in range(self.count())):
            p.setPen(t.color("ink2"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        slot, gap = self.plot.width() / self.count(), 2 if self.count() > 40 else 3
        for row, (metric, line) in enumerate(self.lines):
            top = self.TOP + row * self.ROW
            p.setPen(t.color("ink"))
            p.drawText(QRectF(0, top, self.LEFT - 10, self.ROW), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, metric.label)
            for i, found in enumerate(line):
                box = QRectF(self.plot.left() + i * slot + gap / 2, top + 2, slot - gap, self.ROW - 4)
                if found:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(t.color(*LEVELS[found.level]))
                else:
                    p.setPen(QPen(t.color("grid"), 1))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    box.adjust(0.5, 0.5, -0.5, -0.5)
                p.drawRoundedRect(box, 3, 3)
        base = self.TOP + self.ROW * len(self.lines) + self.BARS
        p.setPen(t.color("ink"))
        p.drawText(QRectF(0, base - self.BARS + 6, self.LEFT - 10, self.BARS - 6), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, tr("运动用力分"))
        most = max(self.efforts) or 1
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.color("ink2"))
        for i, value in enumerate(self.efforts):
            if value:
                height = max(2.0, value / most * (self.BARS - 8))
                p.drawRoundedRect(QRectF(self.plot.left() + i * slot + gap / 2, base - height, slot - gap, height), 2, 2)
        p.setPen(QPen(t.color("axis"), 1))
        p.drawLine(QPointF(self.plot.left(), base + 0.5), QPointF(self.plot.right(), base + 0.5))
        p.setPen(t.color("ink2"))
        every = 7 if self.count() <= 40 else 14
        for i in range(self.count()):
            if (self.count() - 1 - i) % every == 0:
                text = f"{self.day(i).month}/{self.day(i).day}"
                width = QFontMetricsF(p.font()).horizontalAdvance(text)
                p.drawText(QPointF(min(self.x_at(i) - width / 2, self.width() - width - 2), base + 17), text)
        if self.hover is not None:
            p.setPen(QPen(t.color("ink"), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.x_at(self.hover) - slot / 2, self.TOP, slot, base - self.TOP), 4, 4)
        if self.hasFocus():
            p.setPen(QPen(t.color("series"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        if self.hover is not None:
            self._draw_tip(p, t)


class HourChart(Chart):
    """横轴是日期，纵轴是 0 点到 24 点，颜色分五档，由浅到深是心率由低到高。"""

    LEFT, RIGHT, TOP, BOTTOM = 46, 14, 4, 42
    STEPS = ("z1", "z2", "z3", "z4", "z5")

    def __init__(self, name: str, height: int = 290) -> None:
        super().__init__(name, height)
        self.first = date.min
        self.cells: list[float | None] = []
        self.cuts: list[float] = []

    def set_data(self, values: dict[date, list[float | None]], first: date, last: date) -> None:
        self.first, self.hover = first, None
        self.cells = [v for i in range((last - first).days + 1) for v in values.get(first + timedelta(days=i), [None] * 24)]
        ordered = sorted(v for v in self.cells if v is not None)
        self.cuts = [ordered[len(ordered) * i // 5] for i in range(1, 5)] if ordered else []
        self._follow_mouse()
        self.update()

    def count(self) -> int:
        return len(self.cells)

    def has_value(self, index: int) -> bool:
        return self.cells[index] is not None

    def step(self, value: float) -> int:
        return sum(value >= c for c in self.cuts)

    def box(self, index: int) -> QRectF:
        wide, tall = self.plot.width() / (len(self.cells) // 24), self.plot.height() / 24
        return QRectF(self.plot.left() + index // 24 * wide, self.plot.top() + index % 24 * tall, wide, tall)

    def x_at(self, index: int) -> float:
        return self.box(index).center().x()

    def tip(self, index: int) -> Tip:
        day, hour = self.first + timedelta(days=index // 24), index % 24
        return Tip(tr("{day} {hour}–{value} 点", day=date_text(day, weekday=True), hour=hour, value=hour + 1), [(f"{self.cells[index]:.0f}", tr("次/分，中位数"), None)])

    def _follow_mouse(self) -> None:
        if self.mouse_x is None or not self.cells:
            return
        column = int((self.mouse_x - self.plot.left()) // (self.plot.width() / (len(self.cells) // 24)))
        row = int((self.mouse_y - self.plot.top()) // (self.plot.height() / 24))
        index = column * 24 + row if 0 <= row < 24 and 0 <= column < len(self.cells) // 24 else None
        self._set_hover(index if index is not None and self.has_value(index) else None)

    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setFont(theme.font(11))
        if not self.cuts:
            p.setPen(t.color("ink2"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        for i, value in enumerate(self.cells):
            if value is not None:
                p.fillRect(self.box(i).adjusted(0.5, 0.5, -0.5, -0.5), t.color(self.STEPS[self.step(value)]))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(t.color("ink2"))
        metrics, columns = QFontMetricsF(p.font()), len(self.cells) // 24
        for hour in range(0, 25, 4):
            y = self.plot.top() + hour / 24 * self.plot.height()
            p.drawText(QRectF(0, y - 9, self.LEFT - 8, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{hour}:00")
        for i in range(columns):
            if (columns - 1 - i) % 14 == 0:
                day = self.first + timedelta(days=i)
                text = f"{day.month}/{day.day}"
                width = metrics.horizontalAdvance(text)
                p.drawText(QPointF(min(self.x_at(i * 24) - width / 2, self.width() - width - 2), self.plot.bottom() + 17), text)
        x, y = float(self.LEFT), self.height() - 6
        known = [v for v in self.cells if v is not None]
        for i, edge in enumerate([min(known), *self.cuts, max(known)]):  # 每档的界限写在两块颜色之间
            text = f"{edge:.0f}"
            p.setPen(t.color("ink2"))
            p.drawText(QPointF(x, y), text)
            x += metrics.horizontalAdvance(text) + 5
            if i < 5:
                p.fillRect(QRectF(x, y - 9, 12, 10), t.color(self.STEPS[i]))
                x += 17
        p.drawText(QPointF(x, y), tr("次/分　空白：没戴手表，或还没下载"))
        if self.hover is not None:
            p.setPen(QPen(t.color("ink"), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self.box(self.hover))
        if self.hasFocus():
            p.setPen(QPen(t.color("series"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        if self.hover is not None:
            self._draw_tip(p, t)
