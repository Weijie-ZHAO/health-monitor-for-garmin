import math
import random
from datetime import date, datetime, timedelta

import pytest

from garmin_monitor import insight, workouts

TODAY = date(2026, 12, 27)
START = datetime(2026, 1, 1).timestamp()


def ride(i, hr, speed=20.0, km=7.5, lat=10.0, stops=0):
    """第 i 天的一次骑行，speed 是公里/时。"""
    day = date(2026, 1, 1) + timedelta(days=i)
    seconds = km / speed * 3600
    return {"id": f"{i}-{lat}", "day": day.isoformat(), "start_ts": START + 86400 * i, "type": "cycling", "distance": km * 1000, "moving": seconds,
            "seconds": seconds + stops, "elapsed": seconds + stops, "avg_hr": hr, "max_speed": None,
            "start_lat": lat, "start_lon": 20.0, "end_lat": lat + 0.05, "end_lon": 20.0}


def rides(monthly, noise=5.0, seed=1, days=range(0, 360, 2)):
    """两条路线，心率 = 路线水平 + 2 × 速度差 + 每 30 天的变化 + 噪声。"""
    rng = random.Random(seed)
    found = []
    for i in days:
        speed, there = rng.gauss(20, 1.5), i % 4 == 0
        found.append(ride(i, (145 if there else 128) + 2 * (speed - 20) + monthly * i / 30 + rng.gauss(0, noise), speed, lat=10.0 if there else 30.0))
    return found


def test_trend_recovers_a_known_slope():
    found = insight.trend(rides(-0.8), TODAY)
    assert found.kind == "bike" and found.routes == 2
    assert found.whole.low < -0.8 < found.whole.high and found.whole.sure
    assert found.cost == pytest.approx(2, abs=0.6)
    assert found.months[0][1] - found.months[-1][1] == pytest.approx(0.8 * 11, abs=4)


def test_improvement_that_stopped_is_split_in_two():
    """前半年进步、后半年持平：只给全年平均会误以为还在进步。"""
    items = [a | {"avg_hr": a["avg_hr"] - 3 * min(i, 90) * 2 / 30} for i, a in enumerate(rides(0, noise=3))]
    found = insight.trend(items, TODAY)
    assert found.split == date(2026, 7, 1)
    assert found.early.low < -3 < found.early.high and found.early.sure and not found.late.sure
    assert found.whole.sure and found.whole.value > -2.5


def test_no_trend_is_rarely_called_a_trend():
    sure = sum(insight.trend(rides(0, seed=s), TODAY).whole.sure for s in range(12))
    assert sure <= 3  # 95% 区间，12 次里碰巧一两次是正常的


def test_misread_and_interrupted_rides_do_not_count():
    items = rides(0)
    broken = [ride(361, 80), ride(363, 90, stops=3600)]
    assert len(insight.trend(items + broken, TODAY).points) == len(insight.trend(items, TODAY).points)


def test_trend_needs_enough_rides_and_weeks():
    assert insight.trend([], TODAY) is None
    assert insight.trend(rides(0, days=range(0, 40, 4)), TODAY) is None
    assert insight.trend(rides(0, days=range(0, 40)), TODAY) is None  # 次数够，但不到 8 周


def test_routes_and_route_of_agree():
    items = rides(0)
    groups = workouts.routes(items, "bike")
    assert sorted(len(members) for _, members in groups) == [90, 90]
    assert workouts.route_of(ride(365, 130, lat=10.0), items) == next(m for home, m in groups if home["start_lat"] == 10.0)


def night(day, start, minutes, tz=None):
    """start 是相对当天零点的分钟数。"""
    began = datetime.combine(day, datetime.min.time()) + timedelta(minutes=start)
    return {"start_ts": began.timestamp(), "end_ts": (began + timedelta(minutes=minutes)).timestamp(), "tz": tz, "sleep_min": minutes - 20}


def test_shift_compares_work_nights_with_free_nights():
    rows = {}
    for i in range(60):
        day = TODAY - timedelta(days=i)
        rows[day.isoformat()] = night(day, 60 if day.weekday() >= 5 else -10, 480 if day.weekday() >= 5 else 430)
    found = insight.nights(rows, TODAY, 90, [0, 1, 2, 3, 4])
    gap = insight.shift(found)
    assert len(found) == 60 and (gap.work, gap.free) == (205, 300) and gap.gap == 95
    assert insight.clock(gap.work) == "3:25" and insight.clock(-30) == "23:30"
    assert insight.shift(found[:9]) is None
    # 周日到周四上班的人，休息日不一样。
    assert {n.day.weekday() for n in insight.nights(rows, TODAY, 90, [6, 0, 1, 2, 3]) if n.free} == {4, 5}


