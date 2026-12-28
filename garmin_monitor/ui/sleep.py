"""睡眠页：总分、分项、睡够没有、规律度、评价和趋势。"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .. import sleep
from ..analysis import hours
from ..db import Store
from ..facts import Facts
from ..i18n import date_text, tr
from ..parse import local_time
from . import theme
from .charts import LineChart
from .widgets import Fact, FindingList, Ring, card, label, scroll_page, title_row

TREND = 30


def cn_date(day: date) -> str:
    return date_text(day, weekday=True)


class SleepPage(QWidget):
    moved = Signal()  # 换了一晚，需要重新读数据

    def __init__(self) -> None:
        super().__init__()
        self.night: date | None = None  # None 表示跟着最近一晚
        self.latest: date | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area, layout = scroll_page()
        outer.addWidget(area)

        frame, inside = card()
        row = QHBoxLayout()
        self.day = label("", 13, bold=True)
        self.previous, self.following = QPushButton(tr("前一晚")), QPushButton(tr("后一晚"))
        self.previous.clicked.connect(lambda: self._move(-1))
        self.following.clicked.connect(lambda: self._move(1))
        row.addWidget(self.day)
        row.addStretch()
        row.addWidget(self.previous)
        row.addWidget(self.following)
        inside.addLayout(row)
        body = QHBoxLayout()
        body.setSpacing(24)
        self.ring = Ring(tr("睡眠评分"), 136)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.grade, self.feedback, self.times = label("", 20, bold=True), label("", 13), label("", 12, muted=True)
        self.times.setWordWrap(True)
        words.addStretch()
        for widget in (self.grade, self.feedback, self.times):
            words.addWidget(widget)
        words.addStretch()
        self.parts = QGridLayout()
        self.parts.setHorizontalSpacing(18)
        self.parts.setVerticalSpacing(5)
        body.addWidget(self.ring)
        body.addLayout(words, 2)
        body.addLayout(self.parts, 3)
        inside.addLayout(body)
        layout.addWidget(frame)

        frame, inside = card()
        inside.addLayout(title_row(tr("睡够了吗"), tr("和 WHOOP 看的四项相同，另加睡眠债和今晚的建议"))[0])
        facts = QHBoxLayout()
        facts.setSpacing(16)
        self.facts = {key: Fact(title) for key, title in (
            ("enough", tr("睡眠充足度")), ("steady", tr("规律指数")), ("share", tr("睡眠效率")),
            ("stress", tr("睡眠压力")), ("debt", tr("近 7 晚睡眠债")), ("bed", tr("今晚建议上床")))}
        for fact in self.facts.values():
            facts.addWidget(fact, 1)
        inside.addLayout(facts)
        layout.addWidget(frame)

        frame, inside = card()
        inside.addLayout(title_row(tr("评价"))[0])
        self.findings = FindingList()
        inside.addWidget(self.findings)
        layout.addWidget(frame)

        charts = QHBoxLayout()
        charts.setSpacing(12)
        self.trend = LineChart(tr("睡眠评分"), tr("分"), height=180)
        self.pulse = LineChart(tr("睡眠中的心率"), tr("次/分"), height=180, area=True)
        self.pulse.empty_text = tr("这一晚没有全天心率")
        for title, note, chart in ((tr("睡眠评分"), tr("最近 {TREND} 晚", TREND=TREND), self.trend), (tr("睡眠中的心率"), tr("次/分"), self.pulse)):
            frame, inside = card()
            inside.addLayout(title_row(title, note)[0])
            inside.addWidget(chart)
            charts.addWidget(frame, 1)
        layout.addLayout(charts)
        layout.addStretch()

    def _move(self, step: int) -> None:
        if self.latest is None:
            return
        day = (self.night or self.latest) + timedelta(days=step)
        self.night = None if day >= self.latest else day
        self.moved.emit()

    def refresh(self, store: Store, facts: Facts) -> None:
        nights = [d for d, row in facts.rows.items() if row.get("sleep_min") is not None]
        self.latest = date.fromisoformat(max(nights)) if nights else None
        day = self.night or self.latest
        self.following.setEnabled(bool(self.latest and day < self.latest))
        self.previous.setEnabled(bool(nights) and day.isoformat() > min(nights))
        row = facts.row(day) if day else {}
        self.day.setText(tr("{day}早上醒来的这一晚", day=cn_date(day)) if day else tr("睡眠"))
        self._show_score(store, day, row)
        self._show_facts(facts, day, row)
        self.findings.show_findings(sleep.review(facts.rows, day, facts.activities) if day else [])
        self._show_charts(store, facts, day, row)

    def _show_score(self, store: Store, day: date | None, row: dict) -> None:
        score, body = row.get("sleep_score"), store.body("sleep", day) if day else None
        if score is None:
            self.ring.show_value(None, "—")
            self.grade.setText(tr("这一晚没有睡眠数据") if not row.get("sleep_min") else tr("手表没有给出评分"))
        else:
            name, color = sleep.grade(score)
            self.ring.show_value(score / 100, str(score), color)
            self.grade.setText(name)
        self.feedback.setText(sleep.feedback(body))
        if row.get("start_ts") and row.get("end_ts"):
            start, end = (local_time(row[k], row.get("tz")) for k in ("start_ts", "end_ts"))
            place = tr("当地时间 ") if abs((end - datetime.fromtimestamp(row["end_ts"])).total_seconds()) >= 1800 else ""
            nap = tr("，白天小睡 {hours}", hours=hours(row['nap_min'])) if row.get("nap_min") else ""
            self.times.setText(tr("{place}{start:%H:%M} 入睡，{end:%H:%M} 醒来，睡了 {hours}{nap}",
                    place=place, start=start, end=end, hours=hours(row['sleep_min']), nap=nap))
        else:
            self.times.setText("")
        while self.parts.count():
            old = self.parts.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        t = theme.current()
        for i, part in enumerate(sleep.score_parts(body, row)):
            mark = label(f"● {part.grade}", 12)
            mark.setTextFormat(Qt.TextFormat.RichText)
            mark.setText(f'<span style="color:{t.color(part.color).name()}">●</span> {part.grade}')
            for column, widget in enumerate((label(part.label, 12, muted=True), label(part.value, 12, bold=True),
                                             label(tr("理想 {ideal}", ideal=part.ideal) if part.ideal else "", 12, muted=True), mark)):
                self.parts.addWidget(widget, i, column)

    def _show_facts(self, facts: Facts, day: date | None, row: dict) -> None:
        show = self.facts
        need, share = row.get("need_min"), sleep.efficiency(row)
        steady = sleep.regularity(facts.rows, day) if day else None
        owed = sleep.debt(facts.rows, day) if day else None
        show["enough"].show_fact(f"{row['sleep_min'] / need:.0%}" if need and row.get("sleep_min") else "",
                                 tr("需要 {need}（佳明估算）", need=hours(need)) if need else tr("手表没有给出睡眠需求"))
        show["steady"].show_fact(f"{steady:.0f}" if steady is not None else "", tr("最近 7 晚，满分 100"))
        show["share"].show_fact(f"{share:.0%}" if share is not None else "", tr("85% 以上为好"))
        show["stress"].show_fact(f"{row['sleep_stress']:.0f}" if row.get("sleep_stress") else "", tr("佳明压力值，越低越好"))
        show["debt"].show_fact(hours(owed) if owed else tr("没有") if owed is not None else "", tr("比基线需求少睡的总和"))
        window = sleep.bed_window(row) if day == facts.today else ""
        show["bed"].show_fact(window, tr("需要睡 {hours}", hours=hours(row['next_need'])) if window and row.get("next_need") else
                              tr("只在当天早上的数据里有"))

    def _show_charts(self, store: Store, facts: Facts, day: date | None, row: dict) -> None:
        end = day or facts.today
        days = [end - timedelta(days=TREND - 1 - i) for i in range(TREND)]
        self.trend.set_data([(i / (TREND - 1), facts.row(d).get("sleep_score"), cn_date(d)) for i, d in enumerate(days)],
                            [(i / (TREND - 1), f"{days[i].month}/{days[i].day}") for i in range(1, TREND, 7)], ticks=[0, 20, 40, 60, 80, 100])
        points, labels = [], []
        if row.get("start_ts") and row.get("end_ts"):
            start, stop = row["start_ts"], row["end_ts"]
            samples = store.samples("heart_rate", day - timedelta(days=1)) + store.samples("heart_rate", day)
            last = None
            for ts, bpm in samples:
                if not start <= ts <= stop:
                    continue
                if last is not None and ts - last > 12 * 60:
                    points.append(((ts - start) / (stop - start), None, ""))
                points.append(((ts - start) / (stop - start), bpm, f"{local_time(ts, row.get('tz')):%H:%M}"))
                last = ts
            began = local_time(start, row.get("tz"))
            mark = began.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            while (passed := (mark - began).total_seconds()) < stop - start:
                labels.append((passed / (stop - start), f"{mark:%H:%M}"))
                mark += timedelta(hours=2)
        self.pulse.set_data(points, labels, pad=3)
