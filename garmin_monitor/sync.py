"""增量同步：首次回填历史，之后只取有变化的日子。"""

from __future__ import annotations

import time as clock
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import parse, track
from .db import Store
from .i18n import tr
from .sources import AuthError, RateLimited, Source, SourceError

BACKFILL_DAYS = 365  # 一整年，才分得清季节变化和真正的变化
SINGLE_BATCH = 40  # 一天一个请求的接口，每次同步最多补这么多天，剩下的下次再补
TRACK_BATCH = 20  # 每次同步最多下载这么多个
ACTIVITY_DAYS = 365  # 运动要多取一些：个人最好成绩和体能曲线都需要更长的历史
ACTIVITY_REFRESH = 14  # 最近两周的运动每次重取：可能晚传、改名或删除
FITNESS_DAYS, FITNESS_SPAN = 364, 28  # 最大摄氧量；单次天数上限文档没写，保守取 28
OVERLAP_DAYS = 2  # 最近几天每次重取，手表补传后数字会变

# 名称、单次请求最多多少天（官方文档：汇总 1 年，睡眠和身体电量 31 天；HRV 未写明，保守取 28）
RANGES = (("daily", 365), ("sleep", 31), ("hrv", 28), ("body_battery", 31))
# 一天一个请求的接口，以及判断那天有没有数据的列
SINGLES = (("heart_rate", "max_hr"), ("hrv_night", "hrv"), ("detail", "max_hr"))
LABELS = {"daily": tr("每日汇总"), "sleep": tr("睡眠"), "hrv": "HRV",
          "body_battery": tr("身体电量"), "activities": tr("运动"),
          "tracks": tr("运动原始文件"), "fitness": tr("最大摄氧量"), "zones": tr("心率区间"),
          "fitness_age": tr("体能年龄"), "history": tr("更早的历史"), "heart_rate": tr("全天心率"),
          "hrv_night": tr("夜间 HRV 明细"), "detail": tr("久坐时间")}

FIRST_BACKOFF, MAX_BACKOFF = 15 * 60, 4 * 3600


@dataclass
class SyncResult:
    requests: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    auth_failed: bool = False
    blocked_until: float | None = None

    @property
    def ok(self) -> bool:
        return not self.errors and not self.auth_failed and self.blocked_until is None

    def message(self) -> str:
        if self.auth_failed:
            return tr("密钥无效或已过期，请在设置里重新填写")
        if self.blocked_until is not None:
            until = clock.strftime("%H:%M", clock.localtime(self.blocked_until))
            return tr("佳明暂时限流，{until} 之后自动重试", until=until)
        if self.errors:
            if len(self.errors) == len(LABELS):
                return tr("没有同步成功：{next}", next=next(iter(self.errors.values())))
            names = tr("、").join(LABELS[name] for name in self.errors)
            return tr("{names}没有同步成功：{next}", names=names, next=next(iter(self.errors.values())))
        return tr("已同步")


def _earliest(today: date) -> date:
    return today - timedelta(days=BACKFILL_DAYS - 1)


def _window_start(store: Store, endpoint: str, today: date) -> date:
    """从哪天开始取。手表几天没同步时，要回到最后一次真正有数据的那天。"""
    earliest = _earliest(today)
    done = store.get_state(f"done:{endpoint}")
    if done is None:
        return earliest
    start = min(date.fromisoformat(done), today) - timedelta(days=OVERLAP_DAYS)
    last = store.last_day(endpoint)
    if last is not None:
        start = min(start, date.fromisoformat(last))
    return max(start, earliest)


