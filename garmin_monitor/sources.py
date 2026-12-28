"""数据源。两种数据源返回同样格式的 JSON，后面的代码不区分真假。

fetch(endpoint, start, end)：endpoint 是 daily / sleep / hrv / body_battery / activities / fitness / heart_rate /
hrv_night / detail / zones / fitness_age / track。heart_rate、hrv_night、detail、zones、fitness_age 只取一天（start == end）；
track 的 start 是运动编号，返回原始文件，没有文件时返回 None。
"""

from __future__ import annotations

import io
import math
import os
import random
import time as clock
import zipfile
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Protocol

from .i18n import tr

PAGE = 99
MAX_HR = 188  # 模拟数据里的最大心率


class SourceError(Exception):
    """单个接口失败，其他接口还可以继续。"""


class AuthError(SourceError):
    """密钥无效或过期，继续请求没有意义。"""


class RateLimited(SourceError):
    """被佳明限流，必须停下来等。"""


class Source(Protocol):
    throttle: float

    def fetch(self, endpoint: str, start: date, end: date) -> Any: ...


class GarminSource:
    """官方 Personal API。"""

    throttle = 0.4  # 两次请求之间的间隔（秒）

    def __init__(self, api_key: str, base_url: str, token_cache: Path) -> None:
        from garmin_personal_api import PersonalApiAuthenticator
        from garmin_personal_api.constants import BASE_URL_ENV_VAR

        os.environ[BASE_URL_ENV_VAR] = base_url  # 官方库只能用环境变量切换服务器
        self._key = api_key
        self._auth = PersonalApiAuthenticator(bearer_token_cache_file=token_cache)
        self._client: Any = None

    def _connect(self, force: bool = False) -> None:
        from garmin_personal_api import GarminPersonalApiClient, HttpError

        try:
            token = self._auth.obtain_token(self._key, force_refresh=force)
        except HttpError as exc:
            if exc.status_code in (400, 401, 403):
                raise AuthError(tr("密钥无效或已过期，请在设置里重新填写")) from exc
            raise
        if self._client is None:
            self._client = GarminPersonalApiClient(token.access_token)
        else:
            self._client.update_bearer_token(token.access_token)

    def fetch(self, endpoint: str, start: date, end: date) -> Any:
        import requests
        from garmin_personal_api import GarminPersonalApiError, HttpError

        try:
            # 每次都过一遍缓存：令牌 24 小时过期，程序可能连续运行好几天。
            self._connect()
            try:
                return self._call(endpoint, start, end)
            except HttpError as exc:
                if exc.status_code != 401:
                    raise
            self._connect(force=True)
            return self._call(endpoint, start, end)
        except HttpError as exc:
            if endpoint == "track" and exc.status_code in (400, 404):
                return None
            if exc.status_code == 429:
                raise RateLimited(tr("请求过于频繁，佳明暂时限流")) from exc
            if exc.status_code == 401:
                raise AuthError(tr("密钥无效或已过期，请在设置里重新填写")) from exc
            raise SourceError(tr("佳明返回错误 {status_code}", status_code=exc.status_code)) from exc
        except requests.RequestException as exc:
            raise SourceError(tr("连不上佳明服务器，请检查网络")) from exc
        except GarminPersonalApiError as exc:
            raise SourceError(tr("佳明接口异常：{exc}", exc=exc)) from exc

    def _call(self, endpoint: str, start: date, end: date) -> Any:
        client = self._client
        if endpoint == "heart_rate":
            return client.get_daily_heart_rate(start)
        if endpoint == "hrv_night":
            return client.get_daily_hrv(start)
        if endpoint == "detail":  # 官方库没有包装这个接口
            return client.get("/usersummary-service/usersummary/daily", params={"calendarDate": start.isoformat()})
        if endpoint == "activities":
            return self._activities(start, end)
        if endpoint == "track":
            return client.download_activity(start)
        if endpoint == "zones":
            return client.get_heart_rate_zones()
        if endpoint == "fitness_age":
            return client.get_fitness_age(start)
        return {
            "daily": client.get_daily_summaries,
            "sleep": client.get_daily_sleep_summaries,
            "hrv": client.get_daily_hrv_summaries,
            "body_battery": client.get_daily_body_battery,
            "fitness": client.get_daily_vo2_max,
        }[endpoint](start, end)

    def _activities(self, start: date, end: date) -> list[Any]:
        """这个接口分页返回，一页最多 99 条。"""
        found: list[Any] = []
        while True:
            page = self._client.search_activities(start=len(found), limit=PAGE, start_date=start, end_date=end)
            page = page if isinstance(page, list) else []
            found += page
            if len(page) < PAGE:
                return found
            clock.sleep(self.throttle)


