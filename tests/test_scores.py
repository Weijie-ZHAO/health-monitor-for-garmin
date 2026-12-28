"""负荷分、恢复分、睡眠评价、习惯影响：和手算结果对照。"""

import math
import random
from datetime import date, datetime, time, timedelta

import pytest
from conftest import NOW

from garmin_monitor import habits, load, sleep
from garmin_monitor.analysis import morning_brief
from garmin_monitor.evidence import SOURCES
from garmin_monitor.recovery import advice, recovery, target_strain
from garmin_monitor.sync import sync

DAY = date(2026, 12, 27)
ZONES = load.Zones((95, 114, 133, 152, 171), 190, 55)


def ts(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute)).timestamp()


def activity(day=DAY, hour=18, minutes=(0, 0, 0, 0, 0), kind="running", **more):
    seconds = sum(minutes) * 60
    return {"id": f"{day}{hour}", "day": day.isoformat(), "start_ts": ts(day, hour), "type": kind, "seconds": seconds,
            **{f"z{i}": m * 60 for i, m in enumerate(minutes, 1)}} | more


# ---- 负荷 ----
def test_effort_is_minutes_times_zone_number():
    assert load.effort([10, 20, 30, 5, 1]) == 10 + 40 + 90 + 20 + 5


def test_strain_runs_from_0_to_21_and_flattens():
    assert load.strain(0) == 0 and load.strain(1500) == pytest.approx(21) and load.strain(9999) == 21
    points = [load.strain(e) for e in range(0, 1500, 10)]
    steps = [b - a for a, b in zip(points, points[1:])]
    assert all(s > 0 for s in steps) and steps == sorted(steps, reverse=True)
    assert [load.strain_band(v) for v in (9.9, 10, 13.94, 13.96, 18)] == ["轻", "中等", "中等", "高", "极高"]


def test_sitting_all_day_is_no_strain():
    awake = [(ts(DAY, 8) + 120 * i, 88.0) for i in range(400)]
    assert load.day_minutes(awake, [], ZONES) == [0] * 5


def test_workout_is_not_counted_twice():
    beats = [(ts(DAY, 17) + 120 * i, 150.0) for i in range(60)]  # 17:00–19:00 都是第 3 区
    run = activity(minutes=(0, 0, 60, 0, 0), elapsed=3600)  # 18:00–19:00
    assert load.day_minutes(beats, [], ZONES)[2] == pytest.approx(120)
    assert load.day_minutes(beats, [run], ZONES)[2] == pytest.approx(120)


def test_gap_in_heart_rate_is_not_filled():
    beats = [(ts(DAY, 9), 150.0), (ts(DAY, 15), 150.0), (ts(DAY, 15, 2), 60.0)]
    assert load.day_minutes(beats, [], ZONES)[2] == pytest.approx(4 + 2)


def test_watch_zones_are_preferred():
    saved = {"RUNNING": {"floors": [1, 2, 3, 4, 5], "max": 9}, "DEFAULT": {"floors": [95, 114, 133, 152, 171], "max": 190, "rest": 50}}
    assert load.pick_zones(saved, [199], 55) == load.Zones((95, 114, 133, 152, 171), 190, 55)
    assert load.pick_zones(None, [120]).top == 185 and load.pick_zones(None, [178]).top == 178
    assert load.pick_zones(None, []).guessed


def test_fitness_curve_matches_formula():
    start = DAY - timedelta(days=99)
    daily = [activity(start + timedelta(days=i), minutes=(0, 0, 0, 25, 0)) for i in range(70)]  # 每天 100 分，最后 30 天停练
    curve = load.fitness_curve(daily, start, DAY)
    assert curve[0].fitness == pytest.approx(100) and curve[69].fatigue == pytest.approx(100), "一直一样多，曲线应该是平的"
    assert curve[-1].fitness == pytest.approx(100 * math.exp(-30 / 42))
    assert curve[-1].fatigue == pytest.approx(100 * math.exp(-30 / 7))
    assert curve[-1].form == pytest.approx(curve[-1].fitness - curve[-1].fatigue)


def test_long_pause_keeps_the_heart_rate_inside_it():
    ride = activity(hour=10, minutes=(0, 0, 60, 0, 0), elapsed=4 * 3600)  # 骑 1 小时，中途停了 3 小时
    beats = [(ts(DAY, 10) + 120 * i, 150.0) for i in range(60)]  # 前 2 小时心率都高
    assert load.day_minutes(beats, [ride], ZONES)[2] == pytest.approx(120)
    calm = [(ts(DAY, 10) + 120 * i, 70.0) for i in range(60)]
    assert load.day_minutes(calm, [ride], ZONES)[2] == pytest.approx(60)


