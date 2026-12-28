"""实时页：用真实的子进程（模拟手表）和手工事件检查。"""

import time

import pytest
from test_ui import app  # noqa: F401

from garmin_monitor import config
from garmin_monitor.db import Store


@pytest.fixture
def page(app):  # noqa: F811
    from garmin_monitor.ui.live import LivePage

    built = LivePage(config.Settings())
    yield built
    built.stop()


@pytest.fixture
def quiet(page, monkeypatch):
    """不启动子进程，由测试自己发事件。"""
    monkeypatch.setattr(page.link, "start", lambda *a: None)
    return page


def wait_for(app, condition, seconds=8):  # noqa: F811
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, "等待超时"
        app.processEvents()
        time.sleep(0.02)


def test_demo_watch_end_to_end(app, page):  # noqa: F811
    seen = []
    page.reading.connect(lambda bpm, text: seen.append(bpm))
    page.choose("demo", "模拟手表")
    wait_for(app, lambda: len(page.points) >= 2)
    assert page.number.text() == str(page.points[-1][1]) == str(seen[-1])
    process = page.link.process
    page.stop()
    assert process is not None and page.link.process is None
    assert page.number.text() == "—" and seen[-1] is None
    with Store(config.db_path("demo")) as store:
        assert len(store.live_since(0)) >= 2
    with Store(config.db_path("garmin")) as store:
        assert store.live_since(0) == []


def test_real_watch_goes_to_real_database(quiet):
    quiet.choose("AA:BB", "Forerunner")
    quiet.on_event({"type": "beat", "ts": time.time(), "bpm": 71})
    quiet.stop()
    with Store(config.db_path("garmin")) as store:
        assert [bpm for _, bpm in store.live_since(0)] == [71]
    with Store(config.db_path("demo")) as store:
        assert store.live_since(0) == []


def test_old_number_is_not_shown_after_signal_is_lost(quiet, monkeypatch):
    from garmin_monitor.ui import live as module

    quiet.choose("AA:BB", "Forerunner")
    quiet.on_event({"type": "beat", "ts": time.time(), "bpm": 71})
    assert quiet.current() == 71
    quiet.on_event({"type": "beat", "ts": time.time(), "bpm": None})
    assert quiet.current() is None and "贴紧" in quiet.state.text()
    quiet.on_event({"type": "beat", "ts": time.time(), "bpm": 72})
    later = time.time() + module.STALE + 1
    monkeypatch.setattr(module.time, "time", lambda: later)
    quiet._second()
    assert quiet.number.text() == "—"
    quiet.on_event({"type": "state", "state": "searching", "text": "正在找 Forerunner…"})
    assert quiet.state.text() == "正在找 Forerunner…"


def test_choice_is_remembered_and_demo_is_dropped_with_real_data(quiet):
    quiet.choose("demo", "模拟手表")
    loaded = config.Settings.load()
    assert (loaded.live_address, loaded.live_on) == ("demo", True)
    quiet.toggle()
    assert config.Settings.load().live_on is False
    quiet.settings.source = "garmin"
    quiet.source_changed()
    assert config.Settings.load().live_address == ""


def test_find_dialog_lists_devices_and_never_picks_for_you(app):  # noqa: F811
    from PySide6.QtCore import QObject, Signal

    from garmin_monitor.ui.live import FindDialog

    class FakeLink(QObject):
        event = Signal(dict)
        stopped = False

        def start(self, *arguments):
            self.arguments = arguments

        def stop(self):
            self.stopped = True

    link = FakeLink()
    dialog = FindDialog(offer_demo=False, link=link)
    assert link.arguments == ("--scan",) and dialog.list.count() == 0
    link.event.emit({"type": "found", "address": "AA", "name": "", "rssi": -50})
    link.event.emit({"type": "found", "address": "AA", "name": "<b>Forerunner</b>", "rssi": -50})
    link.event.emit({"type": "found", "address": "BB", "name": "别人的", "rssi": -90})
    assert [dialog.list.item(i).text() for i in range(2)] == ["<b>Forerunner</b>（信号强）", "别人的（信号弱）"]
    assert dialog.chosen() is None and not dialog.connect_button.isEnabled()
    dialog.list.setCurrentRow(0)
    assert dialog.chosen() == ("AA", "<b>Forerunner</b>") and dialog.connect_button.isEnabled()
    dialog.reject()
    assert link.stopped


@pytest.mark.parametrize("value", [48, 72, 103, 188])
def test_tray_number_icon(app, value):  # noqa: F811
    from garmin_monitor.ui.app import make_number_icon

    icon = make_number_icon(value)
    assert {s.width() for s in icon.availableSizes()} >= {16, 32, 64}


def test_crashed_process_is_restarted(app, page):  # noqa: F811
    page.choose("demo", "模拟手表")
    page.link.restart.setInterval(50)
    wait_for(app, lambda: page.points)
    first = page.link.process
    first.kill()
    wait_for(app, lambda: page.link.process is not None and page.link.process is not first)
    count = len(page.points)
    wait_for(app, lambda: len(page.points) > count)


def test_tooltip_names_the_reference_line(quiet):
    quiet.settings.live_address = "AA:BB"
    with quiet.store() as store:
        store.save_day("daily", "2026-12-26", {}, 0, table="daily", row={"resting_hr": 58})
    quiet.choose("AA:BB", "Forerunner")
    quiet.isVisible = lambda: True
    quiet.on_event({"type": "beat", "ts": time.time(), "bpm": 71})
    assert quiet.chart.reference_text() == "静息 58"
    assert [(v, n) for v, n, _ in quiet.chart.tip(0).rows] == [("71", "次/分"), ("58", "静息")]
    assert quiet.state.text() == "比静息心率高 13"


def test_real_watch_is_labelled_in_demo_mode(quiet):
    quiet.choose("AA:BB", "Forerunner")
    assert "真实心率" in quiet.source.text() and quiet.unit.isHidden()
    quiet.choose("demo", "模拟手表")
    assert quiet.source.text() == "来自 模拟手表"
