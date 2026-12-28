"""运动评价、原始文件解析、数据库升级。"""

import sqlite3
from datetime import datetime, timedelta

import pytest
from conftest import NOW
from test_scores import DAY, ZONES, activity

from garmin_monitor import load, parse, track, workouts
from garmin_monitor.db import Store
from garmin_monitor.facts import gather
from garmin_monitor.sync import sync


def run(days_ago, km=5.0, speed=3.0, hr=140, **more):
    return activity(DAY - timedelta(days=days_ago), minutes=(5, 10, 10, 0, 0), distance=km * 1000, speed=speed, avg_hr=hr) | {
        "seconds": km * 1000 / speed} | more


def texts(item, history, rows=None, **more):
    return [f.text for f in workouts.review(item, history, rows or {}, **more).findings]


RESTING = {(DAY - timedelta(days=i)).isoformat(): {"resting_hr": 55} for i in range(130)}


def test_formats():
    assert workouts.pace(1000 / 300) == "5:00" and workouts.pace(1000 / 299.6) == "5:00"
    assert workouts.duration(59.7) == "1:00" and workouts.duration(3661) == "1:01:01"
    assert workouts.speed_text({"type": "road_biking", "speed": 10}) == ("36.0 公里/时", "平均速度")
    assert workouts.speed_text({"type": "cycling", "speed": 5, "distance": 6000, "moving": 1000}) == ("21.6 公里/时", "移动速度")
    assert workouts.speed_text({"type": "lap_swimming", "speed": 1}) == ("1:40 /100 米", "平均配速")
    assert workouts.speed_text({"type": "yoga"}) == ("", "")


@pytest.mark.parametrize("kind,name", [
    ("treadmill_running", "跑步机"), ("trail_running", "越野跑"), ("track_running", "跑步"), ("indoor_cycling", "室内骑行"),
    ("mountain_biking", "骑行"), ("open_water_swimming", "游泳"), ("strength_training", "力量训练"), ("fly_fishing", "其他运动")])
def test_families(kind, name):
    assert workouts.family(kind)[1] == name


def test_intensity():
    assert workouts.intensity([10, 40, 5, 0, 0])[0] == "轻松"
    assert workouts.intensity([5, 10, 30, 5, 0])[0] == "中等强度"
    name, shares = workouts.intensity([5, 5, 10, 15, 5])
    assert name == "高强度" and shares == [0.25, 0.25, 0.5]


@pytest.mark.parametrize("km,risk", [(10.9, None), (11.5, "1.64"), (15, "1.52"), (21, "2.28")])
def test_long_run_warning_uses_longest_in_30_days(km, risk):
    history = [run(5, 8), run(20, 10), run(45, 30), activity(DAY - timedelta(days=3), kind="cycling", distance=80_000)]
    found = [t for t in texts(run(0, km), history) if "受伤率" in t]
    assert (risk in found[0]) if risk else not found


def test_best_times():
    history = [run(i, best_5000=1500 + i) for i in range(1, 6)]
    assert any("近一年最快的 5 公里：24:40，快了 21 秒" in t for t in texts(run(0, best_5000=1480), history))
    assert any("第 2 快" in t for t in texts(run(0, best_5000=1501.5), history))
    assert not any("近一年" in t for t in texts(run(0, best_5000=1600), history) + texts(run(0, best_5000=1), history[:2]))


def test_running_economy_against_own_past():
    history = [run(i, speed=3 + 0.02 * (i % 3)) for i in range(2, 40, 4)]
    assert any("平时差不多" in t for t in texts(run(0), history, RESTING))
    assert any("平时快 1" in t for t in texts(run(0, speed=3.4), history, RESTING))
    assert any("平时慢" in t for t in texts(run(0, hr=155), history, RESTING))
    assert not any("同样心率" in t for t in texts(run(0), history[:3], RESTING) + texts(run(0), history))


HOME, OFFICE = (52.0, 13.0), (52.05, 13.05)


def ride(days_ago, minutes=22, hr=130, start=HOME, end=OFFICE, km=7.5, **more):
    return activity(DAY - timedelta(days=days_ago), 9, (0, minutes, 0, 0, 0), "cycling", distance=km * 1000, moving=minutes * 60,
                    avg_hr=hr, start_lat=start[0], start_lon=start[1], end_lat=end[0], end_lon=end[1]) | more


