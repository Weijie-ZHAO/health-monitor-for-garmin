"""规律页：多项指标一览、全年日历、每小时心率、固定路线上的体能变化、作息时间条、两项数据之间的关系。"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable
from datetime import date, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from .. import day as days, insight, load, workouts
from ..analysis import Metric, hours, show
from ..db import Store
from ..evidence import Finding
from ..i18n import month_span, month_year, tr
from ..facts import Facts
from ..sync import SINGLE_BATCH, missing_days
from . import theme
from .charts import CalendarChart, RelationChart, ScatterChart, SpanChart, Tip, TrendChart, nice_ticks
from .overview import HourChart, StripChart
from .sleep import cn_date
from .widgets import FindingList, card, label, scroll_page, title_row

NIGHTS = 90
TEXT: dict[str, Callable[[float], str]] = {
    "score": lambda v: tr("{v:.0f} 分", v=v), "sleep": lambda v: hours(v), "hrv": lambda v: tr("{v:.0f} 毫秒", v=v), "resting": lambda v: tr("{v:.0f} 次/分", v=v),
    "tense": lambda v: f"{v:.0f}%", "steps": lambda v: tr("{v:,.0f} 步", v=v), "effort": lambda v: f"{v:.0f}", "sitting": lambda v: hours(v),
    "bed": lambda v: insight.clock(v + 720), "route": lambda v: tr("{v:.0f} 次/分", v=v),
}
CALENDAR = (("score", tr("睡眠评分")), ("sleep", tr("睡眠时长")), ("hrv", tr("夜间 HRV")), ("resting", tr("静息心率")),
            ("tense", tr("清醒时中高压力占比")), ("steps", tr("步数")), ("effort", tr("运动用力分")), ("sitting", tr("久坐时间")))
COLUMNS = {"score": "sleep_score", "sleep": "sleep_min", "hrv": "hrv", "resting": "resting_hr", "steps": "steps", "sitting": "sedentary_min"}


def signed(name: str, zero: str = tr("平时")) -> Callable[[float], str]:
    """和平时的差，带正负号。"""
    amount = hours if name == "bed" else TEXT[name]
    return lambda v: zero if (text := amount(abs(v))) == amount(0) else f"{'+' if v > 0 else '−'}{text}"


def tick_text(name: str) -> Callable[[float], str]:
    """坐标轴上写短一点：1 小时 30 分写成 1.5 小时。"""
    whole = signed(name)
    return lambda v: tr("{part}{value:g} 小时", part='+' if v > 0 else '−', value=abs(v) / 60) if name in CLOCKED and abs(v) >= 60 else whole(v)


CLOCKED = ("bed", "sleep", "sitting")  # 单位是分钟的
UNITS = {"tense": tr("中高压力占清醒时间"), "effort": tr("用力分")}


def ticks_for(name: str, values: list[float]) -> list[float]:
    """时间按整小时分格，其余按好读的数字分。"""
    low, high = min(values), max(values)
    if name not in CLOCKED:
        return nice_ticks(low, high)
    step = next(s for s in (30, 60, 120, 240) if (high - low) / s <= 7)
    return [i * step for i in range(math.floor(low / step), math.ceil(high / step) + 1)]


class PatternPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.work_days = [0, 1, 2, 3, 4]
        self.values: dict[str, dict[date, float]] = {}
        self.today: date | None = None
        self.rows: days.Rows = {}
        self.found: list[insight.Relation] = []
        self.picked: insight.Pair | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area, layout = scroll_page()
        outer.addWidget(area)

        frame, inside = card()
        row, self.strip_note = title_row(tr("每天和平时比"))
        self.strip_note.setTextFormat(Qt.TextFormat.RichText)
        self.strip_days = QComboBox()
        self.strip_days.setAccessibleName(tr("看多少天"))
        for count in (30, 90):
            self.strip_days.addItem(tr("最近 {count} 天", count=count), count)
        self.strip_days.currentIndexChanged.connect(self._show_strip)
        row.addWidget(self.strip_days)
        inside.addLayout(row)
        self.strip = StripChart(tr("每天各项指标和平时比"))
        self.strip_findings = FindingList()
        inside.addWidget(self.strip)
        inside.addWidget(self.strip_findings)
        layout.addWidget(frame)

        frame, inside = card()
        row, self.calendar_note = title_row(tr("一年日历"))
        self.picker = QComboBox()
        self.picker.setAccessibleName(tr("日历显示哪一项"))
        for key, name in CALENDAR:
            self.picker.addItem(name, key)
        self.picker.currentIndexChanged.connect(self._show_calendar)
        row.addWidget(self.picker)
        inside.addLayout(row)
        self.calendar = CalendarChart(tr("睡眠评分"))
        self.calendar.empty_text = tr("这一项还没有数据")
        inside.addWidget(self.calendar)
        layout.addWidget(frame)

        frame, inside = card()
        row, self.trend_note = title_row(tr("固定路线上的体能"))
        inside.addLayout(row)
        self.trend = TrendChart(tr("换算后的心率"), tr("次/分"))
        self.trend.empty_text = tr("同一条路线要有 {MIN_ROUTE} 次以上、跨 8 周以上才画", MIN_ROUTE=insight.MIN_ROUTE)
        self.trend_findings = FindingList()
        inside.addWidget(self.trend)
        inside.addWidget(self.trend_findings)
        layout.addWidget(frame)

        frame, inside = card()
        row, self.span_note = title_row(tr("作息"))
        self.span_note.setTextFormat(Qt.TextFormat.RichText)
        inside.addLayout(row)
        self.span = SpanChart(tr("每晚的睡眠时段"))
        self.span.LEFT = 46
        self.span_findings = FindingList()
        inside.addWidget(self.span)
        inside.addWidget(self.span_findings)
        layout.addWidget(frame)

        frame, inside = card()
        inside.addLayout(title_row(tr("每小时心率"), tr("最近 {NIGHTS} 天，当地时间，和上面的作息图日期对齐", NIGHTS=NIGHTS))[0])
        self.clock = HourChart(tr("每小时心率"))
        self.clock.empty_text = tr("还没有全天心率")
        inside.addWidget(self.clock)
        layout.addWidget(frame)

        frame, inside = card()
        row, self.relation_note = title_row(tr("哪些事一起变"), tr("点一行看散点，一个点是一天"))
        inside.addLayout(row)
        columns = QHBoxLayout()
        columns.setSpacing(18)
        left, right = QVBoxLayout(), QVBoxLayout()
        self.relations = RelationChart(tr("两项数据的相关"))
        self.relations.picked.connect(self._pick)
        self.short = label("", 12, muted=True)
        self.short.setWordWrap(True)
        left.addWidget(self.relations)
        left.addWidget(self.short)
        left.addStretch()
        self.pair_title = label("", 13, bold=True)
        self.scatter = ScatterChart(tr("散点"))
        self.pair_findings = FindingList()
        for widget in (self.pair_title, self.scatter, self.pair_findings):
            right.addWidget(widget)
        right.addStretch()
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        inside.addLayout(columns)
        note = label(tr("压力用清醒时中高压力所占的时间来算。相关只说明一起变，不说明谁造成谁。图上是和平时的差：平时指前后两周的中位数，再扣掉星期几的影响，避免季节和周末作息造成假象；"
                     "在外地倒时差的日子不算；同时比较很多对时更容易碰巧，已经校正。"), 12, muted=True)
        note.setWordWrap(True)
        inside.addWidget(note)
        layout.addWidget(frame)
        layout.addStretch()

    # ---- 刷新 ----
    def refresh(self, store: Store, facts: Facts) -> None:
        self.today = facts.today
        self.missing = missing_days(store, facts.today)
        self.values = {name: {date.fromisoformat(d): float(v) for d, row in facts.rows.items() if (v := row.get(column)) is not None}
                       for name, column in COLUMNS.items()}
        self.values["tense"] = {date.fromisoformat(d): v for d, row in facts.rows.items() if (v := insight.tense_share(row)) is not None}
        efforts: dict[date, float] = {}
        for item in facts.activities:
            if minutes := load.zone_minutes(item):
                day = date.fromisoformat(item["day"])
                efforts[day] = efforts.get(day, 0) + load.effort(minutes)
        self.values["effort"] = efforts
        self.rows = facts.rows
        self._show_strip()
        self._show_calendar()
        first = facts.today - timedelta(days=NIGHTS - 1)
        self.clock.set_data(days.hourly(store.samples_between("heart_rate", first, facts.today), days.zones(store, facts.rows, first, facts.today)),
                            first, facts.today)
        trend = insight.trend(facts.activities, facts.today)
        self._show_trend(facts, trend)
        self._show_span(facts)
        self.found, short = insight.relations_of(facts.rows, facts.activities, trend, facts.today)
        self._show_relations(short)

    @staticmethod
    def _metric_text(metric: Metric, value: float) -> str:
        return f"{value:.0f}%" if metric.unit == "%" else show(metric, value)

    def _show_strip(self) -> None:
        if self.today is None:
            return
        t, count = theme.current(), self.strip_days.currentData()
        lines = days.glance(self.rows, self.today, count)
        self.strip.set_data(lines, [self.values["effort"].get(self.today - timedelta(days=count - 1 - i), 0.0) for i in range(count)],
                            self.today, self._metric_text)
        self.strip_note.setText(tr('平时指之前 28 天&nbsp;&nbsp;<span style="color:{second}">■</span> 明显差&nbsp;&nbsp;<span style="color:{series}">■</span> 明显好&nbsp;&nbsp;淡色是略差、略好，'
                "灰色和平时一样",
                second=t.second, series=t.series))
        rough = days.rough_days(lines, self.today)
        dates = tr("、").join(f"{d.month}/{d.day}" for d in rough[-8:])
        text = (tr("这 {count} 天里有 {count2} 天至少 {ROUGH} 项同时明显比平时差：{part}{dates}。"
                "睡得差时这几项常常一起变差，不是各自独立的信号。",
                count=count, count2=len(rough), ROUGH=days.ROUGH, part=tr('最近的是 ') if len(rough) > 8 else '', dates=dates)
                if rough else tr("这 {count} 天里没有哪天有 {ROUGH} 项以上同时明显比平时差。", count=count, ROUGH=days.ROUGH))
        self.strip_findings.show_findings([Finding("info", text, own=True)] if any(any(line) for _, line in lines) else [])

    def _show_calendar(self) -> None:
        if self.today is None:
            return
        name, title = self.picker.currentData(), self.picker.currentText()
        values, text = self.values.get(name, {}), TEXT[name]
        self.calendar.setAccessibleName(UNITS.get(name, title))
        self.calendar.set_data(values, self.today - timedelta(days=364), self.today, text)
        shown = self.calendar.values
        words = []
        if shown:
            recent = [v for d, v in shown.items() if (self.today - d).days < 30]
            words.append(tr("{count} 天有数据，中位 {text}", count=len(shown), text=text(statistics.median(shown.values())))
                         + (tr("，最近 30 天 {text}", text=text(statistics.median(recent))) if len(recent) >= 7 else ""))
        if self.missing:
            words.append(tr("全天心率还有 {missing} 天没向佳明取过，每次同步取 {SINGLE_BATCH} 天", missing=self.missing, SINGLE_BATCH=SINGLE_BATCH))
        self.calendar_note.setText(tr("；").join(words))

    def _show_trend(self, facts: Facts, trend: insight.Trend | None) -> None:
        self.trend.set_data(trend.points if trend else [], trend.months if trend else [])
        if trend is None:
            self.trend_note.setText("")
            self.trend_findings.show_findings([])
            return
        sport = tr("骑行") if trend.kind == "bike" else tr("跑步")
        pace = tr("每小时 {value:.0f} 公里", value=trend.speed * 3.6) if trend.kind == "bike" else tr("每公里 {speed}", speed=workouts.pace(trend.speed))
        self.trend_note.setText(tr("{routes} 条常走的路线，{count} 次{sport}，都换算成{pace}时的心率；圆点连线是每月中位数",
                routes=trend.routes, count=len(trend.points), sport=sport, pace=pace))
        first, last = trend.points[0][0], trend.points[-1][0]
        found = [self._slope_text(trend.whole, tr("从 {first}到现在，", first=month_year(first)))]
        if trend.early and trend.late:
            before = max(d for d, _ in trend.points if d < trend.split)
            after = min(d for d, _ in trend.points if d >= trend.split)
            found.append(Finding("info", tr("分两段看：{first}{early}；{after}{late}。",
                    first=month_span(first, before), early=self._short_slope(trend.early), after=month_span(after, last), late=self._short_slope(trend.late))))
        if share := insight.intensity_share(facts.activities, trend.kind):
            found.append(Finding("info", tr("{sport}占你运动中第 3 区以上时间的 {share:.0%}；这类时间平均每周 {share2:.0f} 分钟。",
                    sport=sport, share=share[0], share2=share[1])))
        self.trend_findings.show_findings(found)

    @staticmethod
    def _short_slope(slope: insight.Slope) -> str:
        span = tr("95% 区间 {low:+.1f} 到 {high:+.1f}", low=slope.low, high=slope.high)
        return tr("每月 {value:+.1f} 次（{span}{part}）", value=slope.value, span=span, part='' if slope.sure else tr('，看不出明显变化')).replace("-", "−")

    @staticmethod
    def _slope_text(slope: insight.Slope, when: str) -> Finding:
        span = tr("95% 区间 {low:+.1f} 到 {high:+.1f} 次", low=slope.low, high=slope.high).replace("-", "−")
        if not slope.sure:
            return Finding("info", tr("{when}同样速度下的心率看不出明显变化（每月 {value:+.1f} 次，{span}）。", when=when, value=slope.value, span=span).replace("-", "−"))
        better = slope.value < 0
        return Finding("good" if better else "info",
                       tr("{when}同样速度下的心率平均每月{change}（{span}），", when=when, span=span,
                          change=tr("低 {n:.1f} 次", n=abs(slope.value)) if better else tr("高 {n:.1f} 次", n=abs(slope.value)))
                       + (tr("体能比那时好。") if better else tr("体能可能不如那时，天热、逆风或载重也会造成。")), "固定强度心率")

    def _show_span(self, facts: Facts) -> None:
        t, found = theme.current(), insight.nights(facts.rows, facts.today, NIGHTS, self.work_days)
        by_day, columns = {n.day: n for n in found}, []
        days = [facts.today - timedelta(days=NIGHTS - 1 - i) for i in range(NIGHTS)]
        for day in days:
            night = by_day.get(day)
            columns.append(([(-night.end, -night.start, "second" if night.free else "series")],
                            Tip(tr("{day}早上醒来", day=cn_date(day)), [(f"{insight.clock(night.start)}–{insight.clock(night.end)}", tr("入睡到醒来"), None),
                                                        (hours(night.end - night.start), tr("躺了多久"), None)])) if night else ([], None))
        if found:
            first = math.floor(min(n.start for n in found) / 120) * 120
            last = math.ceil(max(n.end for n in found) / 120) * 120
            ticks = [-m for m in range(last, first - 1, -120)]
        else:
            ticks = [0, 1]
        marks = [((i + 0.5) / NIGHTS, f"{d.month}/{d.day}") for i, d in enumerate(days) if (NIGHTS - 1 - i) % 14 == 0]
        gap = insight.shift(found)
        self.span.lines = [(-gap.work, "series"), (-gap.free, "second")] if gap else []
        self.span.set_data(columns, marks, ticks, lambda v: insight.clock(-v))
        self.span_note.setText(tr("最近 {NIGHTS} 晚，"
                '当地时间&nbsp;&nbsp;<span style="color:{series}">■</span> 第二天上班&nbsp;&nbsp;<span style="color:{second}">■</span> 第二天休息&nbsp;&nbsp;横线是睡眠中点',
                NIGHTS=NIGHTS, series=t.series, second=t.second))
        if gap is None:
            self.span_findings.show_findings([Finding("info", tr("上班日有 10 晚、休息日有 5 晚以上才比较。"))] if found else [])
            return
        size = abs(gap.gap)
        self.span_findings.show_findings([Finding(
            "good" if size < 30 else "info",
            tr("睡眠中点：上班日 {work}，休息日 {free}，", work=insight.clock(gap.work), free=insight.clock(gap.free))
            + (tr("{part} {size:.0f} 分钟。", part=tr('晚') if gap.gap > 0 else tr('早'), size=size) if size >= 5 else tr("基本一样。")), "作息时差")])

    # ---- 关系 ----
    @staticmethod
    def _name(pair: insight.Pair) -> str:
        return f"{pair.x_name} → {pair.y_name}"

    def _show_relations(self, short: list[insight.Pair]) -> None:
        pairs = [f.pair for f in self.found]
        chosen = pairs.index(self.picked) if self.picked in pairs else 0
        self.relations.set_data([(self._name(f.pair), f.r, f.level) for f in self.found], chosen)
        self.relations.setVisible(bool(self.found))
        self.short.setText(tr("数据还不到 {MIN_PAIRS} 天、没有比较的：", MIN_PAIRS=insight.MIN_PAIRS) + tr("；").join(map(self._name, short)) + tr("。") if short else "")
        self.short.setVisible(bool(short))
        for widget in (self.pair_title, self.scatter, self.pair_findings):
            widget.setVisible(bool(self.found))
        if self.found:
            self._show_pair(self.found[chosen])

    def _pick(self, index: int) -> None:
        self.picked = self.found[index].pair
        self._show_pair(self.found[index])

    def _show_pair(self, found: insight.Relation) -> None:
        pair = found.pair
        self.pair_title.setText(self._name(pair))
        self.scatter.setAccessibleName(self._name(pair))
        self.scatter.set_data(found.points, found.groups, ticks_for(pair.x, [x for _, x, _ in found.points]),
                              ticks_for(pair.y, [y for *_, y in found.points]), (signed(pair.x), signed(pair.y)),
                              (tick_text(pair.x), tick_text(pair.y)), tr("{x_name}，和平时比", x_name=pair.x_name), tr("{y_name}，和平时比", y_name=pair.y_name))
        middles = tr("、").join(signed(pair.y, tr("持平"))(m) for *_, m in found.groups)
        order = tr("从早到晚") if pair.x == "bed" else tr("从低到高")
        text = tr("{x_name}{order}分三档，{y_name}和平时比依次是 {middles}（橙色横线，中位数）。",
                x_name=pair.x_name, order=order, y_name=pair.y_name, middles=middles)
        parts = tr("、").join(tr("{r:+.2f}（{a}）", r=r, a=month_span(a, b)) for a, b, r in found.parts).replace("-", "−")
        parts = tr("分三段看，相关依次是 {parts}，{part}。", parts=parts, part=tr('每段都看得出') if found.steady else tr('不是每段都看得出'))
        odds = tr("同时比较了 {count} 对，校正后碰巧出现的概率", count=len(self.found))
        unsure = tr("{odds}约 {chance:.1%}，要低于 {SURE:.0%}（界限是本程序定的）才算较可靠。", odds=odds, chance=found.chance, SURE=insight.SURE) if found.chance >= insight.SURE else ""
        text += {"clear": tr("{odds}低于 {SURE:.0%}。{parts}", odds=odds, SURE=insight.SURE, parts=parts), "hint": tr("{unsure}{parts}数据多了会自动重算。", unsure=unsure, parts=parts),
                 "none": tr("看不出稳定的关系，差别可能是碰巧。")}[found.level]
        why = "压力与睡眠" if {pair.x, pair.y} in ({"tense", "score"}, {"tense", "sleep"}) else ""
        self.pair_findings.show_findings([Finding("info", text, why)])