def test_stress_share_leaves_sleep_out():
    row = {"stress_rest": 500, "stress_low": 300, "stress_medium": 200, "stress_high": 80, "sleep_min": 400}
    assert insight.tense_share(row) == pytest.approx(100 * 280 / 680)
    # 多睡两小时，白天一样紧张：比例不能因此变低。
    longer = row | {"stress_rest": 620, "sleep_min": 520}
    assert insight.tense_share(longer) == insight.tense_share(row)
    assert insight.tense_share(row | {"stress_high": None}) is None
    assert insight.tense_share(row | {"stress_rest": 300}) == pytest.approx(100 * 280 / 480)
    assert insight.tense_share({"stress_rest": 100, "stress_low": 100, "stress_medium": 100, "stress_high": 50, "sleep_min": 300}) is None


def fake(days=200, effect=0.0, seed=3, season=0.0):
    """各项互不相关的数据；effect 让前一天的压力拉低睡眠评分，season 让两者一起随季节变化。"""
    rng, data = random.Random(seed), {name: {} for name in ("score", "hrv", "steps", "sitting", "sleep", "tense", "bed", "effort", "route")}
    for i in range(days):
        day = date(2026, 1, 1) + timedelta(days=i)
        wave = season * math.sin(i / 200 * 2 * math.pi)
        for name in data:
            data[name][day] = rng.gauss(0, 1) + (wave if name in ("score", "tense") else 0)
        data["score"][day] += effect * data["tense"].get(day - timedelta(days=1), 0)
    return data


def test_real_relation_is_found_and_ranked_first():
    found, short = insight.relations(fake(effect=-0.8))
    assert (found[0].pair.x, found[0].pair.y, found[0].level) == ("tense", "score", "clear") and found[0].r < -0.4
    assert not short and len(found) == len(insight.PAIRS)
    low, _, high = (middle for *_, middle in found[0].groups)
    assert low > high


def test_unrelated_and_seasonal_data_are_not_called_reliable():
    wrong = sum(f.level == "clear" for seed in range(6) for f in insight.relations(fake(seed=seed, season=1.5))[0])
    assert wrong == 0


def test_shared_weekly_rhythm_is_not_a_relation():
    """工作日睡得少又骑车通勤、周末相反：两项一起变，但不是互相影响。"""
    data = fake(300)
    for day in data["sleep"]:
        off = day.weekday() >= 5
        data["sleep"][day] += 3 * off
        data["effort"][day] -= 3 * off
    raw = insight.correlation(list(data["sleep"].values()), list(data["effort"].values()))
    found = next(f for f in insight.relations(data)[0] if (f.pair.x, f.pair.y) == ("sleep", "effort"))
    assert raw < -0.4 and abs(found.r) < 0.12 and found.level != "clear"


def test_relation_that_faded_is_only_a_hint():
    data = fake(300)
    for i, day in enumerate(sorted(data["hrv"])):
        before = data["effort"].get(day - timedelta(days=1), 0)
        data["hrv"][day] += (-1.2 if i < 200 else 0.5) * before
    found = next(f for f in insight.relations(data)[0] if (f.pair.x, f.pair.y) == ("effort", "hrv"))
    assert found.chance < insight.SURE and found.level == "hint"
    assert [r < 0 for *_, r in found.parts] == [True, True, False]


def test_points_are_differences_from_usual():
    data = fake(200, effect=-0.8)
    found = insight.relations(data)[0][0]
    shifted = {name: {d: v + 500 for d, v in values.items()} for name, values in data.items()}
    again = insight.relations(shifted)[0][0]
    assert again.pair == found.pair and [round(x, 6) for _, x, _ in again.points] == [round(x, 6) for _, x, _ in found.points]
    assert abs(sum(y for *_, y in found.points)) / len(found.points) < 0.1


def test_short_history_is_not_judged():
    found, short = insight.relations(fake(days=40))
    assert not found and len(short) == len(insight.PAIRS)


def test_days_abroad_and_today_are_left_out():
    rows = {}
    for i in range(30):
        day = TODAY - timedelta(days=i)
        rows[day.isoformat()] = night(day, -10, 430, tz=480 if 10 <= i < 15 else 60) | {"sleep_score": 80}
    found = insight.series(rows, [], None, TODAY)["score"]
    assert len(found) == 24 and TODAY not in found and TODAY - timedelta(days=12) not in found


def test_ties_share_a_rank():
    assert insight.correlation([1, 1, 2, 3], [5, 5, 6, 9]) == pytest.approx(1)
    assert insight.correlation([1, 1, 1], [1, 2, 3]) == 0