def test_same_route_needs_both_ends_and_length():
    near = (HOME[0] + 0.002, HOME[1])  # 约 220 米
    assert workouts.same_route(ride(0), ride(1, start=near))
    for other in (ride(1, start=OFFICE, end=HOME), ride(1, start=(HOME[0] + 0.004, HOME[1])), ride(1, km=9), ride(1) | {"type": "running"},
                  ride(1) | {"end_lat": None}):
        assert not workouts.same_route(ride(0), other)


def test_commute_is_compared_with_the_same_route():
    history = [ride(i, 22 + i % 3) for i in range(12, 0, -1)] + [ride(20 + i, 10, start=OFFICE, end=HOME) for i in range(6)]
    found = workouts.review(ride(0, 21), history, RESTING).findings
    assert found[0].tone == "good" and "第 13 次：移动速度 21.4 公里/时，平时 19.6 公里/时，是最快的一次（移动 21:00）" in found[0].text
    slow = texts(ride(0, 23, hr=165), history, RESTING)
    assert any("比 33% 的次数快" in t for t in slow) and any("同样心率下比平时慢" in t for t in slow)
    assert not any("这条路线" in t for t in texts(ride(0), history[:4], RESTING))


def test_route_numbers_only_go_up():
    # 0.91 倍和 1.09 倍彼此相差超过一成：和"某一次"比的话，编号会忽大忽小。
    rides = [ride(40 - i, km=7.5 * (1, 0.91, 1.09)[i % 3]) for i in range(40)]
    assert not workouts.same_route(rides[1], rides[2])
    earlier = {a["id"]: workouts.route_of(a, rides[:i]) for i, a in enumerate(rides)}
    for past in earlier.values():
        assert [len(earlier[a["id"]]) for a in past] == list(range(len(past))), "同一条路线每次加一，不跳也不退"
    assert max(map(len, earlier.values())) >= 25


def test_misread_heart_rate_is_called_out():
    history = [ride(i, 22 + i % 3, hr=130 + i % 4) for i in range(12, 0, -1)]
    found = texts(ride(0, 23, hr=80), history, RESTING)
    assert any("没测准" in t for t in found) and not any("同样心率" in t for t in found)
    rested = texts(ride(0, 23, hr=80, seconds=3 * 3600), history, RESTING)  # 中途停了很久，心率低是正常的
    assert not any("没测准" in t or "同样心率" in t for t in rested)


def test_impossible_moving_time_is_ignored():
    odd = ride(0, 14, max_speed=9.0)  # 平均 8.9 米/秒，最高才 9.0
    assert workouts.moving(odd) is None and not any("这条路线" in t for t in texts(odd, [ride(i) for i in range(12, 0, -1)]))
    assert workouts.moving(ride(0, 22, max_speed=9.0)) == 22 * 60


def test_longest_ride():
    history = [ride(i, km=k) for i, k in enumerate((5, 6, 7, 8, 40), 1)]
    assert "近一年最长的骑行：50.0 公里。" in texts(ride(0, km=50), history)
    assert "近一年第 2 长的骑行：20.0 公里。" in texts(ride(0, km=20), history)
    assert not any("长的骑行" in t for t in texts(ride(0, km=5.5), history))


def test_swim_is_compared_in_the_same_pool():
    def swim(days_ago, speed, pool=5000):
        return activity(DAY - timedelta(days=days_ago), kind="lap_swimming", minutes=(0, 20, 0, 0, 0), speed=speed, pool=pool, swolf=60)
    history = [swim(i, 0.8) for i in (1, 2, 3)] + [swim(4, 2.0, 2500)]
    assert any("配速 1:40 /100 米，同样长度的泳池平时 2:05；SWOLF 60" in t for t in texts(swim(0, 1.0), history))
    assert not any("SWOLF" in t for t in texts(swim(0, 1.0, 2500), history))


def test_overlapping_records_count_once():
    start = activity(minutes=(0, 0, 0, 0, 0))["start_ts"]
    real = activity(minutes=(0, 60, 0, 0, 0), avg_hr=130) | {"id": "real"}
    copied = real | {"id": "copy", "avg_hr": None, "seconds": 9000, "start_ts": start - 60}
    later = real | {"id": "later", "start_ts": start + 3500}  # 只重叠 100 秒
    assert [a["id"] for a in workouts.unique([copied, real, later])] == ["real", "later"]


def test_hard_day_after_poor_recovery():
    hard = activity(minutes=(0, 5, 10, 30, 5))
    assert any("恢复分只有 20" in t for t in texts(hard, [], scores={DAY: 20}))
    assert not any("恢复分只有" in t for t in texts(hard, [], scores={DAY: 60}) + texts(run(0), [], scores={DAY: 20}))


