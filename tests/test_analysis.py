from datetime import date, timedelta

import pytest
from conftest import NOW

from garmin_monitor.analysis import assess, hours, morning_brief
from garmin_monitor.sync import sync

TODAY = NOW.date()


def history(key, values, day=TODAY):
    """values[0] 是 day 当天，后面依次往前。"""
    return {(day - timedelta(days=i)).isoformat(): {key: v} for i, v in enumerate(values) if v is not None}


@pytest.mark.parametrize("key,value,level", [
    ("resting_hr", 57, "normal"), ("resting_hr", 64, "worse"), ("resting_hr", 50, "better"),
    ("hrv", 40, "worse"), ("hrv", 70, "better"), ("steps", 90, "low"),
])
def test_direction_of_change(key, value, level):
    normal = {"resting_hr": 56, "hrv": 55, "steps": 8000}[key]
    rows = history(key, [value] + [normal, normal + 1, normal - 1] * 5)
    assert assess(rows, key, TODAY, TODAY + timedelta(days=1)).level == level


def test_today_is_not_in_its_own_baseline():
    rows = history("resting_hr", [90] + [56] * 10)
    assert assess(rows, "resting_hr", TODAY, TODAY).baseline == 56


def test_too_little_history_gives_no_verdict():
    rows = history("hrv", [30] + [55] * 6)
    assert assess(rows, "hrv", TODAY, TODAY).level == "none"


def test_baseline_ignores_days_older_than_window():
    rows = history("hrv", [55] + [None] * 28 + [55] * 20)
    assert assess(rows, "hrv", TODAY, TODAY).level == "none"


def test_unfinished_day_is_not_compared():
    rows = history("steps", [300] + [8000] * 20)
    assert assess(rows, "steps", TODAY, TODAY).level == "none"
    assert assess(rows, "steps", TODAY, TODAY + timedelta(days=1)).level == "low"


def test_brief_on_demo_data(store, demo):
    sync(store, demo, TODAY)
    brief = morning_brief(store, TODAY)
    assert brief.fresh and brief.day == TODAY and len(brief.lines) == 4
    assert brief.headline.startswith("恢复分 ") and brief.headline.endswith("恢复不足")
    assert "负荷不超过" in brief.advice


def test_brief_falls_back_when_last_night_is_missing(store, demo):
    sync(store, demo, TODAY)
    brief = morning_brief(store, TODAY + timedelta(days=1))
    assert not brief.fresh and brief.day == TODAY and "还没同步" in brief.advice


def test_brief_without_data(store):
    assert morning_brief(store, TODAY).day is None


def test_hours_text():
    assert [hours(m) for m in (45, 60, 372.4, 59.6)] == ["45 分钟", "1 小时", "6 小时 12 分", "1 小时"]
