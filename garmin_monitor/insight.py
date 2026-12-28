"""长期规律：固定路线上的体能变化、作息时差、两项数据之间有没有关系。

只用标准库。几个容易出假象的地方：
- 佳明的全天平均压力把睡眠也算在内，睡得久平均值自然就低，所以这里只看清醒时段。
- 相邻几天本来就相似，季节也会让两项数据一起变，所以先减去前后两周的中位数，再整周整周地打乱来估计碰巧的概率。
- 通勤和周末作息每周重复，会让不相干的两项一起变，所以还要减去每个星期几自己的平均。
- 只在某几个月成立的关系不算可靠，所以把时间分成三段，每一段都看得出才行。
- 同时比较很多对，总会碰巧出现几对，所以按 Holm 方法校正。
"""

from __future__ import annotations

import random
import statistics
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from operator import mul
from typing import Any

from . import load, workouts
from .i18n import tr
from .parse import local_time

Rows = dict[str, dict[str, Any]]
Series = dict[date, float]

MIN_ROUTE = 15  # 一条路线至少这么多次才用来看趋势
MISREAD = 25  # 平均心率比这条路线平时低这么多，按没测准处理
MIN_MONTH = 3
RESAMPLES = 1000
MIN_PAIRS = 60  # 少于这么多天不判断有没有关系
SHUFFLES = 2000
SMOOTH = 14
SURE = 0.01  # 校正后低于这个概率才算较可靠；取得严，因为换一种处理方式，边界上的结论会变
FAINT = 0.1  # 相关系数不到这么大，等于看不出
MIN_AWAKE = 360  # 清醒时至少测到这么多分钟压力
AWAY = 90  # 时区和平时相差超过这么多分钟的日子算在外地


# ---- 作息时差 ----
@dataclass(frozen=True)
class Night:
    day: date  # 醒来的那天
    start: float  # 相对醒来那天零点的分钟数，零点以前为负
    end: float
    free: bool  # 早上不用上班

    @property
    def middle(self) -> float:
        return (self.start + self.end) / 2


@dataclass(frozen=True)
class Shift:
    work: float  # 睡眠中点的中位数，分钟
    free: float
    nights: tuple[int, int]

    @property
    def gap(self) -> float:
        return self.free - self.work


def nights(rows: Rows, today: date, count: int, work_days: list[int]) -> list[Night]:
    """按当地时钟。"""
    found = []
    for i in range(count - 1, -1, -1):
        day = today - timedelta(days=i)
        row = rows.get(day.isoformat(), {})
        if not row.get("start_ts") or not row.get("end_ts"):
            continue
        midnight = datetime.combine(day, datetime.min.time())
        start, end = ((local_time(row[k], row.get("tz")) - midnight).total_seconds() / 60 for k in ("start_ts", "end_ts"))
        if -720 <= start < end <= 1080:
            found.append(Night(day, start, end, day.weekday() not in work_days))
    return found


def shift(found: list[Night]) -> Shift | None:
    """社会时差：休息日和上班日睡眠中点的差。"""
    work, free = ([n.middle for n in found if n.free is flag] for flag in (False, True))
    if len(work) < 10 or len(free) < 5:
        return None
    return Shift(statistics.median(work), statistics.median(free), (len(work), len(free)))


def clock(minutes: float) -> str:
    minutes = round(minutes) % 1440
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---- 固定路线上的体能 ----
@dataclass(frozen=True)
class Slope:
    value: float  # 每 30 天变化多少次/分
    low: float
    high: float

    @property
    def sure(self) -> bool:
        return self.low > 0 or self.high < 0


@dataclass(frozen=True)
class Trend:
    kind: str
    routes: int
    speed: float  # 换算到这个速度，米每秒
    points: list[tuple[date, float]]  # 每次运动换算后的心率
    months: list[tuple[date, float, int]]  # 月初、中位数、次数
    whole: Slope
    split: date  # 前后两段的分界，取月初
    early: Slope | None
    late: Slope | None
    cost: float  # 每快 1 公里/时，心率高几次


def usable(item: dict[str, Any]) -> bool:
    """停得太久的，平均心率被休息时间拉低，不能比。"""
    seconds = workouts.moving(item)
    return bool(item.get("avg_hr") and item.get("distance") and seconds and seconds >= 0.7 * (item.get("seconds") or seconds))


def _good_routes(activities: list[dict[str, Any]], kind: str) -> list[list[dict[str, Any]]]:
    found = []
    for _, members in workouts.routes(activities, kind):
        members = [a for a in members if usable(a)]
        if len(members) < MIN_ROUTE:
            continue
        usual = statistics.median(a["avg_hr"] for a in members)
        members = [a for a in members if a["avg_hr"] > usual - MISREAD]
        if len(members) >= MIN_ROUTE:
            found.append(members)
    return found


