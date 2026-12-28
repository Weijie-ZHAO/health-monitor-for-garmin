"""一天的时间轴、每天和平时比、每小时心率，以及画它们的图。"""

from datetime import UTC, date, datetime, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_pages import filled, prepared  # noqa: F401
from test_ui import TODAY, app, window  # noqa: F401

from garmin_monitor import analysis, day as days, insight
from garmin_monitor.parse import battery_events

DAY = date(2026, 12, 10)
TZ = 480  # 记录时在东八区，和跑测试的电脑无关


def at(day: date, hour: float) -> float:
    """当地时间 → 时间戳。"""
    return (datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(hours=hour, minutes=-TZ)).timestamp()


def event(kind, day, hour, minutes, impact):
    text = datetime.fromtimestamp(at(day, hour), UTC).strftime("%Y-%m-%dT%H:%M:%S.0")
    return {"eventType": kind, "eventStartTimeGmt": text, "durationInMilliseconds": minutes * 60000, "bodyBatteryImpact": impact}


@pytest.fixture
def one_day(store):
    after = DAY + timedelta(days=1)
    for day, start, end in ((DAY, -1, 7), (after, -0.5, 7)):  # 前一晚 23:00 睡，当晚 23:30 睡
        store.save_day("sleep", day.isoformat(), {}, 0, table="sleep",
                       row={"start_ts": at(day, start), "end_ts": at(day, end), "sleep_min": 420, "tz": TZ})
        store.save_day("hrv_night", day.isoformat(), {}, 0, samples=("hrv", [(at(day, start + 0.1 * i), 50 + i) for i in range(20)]))
    store.save_day("heart_rate", DAY.isoformat(), {}, 0, samples=("heart_rate", [(at(DAY, i / 30), 60 + i % 5) for i in range(720)]))
    events = [event("SLEEP", DAY, -1, 480, 70), event("STRESS", DAY, 10, 60, -8), event("NAP", DAY, 13, 30, 0),
              event("ACTIVITY", DAY, 18, 40, -6), event("RECOVERY", DAY, 21, 30, 2)]
    store.save_day("body_battery", DAY.isoformat(), {"bodyBatteryActivityEvent": events}, 0,
                   samples=("body_battery", [(at(DAY, 7), 90), (at(DAY, 22), 30)]))
    store.save_activities(DAY.isoformat(), DAY.isoformat(), [
        {"id": "1", "day": DAY.isoformat(), "start_ts": at(DAY, 18), "type": "running", "seconds": 2300, "elapsed": 2400, "tz": TZ, "body": "{}"}])
    return store


def test_timeline_covers_midnight_to_midnight(one_day):
    found = days.timeline(one_day, DAY)
    assert len(found.heart) == 720 and found.heart[0][0] == 0 and found.heart[-1][0] < 1
    assert [round(p * 24) for p, _ in found.battery] == [7, 22]
    assert all(0 <= p < 1 for p, _ in found.hrv)
    assert min(p for p, _ in found.hrv) < 0.05 and max(p for p, _ in found.hrv) > 0.97  # 早上醒来的那晚，和当晚入睡以后
    spans = [(s.row, s.name, round(s.start * 24, 2), round(s.end * 24, 2), s.impact) for s in found.spans]
    assert spans == [("睡眠", "睡眠", 0, 7, 70), ("压力", "压力偏高", 10, 11, -8), ("睡眠", "小睡", 13, 13.5, 0),
                     ("运动", "跑步", 18, 18.67, -6), ("放松", "放松", 21, 21.5, 2), ("睡眠", "睡眠", 23.5, 24, None)]
    assert found.spans[0].hours == "23:00–07:00" and (found.zone, found.mixed) == (TZ, False)


def bounds(day, start, end):
    """佳明写在原始记录里的一天起止；start、end 是两头各比 UTC 早多少小时。"""
    midnight = datetime(day.year, day.month, day.day)
    after = midnight + timedelta(days=1)
    return {"startTimestampLocal": midnight.isoformat(), "startTimestampGMT": (midnight - timedelta(hours=start)).isoformat(),
            "endTimestampLocal": after.isoformat(), "endTimestampGMT": (after - timedelta(hours=end)).isoformat()}


def test_travel_day_follows_the_zone_garmin_gave_the_day(one_day):
    """在东八区睡醒，飞到东二区：佳明把这一天按东二区切，图上也要按东二区，心率和睡眠才对得上。"""
    beats = [(at(DAY, 6 + i / 30), 70) for i in range(720)]  # 东二区的 0 点是东八区的 6 点
    one_day.save_day("heart_rate", DAY.isoformat(), bounds(DAY, 2, 2), 0, samples=("heart_rate", beats))
    found = days.timeline(one_day, DAY)
    assert (found.zone, found.mixed) == (120, True)
    assert len(found.heart) == 720 and found.heart[0][0] == 0
    assert [round(s.start * 24, 2) for s in found.spans if s.name == "睡眠"] == [0, 17.5]  # 当晚 23:30 是东二区的 17:30
    assert found.spans[0].hours == "17:00–01:00"
    rows = one_day.days(DAY, DAY)
    assert days.zones(one_day, rows, DAY, DAY) == {DAY.isoformat(): 120}
    assert all(v == 70 for v in days.hourly({DAY.isoformat(): beats}, days.zones(one_day, rows, DAY, DAY))[DAY])


