"""规律页和路线地图：用真实流程的模拟数据刷新，并操作控件。"""

import json
from datetime import timedelta

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from test_insight import rides
from test_pages import filled, prepared  # noqa: F401
from test_ui import TODAY, app, window  # noqa: F401

from garmin_monitor import config, insight
from garmin_monitor.db import Store
from garmin_monitor.facts import gather
from garmin_monitor.ui import theme
from garmin_monitor.ui.patterns import CALENDAR, signed, tick_text


def show(window, size=(1160, 820)):  # noqa: F811
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(*size)
    window.show()


def test_every_calendar_metric_draws(window, filled):  # noqa: F811
    window.refresh()
    page = window.patterns
    seen = set()
    for i, (key, _) in enumerate(CALENDAR):
        page.picker.setCurrentIndex(i)
        assert page.calendar.values, key
        assert "天有数据" in page.calendar_note.text()
        seen.add(page.calendar_note.text())
        page.calendar.grab()
    assert len(seen) == len(CALENDAR)
    assert len(page.calendar.days) == 365 and page.calendar.days[-1] == TODAY


def test_calendar_hover_names_the_right_day(window, filled):  # noqa: F811
    window.refresh()
    show(window)
    chart = window.patterns.calendar
    day = max(chart.values) - timedelta(days=9)
    index = chart.days.index(day)
    spot = chart._box(day).center()
    chart.mouse_x, chart.mouse_y = spot.x(), spot.y()
    chart._follow_mouse()
    assert chart.hover == index and f"{day.month} 月 {day.day} 日" in chart.tip(index).title


def test_calendar_steps_follow_the_values(window, filled):  # noqa: F811
    window.refresh()
    chart = window.patterns.calendar
    steps = [chart.step(v) for v in sorted(chart.values.values())]
    assert steps == sorted(steps) and steps[0] == 0 and steps[-1] == 4


def test_relations_can_be_picked_and_stay_picked(window, filled):  # noqa: F811
    window.refresh()
    page = window.patterns
    assert len(page.found) >= 5
    first = page.pair_title.text()
    page.relations.picked.emit(2)
    chosen = page.pair_title.text()
    assert chosen != first and page.scatter.count() == len(page.found[2].points)
    window.refresh()
    assert page.pair_title.text() == chosen
    for i in range(len(page.found)):
        page._pick(i)
        page.scatter.grab()


def test_differences_are_written_with_signs():
    assert signed("score")(3.2) == "+3 分" and signed("score")(-3.2) == "−3 分" and signed("score")(0.3) == "平时"
    assert signed("bed")(-75) == "−1 小时 15 分" and signed("sleep", "持平")(0) == "持平"
    assert tick_text("sleep")(90) == "+1.5 小时" and tick_text("bed")(-120) == "−2 小时" and tick_text("bed")(30) == "+30 分钟"
    assert tick_text("steps")(0) == "平时" and tick_text("score")(70) == "+70 分"


def test_trend_card_explains_itself(window, filled):  # noqa: F811
    window.refresh()
    page = window.patterns
    with Store(config.db_path("demo")) as store:
        facts = gather(store, TODAY)
    page._show_trend(facts, insight.trend(rides(-0.8), TODAY))
    texts = [f.text for f in page.trend_findings.findings]
    assert "体能比那时好" in texts[0] and "95% 区间 −" in texts[0] and texts[0].startswith("从 2026 年 1 月")
    assert texts[1].startswith("分两段看：1–6 月每月 −") and "；7–12 月每月 " in texts[1]
    assert "都换算成每小时 20 公里时的心率" in page.trend_note.text()
    page._show_trend(facts, insight.trend(rides(0.8), TODAY))
    assert "体能可能不如那时" in page.trend_findings.findings[0].text
    page._show_trend(facts, None)
    assert not page.trend_note.text() and not page.trend_findings.findings
    page.trend.grab()


def test_nights_follow_the_chosen_work_days(window, filled):  # noqa: F811
    window.refresh()
    before = window.patterns.span_findings.findings[0].text
    assert "睡眠中点：上班日" in before
    window.settings.work_days = [2, 3, 4, 5, 6]
    window.refresh()
    assert window.patterns.span_findings.findings[0].text != before


