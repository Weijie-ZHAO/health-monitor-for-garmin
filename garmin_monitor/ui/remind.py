"""提醒页和右下角的提醒小窗。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from PySide6.QtCore import QEvent, QObject, Qt, QTime, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea, QTimeEdit, QVBoxLayout, QWidget,
)

from .. import config
from ..activity import Activity
from ..analysis import hours
from ..db import Store
from ..i18n import date_text, sentence, tr, weekday_name
from ..remind import SOURCES, Nudge, Plan, Reminders, make_plan, plan_day
from . import theme
from .widgets import card, label

HEADLINES = {0: tr("昨晚睡够了"), 1: tr("昨晚睡得偏少"), 2: tr("昨晚没睡好"), 3: tr("昨晚睡得太少")}
NAMES = {  # 出现在安排表里的提醒；早晨简报、加班和熬夜提醒不列出
    "caffeine": tr("最后一杯咖啡"), "nap": tr("小睡 10 到 20 分钟"), "wrap": tr("开始收尾"),
    "leave": tr("下班，运动只做轻松的"), "winddown": tr("调暗灯光和屏幕"), "bed": tr("睡觉"),
}
SHOWN_FOR = 30  # 小窗显示的秒数；人不在电脑前时不计时
PREVIEW = Nudge("preview", tr("连续用电脑 1 小时了"), tr("起来走 5 分钟，接杯水，看看远处。\n这是预览，不会计入今天的提醒。"), "screen", False)


class NudgeWindow(QWidget):
    """右下角的小窗：不抢键盘焦点，不打断正在输入的内容。"""

    snoozed, muted = Signal(str), Signal(str)
    opened = Signal()

    def __init__(self, idle: Callable[[], float] = lambda: 0.0) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(tr("健康提醒"))
        self.setFixedWidth(400)
        self.idle, self.key, self.left = idle, "", 0
        frame, inside = card()
        inside.setSpacing(8)
        self.title, self.text = label("", 16, bold=True), label("", 13)
        self.title.setWordWrap(True)
        self.text.setWordWrap(True)
        self.ok, self.later, self.never = QPushButton(tr("知道了")), QPushButton(tr("10 分钟后再说")), QPushButton(tr("今天不再提醒"))
        self.ok.clicked.connect(self.hide)
        self.later.clicked.connect(lambda: self._choose(self.snoozed))
        self.never.clicked.connect(lambda: self._choose(self.muted))
        row = QHBoxLayout()
        for button in (self.ok, self.later, self.never):
            row.addWidget(button)
        row.addStretch()
        inside.addWidget(self.title)
        inside.addWidget(self.text)
        inside.addSpacing(4)
        inside.addLayout(row)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self._second)

    def _choose(self, signal) -> None:
        self.hide()
        signal.emit(self.key)

    def show_nudge(self, nudge: Nudge, prefix: str = "") -> None:
        self.key, self.left = nudge.key, SHOWN_FOR
        self.title.setText(prefix + nudge.title)
        self.text.setText(nudge.text)
        self.later.setVisible(nudge.can_snooze)
        self.never.setVisible(nudge.key not in ("morning", "preview"))
        self.setStyleSheet(theme.stylesheet(theme.current()))
        self.setFixedHeight(self.layout().totalHeightForWidth(self.width()))
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - 16, area.bottom() - self.height() - 16)
        self.show()
        self.clock.start()

    def _second(self) -> None:
        if self.idle() < SHOWN_FOR and not self.underMouse():
            self.left -= 1
        if self.left <= 0:
            self.hide()

    def hideEvent(self, event) -> None:
        self.clock.stop()
        super().hideEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self.hide()
        self.opened.emit()


class NoWheel(QObject):
    """滚动页面时，避免鼠标恰好停在下拉框上而误改设置。"""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return False


class RemindPage(QScrollArea):
    changed = Signal()  # 设置变了
    preview = Signal()

    def __init__(self, settings: config.Settings, now: Callable[[], datetime] = datetime.now) -> None:
        super().__init__()
        self.settings, self.now = settings, now
        self.reminders = Reminders()
        self.reminders.roll(plan_day(now()))
        self.plan: Plan | None = None
        self.activity = Activity()
        self.states: dict[str, object] = {}
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("page")
        self.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)

        frame, inside = card()
        self.day, self.head, self.reasons = label("", 12, muted=True), label("", 20, bold=True), label("", 13)
        self.reasons.setWordWrap(True)
        self.rows = QGridLayout()
        self.rows.setColumnStretch(1, 1)
        self.rows.setHorizontalSpacing(18)
        self.rows.setVerticalSpacing(10)
        for widget in (self.day, self.head, self.reasons):
            inside.addWidget(widget)
        inside.addSpacing(6)
        inside.addLayout(self.rows)
        layout.addWidget(frame)

        frame, inside = card()
        self.sitting = label("", 13)
        self.sitting.setWordWrap(True)
        self.hour, self.morning, self.resume = (
            QPushButton(tr("暂停 1 小时")), QPushButton(tr("暂停到明早")), QPushButton(tr("恢复提醒")))
        show = QPushButton(tr("看看效果"))
        self.hour.clicked.connect(lambda: self.pause(1))
        self.morning.clicked.connect(lambda: self.pause(None))
        self.resume.clicked.connect(lambda: self.pause(0))
        show.clicked.connect(self.preview)
        row = QHBoxLayout()
        row.addWidget(self.sitting, 1)
        for button in (self.hour, self.morning, self.resume, show):
            row.addWidget(button)
        inside.addLayout(row)
        layout.addWidget(frame)
        layout.addWidget(self._build_options())
        layout.addStretch()

    # ---- 设置 ----
    def _build_options(self) -> QFrame:
        s = self.settings
        frame, inside = card()
        inside.addWidget(label(tr("提醒设置"), 13, bold=True))
        self.wheel = NoWheel(self)

        def combo(choices: list[tuple[str, object]], value: object, name: str) -> QComboBox:
            box = QComboBox()
            if value not in [v for _, v in choices]:
                choices = [*choices, (hours(value) if isinstance(value, int) else str(value), value)]
            for text, data in choices:
                box.addItem(text, data)
            box.setCurrentIndex([v for _, v in choices].index(value))
            box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            box.installEventFilter(self.wheel)
            box.currentIndexChanged.connect(lambda: self._set(name, box.currentData()))
            return box

        def check(text: str, name: str) -> QCheckBox:
            box = QCheckBox(text)
            box.setChecked(getattr(s, name))
            box.toggled.connect(lambda on: self._set(name, on))
            return box

        self.sit = combo([(tr("关闭"), 0), *((tr("每 {m} 分钟", m=m), m) for m in (30, 45, 60, 90))],
                         s.sit_minutes, "sit_minutes")
        self.goal = combo([(hours(m), m) for m in (420, 450, 480, 510)], s.sleep_goal, "sleep_goal")
        nights = [f"{(20 * 60 + 30 * i) // 60 % 24:02d}:{30 * (i % 2):02d}" for i in range(2, 13)]
        self.bed = combo([(tr("自动，按最近的入睡时间"), ""), *((t, t) for t in nights)], s.bedtime, "bedtime")
        self.end = QTimeEdit(QTime.fromString(s.work_end, "HH:mm"))
        self.end.setDisplayFormat("HH:mm")
        self.end.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.end.installEventFilter(self.wheel)
        self.end.timeChanged.connect(lambda t: self._set("work_end", t.toString("HH:mm")))
        days = QHBoxLayout()
        days.setSpacing(4)
        self.days = []
        for i in range(7):
            name = weekday_name(i)
            button = QPushButton(name.removeprefix("周"))
            button.setCheckable(True)
            button.setChecked(i in s.work_days)
            button.setAccessibleName(tr("{name}上班", name=name))
            button.setFixedWidth(38 if len(name) < 3 else 52)
            button.toggled.connect(self._set_days)
            days.addWidget(button)
            self.days.append(button)
        days.addStretch()
        checks = QHBoxLayout()
        checks.setSpacing(18)
        for text, name in ((tr("没睡好时的一天安排"), "remind_sleep"), (tr("睡觉时间"), "remind_bed"),
                           (tr("坐着时心率偏高（要连着手表）"), "remind_heart")):
            checks.addWidget(check(text, name))
        checks.addStretch()
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        for r, c, text, field in ((0, 0, tr("久坐提醒"), self.sit), (0, 2, tr("睡眠目标"), self.goal),
                                  (1, 0, tr("下班时间"), self.end), (1, 2, tr("平时几点睡"), self.bed)):
            grid.addWidget(label(text, 13), r, c)
            grid.addWidget(field, r, c + 1)
        grid.addWidget(label(tr("工作日"), 13), 2, 0)
        grid.addLayout(days, 2, 1, 1, 3)
        grid.setColumnStretch(4, 1)
        inside.addLayout(checks)
        inside.addLayout(grid)
        return frame

    def _set(self, name: str, value: object) -> None:
        setattr(self.settings, name, value)
        self.settings.save()
        if name == "sit_minutes":
            self.reminders.next_sit = None
        self.changed.emit()

    def _set_days(self) -> None:
        self._set("work_days", [i for i, button in enumerate(self.days) if button.isChecked()])

    def pause(self, length: int | None) -> None:
        """length 是小时数；0 表示恢复，None 表示到明天早上 6 点。"""
        now = self.now()
        if length is None:
            until = datetime.combine(plan_day(now) + timedelta(days=1), datetime.min.time()) + timedelta(hours=6)
            self.settings.paused_until = until.timestamp()
        else:
            self.settings.paused_until = now.timestamp() + length * 3600 if length else 0.0
        self.settings.save()
        self.show_state(self.activity)

    # ---- 显示 ----
    def refresh(self, store: Store) -> None:
        plan = make_plan(store, self.settings, plan_day(self.now()))
        saved = store.get_state("reminders", {})
        self.reminders.state = saved if isinstance(saved, dict) else {}
        self.reminders.roll(plan.day)
        rebuild = self.plan != plan
        self.plan = plan
        night = plan.night
        self.day.setText(tr("今天的安排 · {day}", day=date_text(plan.day)))
        self.head.setText(HEADLINES[night.level] if night else tr("昨晚的睡眠还没同步过来"))
        self.reasons.setText(sentence(tr("，#原因").join(night.reasons)) if night else tr("同步后会按昨晚的睡眠调整今天的提醒。"))
        if rebuild:
            self._fill()
        self.show_state(self.activity)

    def _fill(self) -> None:
        while self.rows.count():
            old = self.rows.takeAt(0).widget()
            old.hide()  # 真正删除要等下一轮事件，先藏起来免得和新内容重叠
            old.deleteLater()
        self.states.clear()
        t = theme.current()
        for r, item in enumerate(i for i in self.plan.items if i.key in NAMES):
            text, link = SOURCES[item.why]
            why = label("", 12, muted=True)
            why.setTextFormat(Qt.TextFormat.RichText)
            why.setText(tr('{text} <a style="color:{series}" href="{link}">原文</a>', text=text, series=t.series, link=link))
            why.setOpenExternalLinks(True)
            why.setWordWrap(True)
            state = label("", 12, muted=True)
            top = Qt.AlignmentFlag.AlignTop
            box = QWidget()
            column = QVBoxLayout(box)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(2)
            name = tr("下班，别自己开车") if item.key == "leave" and item.why == "开车" else NAMES[item.key]
            column.addWidget(label(name, 14, bold=True))
            column.addWidget(why)
            self.rows.addWidget(label(f"{item.when:%H:%M}", 14, bold=True), r, 0, top)
            self.rows.addWidget(box, r, 1)
            self.rows.addWidget(state, r, 2, top | Qt.AlignmentFlag.AlignRight)
            self.states[item.key] = state

    def show_state(self, activity: Activity) -> None:
        self.activity = activity
        now, settings = self.now(), self.settings
        if self.plan:
            for item in self.plan.items:
                if item.key in self.states:
                    self.states[item.key].setText(self.reminders.status(item, now))
        paused = now.timestamp() < settings.paused_until
        self.hour.setVisible(not paused)
        self.morning.setVisible(not paused)
        self.resume.setVisible(paused)
        minutes = self.reminders.seated(now) / 60
        text = tr("已连续用电脑 {minutes}", minutes=hours(minutes)) if self.reminders.since is not None else tr("你刚离开了一会儿，回来后重新计时")
        if paused:
            text = tr("提醒已暂停到 {paused_until:%m-%d %H:%M}", paused_until=datetime.fromtimestamp(settings.paused_until))
        elif activity.busy:
            text += tr("。{busy}，提醒先不弹出", busy=activity.busy)
        elif settings.sit_minutes and self.reminders.since is not None:
            if "sit" in self.reminders.state["muted"]:
                text += tr("，今天不再提醒起身")
            else:
                due = self.reminders.next_sit or self.reminders.since + settings.sit_minutes * 60
                text += tr("，再过 {hours}提醒起身", hours=hours(max(1, (due - now.timestamp()) / 60)))
        if self.reminders.state["sits"] and not paused:
            text += tr("。今天提醒过起身 {sits} 次", sits=self.reminders.state['sits'])
        self.sitting.setText(text)

    def retheme(self) -> None:
        if self.plan:
            self._fill()
            self.show_state(self.activity)
