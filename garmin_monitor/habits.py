"""习惯日志：记录当天做了什么，再看它和当晚的恢复有没有关系。

比较的是当晚 HRV 和静息心率偏离自己近期水平的程度，不用恢复分，因为恢复分里已经含有睡眠。
"""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .i18n import tr
from .remind import usual_bedtime
from .sleep import _window, late_exercise

TAGS = (  # 手动记录
    ("alcohol", tr("喝了酒")), ("late_caffeine", tr("下午或晚上喝咖啡、茶")), ("late_meal", tr("睡前 2 小时内吃东西")),
    ("screen", tr("睡前看屏幕")), ("stress", tr("压力大")), ("sick", tr("身体不舒服")), ("travel", tr("出差或旅行")),
    ("breathing", tr("做了慢呼吸或冥想")), ("stretch", tr("拉伸或泡沫轴")), ("nap", tr("白天小睡")), ("read", tr("睡前读书")), ("hot_bath", tr("睡前洗热水澡")),
)
AUTO = (  # 从手表数据自动判断
    ("auto_late_exercise", tr("睡前 4 小时内运动")), ("auto_exercise", tr("当天有运动")),
    ("auto_late_bed", tr("比平时晚睡 1 小时以上")), ("auto_short", tr("睡眠不足 6 小时")), ("auto_steps", tr("步数超过 1 万")),
)
NAMES = dict(TAGS + AUTO)
MIN_EACH = 5  # 做了和没做的晚上都至少要有这么多
SHUFFLES = 2000


@dataclass(frozen=True)
class Impact:
    tag: str
    yes: int
    no: int
    hrv: float  # 做了比没做，当晚 HRV 高出百分之几
    pulse: float | None  # 静息心率高几次
    clear: bool  # 差别能不能排除偶然

    @property
    def label(self) -> str:
        return NAMES[self.tag]


def automatic(rows: dict[str, dict[str, Any]], activities: list[dict[str, Any]], day: date) -> dict[str, int]:
    """day 这天的自动标签。要等第二天早上醒来才知道当晚的睡眠。"""
    today, night = rows.get(day.isoformat(), {}), rows.get((day + timedelta(days=1)).isoformat(), {})
    if night.get("sleep_min") is None:
        return {}
    late = late_exercise(activities, night)
    tags = {"auto_late_exercise": int(bool(late and late[1] < 4)),
            "auto_exercise": int(any(a["day"] == day.isoformat() for a in activities)),
            "auto_short": int(night["sleep_min"] < 360)}
    window, usual = _window(night, day + timedelta(days=1), local=True), usual_bedtime(rows, day)
    if window and usual is not None:
        tags["auto_late_bed"] = int(window[0] - usual > 60)
    if today.get("steps") is not None:
        tags["auto_steps"] = int(today["steps"] >= 10_000)
    return tags


def _change(rows: dict[str, dict[str, Any]], key: str, day: date) -> float | None:
    """day 早上的数值减去之前 28 天的中位数，去掉长期趋势。HRV 用对数。"""
    def value(d: date) -> float | None:
        v = rows.get(d.isoformat(), {}).get(key)
        return math.log(v) if v and key == "hrv" else v
    history = [v for i in range(1, 29) if (v := value(day - timedelta(days=i))) is not None]
    now = value(day)
    return now - statistics.median(history) if now is not None and len(history) >= 7 else None


def impacts(rows: dict[str, dict[str, Any]], tagged: dict[str, dict[str, int]]) -> list[Impact]:
    """每个习惯：做了的日子和没做的日子，第二天早上差多少。

    用随机打乱标签的办法估计偶然出现这种差别的概率，并按 Holm 方法校正同时比较多个习惯的影响。
    """
    hrv = {d: _change(rows, "hrv", date.fromisoformat(d) + timedelta(days=1)) for d in tagged}
    pulse = {d: _change(rows, "resting_hr", date.fromisoformat(d) + timedelta(days=1)) for d in tagged}
    drafts = []
    for tag in NAMES:
        groups = {flag: [d for d, tags in tagged.items() if tags.get(tag) == flag and hrv[d] is not None] for flag in (0, 1)}
        if min(map(len, groups.values())) < MIN_EACH:
            continue
        yes, no = ([hrv[d] for d in groups[flag]] for flag in (1, 0))
        gap = statistics.fmean(yes) - statistics.fmean(no)
        beats = [[pulse[d] for d in groups[flag] if pulse[d] is not None] for flag in (1, 0)]
        drafts.append((_chance(yes, no, gap), Impact(
            tag, len(yes), len(no), 100 * (math.exp(gap) - 1),
            statistics.fmean(beats[0]) - statistics.fmean(beats[1]) if all(beats) else None, False)))
    found, still = [], True
    for i, (chance, impact) in enumerate(sorted(drafts, key=lambda d: d[0])):
        still = still and chance * (len(drafts) - i) < 0.05
        found.append(Impact(**(vars(impact) | {"clear": still})))
    return sorted(found, key=lambda i: (not i.clear, i.hrv))


def _chance(yes: list[float], no: list[float], gap: float) -> float:
    pool, size, rng = yes + no, len(yes), random.Random(len(yes) * 1000 + len(no))
    total, hits = sum(pool), 0
    for _ in range(SHUFFLES):
        part = sum(rng.sample(pool, size))
        hits += abs(part / size - (total - part) / (len(pool) - size)) >= abs(gap) - 1e-12
    return (hits + 1) / (SHUFFLES + 1)
