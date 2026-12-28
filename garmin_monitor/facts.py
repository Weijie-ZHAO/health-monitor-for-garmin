"""一次读出各页面共用的数据，避免每个页面重复计算。"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from . import habits, load, workouts
from .db import Store
from .recovery import Recovery, recovery

ROW_DAYS, ACTIVITY_DAYS, SCORE_DAYS = 365, 365, 90


@dataclass
class Facts:
    today: date
    rows: dict[str, dict[str, Any]]
    activities: list[dict[str, Any]]
    zones: load.Zones  # 通用的
    minutes: dict[date, list[float]]  # 每天各心率区间的分钟数；没有全天心率的日子不出现
    strains: dict[date, float]
    scores: dict[date, Recovery]
    curve: list[load.Form]
    tags: dict[str, dict[str, int]] = field(default_factory=dict)
    zones_saved: bool = True
    own_zones: dict[str, load.Zones] = field(default_factory=dict)  # 手表里给骑行、跑步等单独设的区间
    repeated: int = 0  # 和别的记录时间重叠、没有计入的运动数

    def row(self, day: date) -> dict[str, Any]:
        return self.rows.get(day.isoformat(), {})

    def zones_for(self, kind: str) -> load.Zones:
        """佳明按运动自己的区间统计时间，评价和上色也要用同一套。"""
        return self.own_zones.get(workouts.sport(kind), self.zones)

    def of_day(self, day: date) -> list[dict[str, Any]]:
        return [a for a in self.activities if a["day"] == day.isoformat()]

    def recent_strains(self, day: date) -> list[float]:
        """day 之前 28 天的负荷。"""
        return [s for i in range(1, 29) if (s := self.strains.get(day - timedelta(days=i))) is not None]

    def points(self) -> dict[date, int]:
        return {d: r.score for d, r in self.scores.items()}

    def all_tags(self) -> dict[str, dict[str, int]]:
        """手动记录的习惯加上自动判断的标签。"""
        days = [self.today - timedelta(days=i) for i in range(1, SCORE_DAYS + 1)]
        merged = {d.isoformat(): habits.automatic(self.rows, self.activities, d) | self.tags.get(d.isoformat(), {}) for d in days}
        return {d: tags for d, tags in merged.items() if tags}


def gather(store: Store, today: date) -> Facts:
    rows = store.days(today - timedelta(days=ROW_DAYS), today)
    recorded = store.activities(today - timedelta(days=ACTIVITY_DAYS), today)
    activities = workouts.unique(recorded)
    saved = store.get_state("zones")
    beats = [r["resting_hr"] for r in list(rows.values())[-28:] if r.get("resting_hr")]
    seen = [r["max_hr"] for r in [*activities, *rows.values()] if r.get("max_hr")]
    rest = statistics.median(beats) if beats else None
    zones = load.pick_zones(saved, seen, rest)
    samples = store.samples_between("heart_rate", today - timedelta(days=ROW_DAYS), today)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in activities:
        grouped.setdefault(item["day"], []).append(item)
    minutes = {date.fromisoformat(d): load.day_minutes(points, grouped.get(d, []), zones) for d, points in samples.items()}
    days = [today - timedelta(days=i) for i in range(SCORE_DAYS)]
    first = date.fromisoformat(activities[0]["day"]) if activities else today
    return Facts(today, rows, activities, zones, minutes,
                 {d: load.strain(load.effort(m)) for d, m in minutes.items()},
                 {d: score for d in days if (score := recovery(rows, d))},
                 load.fitness_curve(activities, first, today),
                 store.tags(today - timedelta(days=SCORE_DAYS), today), bool(saved),
                 {name: load.pick_zones(saved, seen, rest, name) for name in saved or {}},
                 len(recorded) - len(activities))