def test_without_heart_rate_nothing_is_invented():
    review = workouts.review(activity(minutes=(0,) * 5), [], {})
    assert review.effort is None and review.strain is None and "没有心率" in review.findings[0].text


def test_week_totals():
    monday = DAY - timedelta(days=DAY.weekday())
    items = [activity(monday, minutes=(0, 0, 10, 0, 0), distance=5000), activity(monday - timedelta(days=1), minutes=(0, 0, 50, 0, 0)),
             activity(monday + timedelta(days=2), kind="strength_training", minutes=(10, 0, 0, 0, 0)), activity(monday - timedelta(days=30))]
    rows = {(monday + timedelta(days=i)).isoformat(): {"intensity_min": 30} for i in range(-3, 7)}
    week = workouts.week(DAY, items, rows)
    assert (week.count, week.effort, week.usual, week.active, week.strength_days) == (2, 40, 50, 210, 1)
    assert week.distances == {"跑步": 5000}
    tones = [f.tone for f in workouts.week_findings(week, DAY)]
    assert tones == ["good", "warn", "info"]
    assert [f.tone for f in workouts.week_findings(week, monday)][1] == "info", "本周没过完，不警告"


def test_max_heart_rate_setting_is_checked():
    over = [run(i, max_hr=196) for i in (3, 9)]
    assert "最高 196" in workouts.zone_check(ZONES, over).text
    assert workouts.zone_check(ZONES, over[:1]) is None and workouts.zone_check(ZONES, [run(1, max_hr=191)] * 5) is None
    assert "推算" in workouts.zone_check(load.pick_zones(None, []), []).text


# ---- 原始文件 ----
def samples(minutes, speed=lambda m: 3.0, heart=lambda m: 140, start=0, step=5):
    found, metres = [], 0.0
    for second in range(start, minutes * 60 + 1, step):
        found.append((float(second), heart(second / 60), metres, 10.0, None))
        metres += speed(second / 60) * step
    return found


def test_each_sport_is_checked_against_its_own_maximum():
    rides = [run(i, max_hr=189) | {"type": "cycling"} for i in range(3)]
    own = load.Zones((90, 108, 126, 144, 162), 180, 55)
    found = workouts.zone_checks(lambda kind: own if workouts.sport(kind) == "CYCLING" else ZONES, [*rides, run(5, max_hr=189)])
    assert [f.text[:16] for f in found] == ["手表里骑行的最大心率设的是 180"[:16]] and "3 次骑行" in found[0].text
    assert workouts.sport("lap_swimming") == "SWIMMING" and workouts.sport("trail_running") == "RUNNING" and workouts.sport("hiking") == "DEFAULT"


def test_splits_by_hand():
    result = track.summarize(samples(20))
    assert [s["meters"] for s in result["splits"]] == [1000, 1000, 1000, 600]
    assert all(s["seconds"] == pytest.approx(s["meters"] / 3, abs=0.2) and s["hr"] == 140 for s in result["splits"])


def test_drift_by_hand():
    # 去掉 10 分钟热身后，前 20 分钟 140、后 20 分钟 147：同样速度下少 1-140/147。
    result = track.summarize(samples(50, heart=lambda m: 140 if m < 30 else 147))
    assert result["drift"] == pytest.approx(100 * (1 - 140 / 147), abs=0.15)
    assert track.summarize(samples(30))["drift"] is None
    assert "功率" in track.summarize(samples(50), wheels=True)["drift_why"]
    uneven = track.summarize(samples(60, speed=lambda m: 4.5 if int(m) % 4 < 2 else 2.0))
    assert uneven["drift"] is None and "匀速" in uneven["drift_why"]


def test_long_rides_get_longer_splits():
    assert track.summarize(samples(40, speed=lambda m: 6), wheels=True)["step"] == 1000
    assert track.summarize(samples(90, speed=lambda m: 6), wheels=True)["step"] == 5000


def test_missing_channels_stay_empty():
    bare = [(t, None, None, None, None) for t in map(float, range(0, 3600, 5))]
    result = track.summarize(bare)
    assert result["splits"] == [] and result["drift"] is None
    assert track.summarize([])["chart"] == []


@pytest.mark.parametrize("file", [b"", b"hello", b"PK\x03\x04broken", b"\x0e\x10" + bytes(40)])
def test_broken_file(file):
    with pytest.raises(track.BadFile):
        track.read(file)