@pytest.mark.parametrize("start, end, slept, expected", [(2, 1, 60, 60), (2, 3, 120, 120), (2, 3, None, 180), (8, 8, None, 480)])
def test_zone_of_a_day_whose_two_ends_differ(store, start, end, slept, expected):
    store.save_day("body_battery", DAY.isoformat(), bounds(DAY, start, end), 0, samples=("body_battery", [(at(DAY, 7), 90)]))
    assert days.zones(store, {DAY.isoformat(): {"tz": slept}}, DAY, DAY)[DAY.isoformat()] == expected


def test_day_next_to_a_time_change_is_marked(one_day):
    after = DAY + timedelta(days=1)
    one_day.save_day("heart_rate", after.isoformat(), bounds(after, 9, 9), 0, samples=("heart_rate", [(at(after, 12), 70)]))
    assert days.timeline(one_day, DAY).mixed and days.timeline(one_day, after).mixed
    assert not days.timeline(one_day, DAY + timedelta(days=3)).mixed


def test_timeline_without_data_is_empty(store):
    assert days.timeline(store, DAY) == days.Timeline([], [], [], [])


@pytest.mark.parametrize("body", [None, [], {}, {"bodyBatteryActivityEvent": None}, {"bodyBatteryActivityEvent": [None, {}, 3]},
                                  {"bodyBatteryActivityEvent": [{"eventStartTimeGmt": "bad", "durationInMilliseconds": 5}]},
                                  {"bodyBatteryActivityEvent": [{"eventStartTimeGmt": "2026-12-10T01:00:00.0", "durationInMilliseconds": 0}]}])
def test_broken_battery_events_are_ignored(body):
    assert battery_events(body) == []


def rows_with(key, values, end=TODAY):
    return {(end - timedelta(days=len(values) - 1 - i)).isoformat(): {key: v} for i, v in enumerate(values)}


def test_glance_compares_with_the_days_before():
    usual = [60, 61, 59, 60, 62, 58, 60, 61, 59, 60]
    lines = {m.key: line for m, line in days.glance(rows_with("resting_hr", [*usual, 70, 57, 60]), TODAY, 3)}
    assert [s.level for s in lines["resting_hr"]] == [-2, 1 if abs(lines["resting_hr"][1].score) <= 1 else 2, 0]
    assert lines["resting_hr"][0].value == 70 and lines["resting_hr"][0].usual == 60  # 偏高是差的一边
    assert lines["hrv"] == [None] * 3


def test_glance_needs_a_week_and_skips_missing_days():
    line = dict((m.key, x) for m, x in days.glance(rows_with("hrv", [50] * 6 + [None] + [50, 50]), TODAY, 9))["hrv"]
    assert [bool(s) for s in line] == [False] * 8 + [True]


def test_dark_cells_match_the_home_page(window, filled):  # noqa: F811
    window.refresh()
    rows, checked = window.patterns.rows, 0
    for metric, line in days.glance(rows, TODAY, 60):
        if metric.key not in analysis.METRICS:
            continue
        for i, found in enumerate(line):
            level = analysis.assess(rows, metric.key, TODAY - timedelta(days=59 - i), TODAY).level
            assert {"worse": -2, "better": 2}.get(level, 0) == (found.level if found and abs(found.level) == 2 else 0)
            checked += abs(found.level) == 2 if found else 0
    assert checked > 10


def test_pressure_of_an_unfinished_day_is_left_out(filled, window):  # noqa: F811
    window.refresh()
    rows = window.patterns.rows
    assert insight.tense_share(rows[TODAY.isoformat()]) is not None
    line = dict((m.key, x) for m, x in days.glance(rows, TODAY, 30))["tense"]
    assert line[-1] is None and any(line)


def test_one_step_of_whole_number_breathing_is_not_a_clear_change():
    line = dict((m.key, x) for m, x in days.glance(rows_with("sleep_resp", [12.0] * 14 + [13.0, 14.0]), TODAY, 2))["sleep_resp"]
    assert [s.level for s in line] == [-1, -2]


def test_rough_days_need_three_bad_metrics():
    bad, fine = days.Standing(1, 2, -1.5), days.Standing(1, 2, -0.8)
    metric = days.GLANCE[0]
    lines = [(metric, [bad, bad]), (metric, [bad, bad]), (metric, [bad, fine]), (metric, [None, None])]
    assert days.rough_days(lines, TODAY) == [TODAY - timedelta(days=1)]


def test_hourly_uses_local_time_and_needs_enough_points():
    points = [(at(DAY, 3 + i / 30), 50 + i % 3) for i in range(30)] + [(at(DAY, 9 + i / 30), 90) for i in range(4)]
    found = days.hourly({DAY.isoformat(): points, "2026-12-11": []}, {DAY.isoformat(): TZ})
    assert list(found) == [DAY] and found[DAY][3] == 51
    assert [h for h, v in enumerate(found[DAY]) if v is not None] == [3]


