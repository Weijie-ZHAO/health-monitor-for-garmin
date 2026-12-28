"""主窗口：今天、睡眠、运动、身体、日志、提醒、实时、趋势、数据表。"""

from __future__ import annotations

import csv
import statistics
from datetime import date, datetime, timedelta

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .. import config, facts as gathering, sleep, workouts
from ..analysis import (
    METRICS, MIN_DAYS, PARTIAL_TODAY, TILES, Assessment, assess, baseline_values, hours, load_rows, morning_brief, show,
)
from ..day import timeline
from ..db import Store
from ..facts import Facts
from ..i18n import languages, tr
from ..load import strain_band
from ..recovery import MIN_NIGHTS, advice, target_strain
from . import theme
from .body import BodyPage
from .charts import ColumnChart, LineChart, Tip, nice_ticks
from .habits import HabitPage
from .live import LivePage
from .overview import DayChart
from .patterns import PatternPage
from .remind import RemindPage
from .sleep import SleepPage, cn_date
from .widgets import Ring, card, label, scroll_page
from .workouts import WorkoutPage

RANGES = (7, 30, 90)
STAGES = (("deep_min", "deep", tr("深睡")), ("rem_min", "rem", "REM"),
          ("light_min", "light", tr("浅睡")), ("awake_min", "awake", tr("清醒")))
TABLE = (
    ("day", tr("日期")), ("recovery", tr("恢复分")), ("strain", tr("负荷分")), ("sleep_min", tr("睡眠（分钟）")), ("sleep_score", tr("睡眠分数")), ("deep_min", tr("深睡（分钟）")),
    ("rem_min", tr("REM（分钟）")), ("light_min", tr("浅睡（分钟）")), ("awake_min", tr("清醒（分钟）")), ("hrv", tr("HRV（毫秒）")),
    ("resting_hr", tr("静息心率")), ("min_hr", tr("最低心率")), ("max_hr", tr("最高心率")), ("bb_max", tr("电量峰值")),
    ("bb_min", tr("电量谷值")), ("stress_avg", tr("平均压力")), ("steps", tr("步数")), ("intensity_min", tr("强度分钟")),
    ("respiration_avg", tr("平均呼吸")), ("spo2_avg", tr("平均血氧（%）")), ("need_min", tr("睡眠需求（分钟）")), ("nap_min", tr("小睡（分钟）")),
    ("sleep_stress", tr("睡眠压力")), ("sleep_resp", tr("睡眠呼吸")), ("moderate_min", tr("中等强度（分钟）")), ("vigorous_min", tr("高强度（分钟）")),
    ("stress_high", tr("高压力（分钟）")), ("floors", tr("爬楼")), ("calories", tr("热量（千卡）")), ("vo2max", tr("最大摄氧量")),
)
DECIMAL = ("strain", "sleep_resp", "vo2max")
STATUS = {  # 图标、文字、颜色。图标表示好坏，不表示数值涨跌
    "normal": ("●", tr("平时范围内"), "good"), "better": ("✓", tr("好于平时"), "good"),
    "worse": ("!", tr("不如平时"), "serious"), "high": ("↑", tr("高于平时"), "ink2"),
    "low": ("↓", tr("低于平时"), "ink2"),
}


class Dial(QFrame):
    """今天页顶部的一格：圆环、结论、几行说明。"""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(14)
        self.ring = Ring(title, 104)
        self.head, self.lines = label("", 15, bold=True), label("", 12, muted=True)
        self.head.setWordWrap(True)
        self.lines.setWordWrap(True)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(title, 12, muted=True))
        words.addWidget(self.head)
        words.addWidget(self.lines)
        words.addStretch()
        row.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(words, 1)

    def show_dial(self, share: float | None, text: str, color: str, head: str, lines: list[str]) -> None:
        self.ring.show_value(share, text, color)
        self.head.setText(head)
        self.lines.setText("\n".join(filter(None, lines)))