def test_real_fit_file_round_trip(demo):
    items = demo.fetch("activities", DAY - timedelta(days=60), DAY)
    item = next(i for i in items if i.get("distance"))
    found = track.read(demo.fetch("track", str(item["activityId"]), None))
    assert found[-1][2] == pytest.approx(item["distance"], rel=0.01)
    assert found[-1][0] == pytest.approx(item["duration"], abs=6)
    assert len(track.summarize(found)["chart"]) <= track.CHART_POINTS + 1


def test_pause_is_removed():
    from garmin_fit_sdk import Encoder, Profile

    encoder, number, start = Encoder(), Profile["mesg_num"], datetime(2026, 12, 1, 10).astimezone()
    encoder.on_mesg(number["FILE_ID"], {"type": "activity", "manufacturer": "development", "product": 0, "time_created": start, "serial_number": 1})
    for second in (0, 5, 10, 610, 615):  # 中间停了 10 分钟
        encoder.on_mesg(number["RECORD"], {"timestamp": start + timedelta(seconds=second), "heart_rate": 120})
    assert [s[0] for s in track.read(encoder.close())] == [0, 5, 10, 10, 15]


# ---- 解析与升级 ----
def test_times_abroad_use_the_local_clock():
    abroad = parse.activity_row({"activityId": 1, "startTimeGMT": "2026-09-01 02:00:00", "startTimeLocal": "2026-09-01 10:00:00"})
    assert abroad["tz"] == 480 and f"{workouts.started(abroad):%m-%d %H:%M}" == "09-01 10:00"
    utc = 1_788_220_800_000  # 2026-09-01 00:00 UTC
    night = parse.sleep_row({"sleepTimeSeconds": 28800, "sleepStartTimestampGMT": utc, "sleepStartTimestampLocal": utc + 8 * 3_600_000,
                             "sleepEndTimestampGMT": utc + 28_800_000})
    assert night["tz"] == 480 and parse.local_time(night["start_ts"], night["tz"]).hour == 8
    assert parse.sleep_row({"sleepTimeSeconds": 1})["tz"] is None


def test_activity_row_tolerates_missing_fields():
    assert parse.activity_row({}) is None and parse.activity_row(None) is None
    row = parse.activity_row({"activityId": 7, "startTimeGMT": "2026-12-01 10:00:00", "startTimeLocal": "2026-12-01 18:00:00"})
    assert row["id"] == "7" and row["day"] == "2026-12-01" and row["distance"] is None and row["type"] == "other"
    assert parse.heart_zones([{"sport": "DEFAULT", **{f"zone{i}Floor": 100 for i in range(1, 6)}}]) == {}
    assert parse.heart_zones(None) == {} and parse.fitness_age(None) is None


def test_old_database_is_upgraded_in_place(tmp_path, demo):
    path = tmp_path / "old.db"
    with Store(path) as store:
        sync(store, demo, NOW.date())
        expected = store.days(DAY - timedelta(days=30), DAY)
        recorded = store.activities(DAY - timedelta(days=90), DAY)
        store.save_tags(DAY, {"alcohol": 1})
    raw = sqlite3.connect(path)
    for table, keep in (("daily", "day, steps, resting_hr"), ("sleep", "day, sleep_min, sleep_score")):
        raw.executescript(f"CREATE TABLE old AS SELECT {keep} FROM {table}; DROP TABLE {table}; ALTER TABLE old RENAME TO {table};")
    for column in ("start_lat", "start_lon", "end_lat", "end_lon", "swolf", "pool", "max_speed", "tz"):  # 上一版的运动表没有这些列
        raw.execute(f"ALTER TABLE activities DROP COLUMN {column}")
    raw.commit()
    raw.close()
    with Store(path) as store:
        assert store.days(DAY - timedelta(days=30), DAY) == expected
        assert recorded and store.activities(DAY - timedelta(days=90), DAY) == recorded
        assert store.tags(DAY, DAY) == {DAY.isoformat(): {"alcohol": 1}}


def test_gather_on_demo_and_empty_data(store, demo):
    empty = gather(store, DAY)
    assert empty.scores == {} and empty.strains == {} and empty.zones.guessed
    for _ in range(4):
        sync(store, demo, DAY)
    facts = gather(store, DAY)
    assert not facts.zones.guessed and len(facts.curve) > 300 and len(facts.recent_strains(DAY)) >= 20
    assert all(1 <= r.score <= 99 for r in facts.scores.values()) and all(0 <= s <= 21 for s in facts.strains.values())
    busy = {a["day"] for a in facts.activities}
    trained = [s for d, s in facts.strains.items() if d.isoformat() in busy]
    idle = [s for d, s in facts.strains.items() if d.isoformat() not in busy]
    assert sum(trained) / len(trained) > sum(idle) / len(idle) + 5
