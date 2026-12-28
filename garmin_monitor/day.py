"""一天的时间轴、最近几十天和平时比的好坏、每天每小时的心率。

时间轴里的"压力偏高""放松""小睡"来自佳明身体电量记录里的事件，每个事件都带着让电量升降了多少。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from . import insight, workouts
from .analysis import METRICS, MIN_DAYS, Metric, baseline_values, usual
from .db import Store
from .i18n import tr
from .parse import battery_events, day_offsets, local_time

Rows = dict[str, dict[str, Any]]
Point = tuple[float, float]  # 0–1 的位置（0 点到 24 点）、数值

ROWS = (tr("睡眠"), tr("运动"), tr("压力"), tr("放松"))
EVENTS = {"SLEEP": (tr("睡眠"), tr("睡眠")), "NAP": (tr("睡眠"), tr("小睡")), "STRESS": (tr("压力"), tr("压力偏高")), "RECOVERY": (tr("放松"), tr("放松"))}
GLANCE = (Metric("sleep_score", tr("睡眠评分"), tr("分"), -1, 5), METRICS["sleep_min"], METRICS["hrv"], METRICS["resting_hr"], METRICS["sleep_resp"],
          METRICS["bb_max"], Metric("tense", tr("清醒时中高压力"), "%", +1, 5))
ROUGH = 3  # 一天里至少这么多项明显比平时差，才单独列出来
FEW = 5  # 一小时里心率少于这么多个点就留空


# ---- 一天 ----
@dataclass(frozen=True)
class Span:
    row: str
    name: str
    start: float  # 0–1，超出当天的部分已截掉
    end: float
    hours: str  # 实际的起止时刻
    impact: int | None  # 身体电量变化


@dataclass(frozen=True)
class Timeline:
    heart: list[Point]
    battery: list[Point]
    hrv: list[Point]
    spans: list[Span]
    zone: float | None = None  # 图上的时间比 UTC 早多少分钟
    mixed: bool = False  # 和前一天、后一天或当天某条记录的时区不同


def zones(store: Store, rows: Rows, first: date, last: date) -> dict[str, float | None]:
    """每天按哪个时区排。用佳明给这一天定的起止；睡眠里记的是睡觉时的时区，出行那天醒来后可能就变了。"""
    found = {d: row.get("tz") for d, row in rows.items()}
    for d, bounds in store.day_bounds(first, last).items():
        start, end = day_offsets(*bounds)
        if start is not None and end is not None and not (start != end and found.get(d) in (start, end)):
            found[d] = end
    return found


def timeline(store: Store, day: date) -> Timeline:
    """当天 0 点到 24 点，按当地时间。睡眠和夜间 HRV 记在醒来那天，所以第二天的也要看，取午夜以前的部分。"""
    midnight, before, after = datetime.combine(day, time()), day - timedelta(days=1), day + timedelta(days=1)
    rows = store.days(before, after)
    around = zones(store, rows, before, after)
    zone, others = around.get(day.isoformat()), list(around.values())

    def place(ts: float) -> float:
        return (local_time(ts, zone) - midnight) / timedelta(days=1)

    def points(kind: str, *days: date) -> list[Point]:
        found = [(place(ts), value) for d in days for ts, value in store.samples(kind, d)]
        return [p for p in found if 0 <= p[0] < 1]

    spans: list[Span] = []

    def add(row: str, name: str, start: float, end: float, tz: float | None, impact: int | None) -> None:
        """tz 是这条记录自己的时区，只用来判断有没有换过；画的时候全天用同一个，才能和心率对齐。"""
        a, b = max(0.0, place(start)), min(1.0, place(end))
        if b > a:
            others.append(tz)
            spans.append(Span(row, name, a, b, f"{local_time(start, zone):%H:%M}–{local_time(end, zone):%H:%M}", impact))

    events = [event for d in (day, after) for event in battery_events(store.body("body_battery", d))]

    def impact_of(kind: str, start: float, end: float) -> int | None:
        for began, ended, what, impact in events:
            if what == kind and min(end, ended) - max(start, began) > 0.5 * min(end - start, ended - began):
                return impact
        return None

    for d in (day, after):
        row = rows.get(d.isoformat(), {})
        if row.get("start_ts") and row.get("end_ts"):
            add(tr("睡眠"), tr("睡眠"), row["start_ts"], row["end_ts"], row.get("tz"), impact_of("SLEEP", row["start_ts"], row["end_ts"]))
    for item in workouts.unique(store.activities(before, after)):
        end = item["start_ts"] + (item.get("elapsed") or item.get("seconds") or 0)
        add(tr("运动"), workouts.family(item["type"])[1], item["start_ts"], end, item.get("tz"), impact_of("ACTIVITY", item["start_ts"], end))
    slept = any(s.name == tr("睡眠") for s in spans)
    for start, end, kind, impact in events:
        if kind in EVENTS and not (kind == "SLEEP" and slept):
            add(*EVENTS[kind], start, end, None, impact)
    return Timeline(points("heart_rate", day), points("body_battery", day), points("hrv", day, after), sorted(spans, key=lambda s: s.start),
                    zone, zone is not None and any(tz not in (None, zone) for tz in others))


# ---- 每天和平时比 ----
@dataclass(frozen=True)
class Standing:
    value: float
    usual: float
    score: float  # 正数是比平时好；±1 是"明显"的界限，和首页的提示相同

    @property
    def level(self) -> int:
        """-2 明显差、-1 略差、0 平时、1 略好、2 明显好。"""
        size = 2 if abs(self.score) > 1 else 1 if abs(self.score) > 0.5 else 0
        return size if self.score > 0 else -size


def glance(rows: Rows, today: date, count: int) -> list[tuple[Metric, list[Standing | None]]]:
    """每项指标一行，每天和它自己之前 28 天比。今天的压力还没测完，不算。"""
    rows = {d: row | {"tense": insight.tense_share(row)} for d, row in rows.items()}
    found = []
    for metric in GLANCE:
        line: list[Standing | None] = []
        for i in range(count - 1, -1, -1):
            day = today - timedelta(days=i)
            value, history = rows.get(day.isoformat(), {}).get(metric.key), baseline_values(rows, metric.key, day)
            if value is None or len(history) < MIN_DAYS or (day == today and metric.key == "tense"):
                line.append(None)
                continue
            middle, limit = usual(metric, history)
            line.append(Standing(value, middle, -metric.bad * (value - middle) / limit))
        found.append((metric, line))
    return found


def rough_days(lines: list[tuple[Metric, list[Standing | None]]], today: date) -> list[date]:
    count = len(lines[0][1])
    return [today - timedelta(days=count - 1 - i) for i in range(count)
            if sum(1 for _, line in lines if line[i] and line[i].level == -2) >= ROUGH]


# ---- 每小时的心率 ----
def hourly(samples: dict[str, list[tuple[float, float]]], zones: dict[str, float | None]) -> dict[date, list[float | None]]:
    """每天 24 个数：每小时心率的中位数，按当地时间。zones 见上面的同名函数。"""
    found = {}
    for key, points in samples.items():
        day = date.fromisoformat(key)
        if not points:
            continue
        first = local_time(points[0][0], zones.get(key))
        zero = points[0][0] - (first - datetime.combine(day, time())).total_seconds()
        groups: list[list[float]] = [[] for _ in range(24)]
        for ts, bpm in points:
            if 0 <= (hour := int((ts - zero) // 3600)) < 24:
                groups[hour].append(bpm)
        found[day] = [statistics.median(g) if len(g) >= FEW else None for g in groups]
    return found
