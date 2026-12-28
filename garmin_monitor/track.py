"""读手表的原始运动文件（FIT）：每公里分段、心率漂移、画图用的曲线、路线。位置只存在本机的数据库里。"""

from __future__ import annotations

import io
import statistics
import zipfile
from datetime import datetime
from typing import Any

from .i18n import tr

VERSION = 3  # 算法改动时加一，下次同步会用保存的文件重新计算
PAUSE = 30  # 两条记录相隔超过这么多秒算暂停
CHART_POINTS = 300
PATH_POINTS = 600
WARMUP = 10 * 60  # 算心率漂移时去掉的热身
STEADY = 30 * 60  # 热身之后至少还要有这么长
VARIATION = 0.12  # 每分钟速度的变异系数超过这个值，不算匀速

Sample = tuple[float | None, ...]  # 秒、心率、累计米、海拔、功率、纬度、经度；后两项可以没有


class BadFile(Exception):
    """文件不是 FIT，或者损坏。"""


def read(file: bytes) -> list[Sample]:
    """返回按时间排列的记录。时间是去掉暂停以后的秒数。"""
    from garmin_fit_sdk import Decoder, Stream

    if file[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(file)) as archive:
                names = [n for n in archive.namelist() if n.lower().endswith(".fit")]
                file = archive.read(names[0]) if names else b""
        except (zipfile.BadZipFile, OSError) as exc:
            raise BadFile("压缩包打不开") from exc
    try:
        decoder = Decoder(Stream.from_byte_array(bytearray(file)))
        if not decoder.is_fit():
            raise BadFile("不是 FIT 文件")
        messages, _ = Decoder(Stream.from_byte_array(bytearray(file))).read()
    except BadFile:
        raise
    except Exception as exc:  # 官方解析库对坏文件会抛出各种错误
        raise BadFile(tr("解析失败：{exc}", exc=exc)) from exc
    found: list[Sample] = []
    clock, last = 0.0, None
    for row in messages.get("record_mesgs", []):
        moment = row.get("timestamp")
        if not isinstance(moment, datetime):
            continue
        if last is not None:
            gap = (moment - last).total_seconds()
            if gap <= 0:
                continue
            clock += gap if gap <= PAUSE else 0
        last = moment
        altitude = row.get("enhanced_altitude", row.get("altitude"))
        values = [_number(v) for v in (row.get("heart_rate"), row.get("distance"), altitude, row.get("power"))]
        found.append((clock, *values, *_place(row.get("position_lat"), row.get("position_long"))))
    return found


def _place(lat: Any, lon: Any) -> tuple[float | None, float | None]:
    """FIT 用 2 的 31 次方表示 180 度。(0, 0) 是还没定位时的占位。"""
    lat, lon = _number(lat), _number(lon)
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return None, None
    lat, lon = lat * 180 / 2 ** 31, lon * 180 / 2 ** 31
    return (lat, lon) if abs(lat) <= 85 and abs(lon) <= 180 else (None, None)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def summarize(samples: list[Sample], wheels: bool = False) -> dict[str, Any]:
    """wheels 表示骑行。缺哪种数据，对应的项就是空的。"""
    metres = max((s[2] for s in samples if s[2] is not None), default=0)
    step = 5000 if wheels and metres >= 20_000 else 1000
    drift, why = _drift(_minutes(samples), wheels)
    return {"splits": _splits(samples, step), "step": step, "drift": drift, "drift_why": why,
            "chart": _chart(samples), "path": _path(samples)}


def _splits(samples: list[Sample], step: float) -> list[dict[str, float | None]]:
    points = [s for s in samples if s[2] is not None]
    if len(points) < 2 or points[-1][2] < step:
        return []
    splits, edge, began, beats, weight, climb = [], points[0][2] + step, points[0][0], 0.0, 0.0, 0.0
    floor = next((p[3] for p in points if p[3] is not None), None)
    for before, now in zip(points, points[1:]):
        span, moved = now[0] - before[0], now[2] - before[2]
        if now[3] is not None:
            floor = now[3] if floor is None else floor
            if now[3] >= floor + 2:  # 海拔有抖动，升高 2 米以上才算爬升
                climb, floor = climb + now[3] - floor, now[3]
            floor = min(floor, now[3])
        if now[1]:
            beats, weight = beats + now[1] * span, weight + span
        while moved > 0 and now[2] >= edge:
            at = before[0] + span * (edge - before[2]) / moved
            splits.append({"meters": step, "seconds": round(at - began, 1),
                           "hr": round(beats / weight) if weight else None, "up": round(climb)})
            began, edge, beats, weight, climb = at, edge + step, 0.0, 0.0, 0.0
    rest = points[-1][2] - (edge - step)
    if rest >= step * 0.2:
        splits.append({"meters": round(rest), "seconds": round(points[-1][0] - began, 1),
                       "hr": round(beats / weight) if weight else None, "up": round(climb)})
    return splits