def test_day_chart_reads_out_everything_at_one_moment(app, one_day):  # noqa: F811
    from garmin_monitor.ui.overview import SLOTS, DayChart

    chart = DayChart("一天")
    chart.resize(900, 500)
    chart.set_data(days.timeline(one_day, DAY), 52)
    assert [lane.name for lane in chart.lanes] == ["心率", "身体电量", "夜间 HRV"]
    tip = chart.tip(int(10.5 / 24 * SLOTS))
    assert tip.title == "10:30" and [r[0] for r in tip.rows][1:] == ["约 76", "压力偏高"]
    assert "10:00–11:00，电量 −8" in tip.rows[-1][1]
    assert "电量 0" in chart.tip(int(13.2 / 24 * SLOTS)).rows[-1][1]
    assert chart.lanes[1].slots[int(3 / 24 * SLOTS)] is None  # 第一个转折点之前不猜
    chart.hover = 100
    chart.grab()
    chart.set_data(days.Timeline([], [], [], days.timeline(one_day, DAY).spans), None)  # 心率还没下载
    chart.grab()
    chart.set_data(days.Timeline([], [], [], []), None)
    chart.grab()


def test_day_card_changes_with_the_day(window, filled):  # noqa: F811
    window.refresh()
    first = window.day_chart.lanes[0].points
    window._move_heart_day(-1)
    assert window.day_chart.lanes[0].points != first and "身体电量的变化" in window.heart_note.text()
    window._move_heart_day(-800)  # 没有同步到那么早
    assert not window.day_chart.lanes and not window.day_chart.spans and window.heart_note.text() == ""


def test_strip_can_show_ninety_days(window, filled):  # noqa: F811
    window.refresh()
    page = window.patterns
    chart = page.strip
    assert chart.count() == 30 and chart.day(29) == TODAY
    page.strip_days.setCurrentIndex(1)
    assert chart.count() == 90 and chart.day(0) == TODAY - timedelta(days=89)
    index = next(i for i in range(89, -1, -1) if any(line[i] and line[i].level for _, line in chart.lines))
    rows = chart.tip(index).rows
    assert any("平时" in name for _, name, _ in rows)
    chart.resize(800, chart.minimumHeight())
    chart.hover = index
    chart.grab()


def test_hour_chart_hover_names_day_and_hour(window, filled):  # noqa: F811
    window.refresh()
    chart = window.patterns.clock
    chart.resize(900, 290)
    index = max(i for i, v in enumerate(chart.cells) if v is not None and i % 24 == 3)
    spot = chart.box(index).center()
    chart.mouse_x, chart.mouse_y = spot.x(), spot.y()
    chart._follow_mouse()
    day = chart.first + timedelta(days=index // 24)
    assert chart.hover == index and chart.tip(index).title.startswith(f"{day.month} 月 {day.day} 日") and chart.tip(index).title.endswith("3–4 点")
    steps = [chart.step(v) for v in sorted(v for v in chart.cells if v is not None)]
    assert steps == sorted(steps) and set(steps) == {0, 1, 2, 3, 4}
    chart.grab()


def test_workout_curves_move_together(window, filled):  # noqa: F811
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.refresh()
    window.show()
    page = window.workouts
    next(i for i in range(len(page.ids)) if (page.table.selectRow(i), page.path)[1])
    assert not page.height_chart.isHidden() and "最高" in page.height_title.text()
    floors = page.zones_now.floors
    assert [band[0] for band in page.pulse.bands] == list(floors)
    page.pulse._set_hover(len(page.pulse.points) // 2)
    assert page.height_chart.hover == page.pulse.hover == page.speed.hover
    page.height_chart.setFocus()
    QTest.keyClick(page.height_chart, Qt.Key.Key_Right)
    assert page.pulse.hover == page.height_chart.hover
    assert not page.speed_box.isHidden()
    page.height_chart._set_hover(None)
    assert page.pulse.hover is None and page.speed.hover is None and page.map.mark is None


def test_pool_swim_hides_the_empty_speed_chart(window):  # noqa: F811
    swim = {"id": "1", "type": "lap_swimming", "distance": 900, "seconds": 180}
    window.workouts._show_track(swim, {"chart": [[1, 120, None, None], [2, 130, None, None]], "splits": [], "step": 1000, "drift_why": ""})
    page = window.workouts
    assert page.speed_box.isHidden() and page.height_chart.isHidden() and len(page.pulse.points) == 2


def test_missing_heart_curve_says_why(window, filled):  # noqa: F811
    from garmin_monitor import config
    from garmin_monitor.db import Store

    day = TODAY - timedelta(days=2)
    with Store(config.db_path("demo")) as store:
        store.conn.execute("DELETE FROM samples WHERE kind = 'heart_rate' AND day = ?", (day.isoformat(),))
        store.conn.commit()
    window.refresh()
    window.heart_day = day
    window.refresh()
    assert "还没下载" in window.heart_note.text()
    with Store(config.db_path("demo")) as store:
        store.set_state("empty:heart_rate", [day.isoformat()])
    window.refresh()
    assert "佳明没有给" in window.heart_note.text()