class Tile(QFrame):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        self.value, self.icon, self.note = label("—", 21, bold=True), label("", 12, bold=True), label("", 12, muted=True)
        self.note.setWordWrap(True)
        self.note.setAlignment(Qt.AlignmentFlag.AlignTop)
        row = QHBoxLayout()
        row.setSpacing(5)
        row.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.note, 1)
        layout.addWidget(label(title, 12, muted=True))
        layout.addWidget(self.value)
        layout.addLayout(row)
        layout.addStretch()

    def show_result(self, result: Assessment, goal: int | None, partial: bool) -> None:
        self.icon.hide()
        if result.value is None:
            self.value.setText("—")
            self.note.setText(tr("还没有数据"))
            return
        self.value.setText(show(result.metric, result.value))
        if partial:
            self.note.setText(tr("到目前为止") + (tr("，目标 {goal:,}", goal=goal) if goal else ""))
        elif result.level == "none":
            self.note.setText(tr("历史不足 7 天，暂不比较"))
        else:
            icon, text, color = STATUS[result.level]
            self.icon.setText(icon)
            self.icon.setStyleSheet(f"color: {theme.current().color(color).name()};")
            self.icon.show()
            self.note.setText(tr("{text}\n平时 {metric}", text=text, metric=show(result.metric, result.baseline)))


