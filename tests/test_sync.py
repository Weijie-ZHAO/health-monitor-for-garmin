from datetime import date, timedelta

import pytest
from conftest import HISTORY, NOW

from garmin_monitor import parse
from garmin_monitor.sources import AuthError, DemoSource, RateLimited, SourceError
from garmin_monitor.sync import missing_days, sync

TODAY = NOW.date()


class Recorder:
    """记录请求，并可以让指定接口出错或返回空。"""

    throttle = 0.0

    def __init__(self, inner, fail=None, empty_after=None):
        self.inner, self.fail, self.empty_after, self.calls = inner, fail or {}, empty_after, []

    def fetch(self, endpoint, start, end):
        self.calls.append((endpoint, start, end))
        if endpoint in self.fail:
            raise self.fail[endpoint]
        if self.empty_after and endpoint != "track" and end > self.empty_after:
            end = self.empty_after
            if start > end:
                return None
        return self.inner.fetch(endpoint, start, end)


def test_first_sync_fills_history_within_documented_limits(store, demo):
    source = Recorder(demo)
    assert sync(store, source, TODAY).ok
    limits = {"daily": 366, "sleep": 31, "hrv": 31, "body_battery": 31, "heart_rate": 1, "hrv_night": 1, "detail": 1,
              "activities": 366, "fitness": 31, "zones": 1, "fitness_age": 1}
    for endpoint, start, end in source.calls:
        if endpoint == "track":
            continue
        assert 1 <= (end - start).days + 1 <= limits[endpoint]
    rows = store.days(TODAY - timedelta(days=HISTORY), TODAY)
    # 119 天：回填 120 天，有 3 天没戴手表，不应该留下全是 0 的假数据。
    assert len(rows) == HISTORY - 3
    assert (TODAY - timedelta(days=11)).isoformat() not in rows
    assert len(store.samples("heart_rate", TODAY - timedelta(days=1))) > 600


def test_ranges_leave_no_gap_or_overlap(store, demo):
    source = Recorder(demo)
    sync(store, source, TODAY)
    chunks = [(s, e) for name, s, e in source.calls if name == "sleep"]
    assert chunks[0][0] == TODAY - timedelta(days=HISTORY - 1)
    assert chunks[-1][1] == TODAY
    for (_, end), (start, _) in zip(chunks, chunks[1:]):
        assert start == end + timedelta(days=1)


def test_second_sync_is_small_and_changes_nothing(store, demo):
    for _ in range(4):  # 心率和运动文件分几次补齐
        sync(store, demo, TODAY)
    before = store.days(TODAY - timedelta(days=200), TODAY)
    source = Recorder(demo)
    sync(store, source, TODAY)
    assert sorted({name for name, *_ in source.calls}) == ["activities", "body_battery", "daily", "detail", "fitness", "heart_rate", "hrv",
                                                             "hrv_night", "sleep"]
    assert len(source.calls) <= 12
    assert store.days(TODAY - timedelta(days=200), TODAY) == before


def test_watch_offline_for_days_is_backfilled_later(store, demo):
    gap_start = TODAY - timedelta(days=6)
    offline = Recorder(demo, empty_after=gap_start)
    for offset in range(6, -1, -1):  # 每天都同步，但手表没有上传
        sync(store, offline, TODAY - timedelta(days=offset))
    assert (TODAY - timedelta(days=3)).isoformat() not in store.days(gap_start, TODAY)
    sync(store, demo, TODAY)
    rows = store.days(gap_start, TODAY)
    assert len(rows) == 7 and all(r.get("sleep_min") for r in rows.values())
    assert store.samples("heart_rate", TODAY - timedelta(days=3))


def test_empty_response_keeps_existing_data(store, demo):
    sync(store, demo, TODAY)
    before = store.samples("heart_rate", TODAY)
    store.save_day("heart_rate", TODAY.isoformat(), None, 0, samples=("heart_rate", []))
    store.save_day("sleep", TODAY.isoformat(), {}, 0, table="sleep", row={})
    assert store.samples("heart_rate", TODAY) == before
    assert store.days(TODAY, TODAY)[TODAY.isoformat()]["sleep_min"]


