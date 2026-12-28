"""用力分、负荷分（0–21）、体能与疲劳。

用力分是 Edwards 区间法：第 1 到第 5 心率区间的分钟数分别乘 1 到 5。
负荷分把一天的用力分压缩到 0–21，档位参照 WHOOP 的公开说明，换算公式是本程序定的。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .i18n import tr

STRAIN_MAX = 21
SCALE, TOP = 8, 1500  # 用力分到负荷分的换算：越往上越难涨，1500 约等于一次超长距离铁人三项
FIT_DAYS, TIRED_DAYS = 42, 7  # 体能和疲劳的时间常数，训练软件的通行取值
STRAIN_BANDS = ((18, tr("极高")), (14, tr("高")), (10, tr("中等")), (0, tr("轻")))
MODERATE = 0.4  # 没有记录运动的时段，心率储备用到四成（中等强度的下限）才算负荷，否则坐着不动的一天也会偏高
LONG_PAUSE = 10 * 60
STEP = 4 * 60  # 全天心率两点相隔超过这么多秒，中间按没戴处理


@dataclass(frozen=True)
class Zones:
    floors: tuple[float, ...]  # 五个区间的下限
    top: float  # 最大心率
    rest: float = 60.0  # 静息心率
    guessed: bool = False  # 没拿到手表里的设置，按最高心率推算的

    def index(self, bpm: float) -> int:
        """0 表示低于第 1 区。"""
        return sum(bpm >= f for f in self.floors)


def pick_zones(saved: dict[str, Any] | None, seen: list[float], rest: float | None = None, sport: str = "DEFAULT") -> Zones:
    """优先用手表里的心率区间；没有就用出现过的最高心率推算。"""
    if saved:
        zone = saved.get(sport) or saved.get("DEFAULT") or next(iter(saved.values()))
        return Zones(tuple(zone["floors"]), zone.get("max") or zone["floors"][0] * 2, rest or zone.get("rest") or 60)
    top = max(seen, default=0)
    top = top if top >= 160 else 185
    return Zones(tuple(top * share for share in (0.5, 0.6, 0.7, 0.8, 0.9)), top, rest or 60, guessed=True)


def zone_minutes(activity: dict[str, Any]) -> list[float] | None:
    values = [activity.get(f"z{i}") for i in range(1, 6)]
    return [(v or 0) / 60 for v in values] if any(values) else None


def effort(minutes: list[float]) -> float:
    return sum(weight * m for weight, m in enumerate(minutes, 1))


def strain(points: float) -> float:
    return min(STRAIN_MAX, STRAIN_MAX * math.log1p(points / SCALE) / math.log1p(TOP / SCALE))


def strain_band(value: float) -> str:
    return next(name for floor, name in STRAIN_BANDS if round(value, 1) >= floor)


def day_minutes(samples: list[tuple[float, float]], activities: list[dict[str, Any]], zones: Zones) -> list[float]:
    """一整天各区间的分钟数。运动时段用运动记录里每秒统计的结果，其余用全天心率。"""
    totals, spans, paused = [0.0] * 5, [], []
    quiet = zones.rest + MODERATE * (zones.top - zones.rest)
    for item in activities:
        exact = zone_minutes(item)
        if exact:
            length, active = item.get("elapsed") or item.get("seconds") or 0, item.get("seconds") or 0
            spans.append((item["start_ts"], item["start_ts"] + length))
            if length - active > LONG_PAUSE:
                paused.append((*spans[-1], exact, [0.0] * 5))
            else:
                totals = [a + b for a, b in zip(totals, exact)]
    for (ts, bpm), (following, _) in zip(samples, [*samples[1:], (samples[-1][0] + 120, 0)] if samples else []):
        zone = zones.index(bpm)
        if not zone or bpm < quiet:
            continue
        length = min(following - ts, STEP) / 60
        for start, end, _, seen in paused:
            if start <= ts < end:
                seen[zone - 1] += length
        if not any(a <= ts < b for a, b in spans):
            totals[zone - 1] += length
    for *_, exact, seen in paused:  # 中途长时间暂停的运动，暂停时的心率只在全天心率里有，两边取多的
        totals = [t + max(a, b) for t, a, b in zip(totals, exact, seen)]
    return totals


@dataclass(frozen=True)
class Form:
    day: date
    fitness: float
    fatigue: float

    @property
    def form(self) -> float:
        return self.fitness - self.fatigue


def fitness_curve(activities: list[dict[str, Any]], start: date, end: date) -> list[Form]:
    """从 start 起逐日累积，只算有心率的运动。

    起点用前六周的平均水平：从 0 开始的话，体能要几个月才涨到位，这期间疲劳会显得过高。
    开头六周仍不可靠，调用者要自己截掉。
    """
    daily: dict[str, float] = {}
    for item in activities:
        if minutes := zone_minutes(item):
            daily[item["day"]] = daily.get(item["day"], 0) + effort(minutes)
    slow, fast = 1 - math.exp(-1 / FIT_DAYS), 1 - math.exp(-1 / TIRED_DAYS)
    length = (end - start).days + 1
    warm = min(FIT_DAYS, length)
    first = sum(daily.get((start + timedelta(days=i)).isoformat(), 0) for i in range(warm)) / max(1, warm)
    curve, fitness, fatigue = [], first, first
    for i in range(length):
        day = start + timedelta(days=i)
        points = daily.get(day.isoformat(), 0)
        fitness, fatigue = fitness + (points - fitness) * slow, fatigue + (points - fatigue) * fast
        curve.append(Form(day, fitness, fatigue))
    return curve
