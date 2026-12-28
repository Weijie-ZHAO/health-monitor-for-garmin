"""把 Personal API 的 JSON 拆成"每天一份"，再取出要用的指标。

字段名来自官方接口文档（Swagger 1.0.0）。任何字段都可能缺失，缺了就记为空。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from .i18n import tr

Json = Any
Points = list[tuple[float, float]]


def to_ts(value: Any) -> float | None:
    """毫秒/秒时间戳，或不带时区的 UTC 时间字符串 → 秒。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    if isinstance(value, dict):
        return to_ts(value.get("date"))
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()


def _offset(local: Any, utc: Any) -> float | None:
    """当时当地的时间比 UTC 早多少分钟。"""
    local, utc = to_ts(local), to_ts(utc)
    minutes = round((local - utc) / 60) if local is not None and utc is not None else None
    return minutes if minutes is not None and abs(minutes) <= 14 * 60 else None


def day_offsets(start_local: Any, start_utc: Any, end_local: Any, end_utc: Any) -> tuple[float | None, float | None]:
    """佳明给这一天定的起止时刻，各比 UTC 早多少分钟；出行和换夏令时那天，两头不一样。"""
    return _offset(start_local, start_utc), _offset(end_local, end_utc)


def local_time(ts: float, tz: float | None) -> datetime:
    """按记录时所在的时区换算；没有记下时区时用电脑的。出国那几天，两者会差好几个小时。"""
    return datetime.fromtimestamp(ts) if tz is None else datetime.fromtimestamp(ts, UTC).replace(tzinfo=None) + timedelta(minutes=tz)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _positive(value: Any) -> Any:
    """佳明用 0 或负数表示"没有测到"。"""
    return value if isinstance(value, (int, float)) and value > 0 else None


def _minutes(seconds: Any) -> float | None:
    return round(seconds / 60, 1) if isinstance(seconds, (int, float)) and seconds >= 0 else None


def split_days(endpoint: str, payload: Json) -> dict[str, Json]:
    """范围接口返回的列表 → {日期: 当天的原始 JSON}。"""
    if endpoint == "daily":
        items, key = _dict(payload).get("data"), "calendarDate"
    elif endpoint == "hrv":
        items, key = _dict(payload).get("hrvSummaries"), "calendarDate"
    elif endpoint == "body_battery":
        items, key = payload, "date"
    elif endpoint == "fitness":
        items, key = [], "calendarDate"
        for item in payload if isinstance(payload, list) else []:  # 日期写在各项运动里面
            days = [_dict(v).get("calendarDate") for v in _dict(item).values()]
            items.append(_dict(item) | {"calendarDate": next((d for d in days if d), None)})
    else:
        items, key = payload, "calendarDate"
    days = {}
    for item in items if isinstance(items, list) else []:
        day = _dict(item).get(key)
        if isinstance(day, str) and len(day) >= 10:
            days[day[:10]] = item
    return days