# ---- 恢复 ----
def nights(**today):
    rng = random.Random(1)
    rows = {(DAY - timedelta(days=i)).isoformat(): {
        "hrv": 50 + rng.choice((-5, 0, 5)), "resting_hr": 55 + rng.choice((-2, 0, 2)), "sleep_resp": 14 + rng.choice((-0.4, 0, 0.4)),
        "sleep_min": 420, "need_min": 480} for i in range(1, 31)}
    rows[DAY.isoformat()] = {"hrv": 50, "resting_hr": 55, "sleep_resp": 14, "sleep_min": 408, "need_min": 480} | today
    return rows


def test_usual_night_scores_about_50():
    assert 40 <= recovery(nights(), DAY).score <= 60


@pytest.mark.parametrize("change,direction", [
    ({"hrv": 42}, -1), ({"hrv": 60}, 1), ({"resting_hr": 60}, -1), ({"resting_hr": 51}, 1),
    ({"sleep_min": 300}, -1), ({"sleep_min": 480}, 1), ({"sleep_resp": 15.5}, -1)])
def test_each_part_moves_the_score(change, direction):
    assert (recovery(nights(**change), DAY).score - recovery(nights(), DAY).score) * direction > 3


def test_recovery_has_limits():
    assert recovery(nights(hrv=5, resting_hr=90, sleep_min=30, sleep_resp=25), DAY).score == 1
    assert recovery(nights(hrv=200, resting_hr=30, sleep_min=700), DAY).score == 99


def test_recovery_needs_hrv_and_two_weeks():
    assert recovery(nights(hrv=None), DAY) is None
    short = {d: r for d, r in nights().items() if d >= (DAY - timedelta(days=13)).isoformat()}
    assert recovery(short, DAY) is None
    assert recovery({}, DAY) is None


def test_missing_parts_are_left_out_not_guessed():
    result = recovery(nights(resting_hr=None, sleep_resp=None), DAY)
    assert [p.key for p in result.parts] == ["hrv", "sleep"]


def test_target_follows_recovery_but_not_beyond_own_level():
    assert target_strain(80, []) == (14, 18) and target_strain(50, []) == (10, 14) and target_strain(20, []) == (0, 10)
    low, high = target_strain(80, [5.0] * 28)
    assert high == 6.5 and low < high
    assert "不超过" in advice(20, (0, 10)) and "14–18" in advice(80, (14, 18))


def test_low_score_with_normal_parts_is_explained(store):
    rows = nights(hrv=46, resting_hr=57, sleep_resp=14.6, sleep_min=390)
    with store.conn:
        for day, row in rows.items():
            store.conn.execute("INSERT INTO hrv (day, hrv) VALUES (?,?)", (day, row["hrv"]))
            store.conn.execute("INSERT INTO daily (day, resting_hr, bb_max) VALUES (?,?,80)", (day, row["resting_hr"]))
            store.conn.execute("INSERT INTO sleep (day, sleep_min, need_min, sleep_resp) VALUES (?,?,?,?)",
                               (day, row["sleep_min"], row["need_min"], row["sleep_resp"]))
    brief = morning_brief(store, DAY)
    assert "恢复不足" in brief.headline and "几项同时偏差" in brief.lines[-1]


# ---- 睡眠 ----
def night(day=DAY, start=(23, 0), end=(7, 0), **more):
    evening = day - timedelta(days=1) if start[0] >= 12 else day
    begin, stop = ts(evening, *start), ts(day, *end)
    return {"start_ts": begin, "end_ts": stop, "sleep_min": (stop - begin) / 60, "awake_min": 0, "need_base": 480, "need_min": 480} | more


def week(build):
    return {(DAY - timedelta(days=i)).isoformat(): build(i, DAY - timedelta(days=i)) for i in range(8)}


def test_regularity_by_hand():
    assert sleep.regularity(week(lambda i, d: night(d)), DAY) == pytest.approx(100)
    # 隔天早晚各挪 1 小时：每 24 小时有 2 小时不一致。
    shifted = week(lambda i, d: night(d, (0, 0), (8, 0)) if i % 2 else night(d))
    assert sleep.regularity(shifted, DAY) == pytest.approx(200 * 22 / 24 - 100)
    assert sleep.regularity({DAY.isoformat(): night()}, DAY) is None


