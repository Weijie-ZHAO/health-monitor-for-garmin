"""启动、后台同步、托盘和提醒。"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import replace
from datetime import date, datetime, timedelta

from PySide6.QtCore import QLockFile, QObject, QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFontMetricsF, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .. import activity, config
from ..db import Store
from ..i18n import tr
from ..live import DEMO_ADDRESS
from ..remind import Heart, plan_day
from ..runner import MissingKey, run_sync
from . import theme
from .remind import PREVIEW, NudgeWindow
from .window import MainWindow

log = logging.getLogger(__name__)


class Stopped(Exception):
    pass


class SyncThread(QThread):
    progress = Signal(str)
    done = Signal(bool, str)  # 是否成功、说明文字

    def __init__(self, settings: config.Settings) -> None:
        super().__init__()
        self.settings = settings

    def _progress(self, text: str) -> None:
        if self.isInterruptionRequested():
            raise Stopped
        self.progress.emit(text)

    def run(self) -> None:
        try:
            result = run_sync(self.settings, progress=self._progress)
        except Stopped:
            return
        except MissingKey as exc:
            self.done.emit(False, str(exc))
        except Exception:  # 后台线程的意外错误要让用户看到，而不是悄悄停掉
            log.exception(tr("同步失败"))
            self.done.emit(False, tr("同步时出现意外错误，详情见 {value}", value=config.home() / 'log.txt'))
        else:
            self.done.emit(result.ok, result.message())


def make_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(theme.LIGHT.color("series"))
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 16, 16)
    p.setPen(QPen(theme.LIGHT.color("surface"), 5, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in
                              ((11, 34), (22, 34), (28, 18), (37, 48), (43, 34), (53, 34))]))
    p.end()
    return QIcon(pixmap)


def make_number_icon(value: int) -> QIcon:
    """把心率数字画成托盘图标。按常见尺寸逐个绘制，缩小后才清晰。"""
    icon, text = QIcon(), str(value)
    for size in (16, 20, 24, 28, 32, 40, 48, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.LIGHT.color("series"))
        p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.2, size * 0.2)
        px = size
        while px > 6 and QFontMetricsF(theme.font(px, bold=True)).horizontalAdvance(text) > size * 0.94:
            px -= 1
        p.setFont(theme.font(min(px, round(size * 0.78)), bold=True))
        p.setPen(theme.LIGHT.color("surface"))
        p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, text)
        p.end()
        icon.addPixmap(pixmap)
    return icon


class Controller(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.settings = config.Settings.load()
        self.thread_: SyncThread | None = None
        self.again = False
        self.last_attempt = 0.0
        self.window = MainWindow(self.settings)
        self.window.sync_requested.connect(self.start_sync)
        self.window.settings_changed.connect(self.start_sync)
        self.window.live.reading.connect(self._show_reading)
        self.shown: int | None = None
        app.styleHints().colorSchemeChanged.connect(self._theme_changed)

        self.tray: QSystemTrayIcon | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(app.windowIcon(), self)
            self.tray.setToolTip(tr("佳明健康监控"))
            self.menu = QMenu()
            self.menu.addAction(tr("打开"), self.show_window)
            self.menu.addAction(tr("实时心率"), self.show_live)
            self.menu.addAction(tr("今天的提醒"), self.show_remind)
            self.pause_action = self.menu.addAction(tr("暂停提醒 1 小时"), self._toggle_pause)
            self.menu.aboutToShow.connect(self._name_pause)
            self.menu.addAction(tr("立即同步"), self.start_sync)
            self.menu.addSeparator()
            self.menu.addAction(tr("退出"), self.quit)
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self._tray_clicked)
            self.tray.show()
            app.setQuitOnLastWindowClosed(False)
        else:
            self.window.keep_running = False
            app.aboutToQuit.connect(self._stop_thread)

        # 每分钟看一次是否到点：电脑休眠醒来后也能及时补上。
        self.day = date.today()
        self.timer = QTimer(self, interval=60_000)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        if self.settings.live_on:
            self.window.live.start()

        self.nudge = NudgeWindow(lambda: activity.read().idle)
        self.nudge.snoozed.connect(self._snooze)
        self.nudge.muted.connect(self._mute)
        self.nudge.opened.connect(self.show_remind)
        self.window.remind.preview.connect(lambda: self.nudge.show_nudge(PREVIEW))
        self.usual: tuple[tuple, int | None] = ((), None)
        self.remind_timer = QTimer(self, interval=15_000)
        self.remind_timer.timeout.connect(self._remind)
        self.remind_timer.start()

    def _tick(self) -> None:
        if date.today() != self.day:
            self.day = date.today()
            self.window.refresh()
        if time.time() - self.last_attempt >= self.settings.sync_minutes * 60:
            self.start_sync()

    def start_sync(self) -> None:
        if self.thread_ is not None:
            self.again = True  # 同步途中改了设置，结束后再来一次
            return
        self.last_attempt = time.time()
        self.window.set_busy(True, tr("正在同步…"))
        self.thread_ = SyncThread(config.Settings(**vars(self.settings)))
        self.thread_.progress.connect(lambda text: self.window.set_busy(True, text))
        self.thread_.done.connect(self._synced)
        self.thread_.finished.connect(self._thread_finished)
        self.thread_.start()

    def _synced(self, ok: bool, message: str) -> None:
        self.window.refresh()
        if not ok:
            self.window.set_busy(True, message)

    def _thread_finished(self) -> None:
        self.thread_ = None
        self.window.set_busy(False)
        if self.again:
            self.again = False
            self.start_sync()

    # ---- 提醒 ----
    def _remind(self, now: datetime | None = None) -> None:
        now, page = now or datetime.now(), self.window.remind
        if page.plan is None or page.plan.day != plan_day(now):
            self.window.refresh_remind()
        state = activity.read()
        if self.nudge.isVisible():
            state = replace(state, busy=tr("上一条提醒还没关掉"))
        nudge = page.reminders.tick(now, state, page.plan.items, self.settings, self._heart(now))
        if nudge:
            demo = nudge.source == "sleep" and self.settings.source == "demo"
            fake = nudge.source == "heart" and self.settings.live_address == DEMO_ADDRESS
            self.nudge.show_nudge(nudge, tr("（模拟数据）") if demo else tr("（模拟手表）") if fake else "")
            self._save_reminders()
        page.show_state(state)

    def _heart(self, now: datetime) -> Heart:
        live = self.window.live
        if live.current() is None:
            return Heart()
        key = (plan_day(now), self.settings.live_address)
        if self.usual[0] != key:  # 平时的水平一天算一次就够
            today = datetime.combine(key[0], datetime.min.time())
            with live.store() as store:
                self.usual = key, store.usual_live_hr((today - timedelta(days=14)).timestamp(), today.timestamp())
        return Heart(tuple(live.points), live.resting, self.usual[1])

    def _save_reminders(self) -> None:
        with Store(config.db_path(self.settings.source)) as store:
            store.set_state("reminders", self.window.remind.reminders.state)

    def _snooze(self, key: str) -> None:
        self.window.remind.reminders.snooze(key, datetime.now())
        self._chosen()

    def _mute(self, key: str) -> None:
        self.window.remind.reminders.mute(key)
        self._chosen()

    def _chosen(self) -> None:
        self._save_reminders()
        self.window.remind.show_state(self.window.remind.activity)

    def _paused(self) -> bool:
        return time.time() < self.settings.paused_until

    def _toggle_pause(self) -> None:
        self.window.remind.pause(0 if self._paused() else 1)

    def _name_pause(self) -> None:
        self.pause_action.setText(tr("恢复提醒") if self._paused() else tr("暂停提醒 1 小时"))

    # ---- 托盘和窗口 ----
    def _show_reading(self, bpm: int | None, text: str) -> None:
        if self.tray is None:
            return
        self.tray.setToolTip(tr("佳明健康监控\n{text}", text=text) if text else tr("佳明健康监控"))
        if bpm != self.shown:
            self.shown = bpm
            self.tray.setIcon(make_number_icon(bpm) if bpm else self.app.windowIcon())

    def _theme_changed(self) -> None:
        self.window.apply_theme()
        self.window.refresh()

    def _tray_clicked(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_window()

    def show_window(self) -> None:
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def show_live(self) -> None:
        self.window.tabs.setCurrentWidget(self.window.live)
        self.show_window()

    def show_remind(self) -> None:
        self.window.tabs.setCurrentWidget(self.window.remind)
        self.show_window()

    def _stop_thread(self) -> None:
        self.window.live.stop()
        self.again = False
        if self.thread_ is not None:
            self.thread_.requestInterruption()
            self.thread_.wait(35_000)  # 最多等一个网络请求超时

    def quit(self) -> None:
        self.timer.stop()
        self.remind_timer.stop()
        self.nudge.hide()
        self.window.keep_running = False
        self.window.hide()
        if self.tray:
            self.tray.hide()
        self._stop_thread()
        self.app.quit()


def run() -> int:
    logging.basicConfig(filename=config.home() / "log.txt", encoding="utf-8", level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = QApplication(sys.argv[:1])
    app.setApplicationName(tr("佳明健康监控"))
    app.setFont(theme.font(13))
    app.setWindowIcon(make_icon())
    lock = QLockFile(str(config.home() / "app.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, tr("佳明健康监控"), tr("程序已经在运行，请点屏幕右下角的托盘图标打开。"))
        return 0
    controller = Controller(app)
    controller.window.refresh()
    controller.window.show()
    controller.start_sync()
    return app.exec()