def test_one_failing_endpoint_does_not_block_others(store, demo):
    result = sync(store, Recorder(demo, fail={"hrv": SourceError("佳明返回错误 500")}), TODAY)
    assert set(result.errors) == {"hrv"} and "HRV" in result.message()
    assert store.days(TODAY, TODAY)[TODAY.isoformat()]["sleep_min"]
    assert store.get_state("last_sync") is None
    # 下次要从头补 HRV，而不是跳过。
    source = Recorder(demo)
    assert sync(store, source, TODAY).ok
    first = min(s for name, s, _ in source.calls if name == "hrv")
    assert first == TODAY - timedelta(days=HISTORY - 1)


def test_rate_limit_backs_off_and_recovers(store, demo):
    limited = Recorder(demo, fail={"sleep": RateLimited("429")})
    time = [1000.0]
    waits = []
    for _ in range(6):
        result = sync(store, limited, TODAY, now=lambda: time[0])
        waits.append(result.blocked_until - time[0])
        calls = len(limited.calls)
        sync(store, limited, TODAY, now=lambda: time[0] + 1)
        assert len(limited.calls) == calls, "限流期间不应该再发请求"
        time[0] = result.blocked_until + 1
    assert waits == [900, 1800, 3600, 7200, 14400, 14400]
    assert sync(store, demo, TODAY, now=lambda: time[0]).ok
    assert store.get_state("backoff") is None


def test_auth_failure_stops_immediately(store, demo):
    source = Recorder(demo, fail={"daily": AuthError("401")})
    result = sync(store, source, TODAY)
    assert result.auth_failed and len(source.calls) == 1


def test_descriptor_order_is_respected():
    item = {
        "heartRateValueDescriptors": [{"index": 1, "key": "timestamp"}, {"index": 0, "key": "heartrate"}],
        "heartRateValues": [[61, 1_766_800_000_000], [None, 1_766_800_120_000], [-1, 1_766_800_240_000]],
    }
    assert parse.heart_rate_points(item) == [(1_766_800_000.0, 61.0)]


@pytest.mark.parametrize("payload", [None, {}, [], {"data": None}, {"data": [None, {"calendarDate": None}]}])
def test_malformed_payload_is_ignored(payload):
    for endpoint in ("daily", "sleep", "hrv", "body_battery"):
        assert parse.split_days(endpoint, payload) == {}


def test_demo_is_repeatable_and_never_in_the_future():
    first, second = DemoSource(NOW), DemoSource(NOW)
    assert first.fetch("heart_rate", TODAY, TODAY) == second.fetch("heart_rate", TODAY, TODAY)
    points = parse.heart_rate_points(first.fetch("heart_rate", TODAY, TODAY))
    assert points[-1][0] <= NOW.timestamp()
    assert first.fetch("daily", TODAY + timedelta(days=1), TODAY + timedelta(days=3)) == {"data": []}


def test_utc_text_is_parsed_as_utc():
    assert parse.to_ts("2026-01-01T00:00:00.0") == 1_767_225_600
    assert parse.to_ts(1_767_225_600_000) == 1_767_225_600
    assert parse.to_ts({"date": "2026-01-01T00:00:00Z", "localDate": "2026-01-01"}) == 1_767_225_600
    assert date.fromtimestamp(0)  # 本地时区可用


def test_history_is_filled_in_batches(store, demo):
    counts = []
    for _ in range(4):
        source = Recorder(demo)
        assert sync(store, source, TODAY).ok
        counts.append((sum(n == "heart_rate" for n, *_ in source.calls), sum(n == "track" for n, *_ in source.calls)))
    assert counts[0] == (40, 20) and counts[-1][1] == 0
    assert len(store.days_with("heart_rate")) == 117  # 120 天里有 3 天没戴
    recent = store.activities(TODAY - timedelta(days=119), TODAY)
    assert len(recent) > 20 and set(store.track_versions()) == {a["id"] for a in recent}