def sync(
    store: Store, source: Source, today: date | None = None,
    progress: Callable[[str], None] = lambda _: None,
    sleep: Callable[[float], None] = clock.sleep, now: Callable[[], float] = clock.time,
) -> SyncResult:
    today = today or date.today()
    result = SyncResult()
    blocked = store.get_state("blocked_until")
    if blocked and now() < blocked:
        result.blocked_until = blocked
        return result

    def request(endpoint: str, start: date, end: date):
        if result.requests and source.throttle:
            sleep(source.throttle)
        result.requests += 1
        return source.fetch(endpoint, start, end)

    try:
        for endpoint, span in RANGES:
            progress(tr("正在同步{label}…", label=LABELS[endpoint]))
            try:
                start, fresh = _window_start(store, endpoint, today), store.get_state(f"done:{endpoint}") is None
                while start <= today:
                    end = min(start + timedelta(days=span - 1), today)
                    _save_range(store, endpoint, request(endpoint, start, end), now())
                    start = end + timedelta(days=1)
                store.set_state(f"done:{endpoint}", today.isoformat())
                if fresh:
                    store.set_state(f"since:{endpoint}", _earliest(today).isoformat())
            except (AuthError, RateLimited):
                raise
            except SourceError as exc:
                result.errors[endpoint] = str(exc)
        for name, step in (
            ("zones", lambda: _sync_zones(store, request, today)),
            ("fitness_age", lambda: _sync_fitness_age(store, request, today)),
            ("activities", lambda: _sync_activities(store, request, today)),
            ("fitness", lambda: _sync_fitness(store, request, today, now)),
            ("history", lambda: _fill_history(store, request, today, now)),
            *((name, lambda name=name, sign=sign: _sync_single(store, request, today, now, progress, name, sign))
              for name, sign in SINGLES),
            ("tracks", lambda: _sync_tracks(store, request, today, progress)),
        ):
            progress(tr("正在同步{label}…", label=LABELS[name]))
            try:
                step()
            except (AuthError, RateLimited):
                raise
            except SourceError as exc:
                result.errors[name] = str(exc)
    except AuthError:
        result.auth_failed = True
    except RateLimited:
        backoff = min(MAX_BACKOFF, (store.get_state("backoff") or FIRST_BACKOFF / 2) * 2)
        result.blocked_until = now() + backoff
        store.set_state("backoff", backoff)
        store.set_state("blocked_until", result.blocked_until)
    if result.ok:
        store.set_state("last_sync", now())
        store.set_state("backoff", None)
        store.set_state("blocked_until", None)
    return result


def _sync_activities(store: Store, request: Callable, today: date) -> None:
    start = today - timedelta(days=ACTIVITY_DAYS - 1)
    if done := store.get_state("done:activities"):
        start = max(start, min(date.fromisoformat(done), today) - timedelta(days=ACTIVITY_REFRESH))
    while start <= today:
        end = min(start + timedelta(days=89), today)
        rows = [row for item in request("activities", start, end) or [] if (row := parse.activity_row(item))]
        store.save_activities(start.isoformat(), end.isoformat(), rows)
        start = end + timedelta(days=1)
    store.set_state("done:activities", today.isoformat())


def _once_a_day(store: Store, name: str, today: date) -> bool:
    return store.get_state(f"done:{name}") != today.isoformat()


def _sync_zones(store: Store, request: Callable, today: date) -> None:
    if _once_a_day(store, "zones", today):
        if zones := parse.heart_zones(request("zones", today, today)):
            store.set_state("zones", zones)
        store.set_state("done:zones", today.isoformat())


def _sync_fitness_age(store: Store, request: Callable, today: date) -> None:
    if _once_a_day(store, "fitness_age", today):
        if age := parse.fitness_age(request("fitness_age", today, today)):
            store.set_state("fitness_age", age)
        store.set_state("done:fitness_age", today.isoformat())


def _sync_fitness(store: Store, request: Callable, today: date, now: Callable[[], float]) -> None:
    start = today - timedelta(days=FITNESS_DAYS - 1)
    if done := store.get_state("done:fitness"):
        start = max(start, min(date.fromisoformat(done), today) - timedelta(days=ACTIVITY_REFRESH))
    while start <= today:
        end = min(start + timedelta(days=FITNESS_SPAN - 1), today)
        _save_range(store, "fitness", request("fitness", start, end), now())
        start = end + timedelta(days=1)
    store.set_state("done:fitness", today.isoformat())


def _fill_history(store: Store, request: Callable, today: date, now: Callable[[], float]) -> None:
    """以前的版本只取了 120 天。把更早的补上，每个接口只补一次。"""
    earliest = _earliest(today)
    for endpoint, span in RANGES:
        since = store.get_state(f"since:{endpoint}")
        if store.get_state(f"done:{endpoint}") is None or (since is not None and since <= earliest.isoformat()):
            continue  # 还没成功取过的，下次会从头取
        start, stop = earliest, date.fromisoformat(since or store.first_day(endpoint) or today.isoformat())
        while start < stop:
            end = min(start + timedelta(days=span - 1), stop - timedelta(days=1))
            _save_range(store, endpoint, request(endpoint, start, end), now())
            start = end + timedelta(days=1)
        store.set_state(f"since:{endpoint}", earliest.isoformat())


