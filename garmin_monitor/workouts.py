"""单次运动的评价和每周小结。比较对象永远是自己过去的同类运动。"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from .evidence import Finding
from .i18n import tr
from .load import Zones, effort, strain, strain_band, zone_minutes
from .parse import local_time

COMPARE_DAYS, MIN_SAME = 90, 5  # 和过去 90 天的同类运动比，至少要有 5 次
FAMILIES = (  # 佳明的类型名里含有这些词就归到一类
    (("treadmill", "indoor_running"), "treadmill", tr("跑步机")), (("trail_running",), "trail", tr("越野跑")), (("running",), "run", tr("跑步")),
    (("virtual_ride", "indoor_cycling"), "indoor_bike", tr("室内骑行")), (("cycling", "biking"), "bike", tr("骑行")),
    (("swimming",), "swim", tr("游泳")), (("hiking",), "hike", tr("徒步")), (("walking",), "walk", tr("步行")),
    (("strength",), "strength", tr("力量训练")), (("yoga",), "yoga", tr("瑜伽")), (("pilates",), "pilates", tr("普拉提")),
    (("rowing",), "row", tr("划船")), (("elliptical",), "elliptical", tr("椭圆机")), (("hiit",), "hiit", tr("间歇训练")),
    (("skiing", "snowboard"), "ski", tr("滑雪")), (("tennis", "badminton", "squash", "pickleball", "racket"), "racket", tr("球拍运动")),
    (("soccer", "basketball", "volleyball"), "ball", tr("球类")), (("cardio",), "cardio", tr("有氧训练")),
)
RUNS = ("run", "trail", "treadmill")
BESTS = ((1000, tr("1 公里")), (5000, tr("5 公里")), (10000, tr("10 公里")), (21098, tr("半程马拉松")), (42195, tr("全程马拉松")))
EFFECTS = ((5, tr("过量")), (4, tr("明显提高")), (3, tr("提高")), (2, tr("保持")), (1, tr("作用较小")), (0, tr("没有作用")))
ROUTE_KM, ROUTE_LENGTH = 0.3, 0.1  # 起点、终点各相差不到 300 米，距离相差不到一成，算同一条路线
SPIKES = ((2.0, "2.28"), (1.3, "1.52"), (1.1, "1.64"))


def family(kind: str) -> tuple[str, str]:
    """归类和中文名。"""
    return next(((key, name) for words, key, name in FAMILIES if any(w in kind for w in words)), (kind, tr("其他运动")))


def sport(kind: str) -> str:
    """手表设置心率区间时用的运动名。"""
    key = family(kind)[0]
    return "RUNNING" if key in RUNS else {"bike": "CYCLING", "indoor_bike": "CYCLING", "swim": "SWIMMING"}.get(key, "DEFAULT")


def title(item: dict[str, Any]) -> str:
    return item.get("name") or family(item["type"])[1]


def pace(speed: float) -> str:
    """每公里用时。"""
    seconds = round(1000 / speed)
    return f"{seconds // 60}:{seconds % 60:02d}"


def duration(seconds: float) -> str:
    total = round(seconds)
    h, m, s = total // 3600, total % 3600 // 60, total % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def speed_text(item: dict[str, Any]) -> tuple[str, str]:
    """数值和名称：跑步走路用配速，其余用时速。"""
    if not item.get("speed"):
        return "", ""
    if family(item["type"])[0] in (*RUNS, "walk", "hike"):
        return tr("{pace} /公里", pace=pace(item['speed'])), tr("平均配速")
    if family(item["type"])[0] == "swim":
        seconds = round(100 / item["speed"])
        return tr("{value}:{value2:02d} /100 米", value=seconds // 60, value2=seconds % 60), tr("平均配速")
    if item.get("distance") and item.get("moving") and moving(item):  # 等红灯的时间不算
        return tr("{value:.1f} 公里/时", value=item['distance'] / item['moving'] * 3.6), tr("移动速度")
    return tr("{value:.1f} 公里/时", value=item['speed'] * 3.6), tr("平均速度")


def effect_text(value: float | None) -> str:
    return next(text for floor, text in EFFECTS if value >= floor) if value is not None else ""


def intensity(minutes: list[float]) -> tuple[str, list[float]]:
    """按心率区间给这次运动定性，并返回轻松、中等、高强度三部分的比例。"""
    total = sum(minutes)
    shares = [sum(minutes[:2]) / total, minutes[2] / total, sum(minutes[3:]) / total]
    name = tr("高强度") if shares[2] >= 0.35 else tr("中等强度") if shares[1] + shares[2] >= 0.4 else tr("轻松")
    return name, shares


def unique(activities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """去掉重复记录：两条运动重叠了较短那条的一半以上时，只留有心率的；都有就留较长的。"""
    kept: list[dict[str, Any]] = []
    for item in sorted(activities, key=lambda a: (not a.get("avg_hr"), -(a.get("seconds") or 0))):
        start, length = item["start_ts"], item.get("seconds") or 0
        shared = (min(start + length, k["start_ts"] + (k.get("seconds") or 0)) - max(start, k["start_ts"]) for k in kept)
        if not any(s > 0.5 * min(length, k.get("seconds") or 0) for s, k in zip(shared, kept)):
            kept.append(item)
    return sorted(kept, key=lambda a: a["start_ts"])


def _apart(a: dict[str, Any], b: dict[str, Any], end: str) -> float:
    """两次运动的起点（或终点）相距多少公里。"""
    lat, lon, lat2, lon2 = a[f"{end}_lat"], a[f"{end}_lon"], b[f"{end}_lat"], b[f"{end}_lon"]
    return 111.2 * math.hypot(lat - lat2, (lon - lon2) * math.cos(math.radians(lat)))


def same_route(a: dict[str, Any], b: dict[str, Any]) -> bool:
    places = [x.get(f"{end}_{axis}") for x in (a, b) for end in ("start", "end") for axis in ("lat", "lon")]
    if None in places or not a.get("distance") or not b.get("distance") or family(a["type"])[0] != family(b["type"])[0]:
        return False
    return (abs(b["distance"] / a["distance"] - 1) <= ROUTE_LENGTH
            and _apart(a, b, "start") <= ROUTE_KM and _apart(a, b, "end") <= ROUTE_KM)


@dataclass
class Review:
    item: dict[str, Any]
    headline: str
    effort: float | None
    strain: float | None
    findings: list[Finding] = field(default_factory=list)


def _efficiency(item: dict[str, Any], resting: float | None) -> float | None:
    """每次"高出静息的心跳"前进多少米。只对户外跑步有意义：骑行受风和坡影响太大。"""
    speed = item.get("flat_speed") or item.get("speed")
    if family(item["type"])[0] != "run" or not (speed and resting and item.get("avg_hr")) or (item.get("seconds") or 0) < 600:
        return None
    net = item["avg_hr"] - resting
    return speed * 60 / net if net >= 25 else None


def review(item: dict[str, Any], history: list[dict[str, Any]], rows: dict[str, dict[str, Any]],
           track: dict[str, Any] | None = None, scores: dict[date, int] | None = None) -> Review:
    """history 是近一年的全部运动；rows 是每日数据；scores 是每天的恢复分。"""
    key, name = family(item["type"])
    day = date.fromisoformat(item["day"])
    minutes = zone_minutes(item)
    points = effort(minutes) if minutes else None
    level = strain(points) if points is not None else None
    before = [a for a in history if a["start_ts"] < item["start_ts"]]
    same = [a for a in before if family(a["type"])[0] == key and (day - date.fromisoformat(a["day"])).days <= COMPARE_DAYS]
    found: list[Finding] = []
    _route(item, before, rows, day, found)

    headline = name
    if minutes:
        kind, shares = intensity(minutes)
        headline = tr("{kind}{name}，总负荷{level}（{level2:.1f}）", kind=kind, name=name, level=strain_band(level), level2=level)
        past = [effort(z) for a in same if (z := zone_minutes(a))]
        if len(past) >= MIN_SAME:
            rank = sum(p < points for p in past) / len(past)
            word = tr("总用力比 {rank:.0%} 的次数多", rank=rank) if rank >= 0.5 else tr("总用力比 {value:.0%} 的次数少", value=1 - rank)
            found.append(Finding("info", tr("和过去 90 天的 {count} 次{name}相比，{word}。", count=len(past), name=name, word=word), "用力分"))
        found.append(Finding("info", tr("轻松、中等、高强度心率各占 {shares:.0%}、{shares2:.0%}、{shares3:.0%}。", shares=shares[0], shares2=shares[1], shares3=shares[2]), "强度分布"))
    else:
        found.append(Finding("info", tr("这次没有心率，算不出负荷，也不计入体能曲线。")))

    _spike(item, before, day, key, found)
    _records(item, before, found)
    _longest(item, before, key, name, found)
    if key == "swim":
        _swim(item, before, found)
    _economy(item, same, rows, day, found)
    if track:
        _drift(track, found)
    if key == "strength":
        _strength(item, same, found)
    _context(item, rows, day, level, scores or {}, found)
    found.sort(key=lambda f: ("warn", "good", "info").index(f.tone))
    return Review(item, headline, points, level, found)


def _spike(item, before, day, key, found) -> None:
    if key not in RUNS or not item.get("distance"):
        return
    runs = [a for a in before if family(a["type"])[0] in RUNS and a.get("distance")]
    recent = [a["distance"] for a in runs if (day - date.fromisoformat(a["day"])).days <= 30]
    if not recent:
        if runs:
            found.append(Finding("info", tr("过去 30 天没有跑过步，没法判断这次距离加得快不快。"), "单次距离"))
        return
    ratio = item["distance"] / max(recent)
    if ratio > 1.1:
        risk = next(r for floor, r in SPIKES if ratio > floor)
        found.append(Finding("warn", tr("这次比过去 30 天最长的一次多跑了 {value:.0%}。这种增幅的受伤率约为平时的 {risk} 倍，接下来几天别再加距离。",
                value=ratio - 1, risk=risk), "单次距离"))


def _records(item, before, found) -> None:
    for metres, name in BESTS:
        mine = item.get(f"best_{metres}")
        others = sorted(b for a in before if (b := a.get(f"best_{metres}")))
        if not mine or len(others) < 3:
            continue
        rank = sum(b <= mine for b in others) + 1
        if rank == 1:
            found.append(Finding("good", tr("近一年最快的 {name}：{mine}，快了 {value:.0f} 秒。", name=name, mine=duration(mine), value=others[0] - mine)))
        elif rank <= 3:
            found.append(Finding("good", tr("近一年第 {rank} 快的 {name}：{mine}。", rank=rank, name=name, mine=duration(mine))))


def _usual_resting(rows, day) -> float | None:
    values = [v for i in range(28) if (v := rows.get((day - timedelta(days=i)).isoformat(), {}).get("resting_hr"))]
    return statistics.median(values) if len(values) >= 7 else None


def _speed_gap(change: float) -> str:
    return tr("比平时快 {n:.0%}", n=change) if change > 0 else tr("比平时慢 {n:.0%}", n=-change)


def _economy(item, same, rows, day, found) -> None:
    mine = _efficiency(item, _usual_resting(rows, day))
    past = [e for a in same if (e := _efficiency(a, _usual_resting(rows, date.fromisoformat(a["day"]))))]
    if mine is None or len(past) < MIN_SAME:
        return
    change = _change(mine, past)
    if not change:
        found.append(Finding("info", tr("同样心率下的速度和平时差不多。"), "心率储备", True))
    else:
        compared, tone = (_speed_gap(change), "good" if change > 0 else "warn")
        found.append(Finding(tone, tr("同样心率下{compared}。", compared=compared) + (
            "" if change > 0 else tr("没恢复好、天热、逆风或路面差都可能造成。")), "心率储备", True))


def _change(mine: float, past: list[float]) -> float:
    """比过去的中位数高出多少；没有超出平时的波动就返回 0。"""
    usual = statistics.median(past)
    noise = 1.4826 * statistics.median(abs(p - usual) for p in past) / usual
    change = mine / usual - 1
    return change if abs(change) > max(0.03, 1.5 * noise) else 0.0


def moving(item: dict[str, Any]) -> float | None:
    """移动时间。算出来的平均速度接近最高速度时，说明佳明把移动时间记少了，不可信。"""
    seconds = item.get("moving") or item.get("seconds")
    if not seconds or (item.get("max_speed") and item.get("distance") and item["distance"] / seconds > 0.9 * item["max_speed"]):
        return None
    return seconds


def routes(items: list[dict[str, Any]], kind: str) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """把同一类运动按路线分组，每组附上路线的中间值，次数多的在前。

    从早到晚依次归到已有的路线，和路线的中间值比，不和某一次比；这样"第几次"只会往上加。
    """
    found: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for a in items:
        if family(a["type"])[0] != kind or not _placed(a):
            continue
        home = next((r for r in found if same_route(r[0], a)), None)
        if home is None:
            found.append((dict(a), [a]))
            continue
        home[1].append(a)
        for key in ("distance", "start_lat", "start_lon", "end_lat", "end_lon"):
            home[0][key] = statistics.median(m[key] for m in home[1])
        found.sort(key=lambda r: -len(r[1]))
    return found


def _placed(a: dict[str, Any]) -> bool:
    return a.get("start_lat") is not None and a.get("end_lat") is not None and bool(a.get("distance"))


def route_of(item: dict[str, Any], history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """和 item 走同一条路线的以往运动。"""
    if not _placed(item):
        return []
    return next((members for home, members in routes(history, family(item["type"])[0]) if same_route(home, item)), [])


def _route(item, before, rows, day, found) -> None:
    """同一条路线上和自己比。路况相近，骑行也能比较速度和心率。"""
    route = route_of(item, before)
    past = [a for a in route if moving(a)]
    mine = moving(item)
    if len(past) < MIN_SAME or not mine:
        return
    speed = {a["id"]: a["distance"] / moving(a) for a in past}
    now, usual = item["distance"] / mine, statistics.median(speed.values())
    rank = sum(v > now for v in speed.values()) + 1
    place = (tr("是最快的一次") if rank == 1 else tr("排第 {rank} 快", rank=rank) if rank <= 3 else
             tr("比 {value:.0%} 的次数快", value=sum(v < now for v in speed.values()) / len(speed)))
    on_foot = family(item["type"])[0] in (*RUNS, "walk", "hike")
    show = (lambda v: tr("{v} /公里", v=pace(v))) if on_foot else (lambda v: tr("{value:.1f} 公里/时", value=v * 3.6))
    found.append(Finding("good" if rank <= 3 and len(past) >= 10 else "info",
                         tr("这条路线近一年第 {value} 次：移动速度 {now}，平时 {usual}，{place}（移动 {mine}）。",
                                 value=len(route) + 1, now=show(now), usual=show(usual), place=place, mine=duration(mine))))

    beats = [a["avg_hr"] for a in past if a.get("avg_hr")]
    if not item.get("avg_hr") or len(beats) < MIN_SAME or mine < 0.7 * (item.get("seconds") or mine):
        return  # 停得太久，平均心率被休息时间拉低，不能比
    low = statistics.median(beats) - item["avg_hr"]
    if low > 25 and now > 0.85 * usual:
        found.append(Finding("warn", tr("平均心率比这条路线平时低 {low:.0f} 次，速度却差不多，多半是手表没测准（太松、太冷或没贴紧）。"
                "这次的负荷会偏低，不要当真。",
                low=low), own=True))
        return
    if family(item["type"])[0] == "run":
        return  # 跑步另有不限路线的比较

    def economy(a: dict[str, Any]) -> float | None:
        resting = _usual_resting(rows, date.fromisoformat(a["day"]))
        net = a["avg_hr"] - resting if resting and a.get("avg_hr") else 0
        return a["distance"] / moving(a) * 60 / net if net >= 25 and moving(a) >= 0.7 * a["seconds"] else None

    mine_now, others = economy(item), [e for a in past if (e := economy(a))]
    if mine_now is None or len(others) < MIN_SAME:
        return
    if change := _change(mine_now, others):
        why = "" if change > 0 else tr("没恢复好、逆风、天热或载重都可能造成。")
        found.append(Finding("good" if change > 0 else "info", tr("这条路线上，同样心率下{compared}。{why}", compared=_speed_gap(change), why=why), "心率储备", True))


def _longest(item, before, key, name, found) -> None:
    others = [a["distance"] for a in before if family(a["type"])[0] == key and a.get("distance")]
    if not item.get("distance") or len(others) < MIN_SAME:
        return
    rank = sum(d >= item["distance"] for d in others) + 1
    if rank <= 3:
        place = tr("最长") if rank == 1 else tr("第 {rank} 长", rank=rank)
        found.append(Finding("good", tr("近一年{place}的{name}：{value:.1f} 公里。", place=place, name=name, value=item['distance'] / 1000)))


def _swim(item, before, found) -> None:
    past = [a for a in before if a.get("pool") and a["pool"] == item.get("pool") and a.get("speed")]
    if not item.get("speed") or len(past) < 3:
        return
    text = tr("配速 {pace} /100 米，同样长度的泳池平时 {pace2}",
            pace=pace(item['speed'] * 10), pace2=pace(statistics.median(a['speed'] for a in past) * 10))
    strokes = [a["swolf"] for a in past if a.get("swolf")]
    if item.get("swolf") and strokes:
        text += tr("；SWOLF {swolf:.0f}，平时 {strokes:.0f}（每趟的秒数加划水次数，越低越省力）",
                swolf=item['swolf'], strokes=statistics.median(strokes))
    found.append(Finding("info", text + tr("。")))


def _drift(track, found) -> None:
    value = track.get("drift")
    if value is None:
        return
    if value < 5:
        found.append(Finding("good", tr("后半程心率与速度的脱节只有 {value:.1f}%，耐力撑得住这个强度。", value=max(value, 0)), "心率漂移", True))
    else:
        found.append(Finding("info" if value < 8 else "warn", tr("后半程同样的心率少出力 {value:.1f}%。可能是强度偏高、天热或缺水。", value=value), "心率漂移", True))


def _strength(item, same, found) -> None:
    if item.get("volume"):
        past = [a["volume"] for a in same if a.get("volume")]
        text = tr("总重量 {volume:,.0f} 公斤", volume=item['volume'])
        if len(past) >= 3:
            text += tr("，过去 90 天的中位数是 {past:,.0f} 公斤", past=statistics.median(past))
        found.append(Finding("info", text + tr("。")))
    found.append(Finding("info", tr("负荷按心率算，会低估力量训练对肌肉的刺激。"), "用力分"))


def _context(item, rows, day, level, scores, found) -> None:
    row, score = rows.get(day.isoformat(), {}), scores.get(day)
    if score is not None and score < 34 and level is not None and level >= 10:
        found.append(Finding("warn", tr("当天恢复分只有 {score}，却练到了{level}负荷。恢复差的日子更适合轻松活动。", score=score, level=strain_band(level)), "HRV 安排训练"))
    if row.get("sleep_min") and row["sleep_min"] < 360:
        found.append(Finding("info", tr("前一晚只睡了 {value:.1f} 小时，表现打折扣是正常的。", value=row['sleep_min'] / 60), "运动"))
    following = rows.get((day + timedelta(days=1)).isoformat(), {})
    if following.get("start_ts"):
        gap = (following["start_ts"] - item["start_ts"] - (item.get("seconds") or 0)) / 3600
        if 0 <= gap < 4 and level is not None and level >= 10:
            found.append(Finding("info", tr("结束 {gap:.1f} 小时后就睡了，可能影响了当晚的睡眠。", gap=gap), "晚间运动"))


# ---- 每周 ----
@dataclass
class Week:
    start: date
    seconds: float
    distances: dict[str, float]  # 中文名 → 米
    effort: float
    usual: float | None  # 前三周的平均用力分
    active: int  # 强度分钟数，高强度按两倍
    strength_days: int
    count: int


def week(day: date, activities: list[dict[str, Any]], rows: dict[str, dict[str, Any]]) -> Week:
    """day 所在的那一周，从周一算起。"""
    start = day - timedelta(days=day.weekday())
    mine = [a for a in activities if start <= date.fromisoformat(a["day"]) <= start + timedelta(days=6)]
    distances: dict[str, float] = {}
    for a in mine:
        if a.get("distance"):
            name = family(a["type"])[1]
            distances[name] = distances.get(name, 0) + a["distance"]
    def total(first: date) -> float:
        return sum(effort(z) for a in activities
                   if first <= date.fromisoformat(a["day"]) < first + timedelta(days=7) and (z := zone_minutes(a)))
    oldest = min((a["day"] for a in activities), default=None)
    usual = [total(start - timedelta(days=7 * i)) for i in (1, 2, 3)] if oldest and oldest <= (start - timedelta(days=21)).isoformat() else []
    active = sum(rows.get((start + timedelta(days=i)).isoformat(), {}).get("intensity_min") or 0 for i in range(7))
    lifted = {a["day"] for a in mine if family(a["type"])[0] == "strength"}
    return Week(start, sum(a.get("seconds") or 0 for a in mine), distances, total(start),
                statistics.fmean(usual) if usual else None, active, len(lifted), len(mine))


def week_findings(w: Week, today: date) -> list[Finding]:
    over = (today - w.start).days >= 6
    found = []
    if w.active >= 150:
        found.append(Finding("good", tr("强度活动 {active} 分钟，达到每周 150 分钟的建议", active=w.active) + (tr("，也超过了 300 分钟的上档。") if w.active > 300 else tr("。")), "活动量"))
    else:
        found.append(Finding("warn" if over else "info", tr("强度活动 {active} 分钟，离每周 150 分钟还差 {value} 分钟。", active=w.active, value=150 - w.active), "活动量"))
    if w.strength_days >= 2:
        found.append(Finding("good", tr("力量训练 {strength_days} 天，达到每周 2 天的建议。", strength_days=w.strength_days)))
    else:
        found.append(Finding("warn" if over else "info", tr("力量训练 {strength_days} 天，建议每周至少 2 天。", strength_days=w.strength_days)))
    if w.usual:
        ratio = w.effort / w.usual
        word = tr("多于平时") if ratio > 1.2 else tr("少于平时") if ratio < 0.8 else tr("和平时差不多")
        found.append(Finding("info", tr("用力分合计 {effort:.0f}，前三周平均 {usual:.0f}，{word}{part}。",
                effort=w.effort, usual=w.usual, word=word, part='' if over else tr('（本周还没过完）')), own=True))
    return found


def form_text(fitness: float, fatigue: float) -> str:
    """状态相对体能的比例。界限是训练圈的经验值，没有直接研究支持。"""
    if fitness < 1:
        return tr("训练量还太少，看不出趋势")
    share = (fitness - fatigue) / fitness
    if share < -0.3:
        return tr("疲劳明显高于体能，该安排轻松日")
    if share < -0.1:
        return tr("正在加量，疲劳在可接受的范围")
    if share <= 0.1:
        return tr("训练和恢复大致平衡")
    return tr("疲劳已消退，适合比赛或测试；长期这样体能会下降") if share > 0.25 else tr("比较轻快")


def zone_checks(zones_for: Callable[[str], Zones], activities: list[dict[str, Any]]) -> list[Finding]:
    """手表可以给骑行、跑步单独设区间，各自和自己的比。"""
    groups: dict[Zones, list[dict[str, Any]]] = {}
    for item in activities:
        groups.setdefault(zones_for(item["type"]), []).append(item)
    usual = zones_for("")
    return [found for zones, items in groups.items()
            if (found := zone_check(zones, items, "" if zones == usual else family(items[0]["type"])[1]))]


def zone_check(zones: Zones, activities: list[dict[str, Any]], name: str = "") -> Finding | None:
    """心率区间设置得不对，负荷就会整体偏高或偏低。"""
    if zones.guessed:
        return Finding("info", tr("还没拿到手表里的心率区间，先按最大心率 {top:.0f} 推算，负荷可能不准。", top=zones.top), own=True)
    over = [a["max_hr"] for a in activities if (a.get("max_hr") or 0) >= zones.top + 3]
    if len(over) < 2:  # 光电心率偶尔会读错，只有一次不算
        return None
    return Finding("warn", tr("手表里{name}的最大心率设的是 {top:.0f}，但近一年有 {count} 次{value}超过它，最高 {over:.0f}。"
            "设低了会让负荷偏高；如果那几次确实很累，可以在手表里改高。",
            name=name, top=zones.top, count=len(over), value=name or tr('运动'), over=max(over)), own=True)


def started(item: dict[str, Any]) -> datetime:
    return local_time(item["start_ts"], item.get("tz"))