def test_both_themes_draw(window, filled, monkeypatch):  # noqa: F811
    window.refresh()
    show(window)
    window.tabs.setCurrentWidget(window.patterns)
    for look in (theme.LIGHT, theme.DARK):
        monkeypatch.setattr(theme, "current", lambda look=look: look)
        window.refresh()
        image = window.patterns.calendar.grab().toImage()
        ratio = image.devicePixelRatio()
        chart = window.patterns.calendar
        day = max(chart.values)
        spot = chart._box(day).center()
        wanted = QColor(getattr(look, chart.STEPS[chart.step(chart.values[day])]))
        got = image.pixelColor(int(spot.x() * ratio), int(spot.y() * ratio))
        assert abs(got.red() - wanted.red()) + abs(got.green() - wanted.green()) + abs(got.blue() - wanted.blue()) < 12


# ---- 地图 ----
def test_route_is_drawn_and_colored(window, filled):  # noqa: F811
    window.refresh()
    page = window.workouts
    row = next(i for i, key in enumerate(page.ids) if (page.table.selectRow(i), page.path)[1])
    assert not page.map_box.isHidden() and len(page.map.paths) == 1
    by_heart = [p[2] for p in page.map.paths[0]]
    page.coloring.setCurrentIndex(1)
    by_speed = [p[2] for p in page.map.paths[0]]
    assert by_heart != by_speed and set(by_speed) <= {-1, 0, 1, 2, 3, 4} and len(set(by_speed)) >= 3
    assert "公里/时" in page.map_key.text()
    page.scope.setCurrentIndex(1)
    assert len(page.map.paths) > 1 and not page.map.single and "条" in page.map_key.text()
    page.map.grab()
    page.scope.setCurrentIndex(0)
    assert len(page.map.paths) == 1 and page.table.currentRow() == row


def test_route_colors_use_the_zones_of_that_sport(window, filled):  # noqa: F811
    """手表可以给骑行单独设区间；用错了，颜色就和佳明统计的区间时间对不上。"""
    def levels():
        window.refresh()
        page = window.workouts
        row = next(i for i, key in enumerate(page.ids) if (page.table.selectRow(i), page.path)[1] and key in runs)
        page.table.selectRow(row)
        return [p[2] for p in page.map.paths[0]], [p[3] for p in page.path]

    with Store(config.db_path("demo")) as store:
        runs = {a["id"] for a in store.activities(TODAY - timedelta(days=119), TODAY) if a["type"] == "running"}
        saved = store.get_state("zones")
        before, _ = levels()
        store.set_state("zones", saved | {"RUNNING": saved["DEFAULT"] | {"floors": [60, 70, 80, 90, 100]}})
    after, beats = levels()
    assert before != after and all(level == 4 for level, bpm in zip(after, beats) if bpm and bpm >= 100)


def test_activity_without_positions_hides_the_map(window, filled):  # noqa: F811
    with Store(config.db_path("demo")) as store:
        for key, body in store.conn.execute("SELECT id, body FROM tracks").fetchall():
            store.conn.execute("UPDATE tracks SET body = ? WHERE id = ?", (json.dumps(json.loads(body) | {"path": []}), key))
        store.conn.commit()
    window.refresh()
    assert window.workouts.map_box.isHidden() and not window.workouts.path


def test_curve_hover_marks_the_place(window, filled):  # noqa: F811
    window.refresh()
    page = window.workouts
    next(i for i in range(len(page.ids)) if (page.table.selectRow(i), page.path)[1])
    middle = len(page.pulse.points) // 2
    page.pulse.hovered.emit(middle)
    lat, lon = page.map.mark
    minute = page.pulse.points[middle][0] * page.length
    near = min(page.path, key=lambda p: abs(p[0] - minute))
    assert (lat, lon) == (near[1], near[2])
    page.pulse.hovered.emit(None)
    assert page.map.mark is None


def test_map_is_offline_by_default_and_the_choice_is_saved(window, filled):  # noqa: F811
    window.refresh()
    show(window)
    page = window.workouts
    window.tabs.setCurrentWidget(page)
    page.map.grab()
    assert not page.online.isChecked() and not page.map.online and page.map.tiles.network is None
    page.map.tiles.url = "http://127.0.0.1:9/{z}/{x}/{y}.png"  # 没有人听的端口
    page.online.setChecked(True)
    assert page.map.online and config.Settings.load().map_online
    assert "OpenStreetMap" in page.map_note.text()
    page.online.setChecked(False)
    assert not config.Settings.load().map_online


def test_map_keys(window, filled):  # noqa: F811
    window.refresh()
    chart = window.workouts.map
    zoom, center = chart.zoom, QPointF(chart.center)
    QTest.keyClick(chart, Qt.Key.Key_Plus)
    assert chart.zoom == zoom + 1
    QTest.keyClick(chart, Qt.Key.Key_Left)
    QTest.keyClick(chart, Qt.Key.Key_0)
    assert chart.zoom == zoom and chart.center == center