def _sync_single(store: Store, request: Callable, today: date, now: Callable[[], float],
                 progress: Callable[[str], None], endpoint: str, sign: str) -> None:
    """一天一个请求的接口。从最近的日子开始补；问过但佳明没有的，记下来不再问。"""
    empty = set(store.get_state(f"empty:{endpoint}") or [])
    days, recent = _single_days(store, today, endpoint, sign)
    for day in [d for d in days if d >= recent or d.isoformat() not in empty][:SINGLE_BATCH]:
        progress(tr("正在同步{label} {day:%m-%d}…", label=LABELS[endpoint], day=day))
        body = request(endpoint, day, day)
        if endpoint == "detail":
            row = parse.detail_row(body)
            store.save_day(endpoint, day.isoformat(), body, now(), table=endpoint, row=row)
            found = any(v is not None for v in row.values())
        else:
            kind, points = (("heart_rate", parse.heart_rate_points(body)) if endpoint == "heart_rate" else
                            ("hrv", parse.hrv_points(body)))
            store.save_day(endpoint, day.isoformat(), body, now(), samples=(kind, points))
            found = bool(points)
        if not found and day <= today - timedelta(days=7):  # 最近几天的可能还没上传
            empty.add(day.isoformat())
            store.set_state(f"empty:{endpoint}", sorted(empty))
    store.set_state(f"done:{endpoint}", today.isoformat())


def _sync_tracks(store: Store, request: Callable, today: date, progress: Callable[[str], None]) -> None:
    """下载原始运动文件。算法版本变了，就用保存的文件重算，不重新下载。"""
    have, asked = store.track_versions(), 0
    for item in reversed(store.activities(_earliest(today), today)):
        if have.get(item["id"]) == track.VERSION:
            continue
        file = store.track_file(item["id"])
        if file is None:
            if item["id"] in have:
                continue  # 佳明那边没有原始文件，例如手动添加的运动
            if asked == TRACK_BATCH:
                break
            asked += 1
            progress(tr("正在下载运动文件 {day}…", day=item['day'][5:]))
            file = request("track", item["id"], item["id"])
        try:
            samples = track.read(file) if file else []
        except track.BadFile:
            samples = []
        wheels = "cycling" in item["type"] or "biking" in item["type"]
        store.save_track(item["id"], track.VERSION, file or None, track.summarize(samples, wheels) if samples else None)


def _save_range(store: Store, endpoint: str, payload, fetched_at: float) -> None:
    for day, item in parse.split_days(endpoint, payload).items():
        if endpoint == "body_battery":
            store.save_day(endpoint, day, item, fetched_at,
                           samples=("body_battery", parse.body_battery_points(item)))
        else:
            store.save_day(endpoint, day, item, fetched_at, table=endpoint, row=parse.ROWS[endpoint](item))


def _single_days(store: Store, today: date, endpoint: str, sign: str) -> tuple[list[date], date]:
    """汇总里有数据、并且还没取过或还可能变化的日子，从最近的开始；以及从哪天起还可能变化。"""
    first = _earliest(today)
    done = store.get_state(f"done:{endpoint}")
    refresh = min(date.fromisoformat(done), today) - timedelta(days=1) if done else today
    have = store.days_with(endpoint)
    known = {d for d, row in store.days(first, today).items() if row.get(sign) is not None}
    days = [first + timedelta(days=i) for i in range(BACKFILL_DAYS)]
    return [d for d in reversed(days) if d.isoformat() in known and (d.isoformat() not in have or d >= refresh)], refresh


def missing_days(store: Store, today: date) -> int:
    """全天心率还有多少天没补完。"""
    empty = set(store.get_state("empty:heart_rate") or [])
    have = store.days_with("heart_rate") | empty
    return sum(row.get("max_hr") is not None and d not in have for d, row in store.days(_earliest(today), today).items())