def daily_row(item: Json) -> dict[str, Any]:
    heart, stress = _dict(item.get("heartRate")), _dict(item.get("stress"))
    battery, active = _dict(item.get("bodyBattery")), _dict(item.get("intensityMinutes"))
    steps = _dict(_dict(item.get("movement")).get("steps"))
    row = {
        "steps": steps.get("value"),
        "step_goal": _positive(steps.get("goal")),
        "resting_hr": _positive(heart.get("restingValue")),
        "min_hr": _positive(heart.get("minValue")),
        "max_hr": _positive(heart.get("maxValue")),
        "stress_avg": _positive(stress.get("avgLevel")),
        "bb_min": _positive(battery.get("minValue")),
        "bb_max": _positive(battery.get("maxValue")),
        "bb_latest": _positive(battery.get("latestValue")),
        "respiration_avg": _positive(_dict(item.get("respiration")).get("avgValue")),
        "spo2_avg": _positive(_dict(item.get("pulseOx")).get("avgValue")),
        "calories": _positive(_dict(item.get("calories")).get("burnedTotal")),
    }
    extra = {
        "active_calories": _dict(item.get("calories")).get("burnedActive"),
        "floors": _dict(_dict(item.get("movement")).get("floorsAscended")).get("value"),
        "bb_charged": battery.get("chargedValue"), "bb_drained": battery.get("drainedValue"),
        "spo2_min": _positive(_dict(item.get("pulseOx")).get("minValue")),
        "moderate_min": active.get("moderate"), "vigorous_min": active.get("vigorous"),
        **{f"stress_{name}": _minutes(ms / 1000 if isinstance(ms := stress.get(key), (int, float)) else None)
           for name, key in (("rest", "restDurationInMillis"), ("low", "lowStressDurationInMillis"),
                             ("medium", "mediumStressDurationInMillis"), ("high", "highStressDurationInMillis"))},
    }
    # 与佳明的算法一致：高强度分钟数按两倍计。
    if active:
        row["intensity_min"] = (active.get("moderate") or 0) + 2 * (active.get("vigorous") or 0)
    # 没戴手表的日子，步数和强度会是 0，不能当成真实数据。
    worn = [v for k, v in row.items() if k not in ("steps", "step_goal", "calories", "intensity_min")]
    if not row["steps"] and all(v is None for v in worn):
        return {}
    return row | extra


def sleep_row(item: Json) -> dict[str, Any]:
    if not _positive(item.get("sleepTimeSeconds")):
        return {}
    overall = _dict(_dict(item.get("sleepScores")).get("overall"))
    need, following = _dict(item.get("sleepNeed")), _dict(item.get("nextSleepNeed"))
    # 时间窗两端都是 0 表示手表没给建议，不是"零点"。
    window = [following.get("recommendedBedtimeStartMins"), following.get("recommendedBedtimeEndMins")]
    window = window if all(isinstance(v, (int, float)) for v in window) and any(window) else [None, None]
    return {
        "start_ts": to_ts(item.get("sleepStartTimestampGMT")),
        "end_ts": to_ts(item.get("sleepEndTimestampGMT")),
        "sleep_min": _minutes(item.get("sleepTimeSeconds")),
        "deep_min": _minutes(item.get("deepSleepSeconds")),
        "light_min": _minutes(item.get("lightSleepSeconds")),
        "rem_min": _minutes(item.get("remSleepSeconds")),
        "awake_min": _minutes(item.get("awakeSleepSeconds")),
        "sleep_score": _positive(overall.get("value")),
        "nap_min": _minutes(item.get("napTimeSeconds")),
        "awake_count": item.get("awakeCount"),
        "sleep_stress": _positive(item.get("avgSleepStress")),
        "sleep_hr": _positive(item.get("avgHeartRate")),
        "sleep_resp": _positive(item.get("averageRespirationValue")),
        "sleep_spo2": _positive(item.get("averageSpO2Value")),
        "sleep_spo2_min": _positive(item.get("lowestSpO2Value")),
        "breathing": item.get("breathingDisruptionSeverity"),
        "need_min": _positive(need.get("actual")), "need_base": _positive(need.get("baseline")),
        "next_need": _positive(following.get("actual")), "bed_start": window[0], "bed_end": window[1],
        "tz": _offset(item.get("sleepStartTimestampLocal"), item.get("sleepStartTimestampGMT")),
    }


def hrv_row(item: Json) -> dict[str, Any]:
    baseline = _dict(item.get("baseline"))
    if not _positive(item.get("lastNightAvg")):
        return {}
    return {
        "hrv": item["lastNightAvg"],
        "hrv_weekly": _positive(item.get("weeklyAvg")),
        "hrv_low": _positive(baseline.get("balancedLow")),
        "hrv_high": _positive(baseline.get("balancedUpper")),
        "hrv_status": item.get("status"),
    }