def _sums(rides: list[tuple[int, float, float, float]]) -> list[float]:
    """一条路线的累计量：次数，速度、时间、心率的和，以及两两乘积的和。"""
    total = [0.0] * 9
    for _, v, t, h in rides:
        for i, value in enumerate((1, v, t, h, v * v, v * t, t * t, v * h, t * h)):
            total[i] += value
    return total


def _fit(routes: list[list[float]]) -> tuple[float, float] | None:
    """心率 = 各路线自己的水平 + 速度的影响 + 时间的影响。返回后两项。"""
    vv = vt = tt = vh = th = 0.0
    for n, v, t, h, sv, svt, st, svh, sth in routes:
        if n > 1:
            vv, vt, tt = vv + sv - v * v / n, vt + svt - v * t / n, tt + st - t * t / n
            vh, th = vh + svh - v * h / n, th + sth - t * h / n
    size = vv * tt - vt * vt
    if size <= 1e-9 * max(vv * tt, 1e-12):
        return None
    return (vh * tt - th * vt) / size, (th * vv - vh * vt) / size


def _slope(groups: list[list[tuple[int, float, float, float]]]) -> Slope | None:
    """区间用重抽样估计：以周为单位，因为同一周里的几次运动状态相近。"""
    best = _fit([_sums(g) for g in groups])
    weeks = sorted({ride[0] for g in groups for ride in g})
    if best is None or len(weeks) < 8:
        return None
    parts = {w: [_sums([r for r in g if r[0] == w]) for g in groups] for w in weeks}
    rng, slopes = random.Random(len(weeks)), []
    for _ in range(RESAMPLES):
        total = [[0.0] * 9 for _ in groups]
        for week in rng.choices(weeks, k=len(weeks)):
            for route, extra in zip(total, parts[week]):
                for i, value in enumerate(extra):
                    route[i] += value
        if fit := _fit(total):
            slopes.append(fit[1])
    slopes.sort()
    if len(slopes) < RESAMPLES * 0.9:
        return None
    return Slope(best[1], slopes[int(0.025 * len(slopes))], slopes[int(0.975 * len(slopes))])


