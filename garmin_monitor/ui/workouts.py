"""运动页：本周小结、体能曲线、每次运动的评价和分段。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .. import workouts
from ..db import Store
from ..facts import Facts
from ..i18n import tr
from ..load import strain, zone_minutes
from ..workouts import duration, family, pace
from .charts import LineChart, LinesChart
from .map import RouteMap
from .sleep import cn_date
from .widgets import Fact, FindingList, Table, ZoneBar, card, label, scroll_page, title_row
from . import theme

CURVE_DAYS, WARMING = 120, 42  # 曲线画多少天；开头六周还没积累够，不画
LISTED = 60


class WorkoutPage(QWidget):
    picked = Signal(str)
    map_switched = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.chosen: str | None = None  # None 表示最近一次
        self.week_back = 0
        self.ids: list[str] = []
        self.filling = False
        self.path: list[list[float | None]] = []
        self.length = 1.0
        self.zone_of: Callable[[float], int] = lambda _: 0
        self.zones_now = None  # 这次运动用的心率区间
        self.load_paths: Callable[[], list] = list  # 由主窗口换成读数据库
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area, layout = scroll_page()
        outer.addWidget(area)
        layout.addLayout(self._build_top())
        layout.addWidget(self._build_detail())
        frame, inside = card()
        row, self.list_note = title_row(tr("运动记录"))
        inside.addLayout(row)
        self.table = Table([tr("运动"), tr("日期"), tr("时长"), tr("距离"), tr("平均心率"), tr("负荷")], select=True)
        self.table.setFixedHeight(300)
        self.table.itemSelectionChanged.connect(self._select)
        inside.addWidget(self.table)
        layout.addWidget(frame)
        layout.addStretch()

    def _build_top(self) -> QHBoxLayout:
        top = QHBoxLayout()
        top.setSpacing(12)
        frame, inside = card()
        row, self.week_note = title_row(tr("每周小结"))
        self.earlier, self.later = QPushButton(tr("前一周")), QPushButton(tr("后一周"))
        self.earlier.clicked.connect(lambda: self._week(1))
        self.later.clicked.connect(lambda: self._week(-1))
        row.addWidget(self.earlier)
        row.addWidget(self.later)
        inside.addLayout(row)
        self.week_total = label("", 18, bold=True)
        self.week_parts = label("", 12, muted=True)
        self.week_parts.setWordWrap(True)
        self.week_findings = FindingList()
        for widget in (self.week_total, self.week_parts, self.week_findings):
            inside.addWidget(widget)
        inside.addStretch()
        top.addWidget(frame, 1)

        frame, inside = card()
        inside.addLayout(title_row(tr("体能与疲劳"), tr("按公开的模型计算，不等于 Strava 的数值"))[0])
        self.form = label("", 18, bold=True)
        self.legend = label("", 12, muted=True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.curve = LinesChart(tr("体能与疲劳"), height=190)
        self.curve.y_text = lambda v: f"{v:.0f}"
        self.curve.empty_text = tr("有 6 周以上的运动记录后才画")
        self.curve_basis = FindingList()
        for widget in (self.form, self.legend, self.curve, self.curve_basis):
            inside.addWidget(widget)
        top.addWidget(frame, 1)
        return top

    def _build_detail(self) -> QWidget:
        frame, inside = card()
        self.when = label("", 12, muted=True)
        self.headline = label("", 20, bold=True)
        inside.addWidget(self.when)
        inside.addWidget(self.headline)
        self.facts_row = QGridLayout()
        self.facts_row.setHorizontalSpacing(16)
        self.facts = [Fact("") for _ in range(8)]
        for i, fact in enumerate(self.facts):
            self.facts_row.addWidget(fact, i // 8, i % 8)
        inside.addLayout(self.facts_row)
        self.zones = ZoneBar()
        inside.addWidget(self.zones)
        inside.addSpacing(4)
        self.findings = FindingList()
        inside.addWidget(self.findings)
        inside.addWidget(self._build_map())
        charts = QHBoxLayout()
        self.pulse = LineChart(tr("心率"), tr("次/分"), height=170)
        self.pulse.RIGHT = 40  # 右边写区间名
        self.speed = LineChart(tr("速度"), "", height=170)
        self.charts = QWidget()
        charts.setContentsMargins(0, 0, 0, 0)
        self.speed_title = label("", 12, bold=True)
        for title, chart in ((label(tr("心率（次/分）"), 12, bold=True), self.pulse), (self.speed_title, self.speed)):
            box = QWidget()
            column = QVBoxLayout(box)
            column.setContentsMargins(0, 0, 0, 0)
            column.addWidget(title)
            column.addWidget(chart)
            charts.addWidget(box, 1)
        self.speed_box = box  # 泳池游泳没有逐秒速度，整块收起来
        self.height_title = label("", 12, bold=True)
        self.height_chart = LineChart(tr("海拔"), tr("米"), height=110, area=True)
        whole = QVBoxLayout(self.charts)
        whole.setContentsMargins(0, 0, 0, 0)
        for part in (charts, self.height_title, self.height_chart):
            whole.addLayout(part) if part is charts else whole.addWidget(part)
        self.curves = (self.pulse, self.speed, self.height_chart)
        for chart in self.curves:
            chart.hovered.connect(self._show_mark)
        inside.addWidget(self.charts)
        self.splits = Table([tr("分段"), tr("用时"), tr("配速"), tr("平均心率"), tr("爬升")])
        inside.addWidget(self.splits)
        self.track_note = label("", 12, muted=True)
        inside.addWidget(self.track_note)
        return frame

    def _build_map(self) -> QWidget:
        self.map_box = QWidget()
        column = QVBoxLayout(self.map_box)
        column.setContentsMargins(0, 4, 0, 4)
        row = QHBoxLayout()
        self.scope, self.coloring = QComboBox(), QComboBox()
        self.scope.setAccessibleName(tr("地图范围"))
        self.coloring.setAccessibleName(tr("路线颜色"))
        self.scope.addItems([tr("这次的路线"), tr("所有路线")])
        self.coloring.addItems([tr("按心率区间上色"), tr("按速度上色")])
        self.map_key = label("", 12, muted=True)
        self.map_key.setTextFormat(Qt.TextFormat.RichText)
        self.online = QCheckBox(tr("加载地图底图（联网）"))
        self.online.setToolTip(tr("会向 OpenStreetMap 的服务器请求你正在看的区域，它能知道大致位置；路线、心率和账号都不会发出去。"))
        self.map = RouteMap()
        self.scope.currentIndexChanged.connect(self._draw_map)
        self.coloring.currentIndexChanged.connect(self._draw_map)
        self.online.toggled.connect(self._map_toggled)
        for widget in (label(tr("路线"), 12, bold=True), self.scope, self.coloring, self.map_key):
            row.addWidget(widget)
        row.addStretch()
        row.addWidget(self.online)
        for text, name, action in (("−", tr("缩小"), lambda: self.map.zoom_by(-1)), ("+", tr("放大"), lambda: self.map.zoom_by(1)), (tr("整条"), tr("回到整条路线"), self.map.reset)):
            button = QPushButton(text)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.clicked.connect(action)
            row.addWidget(button)
        column.addLayout(row)
        column.addWidget(self.map)
        self.map_note = label("", 11, muted=True)
        self.map_note.setTextFormat(Qt.TextFormat.RichText)
        self.map_note.setOpenExternalLinks(True)
        column.addWidget(self.map_note)
        return self.map_box

    def set_online(self, on: bool) -> None:
        """按设置恢复开关，不当成用户点的。"""
        self.online.blockSignals(True)
        self.online.setChecked(on)
        self.online.blockSignals(False)
        self._show_online(on)

    def _map_toggled(self, on: bool) -> None:
        self._show_online(on)
        self.map_switched.emit(on)

    def _show_online(self, on: bool) -> None:
        self.map.set_online(on)
        color = theme.current().series
        self.map_note.setText(tr("点一下地图后可以用滚轮缩放，拖动移动。") + (
            tr('底图 © <a href="https://www.openstreetmap.org/copyright" style="color:{color}">OpenStreetMap 贡献者</a>，'
                    '<a href="https://www.openstreetmap.org/fixthemap" style="color:{color}">报告地图错误</a>',
                    color=color) if on else
            tr("现在没有联网，只画路线形状。")))

    def _draw_map(self) -> None:
        """这次的路线按心率或速度分五档上色；所有路线叠在一起，走得越多颜色越实。"""
        t, everything = theme.current(), self.scope.currentIndex() == 1
        self.coloring.setVisible(not everything)
        if everything:
            paths = self.load_paths()
            self.map_key.setText(tr("{count} 条，走得越多颜色越实", count=len(paths)))
            self.map.show_paths([[(p[1], p[2], -1) for p in path] for path in paths], single=False)
            return
        path, words = self.path, (tr("1 区"), tr("2 区"), tr("3 区"), tr("4 区"), tr("5 区"))
        if self.coloring.currentIndex() == 0:
            levels = [min(4, max(0, self.zone_of(p[3]) - 1)) if p[3] else -1 for p in path]
        else:
            speeds = sorted(p[4] for p in path if p[4] is not None and p[4] > 0.3)
            cuts = [speeds[len(speeds) * i // 5] for i in range(1, 5)] if speeds else []
            levels = [sum(p[4] >= c for c in cuts) if p[4] is not None and cuts else -1 for p in path]
            words = (tr("速度慢"), "", "", "", tr("快（一半路程在 {value:.0f} 公里/时以上）", value=speeds[len(speeds) // 2] * 3.6)) if speeds else ("",) * 5
        self.map_key.setText("&nbsp;".join(f'<span style="color:{getattr(t, f"z{i}")}">■</span>{w}' for i, w in enumerate(words, 1)))
        self.map.show_paths([[(p[1], p[2], level) for p, level in zip(path, levels)]] if path else [])

    def _show_mark(self, index: int | None) -> None:
        """鼠标在曲线上移动时，在地图上标出那一刻的位置。"""
        chart = self.sender()
        for other in self.curves:
            if other is not chart:
                other.follow(index)
        if index is None or not self.path or self.scope.currentIndex() == 1 or index >= len(chart.points):
            self.map.show_mark(None)
            return
        minute = chart.points[index][0] * self.length
        near = min(self.path, key=lambda p: abs(p[0] - minute))
        self.map.show_mark((near[1], near[2]))

    # ---- 刷新 ----
    def refresh(self, store: Store, facts: Facts) -> None:
        self._show_online(self.online.isChecked())
        self._show_week(facts)
        self._show_curve(facts)
        shown = list(reversed(facts.activities))[:LISTED]
        self.ids = [a["id"] for a in shown]
        self.list_note.setText(tr("最近 {count} 次，点一行看评价", count=len(shown)) + (
            tr("；另有 {repeated} 条和别的记录时间重叠，没有重复计入", repeated=facts.repeated) if facts.repeated else ""))
        self.filling = True
        self.table.fill([[workouts.title(a), a["day"], duration(a["seconds"]) if a.get("seconds") else "",
                          tr("{value:.2f} 公里", value=a['distance'] / 1000) if a.get("distance") else "",
                          f"{a['avg_hr']:.0f}" if a.get("avg_hr") else "",
                          f"{strain(workouts.effort(z)):.1f}" if (z := zone_minutes(a)) else ""] for a in shown], fit=False)
        if self.chosen not in self.ids:
            self.chosen = None
        if self.ids:
            self.table.selectRow(self.ids.index(self.chosen) if self.chosen else 0)
        self.filling = False
        item = next((a for a in shown if a["id"] == self.chosen), shown[0] if shown else None)
        self._show_item(store, facts, item)

    def _select(self) -> None:
        row = self.table.currentRow()
        if self.filling or not 0 <= row < len(self.ids):
            return
        self.chosen = self.ids[row] if row else None
        self.picked.emit(self.ids[row])

    def _week(self, step: int) -> None:
        self.week_back = max(0, self.week_back + step)
        self.picked.emit(self.chosen or "")

    def _show_week(self, facts: Facts) -> None:
        week = workouts.week(facts.today - timedelta(days=7 * self.week_back), facts.activities, facts.rows)
        end = week.start + timedelta(days=6)
        self.later.setEnabled(self.week_back > 0)
        self.week_note.setText(f"{week.start.month}/{week.start.day}–{end.month}/{end.day}" + (tr("（本周）") if not self.week_back else ""))
        self.week_total.setText(tr("{count} 次，共 {seconds}", count=week.count, seconds=duration(week.seconds)) if week.count else tr("这一周没有运动记录"))
        self.week_parts.setText(tr("　").join(tr("{name} {value:.1f} 公里", name=name, value=metres / 1000) for name, metres in week.distances.items()))
        self.week_parts.setVisible(bool(week.distances))
        self.week_findings.show_findings(workouts.week_findings(week, facts.today))

    def _show_curve(self, facts: Facts) -> None:
        t = theme.current()
        curve = facts.curve[WARMING:][-CURVE_DAYS:]
        self.curve.set_data([cn_date(f.day) for f in curve],
                            [(tr("体能"), "series", [f.fitness for f in curve]), (tr("疲劳"), "second", [f.fatigue for f in curve])],
                            [(i / max(1, len(curve) - 1), f"{f.day.month}/{f.day.day}") for i, f in enumerate(curve) if (len(curve) - 1 - i) % 21 == 0])
        self.legend.setText(tr('<span style="color:{series}">━</span> 体能（42 天）&nbsp;&nbsp;<span style="color:{second}">━</span> 疲劳（7 天）',
                series=t.series, second=t.second))
        hint = workouts.zone_checks(facts.zones_for, facts.activities)
        if curve:
            now = curve[-1]
            self.form.setText(tr("体能 {fitness:.0f}　疲劳 {fatigue:.0f}　状态 {form:+.0f}", fitness=now.fitness, fatigue=now.fatigue, form=now.form))
            self.curve_basis.show_findings([workouts.Finding("info", workouts.form_text(now.fitness, now.fatigue) + tr("。"), "体能模型", True), *hint])
        else:
            self.form.setText(tr("数据还在积累"))
            self.curve_basis.show_findings(hint)

    def _show_item(self, store: Store, facts: Facts, item: dict | None) -> None:
        self.map_box.setVisible(False)
        for widget in (self.charts, self.splits, self.track_note, self.when):
            widget.setVisible(item is not None)
        if item is None:
            self.headline.setText(tr("还没有运动记录"))
            self.zones.show_minutes(None)
            self.findings.show_findings([])
            for fact in self.facts:
                fact.hide()
            return
        track = store.track(item["id"])
        review = workouts.review(item, facts.activities, facts.rows, track, facts.points())
        start = workouts.started(item)
        self.when.setText(f"{workouts.title(item)} · {cn_date(start.date())} {start:%H:%M}")
        self.headline.setText(review.headline)
        self._show_numbers(item, review)
        self.zones.show_minutes(zone_minutes(item))
        self.findings.show_findings(review.findings)
        self.path, self.zone_of = (track or {}).get("path") or [], facts.zones_for(item["type"]).index
        self.zones_now = facts.zones_for(item["type"])
        self.map_box.setVisible(bool(self.path) or self.scope.currentIndex() == 1)
        self._draw_map()
        self._show_track(item, track)

    def _show_numbers(self, item: dict, review: workouts.Review) -> None:
        speed, speed_name = workouts.speed_text(item)
        effects = [f"{name} {item[key]:.1f}" for key, name in (("aerobic", tr("有氧")), ("anaerobic", tr("无氧"))) if item.get(key)]
        cells = [
            (tr("时长"), duration(item["seconds"]) if item.get("seconds") else "",
             tr("移动 {duration}", duration=duration(item['moving'])) if item.get("moving") and workouts.moving(item) and item["seconds"] - item["moving"] >= 60 else ""),
            (tr("距离"), tr("{value:.2f} 公里", value=item['distance'] / 1000) if item.get("distance") else "", ""),
            (speed_name, speed, ""),
            (tr("平均心率"), f"{item['avg_hr']:.0f}" if item.get("avg_hr") else "", tr("最高 {max_hr:.0f}", max_hr=item['max_hr']) if item.get("max_hr") else ""),
            (tr("用力分"), f"{review.effort:.0f}" if review.effort is not None else "",
             tr("佳明训练负荷 {device_load:.0f}", device_load=item['device_load']) if item.get("device_load") else ""),
            (tr("训练效果"), workouts.effect_text(max(item.get("aerobic") or 0, item.get("anaerobic") or 0) or None), tr("，").join(effects)),
            (tr("爬升"), tr("{ascent:.0f} 米", ascent=item['ascent']) if item.get("ascent") else "", ""),
            (tr("功率"), tr("{power:.0f} 瓦", power=item['power']) if item.get("power") else "", ""),
            (tr("动作"), tr("{sets} 组", sets=item['sets']) if item.get("sets") else "", tr("共 {reps} 次", reps=item['reps']) if item.get("reps") else ""),
            (tr("热量"), tr("{calories:.0f} 千卡", calories=item['calories']) if item.get("calories") else "", ""),
            (tr("身体电量"), f"{item['battery']:+.0f}" if item.get("battery") else "", tr("这次运动的变化")),
        ]
        cells = [c for c in cells if c[1]][:len(self.facts)]
        for i, fact in enumerate(self.facts):
            fact.setVisible(i < len(cells))
            if i < len(cells):
                fact.title.setText(cells[i][0])
                fact.show_fact(cells[i][1], cells[i][2])

    def _show_track(self, item: dict, track: dict | None) -> None:
        points = (track or {}).get("chart") or []
        self.charts.setVisible(bool(points))
        paced = family(item["type"])[0] in (*workouts.RUNS, "walk", "hike")
        if points:
            end = self.length = points[-1][0] or 1
            step = next(s for s in (5, 10, 15, 30, 60, 120, 600) if end / s <= 8)
            labels = [(m / end, tr("{m} 分", m=m)) for m in range(0, int(end) + 1, step)]
            floors = self.zones_now.floors if self.zones_now else ()
            self.pulse.bands = [(low, high, f"z{i}", tr("{i} 区", i=i)) for i, (low, high) in enumerate(zip(floors, [*floors[1:], 999]), 1)]
            self.pulse.set_data([(m / end, bpm, tr("{m:.0f} 分钟", m=m)) for m, bpm, *_ in points], labels, pad=5)
            heights = [h for *_, h in points if h is not None]
            for widget in (self.height_title, self.height_chart):
                widget.setVisible(bool(heights))
            if heights:  # 至少留 20 米的范围，平路才不会画得像山
                self.height_title.setText(tr("海拔（米）　最低 {heights:.0f}，最高 {heights2:.0f}", heights=min(heights), heights2=max(heights)))
                self.height_chart.set_data([(m / end, h, tr("{m:.0f} 分钟", m=m)) for m, *_, h in points], labels, pad=max(2.0, (20 - max(heights) + min(heights)) / 2))
            speeds = [s for _, _, s, _ in points if s and s > 0.3]
            self.speed_box.setVisible(bool(speeds))
            self.speed_title.setText(tr("配速（每公里）") if paced else tr("速度（公里/时）"))
            self.speed.setAccessibleName(tr("配速") if paced else tr("速度"))
            self.speed.unit = tr("每公里") if paced else tr("公里/时")
            if paced and speeds:
                slow = min(20 * 60, max(1000 / v for v in speeds))
                fast = min(1000 / v for v in speeds)
                gap = next(g for g in (15, 30, 60, 120, 300, 1200) if (slow - fast) / g <= 5)
                marks = list(range(int(fast // gap) * gap or gap, int(slow // gap + 2) * gap, gap))
                self.speed.y_text = self.speed.value_text = lambda v: pace(v) if v else ""
                self.speed.set_data([(m / end, max(s, 1000 / marks[-1]) if s and s > 0.3 else None, tr("{m:.0f} 分钟", m=m)) for m, _, s, _ in points],
                                    labels, ticks=[1000 / m for m in reversed(marks)])
            else:
                self.speed.y_text = lambda v: f"{v:g}"
                self.speed.value_text = lambda v: f"{v:.1f}"
                self.speed.set_data([(m / end, s * 3.6 if s is not None else None, tr("{m:.0f} 分钟", m=m)) for m, _, s, _ in points], labels, floor=0, pad=1)
        splits = (track or {}).get("splits") or []
        self.splits.setVisible(bool(splits))
        rows, total = [], 0
        for split in splits:
            total += split["meters"]
            speed = split["meters"] / split["seconds"] if split["seconds"] else 0
            rows.append([tr("{value:g} 公里", value=total / 1000) if split["meters"] == track["step"] else tr("最后 {meters} 米", meters=split['meters']),
                         duration(split["seconds"]), (pace(speed) if paced else tr("{value:.1f} 公里/时", value=speed * 3.6)) if speed else "",
                         str(split["hr"] or ""), tr("{up} 米", up=split['up']) if split["up"] else ""])
        self.splits.horizontalHeaderItem(2).setText(tr("配速") if paced else tr("速度"))
        self.splits.fill(rows)
        why = (track or {}).get("drift_why")
        self.track_note.setText("" if track and not why else tr("没有算心率漂移：{why}。", why=tr(why)) if track else
                                tr("这次运动的原始文件还没下载，或者佳明那边没有，所以没有分段和曲线。"))
        self.track_note.setVisible(bool(self.track_note.text()))