def detail_row(item: Json) -> dict[str, Any]:
    """单日汇总里才有的内容：久坐和活动时长、醒来时的身体电量。"""
    item = _dict(item)
    jet_lag = item.get("isJetLagDay")
    row = {"sedentary_min": _minutes(_positive(item.get("sedentarySeconds"))), "active_min": _minutes(item.get("activeSeconds")),
           "highly_active_min": _minutes(item.get("highlyActiveSeconds")), "bb_wake": _positive(item.get("bodyBatteryAtWakeTime")),
           "bb_sleep": _positive(item.get("bodyBatteryDuringSleep")), "wake_resp": _positive(item.get("avgWakingRespirationValue"))}
    if all(v is None or not v for v in row.values()):
        return {}
    return row | {"jet_lag": int(jet_lag) if isinstance(jet_lag, bool) else None}


def activity_row(item: Json) -> dict[str, Any] | None:
    """一次运动。没有编号或开始时间的不要。"""
    item = _dict(item)
    start, local = to_ts(item.get("startTimeGMT")), str(item.get("startTimeLocal") or "")
    if item.get("activityId") is None or start is None or len(local) < 10:
        return None
    return {
        "id": str(item["activityId"]), "day": local[:10], "start_ts": start,
        "type": str(_dict(item.get("activityType")).get("typeKey") or "other"), "name": item.get("activityName"),
        "distance": _positive(item.get("distance")), "seconds": _positive(item.get("duration")),
        "elapsed": _positive(item.get("elapsedDuration")), "moving": _positive(item.get("movingDuration")), "ascent": _positive(item.get("elevationGain")),
        "speed": _positive(item.get("averageSpeed")), "flat_speed": _positive(item.get("avgGradeAdjustedSpeed")),
        "avg_hr": _positive(item.get("averageHR")), "max_hr": _positive(item.get("maxHR")),
        "calories": _positive(item.get("calories")), "aerobic": _positive(item.get("aerobicTrainingEffect")),
        "anaerobic": _positive(item.get("anaerobicTrainingEffect")), "vo2max": _positive(item.get("vO2MaxValue")),
        "is_pr": int(bool(item.get("isPR") or item.get("pr"))),
        **{f"z{i}": _positive(item.get(f"hrTimeInZone_{i}")) for i in range(1, 6)},
        **{f"best_{m}": _positive(item.get(f"fastestSplit_{m}")) for m in (1000, 5000, 10000, 21098, 42195)},
        "device_load": _positive(item.get("activityTrainingLoad")), "battery": item.get("differenceBodyBattery"),
        "power": _positive(item.get("normPower")) or _positive(item.get("avgPower")),
        "cadence": _positive(item.get("averageRunningCadenceInStepsPerMinute"))
                   or _positive(item.get("averageBikingCadenceInRevPerMinute")),
        "sets": _positive(item.get("totalSets")), "reps": _positive(item.get("totalReps")),
        "volume": _volume(item.get("summarizedExerciseSets")),
        "start_lat": item.get("startLatitude"), "start_lon": item.get("startLongitude"),
        "end_lat": item.get("endLatitude"), "end_lon": item.get("endLongitude"),
        "swolf": _positive(item.get("averageSwolf")), "pool": _positive(item.get("poolLength")),
        "max_speed": _positive(item.get("maxSpeed")),
        "tz": _offset(item.get("startTimeLocal"), item.get("startTimeGMT")),
        "body": json.dumps(item, ensure_ascii=False),
    }


def _volume(sets: Any) -> float | None:
    """力量训练的总重量（公斤）：各组重量乘以次数之和。"""
    grams = [_positive(_dict(s).get("volume")) for s in sets if s] if isinstance(sets, list) else []
    return round(sum(g for g in grams if g) / 1000, 1) or None


