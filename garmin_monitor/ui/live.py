"""实时心率页：管理蓝牙子进程、显示当前心率、选择手表。"""

from __future__ import annotations

import json
import logging
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from .. import config
from ..db import Store
from ..i18n import tr
from ..live import DEMO_ADDRESS, DEMO_NAME
from .charts import LineChart
from .widgets import card, label

log = logging.getLogger(__name__)

WINDOW = 10 * 60  # 曲线显示最近 10 分钟
STALE = 8  # 超过这么多秒没有新数据，就不再显示旧数字
GUIDE = (
    tr("在手表上打开心率广播：按住菜单键，依次进入 传感器和附件（Sensors & Accessories）→ "
    "手腕心率（Wrist Heart Rate）→ 广播心率（Broadcast Heart Rate），再按开始键。型号不同，菜单名称会略有差别。\n"
    "如果找不到手表：有些型号从菜单打开时只走 ANT+，要在室内骑行或虚拟跑步这类活动里打开广播，才会走蓝牙；"
    "较老的型号只支持 ANT+，电脑要另插 ANT+ 接收器，本程序暂不支持。")
)


class LiveLink(QObject):
    """蓝牙子进程的开关和消息。意外退出时会自动重启。"""

    event = Signal(dict)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process: QProcess | None = None
        self.arguments: list[str] = []
        self.buffer = b""
        self.restart = QTimer(self, interval=10_000, singleShot=True)
        self.restart.timeout.connect(self._launch)

    def start(self, *arguments: str) -> None:
        self.stop()
        self.arguments = ["-m", "garmin_monitor.live", *arguments]
        self._launch()

    def _launch(self) -> None:
        self.buffer = b""
        process = self.process = QProcess(self)
        python = Path(sys.executable)
        console = python.with_name("python.exe")  # pythonw 没有标准输出
        process.setProgram(str(console if console.exists() else python))
        process.setArguments(self.arguments)
        process.setWorkingDirectory(str(Path(__file__).resolve().parents[2]))
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._ended)
        process.errorOccurred.connect(self._failed)
        process.start()

    def _read(self) -> None:
        if self.sender() is not self.process or self.process is None:
            return
        self.buffer += bytes(self.process.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                self.event.emit(event)

    def _failed(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart and self.sender() is self.process:
            self._ended()

    def _ended(self, *_: object) -> None:
        if self.sender() is not self.process or self.process is None:
            return
        detail = bytes(self.process.readAllStandardError()).decode("utf-8", "replace").strip()
        if detail:
            log.error(tr("蓝牙进程退出：%s"), detail)
        self.process.deleteLater()
        self.process = None
        self.event.emit({"type": "state", "state": "error", "text": tr("蓝牙进程意外退出，10 秒后重试")})
        self.restart.start()

    def stop(self) -> None:
        """关闭子进程的标准输入，让它先断开手表；3 秒内没退出就强制结束。"""
        self.restart.stop()
        process, self.process = self.process, None
        if process is None:
            return
        process.closeWriteChannel()
        if not process.waitForFinished(3000):
            process.kill()
            process.waitForFinished(1000)
        process.deleteLater()


class FindDialog(QDialog):
    """列出附近正在广播心率的设备，由用户挑选，避免连到别人的设备。"""

    def __init__(self, offer_demo: bool, parent: QWidget | None = None, link: LiveLink | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("查找手表"))
        self.resize(520, 400)
        self.status = label(tr("正在查找附近的心率设备…"), 13)
        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(self._selection)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        guide = label(GUIDE, 12, muted=True)
        guide.setWordWrap(True)
        self.connect_button, cancel = QPushButton(tr("连接")), QPushButton(tr("取消"))
        self.connect_button.setEnabled(False)
        self.connect_button.setDefault(True)
        self.connect_button.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self.connect_button)
        row.addWidget(cancel)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        for widget in (self.status, self.list, guide):
            layout.addWidget(widget)
        layout.addLayout(row)
        self.items: dict[str, QListWidgetItem] = {}
        if offer_demo:
            self._add(DEMO_ADDRESS, DEMO_NAME, tr("演示用，不是真实心率"))
        self.slow = QTimer(self, interval=20_000, singleShot=True)
        self.slow.timeout.connect(self._nothing_yet)
        self.slow.start()
        self.link = link or LiveLink(self)
        self.link.event.connect(self._event)
        self.link.start("--scan")
        self.finished.connect(lambda _: self.link.stop())

    def _add(self, address: str, name: str, note: str) -> None:
        item = self.items.get(address)
        if item is None:
            item = self.items[address] = QListWidgetItem()
            self.list.addItem(item)
        item.setText(tr("{value}（{note}）", value=name or tr('未命名设备'), note=note))
        item.setData(Qt.ItemDataRole.UserRole, (address, name))

    def _event(self, event: dict) -> None:
        if event["type"] == "found":
            rssi = event["rssi"]
            near = tr("信号强") if rssi > -65 else tr("信号中等") if rssi > -80 else tr("信号弱")
            self._add(event["address"], event["name"], near)
            self.status.setText(tr("选择你的手表："))
        elif event.get("state") == "error":
            self.status.setText(event["text"])

    def _nothing_yet(self) -> None:
        if not set(self.items) - {DEMO_ADDRESS}:
            self.status.setText(tr("还没有找到。请确认手表正在广播心率，并且离电脑不远。"))

    def _selection(self) -> None:
        self.connect_button.setEnabled(bool(self.list.selectedItems()))

    def chosen(self) -> tuple[str, str] | None:
        selected = self.list.selectedItems()
        return tuple(selected[0].data(Qt.ItemDataRole.UserRole)) if selected else None


class LivePage(QWidget):
    reading = Signal(object, str)  # 当前心率（没有时为 None）、说明文字

    def __init__(self, settings: config.Settings) -> None:
        super().__init__()
        self.settings = settings
        self.link = LiveLink(self)
        self.link.event.connect(self.on_event)
        self.points: deque[tuple[float, int]] = deque()
        self.unsaved: list[tuple[float, int, str]] = []
        self.last_beat = 0.0
        self.resting: int | None = None
        self.running = False
        self.note = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        frame, inside = card()
        self.source = label("", 12, muted=True)
        self.number, self.unit = label("—", 56, bold=True), label(tr("次/分"), 14, muted=True)
        self.state = label("", 13)
        self.find_button, self.toggle_button = QPushButton(tr("查找手表")), QPushButton()
        self.find_button.clicked.connect(self.find)
        self.toggle_button.clicked.connect(self.toggle)
        top = QHBoxLayout()
        top.addWidget(self.source)
        top.addStretch()
        top.addWidget(self.toggle_button)
        top.addWidget(self.find_button)
        big = QHBoxLayout()
        big.setSpacing(8)
        big.addWidget(self.number)
        big.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBottom)
        big.addStretch()
        inside.addLayout(top)
        inside.addLayout(big)
        inside.addWidget(self.state)
        layout.addWidget(frame)

        frame, inside = card()
        row = QHBoxLayout()
        self.summary = label("", 12, muted=True)
        row.addWidget(label(tr("最近 10 分钟"), 13, bold=True))
        row.addSpacing(8)
        row.addWidget(self.summary)
        row.addStretch()
        inside.addLayout(row)
        self.chart = LineChart(tr("最近 10 分钟的心率"), tr("次/分"), height=200, area=True)
        self.chart.empty_text = tr("连接手表后，这里会显示心率曲线")
        inside.addWidget(self.chart)
        layout.addWidget(frame, 1)
        self.guide = label(GUIDE, 12, muted=True)
        self.guide.setWordWrap(True)
        layout.addWidget(self.guide)

        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self._second)
        self._show()

    # ---- 开关 ----
    def store(self) -> Store:
        """真实手表的心率进真实数据库，模拟手表的进模拟数据库。"""
        demo = self.settings.live_address == DEMO_ADDRESS
        return Store(config.db_path("demo" if demo else "garmin"))

    def start(self) -> None:
        if not self.settings.live_address:
            return
        self.running, self.last_beat, self.note = True, 0.0, tr("正在启动蓝牙…")
        with self.store() as store:
            self.points = deque(store.live_since(time.time() - WINDOW))
            self.resting = store.last_resting_hr()
        self.link.start(f"--address={self.settings.live_address}", f"--name={self.settings.live_name}")
        self.clock.start()
        self._show()

    def stop(self) -> None:
        self.link.stop()
        self.clock.stop()
        self.flush()
        self.running, self.last_beat = False, 0.0
        self._show()

    def toggle(self) -> None:
        self.stop() if self.running else self.start()
        self.settings.live_on = self.running
        self.settings.save()

    def find(self) -> None:
        was_running = self.running
        self.stop()  # 手表已经连着时不会再广播，先断开才能找到
        dialog = FindDialog(self.settings.source == "demo", self)
        picked = dialog.chosen() if dialog.exec() == QDialog.DialogCode.Accepted else None
        if picked:
            self.choose(*picked)
        elif was_running:
            self.start()

    def choose(self, address: str, name: str) -> None:
        self.settings.live_address, self.settings.live_name = address, name
        self.settings.live_on = True
        self.settings.save()
        self.points.clear()
        self.start()

    def source_changed(self) -> None:
        """切换到真实数据后，模拟手表不再有意义。"""
        if self.settings.source != "demo" and self.settings.live_address == DEMO_ADDRESS:
            self.stop()
            self.settings.live_address = self.settings.live_name = ""
            self.settings.live_on = False
            self.settings.save()
            self.points.clear()
            self._show()

    # ---- 数据 ----
    def on_event(self, event: dict) -> None:
        if not self.running:
            return
        if event["type"] == "beat":
            self.last_beat, bpm = time.time(), event["bpm"]
            if bpm is None:
                self.note = tr("手表没有贴紧皮肤")
            else:
                self.note = ""
                self.points.append((event["ts"], bpm))
                self.unsaved.append((event["ts"], bpm, self.settings.live_name))
        elif event["type"] == "state":
            self.last_beat, self.note = 0.0, event["text"]
        self._show()

    def current(self) -> int | None:
        fresh = self.running and time.time() - self.last_beat < STALE and not self.note
        return self.points[-1][1] if fresh and self.points else None

    def flush(self) -> None:
        if self.unsaved:
            rows, self.unsaved = self.unsaved, []
            with self.store() as store:
                store.save_live(rows)

    def _second(self) -> None:
        if len(self.unsaved) >= 15 or (self.unsaved and self.current() is None):
            self.flush()
        self._show()

    # ---- 显示 ----
    def _show(self) -> None:
        settings, bpm = self.settings, self.current()
        name = settings.live_name or settings.live_address
        real = settings.source == "demo" and settings.live_address not in ("", DEMO_ADDRESS)
        self.source.setText(tr("来自 {name}{part}", name=name, part=tr('（真实心率，不是模拟数据）') if real else '') if name else tr("还没有选择手表"))
        self.toggle_button.setVisible(bool(name))
        self.toggle_button.setText(tr("断开") if self.running else tr("连接"))
        self.find_button.setText(tr("换一块手表") if name else tr("查找手表"))
        self.number.setText(str(bpm) if bpm else "—")
        self.unit.setVisible(bpm is not None)
        if bpm:
            text = tr("比静息心率高 {value}", value=bpm - self.resting) if self.resting and bpm > self.resting else tr("正在接收")
        elif self.running:
            text = self.note or tr("暂时没有收到数据")
        else:
            text = tr("已断开") if name else tr("点\"查找手表\"开始")
        self.state.setText(text)
        self.guide.setVisible(bpm is None)
        self.reading.emit(bpm, tr("{name}：{bpm} 次/分", name=name, bpm=bpm) if bpm else text if self.running else "")
        self._draw()

    def _draw(self) -> None:
        now = time.time()
        while self.points and self.points[0][0] < now - WINDOW:
            self.points.popleft()
        if not self.isVisible() or (self.chart.hasFocus() and self.chart.hover is not None):
            return  # 看不见时不画；用键盘查看某个点时不移动曲线
        points, last = [], None
        for ts, bpm in self.points:
            place = 1 - (now - ts) / WINDOW
            if last is not None and ts - last > 10:
                points.append((place, None, ""))
            points.append((place, bpm, f"{datetime.fromtimestamp(ts):%H:%M:%S}"))
            last = ts
        values = [bpm for _, bpm in self.points]
        self.summary.setText(
            tr("平均 {value:.0f}，最低 {values}，最高 {values2} 次/分", value=sum(values) / len(values), values=min(values), values2=max(values)) if values else "")
        labels = [(1 - m / 10, tr("{m} 分钟前", m=m) if m else tr("现在")) for m in (10, 8, 6, 4, 2, 0)]
        self.chart.set_data(points, labels, pad=5,
                            reference=(self.resting, tr("静息")) if self.resting else None)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._draw()
