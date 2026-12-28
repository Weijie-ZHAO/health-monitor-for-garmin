"""不显示窗口，只检查界面能用真实流程的数据刷新。"""

from datetime import timedelta

import pytest
from conftest import NOW

from garmin_monitor import config
from garmin_monitor.db import Store
from garmin_monitor.sync import sync

TODAY = NOW.date()


@pytest.fixture(scope="session")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    from garmin_monitor.ui.window import MainWindow

    built = MainWindow(config.Settings(), today=lambda: TODAY)
    yield built
    built.keep_running = False
    built.close()


@pytest.fixture
def filled(demo):
    with Store(config.db_path("demo")) as store:
        sync(store, demo, TODAY)


def test_empty_database(window):
    window.refresh()
    assert window.brief_head.text() == "还没有睡眠数据"
    assert window.table.rowCount() == 0
    window.grab()


def test_filled(window, filled):
    window.refresh()
    assert window.badge.isVisibleTo(window)
    assert window.brief_head.text().endswith("恢复不足")
    assert window.dials["recovery"].ring.text.endswith("%") and window.dials["sleep"].ring.text.isdigit()
    assert window.table.rowCount() == 29  # 30 天里有 1 天没戴
    window._set_range(90)
    assert window.table.rowCount() == 87
    assert all(group.checkedId() == 90 for group in window.range_groups)
    window.grab()


def test_heart_day_navigation(window, filled):
    window.refresh()
    assert not window.following.isEnabled()
    window._move_heart_day(-1)
    assert window.heart_day == TODAY - timedelta(days=1) and window.following.isEnabled()
    window._move_heart_day(1)
    window._move_heart_day(1)
    assert window.heart_day is None


def test_demo_and_real_data_are_separate(window, filled):
    window.settings.source = "garmin"
    window.refresh()
    assert not window.badge.isVisibleTo(window)
    assert window.table.rowCount() == 0


def test_settings_survive_restart_and_bad_file():
    config.Settings(source="garmin", region="cn").save()
    loaded = config.Settings.load()
    assert (loaded.source, loaded.region) == ("garmin", "cn")
    assert "key" not in (config.home() / "settings.json").read_text(encoding="utf-8")
    (config.home() / "settings.json").write_text('{"source": "x", "sync_minutes": 0, "old": 1}', encoding="utf-8")
    loaded = config.Settings.load()
    assert (loaded.source, loaded.sync_minutes) == ("demo", 30)


def test_sync_without_key_explains_itself(monkeypatch):
    from garmin_monitor import runner

    monkeypatch.setattr(config, "load_api_key", lambda region: None)
    with pytest.raises(runner.MissingKey, match="密钥"):
        runner.run_sync(config.Settings(source="garmin"))
