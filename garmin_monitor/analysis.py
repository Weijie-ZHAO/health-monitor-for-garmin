"""个人基线和晨间简报。全部是本地规则，不联网，也不做医学判断。"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .db import Store
from .i18n import tr
from .recovery import HISTORY, advice as recovery_advice, recovery, target_strain

BASELINE_DAYS = 28
MIN_DAYS = 7  # 少于这么多天就不比较
WIDTH = 1.5  # 超出平时波动的 1.5 倍才算"不同于平时"


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    unit: str
    bad: int  # +1：偏高不好；-1：偏低不好；0：不评价好坏
    floor: float  # 至少差这么多才提示，避免小波动误报
    digits: int = 0


METRICS = {m.key: m for m in (
    Metric("sleep_min", tr("睡眠时长"), "", -1, 30),
    Metric("hrv", tr("夜间 HRV"), tr("毫秒"), -1, 4),
    Metric("resting_hr", tr("静息心率"), tr("次/分"), +1, 2),
    Metric("bb_max", tr("身体电量峰值"), "", -1, 7),
    Metric("stress_avg", tr("平均压力"), "", +1, 4),
    Metric("steps", tr("步数"), tr("步"), 0, 1000),
    Metric("sleep_resp", tr("睡眠呼吸"), tr("次/分#呼吸"), +1, 1.5, 1),  # 佳明只给整数，差 1 可能只是取整
    Metric("sleep_spo2", tr("睡眠血氧"), "%", -1, 2),
)}
TILES = ("sleep_min", "hrv", "resting_hr", "bb_max", "stress_avg", "steps")
VITALS = ("resting_hr", "hrv", "sleep_resp", "sleep_spo2")
RECOVERY = ("sleep_min", "hrv", "resting_hr", "bb_max")
PARTIAL_TODAY = ("stress_avg", "steps")  # 当天还没过完，不能和完整的一天比


@dataclass(frozen=True)
class Assessment:
    metric: Metric
    value: float | None
    baseline: float | None = None
    level: str = "none"  # normal / better / worse / high / low / none

    @property
    def delta(self) -> float | None:
        if self.value is None or self.baseline is None:
            return None
        return self.value - self.baseline


@dataclass
class Brief:
    day: date | None
    fresh: bool
    headline: str
    lines: list[str] = field(default_factory=list)
    advice: str = ""


def hours(minutes: float) -> str:
    total = round(abs(minutes))
    h, m = divmod(total, 60)
    if not h:
        return tr("{m} 分钟", m=m)
    return tr("{h} 小时 {m} 分", h=h, m=m) if m else tr("{h} 小时", h=h)


def show(metric: Metric, value: float) -> str:
    if metric.key == "sleep_min":
        return hours(value)
    text = f"{value:,.{metric.digits}f}"
    return f"{text} {metric.unit}" if metric.unit else text


def baseline_values(rows: dict[str, dict[str, Any]], key: str, day: date) -> list[float]:
    """day 之前 28 天的数值，不含 day 本身。"""
    days = ((day - timedelta(days=i)).isoformat() for i in range(1, BASELINE_DAYS + 1))
    return [v for d in days if (v := rows.get(d, {}).get(key)) is not None]


def usual(metric: Metric, history: list[float]) -> tuple[float, float]:
    """平时的水平，以及差多少才算明显不同。"""
    middle = statistics.median(history)
    spread = 1.4826 * statistics.median(abs(v - middle) for v in history)
    return middle, max(metric.floor, WIDTH * spread)


def assess(rows: dict[str, dict[str, Any]], key: str, day: date, today: date) -> Assessment:
    metric = METRICS[key]
    value = rows.get(day.isoformat(), {}).get(key)
    history = baseline_values(rows, key, day)
    if value is None or len(history) < MIN_DAYS or (day == today and key in PARTIAL_TODAY):
        return Assessment(metric, value)
    middle, limit = usual(metric, history)
    delta = value - middle
    if abs(delta) <= limit:
        level = "normal"
    elif metric.bad == 0:
        level = "high" if delta > 0 else "low"
    else:
        level = "worse" if delta * metric.bad > 0 else "better"
    return Assessment(metric, value, middle, level)


def load_rows(store: Store, day: date, days: int = 1) -> dict[str, dict[str, Any]]:
    """取 days 天的数据，外加算基线需要的历史。"""
    return store.days(day - timedelta(days=days - 1 + BASELINE_DAYS), day)


def latest_night(rows: dict[str, dict[str, Any]], today: date) -> date | None:
    nights = [d for d, row in rows.items() if row.get("sleep_min") is not None and d <= today.isoformat()]
    return date.fromisoformat(max(nights)) if nights else None


def morning_brief(store: Store, today: date) -> Brief:
    rows = load_rows(store, today, days=max(BASELINE_DAYS, HISTORY))
    day = latest_night(rows, today)
    if day is None:
        return Brief(None, False, tr("还没有睡眠数据"), advice=tr("戴着手表睡一晚，同步后这里会出现简报。"))
    results = [assess(rows, key, day, today) for key in RECOVERY]
    known = [r for r in results if r.value is not None]
    compared = [r for r in known if r.level != "none"]
    worse = [r for r in compared if r.level == "worse"]
    better = [r for r in compared if r.level == "better"]

    if not compared:
        headline = tr("数据还在积累")
        advice = tr("有 {MIN_DAYS} 天以上的历史后，才会和你自己的平时水平比较。", MIN_DAYS=MIN_DAYS)
    elif len(worse) >= 2:
        headline = tr("恢复明显不如平时")
        advice = tr("今天适合放低强度，早点休息。")
    elif worse:
        headline = tr("恢复尚可，{label}不如平时", label=worse[0].metric.label)
        advice = tr("照常安排即可，留意身体感受。")
    elif better:
        headline = tr("恢复得比平时好")
        advice = tr("适合安排需要专注或强度较高的事。")
    else:
        headline = tr("恢复正常")
        advice = tr("和平时差不多，照常安排。")

    score = recovery(rows, day)
    if score:  # 有恢复分时以它为准，和"今天"页的圆环说法一致
        headline = tr("恢复分 {score}%：{band}", score=score.score, band=score.band[1])
        advice = recovery_advice(score.score, target_strain(score.score, []))
    fresh = day == today
    if not fresh:
        advice = tr("昨晚的睡眠还没同步过来，下面是最近一次的数据。")
    lines = [_line(r) for r in known]
    if score and score.score < 34 and compared and not worse:
        lines.append(tr("单看每项都不算差，但几项同时偏差，合起来恢复分就低"))
    return Brief(day, fresh, headline, lines, advice)


def _line(result: Assessment) -> str:
    metric, text = result.metric, show(result.metric, result.value)
    if result.level == "none":
        return f"{metric.label} {text}"
    if result.level == "normal":
        return tr("{label} {text}，在平时范围内", label=metric.label, text=text)
    gap, more = show(metric, abs(result.delta)), result.delta > 0
    if metric.key == "sleep_min":
        direction = tr("比平时多 {gap}", gap=gap) if more else tr("比平时少 {gap}", gap=gap)
    else:
        direction = tr("比平时高 {gap}", gap=gap) if more else tr("比平时低 {gap}", gap=gap)
    return tr("{label} {text}，{direction}", label=metric.label, text=text, direction=direction)
