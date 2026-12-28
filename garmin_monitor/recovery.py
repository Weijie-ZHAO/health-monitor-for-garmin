"""恢复分（0–100%）：夜间 HRV、静息心率、睡眠、呼吸各自和自己过去 30 晚比，加权合成。

50 分等于你自己的平时水平。权重和分数换算是本程序定的，和 WHOOP 的分数不能直接对比。
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .i18n import tr
from .load import strain_band

HISTORY, MIN_NIGHTS = 30, 14
SPREAD = 0.8  # 四项部分相关，合成后的波动比单项小
BANDS = ((67, "good", tr("恢复得好")), (34, "warning", tr("恢复一般")), (0, "critical", tr("恢复不足")))
ENOUGH_SLEEP, SLEEP_STEP = 0.85, 0.10  # 睡到需要量的 85% 记为平时水平，每差 10% 算一个标准差


@dataclass(frozen=True)
class Part:
    key: str
    label: str
    value: str
    usual: str
    push: float  # 对分数的推动：正数拉高，负数拉低

    @property
    def effect(self) -> str:
        return tr("拉高") if self.push >= 0.08 else tr("拉低") if self.push <= -0.08 else tr("平常")


@dataclass(frozen=True)
class Recovery:
    score: int
    parts: tuple[Part, ...]

    @property
    def band(self) -> tuple[str, str]:
        """颜色名和说法。"""
        return next((color, text) for floor, color, text in BANDS if self.score >= floor)


def _history(rows: dict[str, dict[str, Any]], key: str, day: date) -> list[float]:
    days = ((day - timedelta(days=i)).isoformat() for i in range(1, HISTORY + 1))
    return [v for d in days if (v := rows.get(d, {}).get(key)) is not None]


def _z(value: float, history: list[float], floor: float) -> float:
    return max(-3.0, min(3.0, (value - statistics.fmean(history)) / max(statistics.stdev(history), floor)))


def recovery(rows: dict[str, dict[str, Any]], day: date) -> Recovery | None:
    """没有当晚的 HRV，或历史不足 14 晚时返回 None。"""
    row = rows.get(day.isoformat(), {})
    waves = _history(rows, "hrv", day)
    if row.get("hrv") is None or len(waves) < MIN_NIGHTS:
        return None
    terms = [(0.5, _z(math.log(row["hrv"]), [math.log(v) for v in waves], 0.05), "hrv", tr("夜间 HRV"),
              tr("{hrv:.0f} 毫秒", hrv=row['hrv']), f"{math.exp(statistics.fmean(map(math.log, waves))):.0f}")]
    for weight, key, label, unit, floor, digits in ((0.2, "resting_hr", tr("静息心率"), tr("次/分"), 1.0, 0),
                                                    (0.1, "sleep_resp", tr("睡眠呼吸"), tr("次/分#呼吸"), 0.3, 1)):
        history = _history(rows, key, day)
        if row.get(key) is not None and len(history) >= MIN_NIGHTS:
            z = -_z(row[key], history, floor)
            z = min(z, 1.0) if key == "sleep_resp" else z  # 呼吸变慢不算恢复更好
            terms.append((weight, z, key, label, f"{row[key]:.{digits}f} {unit}", f"{statistics.fmean(history):.{digits}f}"))
    if row.get("sleep_min") and row.get("need_min"):
        share = row["sleep_min"] / row["need_min"]
        z = max(-3.0, min(1.0, (share - ENOUGH_SLEEP) / SLEEP_STEP))
        terms.append((0.2, z, "sleep", tr("睡眠"), tr("需要量的 {share:.0%}", share=share), f"{ENOUGH_SLEEP:.0%}"))
    total = sum(t[0] for t in terms)
    level = sum(t[0] * t[1] for t in terms) / total
    score = round(100 * statistics.NormalDist().cdf(level / SPREAD))
    return Recovery(min(99, max(1, score)),
                    tuple(Part(key, label, value, usual, w * z / total) for w, z, key, label, value, usual in terms))


def target_strain(score: int, recent: list[float]) -> tuple[float, float]:
    """今天适合的负荷范围。分档参照 WHOOP；再用自己最近 28 天的水平封顶，避免一下子加太多。"""
    low, high = (14.0, 18.0) if score >= 67 else (10.0, 14.0) if score >= 34 else (0.0, 10.0)
    if len(recent) >= 14:
        ceiling = statistics.quantiles(recent, n=10)[-1] + 1.5
        if high > ceiling:
            low, high = max(0.0, min(low, ceiling - 4)), max(ceiling, 4.0)
    return round(low, 1), round(high, 1)


def advice(score: int, target: tuple[float, float]) -> str:
    span = tr("负荷 {target:.0f}–{target2:.0f}", target=target[0], target2=target[1]) if target[0] else tr("负荷不超过 {target:.0f}", target=target[1])
    if score >= 67:
        return tr("可以安排强度训练，{span}（{strain_band}）。", span=span, strain_band=strain_band(target[1] - 0.1))
    if score >= 34:
        return tr("正常训练即可，{span}。想练强度，先看热身时的感觉。", span=span)
    return tr("今天只做轻松活动，{span}，早点睡。", span=span)