def fitness_row(item: Json) -> dict[str, Any]:
    def value(sport: str) -> Any:
        block = _dict(item.get(sport))
        return _positive(block.get("vo2MaxPreciseValue")) or _positive(block.get("vo2MaxValue"))
    return {"vo2max": value("generic"), "vo2max_bike": value("cycling")}


def heart_zones(payload: Json) -> dict[str, dict[str, Any]]:
    """手表里设置的心率区间：{运动: {floors, max, rest, method}}。下限不是递增的不要。"""
    zones = {}
    for item in payload if isinstance(payload, list) else []:
        item = _dict(item)
        floors = [item.get(f"zone{i}Floor") for i in range(1, 6)]
        if all(_positive(f) for f in floors) and floors == sorted(set(floors)):
            zones[str(item.get("sport") or "DEFAULT")] = {
                "floors": floors, "max": _positive(item.get("maxHeartRateUsed")),
                "rest": _positive(item.get("restingHeartRateUsed")), "method": item.get("trainingMethod")}
    return zones


def fitness_age(payload: Json) -> dict[str, float] | None:
    item = _dict(payload[0] if isinstance(payload, list) and payload else payload)
    if not _positive(item.get("fitnessAge")):
        return None
    return {"age": item["fitnessAge"], "real": _positive(item.get("chronologicalAge")),
            "best": _positive(item.get("achievableFitnessAge")), "before": _positive(item.get("previousFitnessAge"))}


def _points(rows: Any, ts_index: int, value_index: int) -> Points:
    points = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, list) or len(row) <= max(ts_index, value_index):
            continue
        ts, value = to_ts(row[ts_index]), _positive(row[value_index])
        if ts is not None and value is not None:
            points[ts] = float(value)
    return sorted(points.items())


def heart_rate_points(item: Json) -> Points:
    columns = {
        str(_dict(d).get("key", "")).lower(): _dict(d).get("index")
        for d in _dict(item).get("heartRateValueDescriptors") or []
    }
    return _points(
        _dict(item).get("heartRateValues"),
        _index(columns.get("timestamp"), 0), _index(columns.get("heartrate"), 1),
    )


def hrv_points(item: Json) -> Points:
    """夜里每 5 分钟一个 HRV。"""
    found = []
    for reading in _dict(item).get("hrvReadings") or []:
        ts, value = to_ts(_dict(reading).get("readingTimeGMT")), _positive(_dict(reading).get("hrvValue"))
        if ts is not None and value is not None:
            found.append((ts, float(value)))
    return sorted(set(found))


def body_battery_points(item: Json) -> Points:
    columns = {
        str(_dict(d).get("bodyBatteryValueDescriptorKey", "")).lower():
            _dict(d).get("bodyBatteryValueDescriptorIndex")
        for d in _dict(item).get("bodyBatteryValueDescriptorDTOList") or []
    }
    return _points(
        _dict(item).get("bodyBatteryValuesArray"),
        _index(columns.get("timestamp"), 0), _index(columns.get("bodybatterylevel"), 1),
    )


def battery_events(item: Json) -> list[tuple[float, float, str, int | None]]:
    """身体电量里的事件：开始、结束、种类（SLEEP / NAP / ACTIVITY / STRESS / RECOVERY）、电量变化。"""
    found = []
    for event in _dict(item).get("bodyBatteryActivityEvent") or []:
        event = _dict(event)
        start, length, impact = to_ts(event.get("eventStartTimeGmt")), event.get("durationInMilliseconds"), event.get("bodyBatteryImpact")
        if start is not None and isinstance(length, (int, float)) and length > 0:
            found.append((start, start + length / 1000, str(event.get("eventType")), impact if isinstance(impact, int) else None))
    return found


def _index(value: Any, default: int) -> int:
    return value if isinstance(value, int) and value >= 0 else default


ROWS = {"daily": daily_row, "sleep": sleep_row, "hrv": hrv_row, "fitness": fitness_row, "detail": detail_row}