def trend(activities: list[dict[str, Any]], today: date) -> Trend | None:
    """同一条路线、换算到同样速度以后，心率随时间怎么变。心率降低说明体能变好。"""
    kinds = Counter(workouts.family(a["type"])[0] for a in activities)
    options = [(kind, _good_routes(activities, kind)) for kind in kinds if kind in ("bike", *workouts.RUNS)]
    kind, routes = max(options, key=lambda o: sum(map(len, o[1])), default=("", []))
    if not routes:
        return None

    def speed(a: dict[str, Any]) -> float:
        return a["distance"] / workouts.moving(a)

    def table(since: date, until: date) -> list[list[tuple[int, float, float, float]]]:
        days = [[(date.fromisoformat(a["day"]), a) for a in g] for g in routes]
        return [[(d.toordinal() // 7, speed(a) * 3.6, (d - today).days / 30, a["avg_hr"]) for d, a in g if since <= d < until] for g in days]

    groups = table(date.min, date.max)
    whole, fit = _slope(groups), _fit([_sums(g) for g in groups])
    if whole is None or fit is None:
        return None
    everything = [a for g in routes for a in g]
    level, pace = statistics.fmean(a["avg_hr"] for a in everything), statistics.fmean(map(speed, everything))
    points = []
    for g in routes:
        own_speed, own_level = statistics.fmean(map(speed, g)), statistics.fmean(a["avg_hr"] for a in g)
        points += [(date.fromisoformat(a["day"]), level + a["avg_hr"] - own_level - fit[0] * (speed(a) - own_speed) * 3.6) for a in g]
    points.sort()
    months: dict[date, list[float]] = {}
    for day, value in points:
        months.setdefault(day.replace(day=1), []).append(value)
    middle = points[0][0] + (points[-1][0] - points[0][0]) / 2
    split = (middle + timedelta(days=15)).replace(day=1)
    return Trend(kind, len(routes), pace, points, [(m, statistics.median(v), len(v)) for m, v in months.items() if len(v) >= MIN_MONTH],
                 whole, split, _slope(table(date.min, split)), _slope(table(split, date.max)), fit[0])


def intensity_share(activities: list[dict[str, Any]], kind: str) -> tuple[float, float] | None:
    """第 3 区以上的时间里这种运动占多少，以及每周一共多少分钟。"""
    mine = total = 0.0
    days = [date.fromisoformat(a["day"]) for a in activities]
    for item in activities:
        if minutes := load.zone_minutes(item):
            hard = sum(minutes[2:])
            total += hard
            mine += hard if workouts.family(item["type"])[0] == kind else 0
    weeks = ((max(days) - min(days)).days + 1) / 7 if days else 0
    return (mine / total, total / weeks) if total and weeks >= 4 else None


# ---- 两项数据之间的关系 ----
@dataclass(frozen=True)
class Pair:
    x: str
    y: str
    before: bool  # x 取前一天的
    x_name: str
    y_name: str


PAIRS = (  # 只放事先想好、时间上有先后、不是同一个数换算出来的
    Pair("tense", "score", True, tr("白天的压力"), tr("当晚睡眠评分")),
    Pair("tense", "hrv", True, tr("白天的压力"), tr("当晚 HRV")),
    Pair("effort", "score", True, tr("当天运动量"), tr("当晚睡眠评分")),
    Pair("effort", "hrv", True, tr("当天运动量"), tr("当晚 HRV")),
    Pair("steps", "score", True, tr("当天步数"), tr("当晚睡眠评分")),
    Pair("sitting", "score", True, tr("当天久坐时间"), tr("当晚睡眠评分")),
    Pair("bed", "sleep", False, tr("入睡时间"), tr("睡眠时长")),
    Pair("bed", "hrv", False, tr("入睡时间"), tr("当晚 HRV")),
    Pair("sleep", "tense", False, tr("睡眠时长"), tr("第二天的压力")),
    Pair("hrv", "tense", False, tr("夜间 HRV"), tr("第二天的压力")),
    Pair("sleep", "effort", False, tr("睡眠时长"), tr("第二天运动量")),
    Pair("sleep", "route", False, tr("睡眠时长"), tr("第二天同路线同速度的心率")),
    Pair("hrv", "route", False, tr("夜间 HRV"), tr("第二天同路线同速度的心率")),
)


LEVELS = ("clear", "hint", "none")


@dataclass(frozen=True)
class Relation:
    pair: Pair
    points: list[tuple[date, float, float]]  # 都是和平时的差
    r: float
    chance: float  # 校正后，碰巧出现这么强关系的概率
    level: str  # clear 较可靠；hint 有苗头：校正后还不能确定，或者只在一部分时间成立；none 看不出
    parts: list[tuple[date, date, float]]  # 按时间分三段，各段的起、止和相关系数
    groups: list[tuple[float, float, float]] = field(default_factory=list)  # x 从低到高三档：起、止、y 的中位数

    @property
    def steady(self) -> bool:
        return _steady(self.r, self.parts)


def _steady(r: float, parts: list[tuple[date, date, float]]) -> bool:
    return all((part if r > 0 else -part) >= FAINT for *_, part in parts)


def tense_share(row: dict[str, Any]) -> float | None:
    """清醒时测到压力的时间里，中、高压力占百分之几。睡着时几乎都是低压力，要先减掉。"""
    parts = [row.get(f"stress_{name}") for name in ("rest", "low", "medium", "high")]
    if row.get("sleep_min") is None or None in parts:
        return None
    awake = sum(parts) - row["sleep_min"]
    return min(100.0, 100 * (parts[2] + parts[3]) / awake) if awake >= MIN_AWAKE else None


def at_home(rows: Rows) -> Callable[[dict[str, Any]], bool]:
    zones = Counter(row["tz"] for row in rows.values() if row.get("tz") is not None)
    usual = zones.most_common(1)[0][0] if zones else None
    return lambda row: row.get("tz") is None or abs(row["tz"] - usual) <= AWAY


def series(rows: Rows, activities: list[dict[str, Any]], routes: Trend | None, today: date) -> dict[str, Series]:
    """今天还没过完，不算。在外地倒时差的日子也不算。"""
    home, days = at_home(rows), {}
    for key, row in rows.items():
        if (day := date.fromisoformat(key)) < today and home(row):
            days[day] = row
    found: dict[str, Series] = {
        name: {d: float(v) for d, row in days.items() if (v := row.get(column)) is not None}
        for name, column in (("score", "sleep_score"), ("hrv", "hrv"), ("steps", "steps"), ("sitting", "sedentary_min"), ("sleep", "sleep_min"))}
    found["tense"] = {d: v for d, row in days.items() if (v := tense_share(row)) is not None}
    found["bed"] = {d: (moment.hour * 60 + moment.minute - 720) % 1440 for d, row in days.items()
                    if row.get("start_ts") and (moment := local_time(row["start_ts"], row.get("tz")))}
    effort: dict[date, float] = dict.fromkeys((d for d, row in days.items() if row.get("max_hr")), 0.0)
    for item in activities:
        if (day := date.fromisoformat(item["day"])) in effort and (minutes := load.zone_minutes(item)):
            effort[day] += load.effort(minutes)
    found["effort"] = effort
    grouped: dict[date, list[float]] = {}
    for day, value in routes.points if routes else []:
        if day in days:
            grouped.setdefault(day, []).append(value)
    found["route"] = {d: statistics.fmean(v) for d, v in grouped.items()}
    return found


def detrend(values: Series) -> Series:
    """和平时的差：先减去前后两周的中位数，再减去每个星期几自己的平均；最后让中位数落在 0，图上的"平时"才准。"""
    days = sorted(values)
    found = {}
    for day in days:
        near = days[bisect_left(days, day - timedelta(days=SMOOTH)):bisect_left(days, day + timedelta(days=SMOOTH + 1))]
        found[day] = values[day] - statistics.median(values[d] for d in near)
    for weekday in range(7):
        if same := [d for d in days if d.weekday() == weekday]:
            usual = statistics.fmean(found[d] for d in same)
            for day in same:
                found[day] -= usual
    middle = statistics.median(found.values()) if found else 0
    return {day: value - middle for day, value in found.items()}


def _standard_ranks(values: list[float]) -> list[float]:
    """名次（并列取平均），再换算成平均 0、平方和 1，这样相乘求和就是相关系数。"""
    order, ranks, i = sorted(range(len(values)), key=values.__getitem__), [0.0] * len(values), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2
        i = j + 1
    middle = statistics.fmean(ranks)
    size = sum((v - middle) ** 2 for v in ranks) ** 0.5
    return [(v - middle) / size for v in ranks] if size else [0.0] * len(ranks)


def correlation(x: list[float], y: list[float]) -> float:
    return sum(map(mul, _standard_ranks(x), _standard_ranks(y)))


def _chance(x: list[float], y: list[float], r: float) -> float:
    """把 x 整周整周地打乱，看碰巧达到这么强的关系有多常见。"""
    x, y, n = _standard_ranks(x), _standard_ranks(y), len(x)
    count = n // 7
    blocks = [x[i * n // count:(i + 1) * n // count] for i in range(count)]
    rng, hits = random.Random(n), 0
    for _ in range(SHUFFLES):
        rng.shuffle(blocks)
        hits += abs(sum(map(mul, [v for block in blocks for v in block], y))) >= abs(r) - 1e-12
    return (hits + 1) / (SHUFFLES + 1)


def relations(data: dict[str, Series]) -> tuple[list[Relation], list[Pair]]:
    """每一对的结果，可靠的在前；以及数据还不够、没有判断的。"""
    flat, drafts, short = {name: detrend(values) for name, values in data.items()}, [], []
    for pair in PAIRS:
        back = timedelta(days=int(pair.before))
        days = [d for d in sorted(data[pair.y]) if d - back in data[pair.x]]
        if len(days) < MIN_PAIRS:
            short.append(pair)
            continue
        x, y = [flat[pair.x][d - back] for d in days], [flat[pair.y][d] for d in days]
        cuts = [len(days) * i // 3 for i in range(4)]
        r, parts = correlation(x, y), [(days[a], days[b - 1], correlation(x[a:b], y[a:b])) for a, b in zip(cuts, cuts[1:])]
        drafts.append((_chance(x, y, r), pair, list(zip(days, x, y)), r, parts))
    found, worst = [], 0.0
    for i, (chance, pair, points, r, parts) in enumerate(sorted(drafts, key=lambda d: d[0])):
        worst = max(worst, min(1.0, chance * (len(drafts) - i)))
        steady = _steady(r, parts)
        level = "clear" if steady and worst < SURE else "hint" if worst < 0.05 or steady and chance < 0.05 else "none"
        found.append(Relation(pair, points, r, worst, level, parts, _groups(points)))
    return sorted(found, key=lambda f: (LEVELS.index(f.level), f.chance, -abs(f.r))), short


def _groups(points: list[tuple[date, float, float]]) -> list[tuple[float, float, float]]:
    ordered = sorted((x, y) for _, x, y in points)
    cuts = [round(len(ordered) * i / 3) for i in range(4)]
    parts = [ordered[a:b] for a, b in zip(cuts, cuts[1:])]
    return [(p[0][0], p[-1][0], statistics.median(y for _, y in p)) for p in parts if p]


_KEPT: dict[tuple, tuple[list[Relation], list[Pair]]] = {}


def relations_of(rows: Rows, activities: list[dict[str, Any]], routes: Trend | None, today: date) -> tuple[list[Relation], list[Pair]]:
    """打乱检验要算一会儿；数据没变就用上次的结果。"""
    data = series(rows, activities, routes, today)
    key = tuple((name, tuple(values.items())) for name, values in data.items())
    if key not in _KEPT:
        _KEPT.clear()
        _KEPT[key] = relations(data)
    return _KEPT[key]
