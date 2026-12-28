"""身体页：恢复与负荷的走势、健康指标、压力、最大摄氧量、慢呼吸练习。"""

from __future__ import annotations

import time
from datetime import date, timedelta

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..analysis import METRICS, VITALS, assess, show
from ..db import Store
from ..evidence import Finding
from ..facts import Facts
from ..i18n import tr
from . import theme
from .charts import ColumnChart, LineChart, Tip
from .sleep import cn_date
from .widgets import Fact, FindingList, card, label, scroll_page, title_row

DAYS = 30
STRESS = (("stress_rest", "z1", tr("休息"), 0), ("stress_low", "z2", tr("低"), 1), ("stress_medium", "z3", tr("中"), 2), ("stress_high", "z5", tr("高"), 3))
STEPS = ((2.0, tr("吸气")), (1.0, tr("再吸一小口")), (6.0, tr("慢慢呼气")))  # 循环叹息：两次吸气，一次长呼气


def stress_level(row: dict) -> float | None:
    """0–3：休息、低、中、高压力时长的加权平均。"""
    minutes = [(row.get(key) or 0, weight) for key, _, _, weight in STRESS]
    total = sum(m for m, _ in minutes)
    return sum(m * w for m, w in minutes) / total if total >= 60 else None


class Breather(QWidget):
    """跟着圆圈大小呼吸，5 分钟。"""

    LENGTH = 300

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName(tr("慢呼吸练习"))
        self.began: float | None = None
        self.timer = QTimer(self, interval=40)
        self.timer.timeout.connect(self._tick)
        self.setMinimumHeight(150)

    def sizeHint(self) -> QSize:
        return QSize(260, 150)

    def toggle(self) -> bool:
        self.began = None if self.began is not None else time.monotonic()
        self.timer.start() if self.began is not None else self.timer.stop()
        self.update()
        return self.began is not None

    def _tick(self) -> None:
        if self.began is not None and time.monotonic() - self.began >= self.LENGTH:
            self.toggle()
        self.update()

    def state(self, passed: float) -> tuple[str, float]:
        """此刻该做什么，以及圆圈大小（0–1）。"""
        at = passed % sum(s for s, _ in STEPS)
        if at < 2:
            return STEPS[0][1], 0.75 * at / 2
        if at < 3:
            return STEPS[1][1], 0.75 + 0.25 * (at - 2)
        return STEPS[2][1], 1 - (at - 3) / 6

    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        passed = time.monotonic() - self.began if self.began is not None else 0
        text, size = self.state(passed) if self.began is not None else (tr("5 分钟"), 0.6)
        radius = 34 + 34 * size
        p.setPen(QPen(t.color("series"), 2))
        p.setBrush(t.color("series", 0.12))
        p.drawEllipse(QPointF(self.width() / 2, self.height() / 2), radius, radius)
        p.setPen(t.color("ink"))
        p.setFont(theme.font(13, bold=True))
        p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, text)
        if self.began is not None:
            left = max(0, round(self.LENGTH - passed))
            p.setFont(theme.font(11))
            p.setPen(t.color("ink2"))
            p.drawText(QPointF(4, self.height() - 6), tr("还剩 {value}:{value2:02d}", value=left // 60, value2=left % 60))

    def hideEvent(self, event) -> None:
        if self.began is not None:
            self.toggle()
        super().hideEvent(event)


class BodyPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area, layout = scroll_page()
        outer.addWidget(area)

        frame, inside = card()
        row, self.vital_day = title_row(tr("健康指标"))
        inside.addLayout(row)
        facts = QHBoxLayout()
        self.vitals = {key: Fact(METRICS[key].label) for key in VITALS}
        self.skin = Fact(tr("皮肤温度"))
        self.skin.show_fact("—", tr("佳明的官方接口不提供"))
        for fact in (*self.vitals.values(), self.skin):
            facts.addWidget(fact, 1)
        inside.addLayout(facts)
        self.vital_findings = FindingList()
        inside.addWidget(self.vital_findings)
        layout.addWidget(frame)

        charts = QHBoxLayout()
        charts.setSpacing(12)
        self.recovery = ColumnChart(tr("恢复分"), height=180)
        self.strain = ColumnChart(tr("负荷分"), height=180)
        for title, note, chart in ((tr("恢复分"), tr("最近 {DAYS} 天，绿 67 以上，黄 34–66，红 33 以下", DAYS=DAYS), self.recovery),
                                   (tr("负荷分"), tr("最近 {DAYS} 天，0–21", DAYS=DAYS), self.strain)):
            frame, inside = card()
            inside.addLayout(title_row(title, note)[0])
            inside.addWidget(chart)
            charts.addWidget(frame, 1)
        layout.addLayout(charts)

        pair = QHBoxLayout()
        pair.setSpacing(12)
        frame, inside = card()
        row, self.stress_note = title_row(tr("压力"))
        inside.addLayout(row)
        self.stress_now = label("", 18, bold=True)
        self.stress_legend = label("", 12, muted=True)
        self.stress_legend.setTextFormat(Qt.TextFormat.RichText)
        self.stress = ColumnChart(tr("每天各级压力的时长"), height=170)
        for widget in (self.stress_now, self.stress_legend, self.stress):
            inside.addWidget(widget)
        pair.addWidget(frame, 3)
        frame, inside = card()
        inside.addLayout(title_row(tr("慢呼吸"), tr("吸气，再吸一小口，然后慢慢呼气"))[0])
        self.breather = Breather()
        self.breathe = QPushButton(tr("开始"))
        self.breathe.clicked.connect(self._breathe)
        self.breather.timer.timeout.connect(self._name_button)
        self.breath_basis = FindingList()
        inside.addWidget(self.breather, 1)
        inside.addWidget(self.breathe, 0, Qt.AlignmentFlag.AlignCenter)
        inside.addWidget(self.breath_basis)
        pair.addWidget(frame, 2)
        layout.addLayout(pair)

        frame, inside = card()
        inside.addLayout(title_row(tr("最大摄氧量和体能年龄"), tr("佳明估算"))[0])
        self.fitness = label("", 18, bold=True)
        self.vo2 = LineChart(tr("最大摄氧量"), tr("毫升/千克/分"), height=170)
        self.vo2.value_text = lambda v: f"{v:.1f}"
        self.vo2.empty_text = tr("还没有数据：带心率和定位跑步 10 分钟以上，佳明才会估算")
        self.vo2_findings = FindingList()
        for widget in (self.fitness, self.vo2, self.vo2_findings):
            inside.addWidget(widget)
        layout.addWidget(frame)
        layout.addStretch()

    def _breathe(self) -> None:
        self.breather.toggle()
        self._name_button()

    def _name_button(self) -> None:
        self.breathe.setText(tr("停止") if self.breather.began is not None else tr("开始"))

    def refresh(self, store: Store, facts: Facts) -> None:
        self._show_vitals(facts)
        self._show_scores(facts)
        self._show_stress(facts)
        self._show_fitness(store, facts)
        self.breath_basis.show_findings([Finding("info", tr("想放松、睡前或压力大时做。头晕就停下。"), "慢呼吸")])

    def _show_vitals(self, facts: Facts) -> None:
        known = [d for d, row in facts.rows.items() if row.get("sleep_min") is not None]
        day = date.fromisoformat(max(known)) if known else facts.today
        self.vital_day.setText(tr("{day}早上，和自己近 28 天比", day=cn_date(day)))
        odd = []
        for key, fact in self.vitals.items():
            result = assess(facts.rows, key, day, facts.today)
            if result.value is None:
                fact.show_fact("—", tr("没有数据，要在手表里打开睡眠血氧") if key == "sleep_spo2" else tr("没有数据"))
                continue
            usual = tr("平时 {metric}", metric=show(result.metric, result.baseline)) if result.baseline is not None else tr("历史不足，暂不比较")
            state = {"normal": tr("● 平时范围内"), "better": tr("✓ 好于平时"), "worse": tr("! 偏离平时")}.get(result.level, "")
            fact.show_fact(show(result.metric, result.value), f"{state}\n{usual}" if state else usual)
            if result.level == "worse":
                odd.append(result.metric.label)
        findings = []
        if len(odd) >= 2:
            findings.append(Finding("warn", tr("{odd}同时偏离平时。常见原因是太累、喝酒或快要生病，今天少练多歇；不舒服就去看医生。", odd=tr('、').join(odd)), "生理异常", True))
        elif odd:
            findings.append(Finding("info", tr("只有{odd}偏离平时，单项单日的波动很常见，看接下来几天。", odd=odd[0]), "HRV 解读"))
        elif known:
            findings.append(Finding("good", tr("各项都在平时范围内。")))
        breathing = facts.row(day).get("breathing")
        if breathing in ("MEDIUM", "HIGH"):
            findings.append(Finding("warn", tr("佳明提示夜里呼吸波动较多。经常出现时，建议去医院做睡眠检查；手表不能诊断。")))
        self.vital_findings.show_findings(findings)

    def _show_scores(self, facts: Facts) -> None:
        days = [facts.today - timedelta(days=DAYS - 1 - i) for i in range(DAYS)]
        labels = [((i + 0.5) / DAYS, f"{days[i].month}/{days[i].day}") for i in range(1, DAYS, 7)]
        scores, strains = [], []
        for day in days:
            result, load = facts.scores.get(day), facts.strains.get(day)
            scores.append(([(0, result.score, result.band[0])], Tip(cn_date(day), [(f"{result.score}%", result.band[1], None)])) if result else ([], None))
            strains.append(([(0, load, "series")], Tip(cn_date(day), [(f"{load:.1f}", tr("负荷"), None)])) if load else ([], None))
        self.recovery.set_data(scores, labels, [0, 25, 50, 75, 100])
        self.strain.set_data(strains, labels, [0, 7, 14, 21])

    def _show_stress(self, facts: Facts) -> None:
        t = theme.current()
        days = [facts.today - timedelta(days=DAYS - 1 - i) for i in range(DAYS)]
        columns = []
        for day in days:
            row, base, parts = facts.row(day), 0.0, []
            for key, color, _, _ in STRESS:
                if row.get(key):
                    parts.append((base / 60, (base + row[key]) / 60, color))
                    base += row[key]
            columns.append((parts, Tip(cn_date(day), [(tr("{value:.1f} 小时", value=row[key] / 60), name, t.color(color))
                                                      for key, color, name, _ in reversed(STRESS) if row.get(key)])))
        self.stress.set_data(columns, [((i + 0.5) / DAYS, f"{days[i].month}/{days[i].day}") for i in range(1, DAYS, 7)],
                             [0, 6, 12, 18, 24], lambda v: tr("{v:.0f} 时", v=v))
        self.stress_legend.setText("&nbsp;&nbsp;".join(f'<span style="color:{getattr(t, color)}">■</span> {name}' for _, color, name, _ in STRESS))
        now = stress_level(facts.row(facts.today))
        past = [s for i in range(1, 15) if (s := stress_level(facts.row(facts.today - timedelta(days=i)))) is not None]
        self.stress_now.setText(tr("今天到目前 {now:.1f}", now=now) if now is not None else tr("今天还没有数据"))
        self.stress_note.setText(tr("0–3，由佳明各级压力的时长折算") + (tr("；近 14 天平均 {value:.1f}", value=sum(past) / len(past)) if len(past) >= 7 else ""))

    def _show_fitness(self, store: Store, facts: Facts) -> None:
        found = [(date.fromisoformat(d), row["vo2max"]) for d, row in facts.rows.items() if row.get("vo2max")]
        findings = []
        if found:
            first, span = found[0][0], max(1, (facts.today - found[0][0]).days)
            marks = [first + timedelta(days=round(span * i / 5)) for i in range(6)]
            self.vo2.set_data([((d - first).days / span, v, cn_date(d)) for d, v in found],
                              [((d - first).days / span, f"{d.month}/{d.day}") for d in marks], pad=1)
            findings.append(Finding("info", tr("从 {found:.1f} 到 {found2:.1f}。看自己的变化，不要拿绝对值和别人比。", found=found[0][1], found2=found[-1][1]), "摄氧量误差"))
            findings.append(Finding("info", tr("它是和长期健康关系最明确的运动指标之一。"), "心肺体能"))
        else:
            self.vo2.set_data([], [])
        age = store.get_state("fitness_age")
        texts = [tr("最大摄氧量 {found:.1f}", found=found[-1][1])] if found else []
        if age:
            texts.append(tr("体能年龄 {age:.0f} 岁", age=age['age']) + (tr("（实际 {real:.0f} 岁）", real=age['real']) if age.get("real") else ""))
        self.fitness.setText(tr("　").join(texts) or tr("还没有数据"))
        self.vo2_findings.show_findings(findings)
