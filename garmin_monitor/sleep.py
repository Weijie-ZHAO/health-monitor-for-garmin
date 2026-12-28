"""睡眠评价：佳明的总分和分项，加上睡够没有、规律度、效率、睡眠压力和睡眠债。"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from .analysis import hours
from .evidence import Finding
from .i18n import sentence, tr
from .parse import local_time

GRADES = {"EXCELLENT": (tr("优秀"), "good"), "GOOD": (tr("良好"), "good"), "FAIR": (tr("一般"), "warning"), "POOR": (tr("较差"), "critical")}
PARTS = (("totalDuration", tr("时长")), ("deepPercentage", tr("深睡")), ("remPercentage", "REM"), ("lightPercentage", tr("浅睡")),
         ("stress", tr("睡眠压力")), ("awakeCount", tr("清醒次数")), ("restlessness", tr("躁动")))
FEEDBACK = {  # 佳明给出的总体说法，只翻译含义明确的词
    "HIGHLY_RECOVERING": tr("恢复作用很强"), "OPTIMAL_STRUCTURE": tr("结构理想"), "RECOVERING": tr("有恢复作用"), "DEEP": tr("睡得深"),
    "REFRESHING": tr("睡得解乏"), "CONTINUOUS": tr("睡得连续"), "CALM": tr("睡得平静"), "NOT_RESTORATIVE": tr("恢复作用不足"),
    "LIGHT": tr("睡得浅"), "NOT_REFRESHING": tr("不够解乏"), "DISCONTINUOUS": tr("不连续"), "RESTLESS": tr("不安稳"),
    "POOR_QUALITY": tr("质量差"), "POOR_STRUCTURE": tr("结构不好"), "NONRECOVERING": tr("没有恢复作用"),
    "NOT_ENOUGH_REM": tr("REM 不足"), "TOO_MUCH_REM": tr("REM 偏多"),
}
DEBT_NIGHTS = 7


@dataclass(frozen=True)
class ScorePart:
    label: str
    value: str
    ideal: str
    grade: str
    color: str


def grade(score: float) -> tuple[str, str]:
    """佳明的分档：90 优秀，80 良好，60 一般。"""
    return GRADES["EXCELLENT" if score >= 90 else "GOOD" if score >= 80 else "FAIR" if score >= 60 else "POOR"]


def score_parts(body: dict[str, Any] | None, row: dict[str, Any]) -> list[ScorePart]:
    """佳明评分的分项。理想范围由佳明按年龄给出；手表没给的项不显示。"""
    scores = (body or {}).get("sleepScores")
    found = []
    for key, label in PARTS:
        item = scores.get(key) if isinstance(scores, dict) else None
        known = GRADES.get(str(item.get("qualifierKey")).upper()) if isinstance(item, dict) else None
        if not known:
            continue
        low, high = item.get("optimalStart"), item.get("optimalEnd")
        ranged = low is not None and high is not None
        if key == "totalDuration":
            value, ideal = hours(row.get("sleep_min") or 0), tr("{value:.0f} 小时", value=high / 3600) if high else ""
        elif key == "stress":
            value, ideal = f"{row['sleep_stress']:.0f}" if row.get("sleep_stress") else "", f"{low:.0f}–{high:.0f}" if ranged else ""
        elif key == "awakeCount":
            value = tr("{awake_count} 次", awake_count=row['awake_count']) if row.get("awake_count") is not None else ""
            ideal = tr("不超过 {high:.0f} 次", high=high) if ranged else ""
        elif key == "restlessness":
            value, ideal = "", ""
        else:
            share = item.get("value")
            value = f"{share:.0f}%" if share is not None else ""
            ideal = f"{low:.0f}–{high:.0f}%" if ranged else ""
        found.append(ScorePart(label, value, ideal, *known))
    return found


def feedback(body: dict[str, Any] | None) -> str:
    """把 NEGATIVE_LONG_BUT_LIGHT 这类代码说成中文；不认识的不显示。"""
    code = str((body or {}).get("sleepScoreFeedback") or "")
    code = code.removeprefix("POSITIVE_").removeprefix("NEGATIVE_")
    start = ""
    for prefix, text in (("LONG_AND_", tr("睡得久，")), ("LONG_BUT_", tr("睡得久，但")), ("SHORT_BUT_", tr("睡得少，但")), ("SHORT_AND_", tr("睡得少，"))):
        if code.startswith(prefix):
            code, start = code.removeprefix(prefix), text
    return sentence(start + FEEDBACK[code]) if code in FEEDBACK else ""


def efficiency(row: dict[str, Any]) -> float | None:
    if row.get("sleep_min") is None or row.get("awake_min") is None:
        return None
    return row["sleep_min"] / (row["sleep_min"] + row["awake_min"])


def _window(row: dict[str, Any], day: date, local: bool = False) -> tuple[float, float] | None:
    """入睡和醒来，从前一天中午起算的分钟数。

    local 表示按当地时钟。算规律指数时不用它：倒时差本来就是作息不规律。
    """
    if not row.get("start_ts") or not row.get("end_ts"):
        return None
    noon = datetime.combine(day - timedelta(days=1), datetime.min.time()) + timedelta(hours=12)
    start, end = ((local_time(row[k], row.get("tz") if local else None) - noon).total_seconds() / 60 for k in ("start_ts", "end_ts"))
    return (start, end) if 0 <= start < end <= 1440 else None


def regularity(rows: dict[str, dict[str, Any]], day: date, nights: int = 7) -> float | None:
    """睡眠规律指数：相隔 24 小时的两个时刻，同为睡着或同为醒着的比例，换算到 -100–100。

    只用入睡和醒来时间，不算夜里短暂醒来，所以会比论文里的数值略高。
    """
    windows = {i: w for i in range(nights + 1)
               if (w := _window(rows.get((day - timedelta(days=i)).isoformat(), {}), day - timedelta(days=i)))}
    same = []
    for i in range(nights):
        if i in windows and i + 1 in windows:
            (a, b), (c, d) = windows[i], windows[i + 1]
            both = max(0, min(b, d) - max(a, c))
            same.append(1 - ((b - a) + (d - c) - 2 * both) / 1440)
    return 200 * statistics.fmean(same) - 100 if len(same) >= 4 else None


def debt(rows: dict[str, dict[str, Any]], day: date) -> float | None:
    """最近 7 晚比基线需求少睡的总分钟数。多睡的晚上可以抵掉，小睡也算；至少要有 5 晚数据。"""
    gaps = []
    for i in range(DEBT_NIGHTS):
        row = rows.get((day - timedelta(days=i)).isoformat(), {})
        if row.get("sleep_min") is not None and row.get("need_base"):
            gaps.append(row["need_base"] - row["sleep_min"] - (row.get("nap_min") or 0))
    return max(0.0, sum(gaps) / len(gaps) * DEBT_NIGHTS) if len(gaps) >= 5 else None


def bed_window(row: dict[str, Any]) -> str:
    """手表建议今晚几点上床。"""
    if row.get("bed_start") is None or row.get("bed_end") is None:
        return ""
    return "–".join(f"{int(v) // 60 % 24:02d}:{int(v) % 60:02d}" for v in (row["bed_start"], row["bed_end"]))


def late_exercise(activities: list[dict[str, Any]], row: dict[str, Any]) -> tuple[dict[str, Any], float] | None:
    """入睡前 12 小时内最后一次运动，以及它结束到入睡隔了几小时。"""
    start = row.get("start_ts")
    if not start:
        return None
    ends = [(a["start_ts"] + (a.get("seconds") or 0), a) for a in activities]
    before = [(end, a) for end, a in ends if start - 12 * 3600 <= end <= start]
    if not before:
        return None
    end, item = max(before, key=lambda pair: pair[0])
    return item, (start - end) / 3600


def review(rows: dict[str, dict[str, Any]], day: date, activities: list[dict[str, Any]]) -> list[Finding]:
    """对一晚睡眠的评价，最要紧的在前面。"""
    row = rows.get(day.isoformat(), {})
    if row.get("sleep_min") is None:
        return []
    found: list[Finding] = []
    minutes, need = row["sleep_min"], row.get("need_min")
    if minutes < 420:
        found.append(Finding("warn", tr("睡了 {minutes}，不到成人建议的 7 小时。", minutes=hours(minutes)), "睡眠时长"))
    else:
        found.append(Finding("good", tr("睡了 {minutes}，达到成人建议的 7 小时。", minutes=hours(minutes)), "睡眠时长"))
    if need and minutes < need - 15:
        found.append(Finding("info", tr("佳明估算你昨晚需要 {need}，还差 {hours}。", need=hours(need), hours=hours(need - minutes))))
    owed = debt(rows, day)
    if owed is not None and owed >= 180:
        found.append(Finding("warn", tr("最近 7 晚一共少睡约 {owed}。连续睡不够，状态变差时自己往往察觉不到。", owed=hours(owed)), "连续睡不够", True))
    share = efficiency(row)
    if share is not None:
        awake = row["awake_min"]
        good = share >= 0.85 and awake <= 20
        text = tr("入睡后有 {share:.0%} 的时间睡着，清醒 {awake:.0f} 分钟", share=share, awake=awake)
        found.append(Finding("good" if good else "warn", text + (tr("，达到标准。") if good else tr("，标准是至少 85%、不超过 20 分钟。")), "睡眠效率"))
    steady = regularity(rows, day)
    if steady is not None:
        tone = "good" if steady >= 81 else "info" if steady >= 74 else "warn"
        word = tr("高于") if steady >= 81 else tr("低于")
        found.append(Finding(tone, tr("最近 7 晚作息规律指数 {steady:.0f}，{word}研究人群的中位数 81。", steady=steady, word=word), "规律度"))
    late = late_exercise(activities, row)
    if late and late[1] < 4:
        found.append(Finding("info", tr("运动结束 {late:.1f} 小时后就睡了。间隔不到 4 小时、强度又高时，容易睡得晚、睡得浅。", late=late[1]), "晚间运动"))
    if row.get("deep_min") is not None:
        found.append(Finding("info", tr("深睡和 REM 的数字误差较大，看几周的趋势，不要纠结某一晚。"), "分期误差"))
    return found