class DemoSource:
    """模拟数据：同一天每次生成的结果相同，只生成到"现在"为止。"""

    throttle = 0.0

    def __init__(self, now: datetime | None = None) -> None:
        self._fixed_now = now

    @property
    def now(self) -> datetime:
        return self._fixed_now or datetime.now()

    # ---- 每天的隐藏状态 ----
    def _strain(self, day: date) -> float:
        """0 左右波动的疲劳程度，受前几天影响。"""
        if day == self.now.date():
            return 1.8  # 最近一晚固定偏差，演示时简报才有内容
        return sum(0.6 ** lag * random.Random(f"s{day - timedelta(days=lag)}").gauss(0, 0.55)
                   for lag in range(8))

    def _worn(self, day: date) -> bool:
        return (self.now.date() - day).days not in (11, 38, 39)

    def _night(self, day: date) -> dict[str, Any] | None:
        """在 day 这天早上醒来的那次睡眠。"""
        rng = random.Random(f"n{day}")
        strain = self._strain(day)
        weekend = day.weekday() >= 5
        asleep = 7.3 * 60 - 34 * strain + (35 if weekend else 0) + rng.gauss(0, 16)
        awake = max(4, 18 + 9 * strain + rng.gauss(0, 6))
        wake = datetime.combine(day, time(7, 5)) + timedelta(
            minutes=(50 if weekend else 0) + rng.gauss(0, 14))
        if not self._worn(day) or wake > self.now:
            return None
        deep = asleep * min(0.27, max(0.08, 0.18 - 0.03 * strain + rng.gauss(0, 0.015)))
        rem = asleep * min(0.30, max(0.10, 0.22 - 0.02 * strain + rng.gauss(0, 0.02)))
        return {
            "start": wake - timedelta(minutes=asleep + awake), "end": wake,
            "asleep": asleep, "awake": awake, "deep": deep, "rem": rem,
            "light": asleep - deep - rem,
            "score": round(min(98, max(25, 80 - 11 * strain + rng.gauss(0, 3)))),
        }

    def _resting(self, day: date) -> int:
        return round(56 + 2.1 * self._strain(day) + random.Random(f"r{day}").gauss(0, 0.6))

    def _workout(self, day: date) -> tuple[datetime, datetime] | None:
        rng = random.Random(f"w{day}")
        if rng.random() > 0.45 or day == self.now.date():
            return None
        start = datetime.combine(day, time(18, 20)) + timedelta(minutes=rng.randint(-30, 50))
        return start, start + timedelta(minutes=rng.randint(30, 55))

    def _session(self, day: date) -> dict[str, Any] | None:
        """当天那次运动的细节：类型、每分钟心率、速度。"""
        workout = self._workout(day)
        if not workout or not self._worn(day):
            return None
        rng, rest = random.Random(f"a{day}"), self._resting(day)
        sport = rng.choices(("running", "cycling", "strength_training"), (7, 2, 1))[0]
        kind = "easy" if sport == "strength_training" else rng.choices(("easy", "tempo", "interval"), (6, 2, 2))[0]
        level = {"easy": 0.54, "tempo": 0.73, "interval": 0.72}[kind] + rng.gauss(0, 0.02)
        minutes = round((workout[1] - workout[0]).total_seconds() / 60)
        progress = max(0.0, 1 - (self.now.date() - day).days / 365)
        # 每一次"高出静息的心跳"能跑多少米；体能越好越大，疲劳时变小。
        per_beat = (2.05 + 0.25 * progress - 0.04 * self._strain(day) + rng.gauss(0, 0.05)) * (2.6 if sport == "cycling" else 1)
        drift = 0.0 if kind == "interval" else rng.uniform(0.0004, 0.0022)
        heart, speeds = [], []
        for i in range(minutes):
            wave = (0.13 if i % 5 < 3 else -0.13) if kind == "interval" and 10 <= i < minutes - 6 else 0
            speeds.append(per_beat * (MAX_HR - rest) * (level + wave + rng.gauss(0, 0.01)) / 60)
            share = (level + wave + drift * i) * min(1, 0.4 + i / 8) + rng.gauss(0, 0.012)
            heart.append(round(min(MAX_HR, rest + (MAX_HR - rest) * share)))
        speeds = [] if sport == "strength_training" else speeds
        return {"start": workout[0], "minutes": minutes, "sport": sport, "kind": kind, "heart": heart,
                "average": sum(heart) / minutes, "speeds": speeds, "ascent": rng.uniform(10, 70)}

    def _heart_points(self, day: date) -> list[tuple[datetime, int]]:
        if not self._worn(day):
            return []
        rng = random.Random(f"h{day}")
        rest, night, session = self._resting(day), self._night(day), self._session(day)
        bed = self._night(day + timedelta(days=1))
        bed_at = bed["start"] if bed else datetime.combine(day, time(23, 45))
        moment = datetime.combine(day, time())
        stop = min(moment + timedelta(days=1), self.now)
        points, drift, burst = [], 0.0, 0.0
        while moment < stop:
            drift = 0.93 * drift + rng.gauss(0, 1.3)
            burst = max(0.0, burst * 0.8 + (rng.uniform(12, 34) if rng.random() < 0.025 else 0))
            hour = moment.hour + moment.minute / 60
            if (night and moment < night["end"]) or moment >= bed_at:
                bpm = rest + 2 + 2.5 * math.cos((hour - 1) / 5) + drift * 0.5
            elif session and 0 <= (passed := (moment - session["start"]).total_seconds() / 60) < session["minutes"]:
                bpm = session["heart"][int(passed)]
            else:
                bpm = rest + 15 + 5 * math.sin((hour - 9) / 14 * math.pi) + drift + burst
            # 每天有一小段手表摘下来充电。
            if not (day.toordinal() % 3 == 0 and 12.4 <= hour < 13.2):
                points.append((moment, max(38, round(bpm))))
            moment += timedelta(minutes=2)
        return points

    def _battery_points(self, day: date) -> list[tuple[datetime, int]]:
        if not self._worn(day):
            return []
        strain, night = self._strain(day), self._night(day)
        midnight = datetime.combine(day, time())
        peak = min(100, max(30, 84 - 13 * strain + random.Random(f"b{day}").gauss(0, 3)))
        low, start = max(8, peak - 62), max(10, peak - 48)
        wake = night["end"] if night else midnight + timedelta(hours=7)
        points = []
        for step in range(0, 24 * 4):
            moment = midnight + timedelta(minutes=15 * step)
            if moment > self.now:
                break
            if moment < wake:
                level = start + (peak - start) * (moment - midnight) / (wake - midnight)
            else:
                level = peak - (peak - low) * min(1, (moment - wake) / timedelta(hours=16.2))
            points.append((moment, round(level)))
        return points

    # ---- 对外：与官方接口同样的 JSON ----
    def fetch(self, endpoint: str, start: date, end: date) -> Any:
        if endpoint == "zones":
            floors = {f"zone{i}Floor": round(MAX_HR * (0.4 + i / 10)) for i in range(1, 6)}
            return [{"sport": "DEFAULT", "trainingMethod": "HR_MAX", "maxHeartRateUsed": MAX_HR,
                     "restingHeartRateUsed": 56, **floors}]
        if endpoint == "fitness_age":
            return [{"chronologicalAge": 35, "fitnessAge": 31.5, "achievableFitnessAge": 29.0}]
        if endpoint == "track":
            return self._track(date.fromordinal(int(start)))
        build = {"daily": self._daily, "sleep": self._sleep, "hrv": self._hrv,
                 "body_battery": self._battery, "heart_rate": self._heart, "hrv_night": self._hrv_night, "detail": self._detail,
                 "activities": self._activity, "fitness": self._vo2max}[endpoint]
        last = min(end, self.now.date())
        days = [start + timedelta(days=i) for i in range((last - start).days + 1)]
        items = [item for item in map(build, days) if item is not None]
        if endpoint == "daily":
            return {"data": items}
        if endpoint == "hrv":
            return {"hrvSummaries": items, "userProfilePk": 0}
        if endpoint in ("heart_rate", "hrv_night", "detail"):
            return items[0] if items else None
        return items

    def _daily(self, day: date) -> dict[str, Any]:
        base = {"calendarDate": day.isoformat(), "source": "garmin",
                "includesWellnessData": self._worn(day)}
        if not self._worn(day):
            return base | {"movement": {"steps": {"goal": 8000, "value": 0}}}
        rng, strain = random.Random(f"d{day}"), self._strain(day)
        heart = [bpm for _, bpm in self._heart_points(day)]
        battery = [level for _, level in self._battery_points(day)]
        elapsed = min(1.0, max(0.0, (self.now - datetime.combine(day, time(7))) / timedelta(hours=15)))
        workout = self._workout(day)
        steps = (rng.gauss(7200, 1500) + (3600 if workout else 0)) * elapsed
        active = round((workout[1] - workout[0]).total_seconds() / 60) if workout else 0
        return base | {
            "movement": {"steps": {"goal": 8000, "value": max(0, round(steps))}},
            "calories": {"burnedTotal": round(1650 * max(elapsed, 0.1) + steps * 0.04 + active * 8)},
            "heartRate": {"minValue": min(heart, default=None), "maxValue": max(heart, default=None),
                          "restingValue": self._resting(day)},
            "intensityMinutes": {"goal": 150, "moderate": active // 3, "vigorous": active - active // 3},
            "stress": _stress_parts(round(min(80, max(12, 31 + 7 * strain + rng.gauss(0, 2.5)))), elapsed),
            "bodyBattery": {"minValue": min(battery, default=None), "maxValue": max(battery, default=None),
                            "latestValue": battery[-1] if battery else None,
                            "chargedValue": max(0, max(battery) - battery[0]) if battery else None,
                            "drainedValue": max(battery) - battery[-1] if battery else None},
            "respiration": {"avgValue": round(14 + 0.4 * strain + rng.gauss(0, 0.4))},
            "pulseOx": {"avgValue": round(96 + rng.gauss(0, 0.7))},
        }

    def _sleep(self, day: date) -> dict[str, Any] | None:
        night = self._night(day)
        if night is None:
            return None
        seconds = {k: round(night[k] * 60) for k in ("deep", "light", "rem", "awake")}
        return {
            "calendarDate": day.isoformat(),
            "sleepTimeSeconds": seconds["deep"] + seconds["light"] + seconds["rem"],
            "sleepStartTimestampGMT": _utc_text(night["start"]),
            "sleepEndTimestampGMT": _utc_text(night["end"]),
            "deepSleepSeconds": seconds["deep"], "lightSleepSeconds": seconds["light"],
            "remSleepSeconds": seconds["rem"], "awakeSleepSeconds": seconds["awake"],
            "averageRespirationValue": round(14 + 0.3 * self._strain(day) + random.Random(f"p{day}").gauss(0, 0.3), 1),
            "avgHeartRate": self._resting(day) + 3, "napTimeSeconds": 0,
            "sleepNeed": self._need(day), "nextSleepNeed": self._need(day + timedelta(days=1)),
            **_score_parts(night),
        }

    def _need(self, day: date) -> dict[str, Any]:
        """佳明的睡眠需求：基线 8 小时，前一天练得多、前几晚睡得少就增加。"""
        before = day - timedelta(days=1)
        workout, nights = self._workout(before), [self._night(day - timedelta(days=i)) for i in (1, 2, 3)]
        short = sum(max(0, 450 - n["asleep"]) for n in nights if n)
        actual = 480 + (15 if workout else 0) + min(45, round(short / 5 / 15) * 15)
        return {"calendarDate": day.isoformat(), "baseline": 480, "actual": actual,
                "recommendedBedtimeStartMins": 1410 - (actual - 480), "recommendedBedtimeEndMins": 1440 - (actual - 480)}

    def _activity(self, day: date) -> dict[str, Any] | None:
        session = self._session(day)
        if session is None:
            return None
        start, seconds, speeds = session["start"], session["minutes"] * 60, session["speeds"]
        floors = [MAX_HR * share for share in (0.5, 0.6, 0.7, 0.8, 0.9)]
        zones = [0] * 6
        for bpm in session["heart"]:
            zones[sum(bpm >= f for f in floors)] += 60
        names = {"running": tr("跑步"), "cycling": tr("骑行"), "strength_training": tr("力量训练")}
        item = {
            "activityId": day.toordinal(), "activityName": tr("傍晚{names}", names=names[session['sport']]),
            "startTimeLocal": f"{start:%Y-%m-%d %H:%M:%S}", "startTimeGMT": f"{start.astimezone(UTC):%Y-%m-%d %H:%M:%S}",
            "activityType": {"typeKey": session["sport"]}, "duration": seconds, "elapsedDuration": seconds, "movingDuration": seconds * 0.99,
            "averageHR": round(session["average"]), "maxHR": max(session["heart"]), "calories": round(session["minutes"] * 9.5),
            "startLatitude": 10.0, "startLongitude": 20.0, "endLatitude": 10.0, "endLongitude": 20.0,
            "aerobicTrainingEffect": {"easy": 2.6, "tempo": 3.6, "interval": 3.9}[session["kind"]],
            "anaerobicTrainingEffect": {"easy": 0.1, "tempo": 0.9, "interval": 2.4}[session["kind"]],
            **{f"hrTimeInZone_{i}": zones[i] for i in range(1, 6)},
        }
        item |= {"activityTrainingLoad": round(sum(n * z for n, z in enumerate(zones)) / 60 * 0.9),
                 "differenceBodyBattery": -round(session["minutes"] * session["average"] / 600)}
        if session["sport"] == "strength_training":
            sets = max(6, session["minutes"] // 4)
            item |= {"totalSets": sets, "totalReps": sets * 10, "summarizedExerciseSets": [
                {"category": "SQUAT", "sets": sets // 2, "reps": sets * 5, "volume": sets * 5 * 50_000},
                {"category": "BENCH_PRESS", "sets": sets - sets // 2, "reps": sets * 5, "volume": sets * 5 * 35_000}]}
        if speeds:
            distance = sum(speeds) * 60
            item |= {"distance": distance, "averageSpeed": distance / seconds, "elevationGain": session["ascent"]}
            if session["sport"] == "running":
                item |= {f"fastestSplit_{m}": _best(speeds, m) for m in (1000, 5000, 10000) if distance >= m}
                item |= {"avgGradeAdjustedSpeed": distance / seconds * (1 + session["ascent"] / distance * 3),
                         "averageRunningCadenceInStepsPerMinute": 160 + 4 * distance / seconds,
                         "vO2MaxValue": round(self._vo2(day))}
        return item

    def _vo2(self, day: date) -> float:
        months = (self.now.date() - day).days / 30
        return 48 - 0.35 * months + 0.4 * math.sin(day.toordinal() / 17)

    def _vo2max(self, day: date) -> dict[str, Any] | None:
        session = self._session(day)
        if session is None or session["sport"] != "running":
            return None
        value = round(self._vo2(day), 1)
        return {"generic": {"calendarDate": day.isoformat(), "vo2MaxPreciseValue": value, "vo2MaxValue": round(value)},
                "cycling": None}

    def journal(self, days: int) -> dict[date, dict[str, int]]:
        """模拟的习惯日志：第二天状态差的晚上更可能喝了酒，让"日志"页有内容可看。"""
        found = {}
        for i in range(1, days + 1):
            day = self.now.date() - timedelta(days=i)
            rng, tired = random.Random(f"j{day}"), self._strain(day + timedelta(days=1)) > 0.5
            found[day] = {"alcohol": int(rng.random() < (0.55 if tired else 0.06)), "screen": int(rng.random() < 0.6),
                          "read": int(rng.random() < 0.3), "late_meal": int(rng.random() < 0.2)}
        return found

    def _track(self, day: date) -> bytes | None:
        """用官方库写一个真正的 FIT 文件，解析时走的路和真实数据一样。"""
        from garmin_fit_sdk import Encoder, Profile

        session = self._session(day)
        if session is None:
            return None
        encoder, number = Encoder(), Profile["mesg_num"]
        start = session["start"].astimezone(UTC)
        encoder.on_mesg(number["FILE_ID"], {"type": "activity", "manufacturer": "development", "product": 0,
                                            "time_created": start, "serial_number": 1})
        heart, speeds, distance = session["heart"], session["speeds"], 0.0
        total, bend = sum(speeds) * 60, 2 ** 31 / 180
        for second in range(0, session["minutes"] * 60, 5):
            index, share = divmod(second / 60, 1)
            index = int(index)
            following = heart[min(index + 1, len(heart) - 1)]
            record = {"timestamp": start + timedelta(seconds=second),
                      "heart_rate": round(heart[index] * (1 - share) + following * share)}
            if speeds:
                record |= {"distance": distance, "enhanced_speed": speeds[index],
                           "enhanced_altitude": 40 + session["ascent"] / 4 * (1 - math.cos(second / 700))}
                # 假的路线：绕一圈回到起点，边上带些弯。
                turn = 2 * math.pi * distance / total
                reach = total / 2 / math.pi / 111_000 * (0.8 + 0.13 * math.sin(3 * turn) + 0.05 * math.sin(11 * turn))
                record |= {"position_lat": round((10 + reach * math.sin(turn)) * bend),
                           "position_long": round((20 + reach * math.cos(turn) - total / 2 / math.pi / 111_000 * 0.8) * bend)}
                distance += speeds[index] * 5
            encoder.on_mesg(number["RECORD"], record)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{day.toordinal()}_ACTIVITY.fit", encoder.close())
        return packed.getvalue()

    def _hrv(self, day: date) -> dict[str, Any] | None:
        if self._night(day) is None:
            return None
        def value(d: date) -> float:
            return 52 - 6.5 * self._strain(d) + random.Random(f"v{d}").gauss(0, 2)
        week = [value(day - timedelta(days=i)) for i in range(7)]
        return {
            "calendarDate": day.isoformat(), "lastNightAvg": max(15, round(week[0])),
            "weeklyAvg": round(sum(week) / 7),
            "baseline": {"lowUpper": 41, "balancedLow": 45, "balancedUpper": 60, "markerValue": 0.5},
            "status": "BALANCED" if sum(week) / 7 >= 45 else "UNBALANCED",
        }

    def _hrv_night(self, day: date) -> dict[str, Any] | None:
        summary, night = self._hrv(day), self._night(day)
        if summary is None:
            return None
        rng, count = random.Random(f"g{day}"), int((night["end"] - night["start"]).total_seconds() // 300)
        wave, readings = 0.0, []
        for i in range(count):
            wave = 0.8 * wave + rng.gauss(0, 4)
            value = max(12, round(summary["lastNightAvg"] * (0.88 + 0.24 * i / count) + wave))
            readings.append({"hrvValue": value, "readingTimeGMT": _utc_text(night["start"] + timedelta(minutes=5 * i))})
        return {"hrvSummary": summary, "hrvReadings": readings}

    def _detail(self, day: date) -> dict[str, Any] | None:
        points, night = self._battery_points(day), self._night(day)
        if not points:
            return None
        rng, workout = random.Random(f"o{day}"), self._workout(day)
        elapsed = min(1.0, max(0.05, (self.now - datetime.combine(day, time(7))) / timedelta(hours=16)))
        busy = 45 if workout else 0
        sitting = rng.gauss(9.6 if day.weekday() < 5 else 7.4, 0.9) * 3600
        return {"calendarDate": day.isoformat(), "sedentarySeconds": round(sitting * elapsed),
                "activeSeconds": round(rng.gauss(95, 20) * 60 * elapsed), "highlyActiveSeconds": round(max(0, rng.gauss(12, 6) + busy) * 60 * elapsed),
                "bodyBatteryAtWakeTime": max(level for _, level in points) if night else None, "isJetLagDay": False}

    def _battery(self, day: date) -> dict[str, Any] | None:
        points = self._battery_points(day)
        if not points:
            return None
        keys = ("timestamp", "bodyBatteryStatus", "bodyBatteryLevel", "bodyBatteryVersion")
        return {
            "date": day.isoformat(),
            "bodyBatteryValueDescriptorDTOList": [
                {"bodyBatteryValueDescriptorIndex": i, "bodyBatteryValueDescriptorKey": k}
                for i, k in enumerate(keys)],
            "bodyBatteryValuesArray": [[_ms(t), "MEASURED", level, 2.0] for t, level in points],
            "bodyBatteryActivityEvent": self._battery_events(day, points),
        }

    def _battery_events(self, day: date, points: list[tuple[datetime, int]]) -> list[dict[str, Any]]:
        rng, night, session, midnight = random.Random(f"e{day}"), self._night(day), self._session(day), datetime.combine(day, time())
        spans = []
        if night:
            spans.append(("SLEEP", night["start"], (night["end"] - night["start"]).total_seconds() / 60, points[0][1] // 2 + 45))
        if day.weekday() < 5:
            spans.append(("STRESS", midnight + timedelta(minutes=rng.randint(570, 660)), rng.randint(40, 110), -rng.randint(4, 14)))
        if rng.random() < 0.5:
            spans.append(("RECOVERY", midnight + timedelta(minutes=rng.randint(1200, 1290)), rng.randint(20, 60), rng.randint(0, 3)))
        if session:
            spans.append(("ACTIVITY", session["start"], session["minutes"], -rng.randint(4, 12)))
        return [{"eventType": kind, "eventStartTimeGmt": _utc_text(start), "timezoneOffset": 0, "durationInMilliseconds": round(minutes * 60000),
                 "bodyBatteryImpact": impact} for kind, start, minutes, impact in spans if start <= self.now]

    def _heart(self, day: date) -> dict[str, Any] | None:
        points = self._heart_points(day)
        if not points:
            return None
        return {
            "calendarDate": {"localDate": day.isoformat()},
            "restingHeartRate": self._resting(day),
            "heartRateValueDescriptors": [{"index": 0, "key": "timestamp"}, {"index": 1, "key": "heartrate"}],
            "heartRateValues": [[_ms(t), bpm] for t, bpm in points],
        }


def _best(speeds: list[float], metres: float) -> float:
    """按每分钟的速度，算出跑完这段距离最快用了多少秒。"""
    marks = [0.0]
    for speed in speeds:
        marks.append(marks[-1] + speed * 60)
    best = math.inf
    for i, start in enumerate(marks):
        for j in range(i, len(speeds)):
            if marks[j + 1] >= start + metres:
                best = min(best, (j - i) * 60 + (start + metres - marks[j]) / speeds[j])
                break
    return best


def _stress_parts(level: int, elapsed: float) -> dict[str, Any]:
    """平均压力越高，处在中、高压力的时间越长。"""
    high, medium, low = level * level / 24_000, level / 260, 0.24
    shares = {"rest": 0.92 - high - medium - low, "low": low, "medium": medium, "high": high, "activity": 0.05}
    total = 24 * 3_600_000 * max(elapsed, 0.3)
    names = {"rest": "restDurationInMillis", "low": "lowStressDurationInMillis", "medium": "mediumStressDurationInMillis",
             "high": "highStressDurationInMillis", "activity": "activityDurationInMillis"}
    return {"avgLevel": level, **{names[k]: round(v * total) for k, v in shares.items()}}


def _score_parts(night: dict[str, Any]) -> dict[str, Any]:
    """睡眠评分的分项，格式同官方接口。"""
    def grade(value: float, *steps: float) -> str:
        return ("POOR", "FAIR", "GOOD", "EXCELLENT")[sum(value >= s for s in steps)]

    asleep, score = night["asleep"], night["score"]
    share = {k: round(100 * night[k] / asleep) for k in ("deep", "rem", "light")}
    wakes, stress = round(night["awake"] / 14), round(min(60, max(8, 58 - 0.5 * score)))
    ranges = {"deep": (16, 33), "rem": (21, 31), "light": (30, 64)}
    return {
        "awakeCount": wakes, "avgSleepStress": stress,
        "sleepScoreFeedback": ("POSITIVE_LONG_AND_DEEP" if score >= 80 else "NEGATIVE_SHORT_AND_NONRECOVERING"
                               if asleep < 360 else "NEGATIVE_NOT_RESTORATIVE" if score < 60 else "POSITIVE_CONTINUOUS"),
        "sleepScores": {
            "overall": {"value": score, "qualifierKey": grade(score, 60, 80, 90)},
            "totalDuration": {"qualifierKey": grade(asleep, 360, 420, 480), "optimalStart": 28800, "optimalEnd": 28800},
            "stress": {"qualifierKey": grade(-stress, -34, -25, -16), "optimalStart": 0, "optimalEnd": 15},
            "awakeCount": {"qualifierKey": grade(-wakes, -4, -2, -1), "optimalStart": 0, "optimalEnd": 1},
            "restlessness": {"qualifierKey": grade(score, 55, 72, 88)},
            **{f"{k}Percentage": {"value": v, "optimalStart": ranges[k][0], "optimalEnd": ranges[k][1],
                                  "qualifierKey": grade(-max(ranges[k][0] - v, v - ranges[k][1], 0), -8, -3, 0)}
               for k, v in share.items()},
        },
    }


def _ms(moment: datetime) -> int:
    return round(moment.timestamp() * 1000)


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.0")