def _minutes(samples: list[Sample]) -> list[tuple[float, float | None, float | None]]:
    """每分钟一条：平均心率、走了多少米、平均功率。"""
    buckets: dict[int, list[Sample]] = {}
    for sample in samples:
        buckets.setdefault(int(sample[0] // 60), []).append(sample)
    edges = {}
    for index, group in buckets.items():
        edges[index] = next((s[2] for s in group if s[2] is not None), None)
    found = []
    for index in sorted(buckets):
        hearts = [s[1] for s in buckets[index] if s[1]]
        watts = [s[4] for s in buckets[index] if s[4] is not None]
        start, end = edges[index], edges.get(index + 1)
        if hearts and index + 1 in edges:
            found.append((statistics.fmean(hearts), end - start if None not in (start, end) else None,
                          statistics.fmean(watts) if watts else None))
    return found


def _drift(minutes: list[tuple[float, float | None, float | None]], wheels: bool) -> tuple[float | None, str]:
    """后半程比前半程，同样的心率少输出了百分之几。只对匀速的长时间运动有意义。"""
    body = minutes[WARMUP // 60:]
    if len(body) < STEADY // 60:
        return None, f"热身之后要有 {STEADY // 60} 分钟以上才能算"
    power = all(m[2] for m in body)
    if wheels and not power:
        return None, "没有功率数据，而骑行的速度受风、坡和红绿灯影响太大"
    output = [m[2] if power else m[1] for m in body]
    if not all(output):
        return None, "没有连续的速度或功率"
    if statistics.pstdev(output) / statistics.fmean(output) > VARIATION:
        return None, "速度变化大，不是匀速运动"
    half = len(body) // 2
    first, second = (sum(output[a:b]) / sum(m[0] for m in body[a:b]) for a, b in ((0, half), (half, None)))
    return round(100 * (first - second) / first, 1), ""


def _chart(samples: list[Sample]) -> list[list[float | None]]:
    """[分钟, 心率, 米每秒, 海拔]，最多 300 点。"""
    if len(samples) < 2:
        return []
    width = max(samples[-1][0] / CHART_POINTS, 10)
    found, group, edge = [], [samples[0]], width
    for sample in samples[1:]:
        group.append(sample)
        if sample[0] >= edge or sample is samples[-1]:
            span, first, last = group[-1][0] - group[0][0], group[0][2], group[-1][2]
            hearts, heights = [s[1] for s in group if s[1]], [s[3] for s in group if s[3] is not None]
            found.append([round(sample[0] / 60, 2), round(statistics.fmean(hearts)) if hearts else None,
                          round((last - first) / span, 2) if span and None not in (first, last) else None,
                          round(statistics.fmean(heights), 1) if heights else None])
            group, edge = [sample], sample[0] + width
    return found


def _path(samples: list[Sample]) -> list[list[float | None]]:
    """[分钟, 纬度, 经度, 心率, 米每秒]，最多约 600 点。五位小数约 1 米。"""
    points = [s for s in samples if len(s) > 6 and s[5] is not None]
    if len(points) < 2:
        return []
    width, found, group = max((points[-1][0] - points[0][0]) / PATH_POINTS, 5), [], [points[0]]
    edge = points[0][0] + width
    for point in points[1:]:
        group.append(point)
        if point[0] < edge and point is not points[-1]:
            continue
        span, first, last = point[0] - group[0][0], group[0][2], point[2]
        beats = [s[1] for s in group if s[1]]
        found.append([round(point[0] / 60, 2), round(point[5], 5), round(point[6], 5), round(statistics.fmean(beats)) if beats else None,
                      round((last - first) / span, 2) if span and None not in (first, last) else None])
        group, edge = [point], point[0] + width
    start = points[0]
    return [[round(start[0] / 60, 2), round(start[5], 5), round(start[6], 5), start[1] and round(start[1]), found[0][4]], *found]
