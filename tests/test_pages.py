"""睡眠、运动、身体、日志四页：用真实流程的数据刷新，并操作按钮。"""

import shutil
from datetime import timedelta

import pytest
from conftest import NOW
from test_ui import TODAY, app, window  # noqa: F401

from garmin_monitor import config, runner
from garmin_monitor.db import Store
from garmin_monitor.sources import DemoSource
from garmin_monitor.sync import sync
from garmin_monitor.ui.body import Breather, stress_level


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    """同步三次的模拟数据，只做一遍，各项测试各用一份副本。"""
    path = tmp_path_factory.mktemp("demo") / "demo.db"
    with Store(path) as store:
        source = DemoSource(NOW)
        for _ in range(3):
            assert sync(store, source, TODAY).ok
        for day, tags in source.journal(90).items():
            store.save_tags(day, tags)
    return path


@pytest.fixture
def filled(prepared):
    target = config.db_path("demo")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(prepared, target)


def test_empty_pages_explain_what_is_missing(window):  # noqa: F811
    window.refresh()
    assert window.workouts.headline.text() == "还没有运动记录"
    assert window.sleep_page.grade.text() == "这一晚没有睡眠数据"
    assert "还不能比较" in window.habits.empty.text()
    assert window.dials["recovery"].ring.text == "—" and "晚以上" in window.dials["recovery"].lines.text()
    for i in range(window.tabs.count()):
        window.tabs.setCurrentIndex(i)
        window.grab()


def test_sleep_page_moves_between_nights(window, filled):  # noqa: F811
    window.refresh()
    page = window.sleep_page
    latest = page.ring.text
    assert latest.isdigit() and page.parts.count() == 7 * 4 and not page.following.isEnabled()
    page._move(-1)
    assert page.night == TODAY - timedelta(days=1) and page.following.isEnabled()
    assert page.facts["bed"].value.text() == "—", "旧的上床建议不能当作今晚的"
    page._move(1)
    assert page.night is None and page.ring.text == latest


def test_workout_page_shows_the_chosen_activity(window, filled):  # noqa: F811
    window.refresh()
    page = window.workouts
    assert page.table.rowCount() == min(60, len(page.ids)) and page.chosen is None
    first = page.when.text()
    page.table.selectRow(3)
    assert page.chosen == page.ids[3] and page.when.text() != first
    assert page.table.currentRow() == 3 and page.findings.findings
    window.refresh()
    assert page.chosen == page.ids[3], "刷新后保持选中的那次"
    page._week(1)
    assert page.week_back == 1 and page.later.isEnabled()
    page._week(-5)
    assert page.week_back == 0


def test_every_activity_can_be_shown(window, filled):  # noqa: F811
    window.refresh()
    for i in range(0, len(window.workouts.ids), 4):
        window.workouts.table.selectRow(i)
        window.workouts.grab()


def test_standing_still_is_drawn_as_zero_speed(window):  # noqa: F811
    ride = {"id": "1", "type": "cycling", "distance": 900, "seconds": 180}
    track = {"chart": [[1, 120, 5.0, 10], [2, 110, 0.0, 10], [3, 120, None, 10]], "splits": [], "step": 1000, "drift_why": ""}
    window.workouts._show_track(ride, track)
    assert [p[1] for p in window.workouts.speed.points] == [18.0, 0.0, None]


def test_body_page(window, filled):  # noqa: F811
    window.refresh()
    assert "次/分" in window.body.vitals["resting_hr"].value.text()
    assert "不提供" in window.body.skin.note.text()
    assert "最大摄氧量" in window.body.fitness.text() and "体能年龄" in window.body.fitness.text()


def test_stress_level():
    assert stress_level({"stress_rest": 60, "stress_low": 60, "stress_medium": 60, "stress_high": 60}) == 1.5
    assert stress_level({"stress_rest": 600}) == 0 and stress_level({}) is None


def test_breathing_guide(app):  # noqa: F811
    guide = Breather()
    assert [guide.state(t)[0] for t in (0, 1.9, 2.1, 3.1, 8.9, 9.1)] == ["吸气", "吸气", "再吸一小口", "慢慢呼气", "慢慢呼气", "吸气"]
    assert guide.state(2.9999)[1] == pytest.approx(1, abs=0.01) and guide.state(8.9999)[1] == pytest.approx(0, abs=0.01)
    assert guide.toggle() is True and guide.toggle() is False


def test_journal_is_saved_and_read_back(window, filled):  # noqa: F811
    window.refresh()
    page = window.habits
    assert page.state.text() == "还没有记录" and page.table.rowCount() >= 4
    page.boxes["alcohol"].setChecked(True)
    page._save()
    assert page.state.text() == "已保存"
    page._move(-1)
    assert page.day == TODAY - timedelta(days=1)
    page._move(5)
    assert page.day == TODAY and page.boxes["alcohol"].isChecked() and not page.boxes["read"].isChecked()


def test_journal_goes_to_the_current_source(window, filled):  # noqa: F811
    window.settings.source = "garmin"
    window.refresh()
    window.habits._save()
    with Store(config.db_path("garmin")) as store:
        assert TODAY.isoformat() in store.tags(TODAY, TODAY)
    with Store(config.db_path("demo")) as store:
        assert TODAY.isoformat() not in store.tags(TODAY, TODAY)


def test_demo_journal_is_created_once():
    settings = config.Settings()
    assert runner.run_sync(settings).ok
    with Store(config.db_path("demo")) as store:
        assert store.get_state("demo_journal")