class SettingsDialog(QDialog):
    def __init__(self, settings: config.Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("设置"))
        self.setMinimumWidth(460)
        self.source, self.region, self.key = QComboBox(), QComboBox(), QLineEdit()
        self.source.addItem(tr("模拟数据"), "demo")
        self.source.addItem(tr("我的佳明账号"), "garmin")
        self.region.addItem(tr("国际区（connect.garmin.com）"), "com")
        self.region.addItem(tr("国区（connect.garmin.cn）"), "cn")
        self.source.setCurrentIndex(self.source.findData(settings.source))
        self.region.setCurrentIndex(self.region.findData(settings.region))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText(tr("留空则继续使用已保存的密钥"))
        form = QFormLayout()
        form.setSpacing(10)
        form.addRow(tr("数据来源"), self.source)
        form.addRow(tr("账号区域"), self.region)
        form.addRow(tr("Personal API 密钥"), self.key)
        self.language = QComboBox()
        self.language.addItem(tr("跟随系统"), "auto")
        for code, name in languages().items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(settings.language)))
        form.addRow(tr("界面语言"), self.language)
        hint = label(tr("在 Garmin Connect 网页版的设置里创建密钥（Personal API Key），粘贴到这里。"
                     "密钥保存在 Windows 凭据管理器中，不会写进文件。"), 12, muted=True)
        hint.setWordWrap(True)
        self.later = label(tr("从托盘图标的菜单退出程序，再打开就会换成新语言。"), 12)
        self.later.setWordWrap(True)
        self.later.hide()
        buttons = QDialogButtonBox()
        buttons.addButton(tr("保存"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(tr("取消"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(self.later)
        layout.addWidget(buttons)
        self.source.currentIndexChanged.connect(self._toggle)
        self.language.currentIndexChanged.connect(lambda: self.later.setVisible(self.language.currentData() != settings.language))
        self._toggle()

    def _toggle(self) -> None:
        real = self.source.currentData() == "garmin"
        self.region.setEnabled(real)
        self.key.setEnabled(real)

    def accept(self) -> None:
        region, key = self.region.currentData(), self.key.text().strip()
        if self.source.currentData() == "garmin":
            try:
                if key:
                    config.save_api_key(region, key)
                elif not config.load_api_key(region):
                    QMessageBox.information(self, tr("设置"), tr("请先粘贴密钥。"))
                    return
            except Exception as exc:  # 凭据管理器的错误类型因系统而异
                QMessageBox.warning(self, tr("设置"), tr("无法使用 Windows 凭据管理器：{exc}", exc=exc))
                return
        super().accept()


class MainWindow(QMainWindow):
    sync_requested = Signal()
    settings_changed = Signal()

    def __init__(self, settings: config.Settings, today=date.today, now=datetime.now) -> None:
        super().__init__()
        self.settings, self.today = settings, today
        self.heart_day: date | None = None
        self.range_days = 30
        self.keep_running = True  # 关闭窗口时缩到托盘
        self.setWindowTitle(tr("佳明健康监控"))
        self.resize(1160, 820)
        self.setMinimumSize(900, 640)
        page = QWidget()
        page.setObjectName("page")
        self.setCentralWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 14, 20, 16)
        layout.setSpacing(8)
        layout.addLayout(self._build_header())
        self.tabs = QTabWidget()
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setFont(theme.font(13))
        self.tabs.addTab(self._build_today(), tr("今天"))
        self.sleep_page, self.workouts, self.body, self.habits = SleepPage(), WorkoutPage(), BodyPage(), HabitPage()
        self.patterns = PatternPage()
        for page, name in ((self.sleep_page, tr("睡眠")), (self.workouts, tr("运动")), (self.body, tr("身体")),
                           (self.patterns, tr("规律")), (self.habits, tr("日志"))):
            self.tabs.addTab(page, name)
        self.sleep_page.moved.connect(lambda: self._refresh_page(self.sleep_page))
        self.workouts.load_paths = self._load_paths
        self.workouts.set_online(settings.map_online)
        self.workouts.map_switched.connect(self._save_map)
        self.workouts.picked.connect(lambda _: self._refresh_page(self.workouts))
        self.habits.moved.connect(lambda: self._refresh_page(self.habits))
        self.habits.saved.connect(self._save_tags)
        self.remind = RemindPage(settings, now)
        self.remind.changed.connect(self.refresh_remind)
        self.tabs.addTab(self.remind, tr("提醒"))
        self.live = LivePage(settings)
        self.tabs.addTab(self.live, tr("实时"))
        self.range_groups: list[QButtonGroup] = []
        self.tabs.addTab(self._build_trends(), tr("趋势"))
        self.tabs.addTab(self._build_table(), tr("数据表"))
        layout.addWidget(self.tabs)
        self.apply_theme()

    # ---- 搭界面 ----
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.badge = label(tr("模拟数据"), 12, bold=True)
        self.badge.setObjectName("badge")
        self.status = label("", 12, muted=True)
        self.sync_button = QPushButton(tr("立即同步"))
        settings_button = QPushButton(tr("设置"))
        self.sync_button.clicked.connect(self.sync_requested)
        settings_button.clicked.connect(self.open_settings)
        row.addWidget(label(tr("健康监控"), 18, bold=True))
        row.addSpacing(8)
        row.addWidget(self.badge)
        row.addStretch()
        row.addWidget(self.status)
        row.addSpacing(8)
        row.addWidget(self.sync_button)
        row.addWidget(settings_button)
        return row

    def _build_today(self) -> QWidget:
        page, layout = scroll_page()
        self.dials = {key: Dial(title) for key, title in (("recovery", tr("恢复")), ("strain", tr("负荷")), ("sleep", tr("睡眠")))}
        row = QHBoxLayout()
        row.setSpacing(12)
        for dial in self.dials.values():
            row.addWidget(dial, 1)
        layout.addLayout(row)
        layout.addWidget(label(tr("恢复分和负荷分按公开研究的方法计算，只参照了 WHOOP 公开的分档，数值和 WHOOP 不能直接比较。"), 11, muted=True))
        frame, inside = card()
        self.brief_day, self.brief_head = label("", 12, muted=True), label("", 20, bold=True)
        self.brief_advice, self.brief_lines = label("", 13), label("", 13, muted=True)
        self.brief_lines.setWordWrap(True)
        for widget in (self.brief_day, self.brief_head, self.brief_advice, self.brief_lines):
            inside.addWidget(widget)
        layout.addWidget(frame)

        self.tile_title = label("", 13, bold=True)
        layout.addWidget(self.tile_title)
        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self.tiles = {key: Tile(METRICS[key].label) for key in TILES}
        for tile in self.tiles.values():
            tiles.addWidget(tile, 1)
        layout.addLayout(tiles)

        frame, inside = card()
        self.heart_title, self.heart_note = label("", 13, bold=True), label("", 12, muted=True)
        self.previous, self.following = QPushButton(tr("前一天")), QPushButton(tr("后一天"))
        self.previous.clicked.connect(lambda: self._move_heart_day(-1))
        self.following.clicked.connect(lambda: self._move_heart_day(1))
        row = QHBoxLayout()
        row.addWidget(self.heart_title)
        row.addSpacing(8)
        row.addWidget(self.heart_note)
        row.addStretch()
        row.addWidget(self.previous)
        row.addWidget(self.following)
        inside.addLayout(row)
        self.day_chart = DayChart(tr("一天的心率、身体电量、HRV 和时段"))
        inside.addWidget(self.day_chart)
        layout.addWidget(frame, 1)
        return page

    def _range_row(self) -> QHBoxLayout:
        row, group = QHBoxLayout(), QButtonGroup(self)
        for days in RANGES:
            button = QPushButton(tr("最近 {days} 天", days=days))
            button.setCheckable(True)
            button.setChecked(days == self.range_days)
            group.addButton(button, days)
            row.addWidget(button)
        group.idClicked.connect(self._set_range)
        self.range_groups.append(group)
        row.addStretch()
        return row

    def _build_trends(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        layout.addLayout(self._range_row())
        grid = QGridLayout()
        grid.setSpacing(12)
        self.resting_chart = LineChart(tr("静息心率"), tr("次/分"), height=190)
        self.hrv_chart = LineChart(tr("夜间 HRV"), tr("毫秒"), height=190)
        self.sleep_chart = ColumnChart(tr("睡眠结构"), height=190)
        self.battery_chart = ColumnChart(tr("身体电量"), height=190)
        self.legend = label("", 12, muted=True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        cells = (
            (tr("静息心率"), label(tr("次/分"), 12, muted=True), self.resting_chart),
            (tr("夜间 HRV"), label(tr("毫秒"), 12, muted=True), self.hrv_chart),
            (tr("睡眠结构"), self.legend, self.sleep_chart),
            (tr("身体电量"), label(tr("每天的最低值到最高值"), 12, muted=True), self.battery_chart),
        )
        for i, (title, note, chart) in enumerate(cells):
            frame, inside = card()
            row = QHBoxLayout()
            row.addWidget(label(title, 13, bold=True))
            row.addSpacing(6)
            row.addWidget(note)
            row.addStretch()
            inside.addLayout(row)
            inside.addWidget(chart)
            grid.addWidget(frame, i // 2, i % 2)
        layout.addLayout(grid, 1)
        return page

    def _build_table(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        row = self._range_row()
        export = QPushButton(tr("导出 CSV"))
        export.clicked.connect(self.export_csv)
        row.addWidget(export)
        layout.addLayout(row)
        self.table = QTableWidget(0, len(TABLE))
        self.table.setHorizontalHeaderLabels([title for _, title in TABLE])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setFont(theme.font(12))
        layout.addWidget(self.table)
        return page

    # ---- 外观 ----
    def apply_theme(self) -> None:
        t = theme.current()
        self.setStyleSheet(theme.stylesheet(t))
        self.legend.setText("&nbsp;&nbsp;".join(
            f'<span style="color:{getattr(t, color)}">■</span> {name}' for _, color, name in STAGES))
        self.remind.retheme()

    # ---- 刷新 ----
    def refresh(self) -> None:
        today = self.today()
        with Store(config.db_path(self.settings.source)) as store:
            self.badge.setVisible(self.settings.source == "demo")
            self._show_last_sync(store)
            facts = gathering.gather(store, today)
            self._refresh_brief(store, today)
            self._refresh_dials(store, facts)
            self.patterns.work_days = self.settings.work_days
            for page in (self.sleep_page, self.workouts, self.body, self.patterns, self.habits):
                page.refresh(store, facts)
            self._refresh_tiles(store, today)
            self._refresh_heart(store, today)
            self._refresh_ranges(store, today, facts)
            self.remind.refresh(store)

    def _refresh_page(self, page: QWidget) -> None:
        with Store(config.db_path(self.settings.source)) as store:
            page.refresh(store, gathering.gather(store, self.today()))

    def _load_paths(self) -> list:
        with Store(config.db_path(self.settings.source)) as store:
            return store.paths()

    def _save_map(self, on: bool) -> None:
        self.settings.map_online = on
        self.settings.save()

    def _save_tags(self, day: date, tags: dict[str, int]) -> None:
        with Store(config.db_path(self.settings.source)) as store:
            store.save_tags(day, tags)
        self._refresh_page(self.habits)

    def _refresh_dials(self, store: Store, facts: Facts) -> None:
        nights = [d for d, row in facts.rows.items() if row.get("sleep_min") is not None]
        day = date.fromisoformat(max(nights)) if nights else facts.today
        old = "" if day == facts.today else tr("{day}的数据，昨晚的还没同步", day=cn_date(day))
        result = facts.scores.get(day)
        target = target_strain(result.score, facts.recent_strains(day)) if result else None
        if result:
            parts = [tr("{label} {value}（平时 {usual}）{effect}", label=p.label, value=p.value, usual=p.usual, effect=p.effect)
                     if p.effect != tr("平常") else tr("{label} {value}（平时 {usual}）", label=p.label, value=p.value, usual=p.usual)
                     for p in result.parts]
            self.dials["recovery"].show_dial(result.score / 100, f"{result.score}%", result.band[0], result.band[1], [old, *parts])
            self.brief_advice.setText(advice(result.score, target) if not old else self.brief_advice.text())
        else:
            self.dials["recovery"].show_dial(None, "—", "series", tr("还算不出来"),
                                             [tr("需要手表支持夜间 HRV，并积累 {MIN_NIGHTS} 晚以上。", MIN_NIGHTS=MIN_NIGHTS)])
        load = facts.strains.get(facts.today)
        lines = [tr("适合的范围 {target:.0f}–{target2:.0f}", target=target[0], target2=target[1])] if target and not old else []
        lines += [f"{workouts.title(a)} {workouts.duration(a['seconds'])}" for a in facts.of_day(facts.today) if a.get("seconds")][:2]
        minutes = facts.minutes.get(facts.today)
        if minutes:
            lines.append(tr("中等以上强度心率 {minutes:.0f} 分钟", minutes=sum(minutes)))
        if facts.zones.guessed:
            lines.append(tr("还没有手表里的心率区间，先按最高心率推算"))
        self.dials["strain"].show_dial((load or 0) / 21, f"{load:.1f}" if load is not None else "—", "series",
                                       tr("{load}（满分 21）", load=strain_band(load)) if load is not None else tr("今天还没有心率"), lines)
        row, score = facts.row(day), facts.row(day).get("sleep_score")
        name, color = sleep.grade(score) if score else (tr("手表没有给出评分") if nights else tr("还没有睡眠数据"), "series")
        need, bed = row.get("need_min"), sleep.bed_window(row) if not old else ""
        self.dials["sleep"].show_dial((score or 0) / 100, str(score or "—"), color, name, [
            old, sleep.feedback(store.body("sleep", day)),
            tr("睡了 {hours}", hours=hours(row['sleep_min'])) + (tr("，需要 {need}", need=hours(need)) if need else "") if row.get("sleep_min") else "",
            tr("今晚建议 {bed} 上床", bed=bed) if bed else ""])

    def refresh_remind(self) -> None:
        with Store(config.db_path(self.settings.source)) as store:
            self.remind.refresh(store)

    def _show_last_sync(self, store: Store) -> None:
        last = store.get_state("last_sync")
        self.status.setText(tr("上次同步 {last:%m-%d %H:%M}", last=datetime.fromtimestamp(last)) if last else tr("还没有同步过"))

    def _refresh_brief(self, store: Store, today: date) -> None:
        brief = morning_brief(store, today)
        self.brief_day.setText(tr("晨间简报 · {day}", day=cn_date(brief.day)) if brief.day else tr("晨间简报"))
        self.brief_head.setText(brief.headline)
        self.brief_advice.setText(brief.advice)
        self.brief_lines.setText(tr("；").join(brief.lines))
        self.brief_lines.setVisible(bool(brief.lines))

    def _refresh_tiles(self, store: Store, today: date) -> None:
        rows = load_rows(store, today, days=30)
        day = date.fromisoformat(max(rows)) if rows else today
        self.tile_title.setText(tr("今天的指标") if day == today else tr("{day}的指标", day=cn_date(day)))
        current = rows.get(day.isoformat(), {})
        for key, tile in self.tiles.items():
            tile.show_result(assess(rows, key, day, today), current.get("step_goal") if key == "steps" else None,
                             day == today and key in PARTIAL_TODAY)

    def _refresh_heart(self, store: Store, today: date) -> None:
        day = self.heart_day or today
        self.heart_title.setText(tr("一天 · {day}", day=cn_date(day)))
        self.following.setEnabled(day < today)
        row = store.days(day, day).get(day.isoformat(), {})
        found, notes = timeline(store, day), []
        if row.get("min_hr") and row.get("max_hr"):
            notes.append(tr("心率最低 {min_hr}，最高 {max_hr} 次/分", min_hr=row['min_hr'], max_hr=row['max_hr']))
        if any(s.impact is not None for s in found.spans):
            notes.append(tr("时段后面的数字是身体电量的变化"))
        if not found.heart and found.spans:
            waiting = row.get("max_hr") and day.isoformat() not in (store.get_state("empty:heart_rate") or [])
            notes.append(tr("心率曲线还没下载") if waiting else tr("佳明没有给这天的心率曲线"))
        if found.mixed:
            notes.append(tr("这天前后时差变过，图上统一按 UTC{value:+g}", value=found.zone / 60).replace("-", "−"))
        self.heart_note.setText(tr("；").join(notes))
        self.day_chart.set_data(found, row.get("resting_hr"))

    def _refresh_ranges(self, store: Store, today: date, facts: Facts | None = None) -> None:
        facts = facts or gathering.gather(store, today)
        count = self.range_days
        rows = load_rows(store, today, days=count)
        days = [today - timedelta(days=count - 1 - i) for i in range(count)]
        data = [rows.get(d.isoformat(), {}) for d in days]
        every = {7: 1, 30: 7, 90: 14}[count]
        marks = [i for i in range(count) if (count - 1 - i) % every == 0]

        line_labels = [(i / (count - 1), f"{days[i].month}/{days[i].day}") for i in marks]
        for chart, key in ((self.resting_chart, "resting_hr"), (self.hrv_chart, "hrv")):
            history = baseline_values(rows, key, today)
            middle = statistics.median(history) if len(history) >= MIN_DAYS else None
            chart.set_data([(i / (count - 1), row.get(key), cn_date(day)) for i, (day, row) in enumerate(zip(days, data))],
                           line_labels, reference=(middle, tr("平时")) if middle else None)

        column_labels = [((i + 0.5) / count, f"{days[i].month}/{days[i].day}") for i in marks]
        t = theme.current()
        sleep, battery, longest = [], [], 8 * 60
        for day, row in zip(days, data):
            segments, base = [], 0.0
            for key, color, _ in STAGES:
                if row.get(key):
                    segments.append((base, base + row[key], color))
                    base += row[key]
            longest = max(longest, base)
            tip = Tip(tr("{day}，共睡 {hours}", day=cn_date(day), hours=hours(row.get('sleep_min') or 0)),
                      [(hours(row[key]), name, t.color(color)) for key, color, name in reversed(STAGES) if row.get(key)])
            sleep.append((segments, tip))
            low, high = row.get("bb_min"), row.get("bb_max")
            known = low is not None and high is not None
            battery.append(([(low, high, "series")] if known else [],
                            Tip(cn_date(day), [(str(high), tr("最高"), None), (str(low), tr("最低"), None)])))
        top = nice_ticks(0, longest / 60)[-1]
        ticks = [h * 60 for h in range(0, int(top) + 1, 2)]
        if ticks[-1] < longest:
            ticks.append(ticks[-1] + 120)
        self.sleep_chart.set_data(sleep, column_labels, ticks, lambda v: tr("{value:.0f} 时", value=v / 60))
        self.battery_chart.set_data(battery, column_labels, [0, 25, 50, 75, 100])
        self._fill_table([(d, r | {"recovery": facts.points().get(d), "strain": facts.strains.get(d)}) for d, r in zip(days, data) if r])

    def _fill_table(self, items: list[tuple[date, dict]]) -> None:
        self.table_rows = [[day.isoformat() if key == "day" else
                            round(row[key], 1) if key in DECIMAL and row.get(key) is not None else row.get(key) for key, _ in TABLE]
                           for day, row in reversed(items)]
        self.table.setRowCount(len(self.table_rows))
        for r, values in enumerate(self.table_rows):
            for c, value in enumerate(values):
                text = "" if value is None else value if isinstance(value, str) else (
                    f"{value:.1f}" if TABLE[c][0] in DECIMAL else f"{value:,.0f}")
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | (
                    Qt.AlignmentFlag.AlignLeft if c == 0 else Qt.AlignmentFlag.AlignRight))
                self.table.setItem(r, c, item)
        self.table.ensurePolished()
        self.table.resizeColumnsToContents()  # 填完再算一次；让表头自动调整的话，每填一格都要重算，会卡几秒
        self.table.setColumnWidth(0, 110)

    # ---- 操作 ----
    def _set_range(self, days: int) -> None:
        self.range_days = days
        for group in self.range_groups:
            group.button(days).setChecked(True)
        with Store(config.db_path(self.settings.source)) as store:
            self._refresh_ranges(store, self.today())

    def _move_heart_day(self, step: int) -> None:
        today = self.today()
        day = min((self.heart_day or today) + timedelta(days=step), today)
        self.heart_day = None if day == today else day  # None 表示一直跟着"今天"
        with Store(config.db_path(self.settings.source)) as store:
            self._refresh_heart(store, today)

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.sync_button.setEnabled(not busy)
        if text:
            self.status.setText(text)

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.settings.source = dialog.source.currentData()
        self.settings.region = dialog.region.currentData()
        self.settings.language = dialog.language.currentData()
        self.settings.save()
        self.heart_day = self.sleep_page.night = self.workouts.chosen = self.habits.day = None
        self.live.source_changed()
        self.refresh()
        self.settings_changed.emit()

    def export_csv(self) -> None:
        name = tr("{part}数据-{today}.csv", part=tr('模拟') if self.settings.source == 'demo' else tr('佳明'), today=self.today())
        path, _ = QFileDialog.getSaveFileName(self, tr("导出 CSV"), name, "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as handle:  # 让 Excel 正确显示中文
                writer = csv.writer(handle)
                writer.writerow([title for _, title in TABLE])
                writer.writerows(self.table_rows)
        except OSError as exc:
            QMessageBox.warning(self, tr("导出 CSV"), tr("没有保存成功：{exc}", exc=exc))

    def closeEvent(self, event) -> None:
        if self.keep_running:
            event.ignore()
            self.hide()
        else:
            super().closeEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(1160, 820)
