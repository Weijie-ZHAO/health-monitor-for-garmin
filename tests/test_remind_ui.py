"""提醒页、小窗和主程序之间的配合。"""

from datetime import datetime, timedelta

import pytest
from conftest import NOW
from test_ui import app  # noqa: F401

from garmin_monitor import activity, config
from garmin_monitor.activity import Activity
from garmin_monitor.db import Store
from garmin_monitor.sync import sync


@pytest.fixture
def page(app, demo):  # noqa: F811
    from garmin_monitor.ui.remind import RemindPage

    with Store(config.db_path("demo")) as store:
        sync(store, demo, NOW.date())
        built = RemindPage(config.Settings(), now=lambda: NOW)
        built.refresh(store)
    return built


def test_page_lists_the_day(page):
    assert page.head.text() in ("昨晚没睡好", "昨晚睡得太少")
    assert set(page.states) == {"nap", "caffeine", "winddown", "bed"}  # 12-27 是周日，没有下班提醒
    assert page.states["nap"].text() == "已过时间" and page.states["bed"].text() == "待提醒"
    page.grab()


def test_options_save_and_change_the_plan(page):
    changed = []
    page.changed.connect(lambda: changed.append(1))
    page.days[6].setChecked(True)  # 周日也上班
    page.sit.setCurrentIndex(page.sit.findData(30))
    page.bed.setCurrentIndex(page.bed.findData("00:30"))
    saved = config.Settings.load()
    assert (saved.work_days, saved.sit_minutes, saved.bedtime) == ([0, 1, 2, 3, 4, 6], 30, "00:30") and len(changed) == 3
    with Store(config.db_path("demo")) as store:
        page.refresh(store)
    assert "leave" in page.states


def test_pause_until_morning(page):
    page.pause(None)
    assert datetime.fromtimestamp(page.settings.paused_until) == datetime(2026, 12, 28, 6, 0)
    assert page.sitting.text() == "提醒已暂停到 12-28 06:00"
    assert page.resume.isVisibleTo(page) and not page.hour.isVisibleTo(page)
    page.pause(0)
    assert "暂停" not in page.sitting.text()


def test_missing_night(app):  # noqa: F811
    from garmin_monitor.ui.remind import RemindPage

    built = RemindPage(config.Settings(), now=lambda: NOW)
    with Store(":memory:") as store:
        built.refresh(store)
    assert "还没同步" in built.head.text() and list(built.states) == ["bed"]


def test_popup_closes_itself_only_when_someone_is_there(app):  # noqa: F811
    from garmin_monitor.remind import Nudge
    from garmin_monitor.ui.remind import NudgeWindow

    idle = [500.0]
    window = NudgeWindow(lambda: idle[0])
    window.underMouse = lambda: False
    window.show_nudge(Nudge("sit", "标题", "正文", "screen", True), "（模拟数据）")
    assert window.title.text() == "（模拟数据）标题" and window.later.isVisibleTo(window)
    for _ in range(60):
        window._second()
    assert window.isVisible()
    idle[0] = 0.0
    for _ in range(30):
        window._second()
    assert not window.isVisible()


def test_controller_shows_saves_and_mutes(app, demo, monkeypatch):  # noqa: F811
    from garmin_monitor.ui.app import Controller

    now = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(activity, "read", lambda: Activity(idle=1))
    with Store(config.db_path("demo")) as store:
        from garmin_monitor.sources import DemoSource
        sync(store, DemoSource(now), now.date())
    controller = Controller(app)
    try:
        controller.window.remind.now = lambda: now
        controller.window.refresh()
        controller._remind(now)
        assert controller.nudge.isVisible() and controller.nudge.title.text().startswith("（模拟数据）昨晚")
        with Store(config.db_path("demo")) as store:
            assert "morning" in store.get_state("reminders")["done"]
        controller.nudge.hide()
        later = now
        while not controller.nudge.isVisible():
            later += timedelta(seconds=15)
            controller._remind(later)
        assert controller.nudge.title.text() == "连续用电脑 1 小时了"  # 真实的使用情况，不标"模拟"
        controller.nudge.never.click()
        assert not controller.nudge.isVisible()
        with Store(config.db_path("demo")) as store:
            assert store.get_state("reminders")["muted"] == ["sit"]
        controller.window.remind.now = datetime.now
        controller._toggle_pause()
        assert controller._paused()
        controller._toggle_pause()
        assert not controller._paused()
    finally:
        for timer in (controller.timer, controller.remind_timer):
            timer.stop()
        controller.nudge.hide()
        controller.window.keep_running = False
        controller.window.close()
        if controller.tray:
            controller.tray.hide()