class Tiny:
    """只有汇总的假数据源：一年的回填也很快。没有 old_detail 时，30 天以前的单日明细是空的。"""

    throttle = 0.0

    def fetch(self, endpoint, start, end):
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)] if isinstance(start, date) else []
        if endpoint == "daily":
            return {"data": [{"calendarDate": d.isoformat(), "heartRate": {"maxValue": 150}} for d in days]}
        if endpoint == "sleep":
            return [{"calendarDate": d.isoformat(), "sleepTimeSeconds": 25_000} for d in days]
        if endpoint == "detail":
            return {"sedentarySeconds": 30_000} if (TODAY - start).days < 30 else None
        return None


def test_older_version_gets_the_rest_of_the_year_once(store, monkeypatch):
    sync(store, Tiny(), TODAY)
    assert len(store.days(TODAY - timedelta(days=400), TODAY)) == HISTORY
    for endpoint in ("daily", "sleep", "hrv", "body_battery"):  # 以前的版本不记录补到了哪天
        store.conn.execute("DELETE FROM state WHERE key = ?", (f"since:{endpoint}",))
    monkeypatch.setattr("garmin_monitor.sync.BACKFILL_DAYS", 365)
    source = Recorder(Tiny())
    assert sync(store, source, TODAY).ok
    rows = store.days(TODAY - timedelta(days=400), TODAY)
    assert len(rows) == 365 and all(r["sleep_min"] and r["max_hr"] for r in rows.values())
    limits = {"daily": 366, "sleep": 31, "hrv": 28, "body_battery": 31}
    assert all((e - s).days < limits[n] for n, s, e in source.calls if n in limits)
    again = Recorder(Tiny())
    sync(store, again, TODAY)
    assert min(s for n, s, _ in again.calls if n == "sleep") >= TODAY - timedelta(days=2), "补过一次就不再补"


def test_days_garmin_has_nothing_for_are_asked_once(store):
    for _ in range(6):
        sync(store, Tiny(), TODAY)
    last = Recorder(Tiny())
    sync(store, last, TODAY)
    assert [s for n, s, _ in last.calls if n == "detail"] == [TODAY, TODAY - timedelta(days=1)]
    rows = store.days(TODAY - timedelta(days=HISTORY), TODAY)
    assert sum(r["sedentary_min"] is not None for r in rows.values() if "sedentary_min" in r) == 30
    assert missing_days(store, TODAY) <= 7  # 最近一周的可能还没上传，会继续问


def test_deleted_activity_disappears(store, demo):
    sync(store, demo, TODAY)
    found = store.activities(TODAY - timedelta(days=13), TODAY)
    assert found

    class Deleted(Recorder):
        def fetch(self, endpoint, start, end):
            items = super().fetch(endpoint, start, end)
            return [i for i in items if str(i["activityId"]) != found[-1]["id"]] if endpoint == "activities" else items

    sync(store, Deleted(demo), TODAY)
    left = {a["id"] for a in store.activities(TODAY - timedelta(days=13), TODAY)}
    assert left == {a["id"] for a in found} - {found[-1]["id"]}


def test_missing_or_broken_track_is_asked_only_once(store, demo):
    class NoFiles(Recorder):
        def fetch(self, endpoint, start, end):
            answer = super().fetch(endpoint, start, end)
            return (None if int(start) % 2 else b"not a fit file") if endpoint == "track" else answer

    for _ in range(4):
        assert sync(store, NoFiles(demo), TODAY).ok
    last = NoFiles(demo)
    sync(store, last, TODAY)
    assert not [c for c in last.calls if c[0] == "track"]
    assert all(store.track(a["id"]) is None for a in store.activities(TODAY - timedelta(days=60), TODAY))


def test_new_algorithm_version_reuses_saved_files(store, demo, monkeypatch):
    for _ in range(4):
        sync(store, demo, TODAY)
    monkeypatch.setattr("garmin_monitor.track.VERSION", 99)
    source = Recorder(demo)
    sync(store, source, TODAY)
    assert not [c for c in source.calls if c[0] == "track"]
    assert set(store.track_versions().values()) == {99}