def test_debt_adds_up_and_naps_count():
    rows = week(lambda i, d: night(d, end=(6, 0)))
    assert sleep.debt(rows, DAY) == pytest.approx(7 * 60)
    assert sleep.debt(week(lambda i, d: night(d, end=(6, 0), nap_min=60)), DAY) == 0
    assert sleep.debt(week(lambda i, d: night(d, end=(9, 0))), DAY) == 0
    assert sleep.debt(dict(list(rows.items())[:4]), DAY) is None


def test_grades_follow_garmin():
    assert [sleep.grade(s)[0] for s in (100, 90, 89, 80, 79, 60, 59)] == ["优秀", "优秀", "良好", "良好", "一般", "一般", "较差"]


def test_feedback_is_translated_or_hidden():
    assert sleep.feedback({"sleepScoreFeedback": "NEGATIVE_LONG_BUT_LIGHT"}) == "睡得久，但睡得浅"
    assert sleep.feedback({"sleepScoreFeedback": "POSITIVE_DEEP"}) == "睡得深"
    assert sleep.feedback({"sleepScoreFeedback": "SOMETHING_NEW"}) == sleep.feedback(None) == ""


def test_bed_window_wraps_midnight():
    assert sleep.bed_window({"bed_start": 1425, "bed_end": 1455}) == "23:45–00:15"
    assert sleep.bed_window({}) == ""


def test_night_review():
    rows = week(lambda i, d: night(d, (1, 0), (6, 30), awake_min=45))
    found = sleep.review(rows, DAY, [activity(DAY - timedelta(days=1), 22, (0, 0, 0, 60, 0))])
    assert found[0].tone == "warn" and "不到成人建议的 7 小时" in found[0].text
    assert any("少睡约" in f.text for f in found) and any("2.0 小时后就睡了" in f.text for f in found)
    assert sleep.review({}, DAY, []) == []
    good = sleep.review(week(lambda i, d: night(d, awake_min=10)), DAY, [])
    assert {f.tone for f in good} == {"good"}


# ---- 习惯 ----
def diary(effect, seed=3, days=80):
    rng, rows, tags = random.Random(seed), {}, {}
    for i in range(days, -1, -1):
        day = DAY - timedelta(days=i)
        drank = rng.random() < 0.3
        tags[day.isoformat()] = {"alcohol": int(drank), "read": int(rng.random() < 0.5)}
        rows[(day + timedelta(days=1)).isoformat()] = {
            "hrv": 50 * math.exp(rng.gauss(0, 0.08) + (effect if drank else 0)), "resting_hr": 55 + rng.gauss(0, 1) - 10 * (effect if drank else 0)}
    return rows, tags


def test_planted_habit_effect_is_found():
    found = {i.tag: i for i in habits.impacts(*diary(-0.2))}
    assert found["alcohol"].clear and -26 < found["alcohol"].hrv < -11 and found["alcohol"].pulse > 1
    assert not found["read"].clear


def test_no_effect_is_rarely_called_clear():
    false = sum(i.clear for seed in range(20) for i in habits.impacts(*diary(0, seed)))
    assert false <= 4  # 20 份日志、每份两个习惯；按 5% 的整体错误率，平均只有 1 次


def test_rare_habits_are_not_compared():
    rows, tags = diary(-0.2)
    for i, entry in enumerate(tags.values()):
        entry["alcohol"] = int(i < 3)
    assert "alcohol" not in {i.tag for i in habits.impacts(rows, tags)}
    assert habits.impacts({}, {}) == []


def test_automatic_tags_wait_for_the_night(store, demo):
    sync(store, demo, NOW.date())
    rows = store.days(DAY - timedelta(days=60), DAY)
    assert habits.automatic(rows, [], DAY) == {}
    assert set(habits.automatic(rows, [], DAY - timedelta(days=1))) <= set(habits.NAMES)


def test_every_basis_exists():
    import pathlib
    import re

    source = "".join(p.read_text(encoding="utf-8") for p in pathlib.Path(sleep.__file__).parent.rglob("*.py"))
    names = re.findall(r'Finding\([^\n]*?, "([^"]{2,12})"(?:, True)?\)', source)
    names = {n for n in names if not n.endswith("。")}  # 没写依据的评价，匹配到的是正文
    assert len(names) > 12 and names <= set(SOURCES)
