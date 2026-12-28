"""提醒规则：昨晚没睡好时的一天安排、就寝、久坐、静坐心率偏高。

只做计算，不碰界面和系统接口。每条建议的依据写在 SOURCES 里；标了"本程序的取舍"的数字没有直接研究支持。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from .activity import Activity
from .analysis import METRICS, assess, hours, load_rows, morning_brief
from .config import Settings
from .db import Store
from .evidence import SOURCES
from .i18n import sentence, tr
from .parse import local_time

SEVERE, SHORT = 5 * 60, 6 * 60  # 分钟
POOR_SCORE = 60  # 佳明把 60 分以下定为"较差"
EARLIER = (0, 30, 45, 60)  # 各档没睡好时，今晚提前多少分钟睡（本程序的取舍）
LEAVE_EARLY = {2: 30, 3: 60}  # 提前多少分钟下班（本程序的取舍）
CAFFEINE = timedelta(hours=8, minutes=48)

BREAK = 5 * 60  # 离开这么多秒算休息过，重新计时
WATCHING = 60 * 60  # 放视频时最多容许这么久不动键鼠
GAP = 10 * 60  # 两条提醒至少隔这么久
SNOOZE = 10 * 60
HEART_AGAIN = 90 * 60


def plan_day(now: datetime) -> date:
    """凌晨 4 点以前还算前一天，熬夜时就寝提醒才不会错乱。"""
    return (now - timedelta(hours=4)).date()


# ---- 昨晚睡得怎么样 ----
@dataclass(frozen=True)
class Night:
    level: int  # 0 正常，1 偏短，2 没睡好，3 严重不足
    minutes: float
    reasons: tuple[str, ...] = ()
    short_nights: int = 0  # 最近 7 晚里有几晚没达到目标


def review_night(rows: dict[str, dict[str, Any]], day: date, goal: int) -> Night | None:
    row = rows.get(day.isoformat(), {})
    minutes, score = row.get("sleep_min"), row.get("sleep_score")
    if minutes is None:
        return None
    week = [rows.get((day - timedelta(days=i)).isoformat(), {}).get("sleep_min") for i in range(7)]
    short_nights = sum(1 for m in week if m is not None and m < goal - 15)
    worse = [METRICS[k].label for k in ("hrv", "resting_hr", "bb_max") if assess(rows, k, day, day).level == "worse"]
    low_score = score is not None and score < POOR_SCORE

    reasons = [tr("睡了 {minutes}", minutes=hours(minutes))]
    if low_score:
        reasons.append(tr("睡眠评分 {score}", score=score))
    if len(worse) >= 2:
        reasons.append(tr("{names}不如平时", names=tr("、").join(worse)))
    if short_nights >= 3:
        reasons.append(tr("最近 7 晚有 {short_nights} 晚没睡够", short_nights=short_nights))
    level = (3 if minutes < SEVERE else
             2 if minutes < SHORT or low_score or len(worse) >= 2 else
             1 if minutes < goal - 15 else 0)
    return Night(level, minutes, tuple(reasons), short_nights)


def usual_bedtime(rows: dict[str, dict[str, Any]], day: date) -> int | None:
    """最近 28 晚入睡时间的中位数，用"中午 12 点之后的分钟数"表示，跨零点也能算。"""
    starts = []
    for i in range(28):
        row = rows.get((day - timedelta(days=i)).isoformat(), {})
        if row.get("start_ts") is not None:
            moment = local_time(row["start_ts"], row.get("tz"))
            starts.append((moment.hour * 60 + moment.minute - 720) % 1440)
    return round(statistics.median(starts)) if len(starts) >= 7 else None


# ---- 一天的安排 ----
@dataclass(frozen=True)
class Item:
    key: str
    when: datetime  # 界面上显示的时间
    at: datetime  # 从什么时候开始可以提醒
    until: datetime  # 过了这个时间就不再提醒
    title: str
    text: str
    why: str = ""  # SOURCES 里的键
    after: tuple[str, int] | None = None  # 在另一条提醒之后至少隔多少分钟


@dataclass(frozen=True)
class Plan:
    day: date
    night: Night | None
    bedtime: datetime
    items: tuple[Item, ...]


def clock(text: str, fallback: str) -> time:
    try:
        return time.fromisoformat(text)
    except ValueError:
        return time.fromisoformat(fallback)


def make_plan(store: Store, settings: Settings, day: date) -> Plan:
    rows = load_rows(store, day, days=28)
    night = review_night(rows, day, settings.sleep_goal)
    level = night.level if night and settings.remind_sleep else 0
    noon = datetime.combine(day, time(12))
    if settings.bedtime:
        fixed = clock(settings.bedtime, "23:30")
        offset = (fixed.hour * 60 + fixed.minute - 720) % 1440
    else:
        offset = usual_bedtime(rows, day)
        offset = 690 if offset is None else min(max(offset, 480), 900)  # 默认 23:30；限制在 20:00 到次日 3:00
    bed = noon + timedelta(minutes=(offset - EARLIER[level]) // 5 * 5)
    items = _items(day, night, level, bed, settings)
    if night:
        items.insert(0, _morning(store, day, night, level, bed, settings))
    return Plan(day, night, bed, tuple(items))


def leave_time(day: date, level: int, settings: Settings) -> datetime | None:
    if level < 2 or day.weekday() not in settings.work_days:
        return None
    return datetime.combine(day, clock(settings.work_end, "18:00")) - timedelta(minutes=LEAVE_EARLY[level])


def _morning(store: Store, day: date, night: Night, level: int, bed: datetime, settings: Settings) -> Item:
    if level >= 2:
        leave = leave_time(day, level, settings)
        title = tr("昨晚睡得太少，今天别硬撑") if level == 3 else tr("昨晚没睡好，今天放慢一点")
        goals = (tr("{leave:%H:%M} 下班，", leave=leave) if leave else "") + tr("{bed:%H:%M} 睡觉", bed=bed)
        text = (tr("{reasons}。\n重要的事先做，不急的往后排；争取 {goals}。", reasons=sentence(tr('，#原因').join(night.reasons)), goals=goals)
                + (tr("\n今天尽量别自己开车。") if level == 3 else ""))
    else:
        brief = morning_brief(store, day)
        title, text = brief.headline, "\n".join([*brief.lines[:3], brief.advice])
    start = datetime.combine(day, time(5))
    return Item("morning", start, start, datetime.combine(day, time(15)), title, text,
                "开车" if level == 3 else "睡眠时长")


def _items(day: date, night: Night | None, level: int, bed: datetime, settings: Settings) -> list[Item]:
    def minutes(n: int) -> timedelta:
        return timedelta(minutes=n)

    end_of_day = datetime.combine(day + timedelta(days=1), time(4))
    items: list[Item] = []
    if level >= 2:
        cut = bed - CAFFEINE
        cut -= minutes(cut.minute % 5)
        items.append(Item(
            "caffeine", cut, cut - minutes(20), cut + minutes(240), tr("{cut:%H:%M} 以后别再喝咖啡和浓茶", cut=cut),
            tr("今晚打算 {bed:%H:%M} 睡，喝得太晚会睡得更少。犯困就起来走走。", bed=bed), "咖啡因"))
        nap = datetime.combine(day, time(13))
        items.append(Item(
            "nap", nap, nap, nap + minutes(100), tr("可以小睡 10 到 20 分钟"),
            tr("设好闹钟，别睡太久，也别拖到下午 3 点以后。睡不着就闭眼歇一会儿。"), "小睡"))
    if leave := leave_time(day, level, settings):
        end = datetime.combine(day, clock(settings.work_end, "18:00"))
        items.append(Item(
            "wrap", leave - minutes(30), leave - minutes(30), leave, tr("开始收尾，争取 {leave:%H:%M} 下班", leave=leave),
            tr("昨晚没睡好，不急的事挪到明天。"), "连续睡不够"))
        items.append(Item(
            "leave", leave, leave, end + minutes(30), tr("该下班了"),
            tr("今天早点走。想运动就散散步，高强度训练改天再做。")
            + (tr("\n睡得这么少，别自己开车，坐车或打车回去。") if level == 3 else ""),
            "开车" if level == 3 else "运动"))
        items.append(Item(
            "overtime", end + minutes(30), end + minutes(30), end + minutes(210), tr("已经过了下班时间"),
            tr("昨晚没睡好，今天更需要休息。剩下的留到明天吧。"), "连续睡不够", after=("leave", 30)))
    if level >= 1:
        items.append(Item(
            "winddown", bed - minutes(180), bed - minutes(180), bed - minutes(60), tr("把灯光和屏幕调暗吧"),
            tr("从现在到睡前都别太亮，工作也早点放下。今晚争取 {bed:%H:%M} 睡，比平时早 {EARLIER} 分钟。", bed=bed, EARLIER=EARLIER[level]), "光线"))
    if settings.remind_bed:
        text = tr("洗漱一下，{bed:%H:%M} 睡。", bed=bed) + (tr("昨晚没睡好，今晚早点补回来。") if level else tr("这是你平时睡觉的时间，按时睡，作息更稳。"))
        if night and night.short_nights >= 3 and (day + timedelta(days=1)).weekday() not in settings.work_days:
            text += tr("明天不上班，可以多睡 1 小时左右。")
        items.append(Item("bed", bed, bed - minutes(30), end_of_day, tr("准备睡觉了"), text, "作息"))
        items.append(Item("late", bed + minutes(30), bed + minutes(30), end_of_day, tr("还没睡？"),
                          tr("已经比计划晚了。关掉电脑，剩下的明天再做。"), "睡眠时长", after=("bed", 30)))
    return sorted(items, key=lambda i: i.at)


# ---- 静坐心率 ----
@dataclass(frozen=True)
class Heart:
    points: tuple[tuple[float, int], ...] = ()  # 最近 10 分钟
    resting: int | None = None
    usual: int | None = None  # 平时坐在电脑前的心率

    @property
    def limit(self) -> int | None:
        """偏高的界线（本程序的取舍）：优先和你自己平时坐着时比。"""
        if self.resting is None:
            return None
        return max(self.usual + 15, self.resting + 20) if self.usual else self.resting + 30

    def high(self, now: float) -> float | None:
        """最近 10 分钟一直偏高时返回平均值。记录不完整就不判断。"""
        recent = [(ts, bpm) for ts, bpm in self.points if ts > now - 600]
        if self.limit is None or not recent or recent[0][0] > now - 540:
            return None
        times = [ts for ts, _ in recent] + [now]
        if max(b - a for a, b in zip(times, times[1:])) > 60:
            return None
        values = [bpm for _, bpm in recent]
        above = sum(v >= self.limit for v in values)
        return statistics.fmean(values) if above >= 0.9 * len(values) else None


# ---- 什么时候弹出 ----
@dataclass(frozen=True)
class Nudge:
    key: str
    title: str
    text: str
    source: str  # sleep：来自手表的睡眠数据；heart：来自实时心率；screen：来自电脑使用
    can_snooze: bool


@dataclass
class Reminders:
    """每十几秒调用一次 tick，最多返回一条要弹出的提醒。"""

    state: dict[str, Any] = field(default_factory=dict)  # 当天已提醒的记录，重启后还在
    since: float | None = None  # 这一轮从什么时候开始连续用电脑
    next_sit: float | None = None
    last_tick: float = 0.0

    def roll(self, day: date) -> None:
        if self.state.get("day") != day.isoformat():
            self.state = {"day": day.isoformat(), "done": {}, "muted": [], "snoozed": {}, "sits": 0,
                          "last": self.state.get("last", 0.0)}

    def seated(self, now: datetime) -> float:
        """已经连续用了多少秒电脑。"""
        return now.timestamp() - self.since if self.since is not None else 0.0

    def _follow(self, ts: float, activity: Activity) -> None:
        slept = self.last_tick and ts - self.last_tick > BREAK  # 电脑休眠过
        self.last_tick = ts
        away = activity.idle >= BREAK and not (activity.display_on and activity.idle < WATCHING)
        if away or slept:
            self.since = self.next_sit = None
            self.state["snoozed"].pop("sit", None)
        if not away and self.since is None:
            self.since = ts - min(activity.idle, BREAK)

    def tick(self, now: datetime, activity: Activity, items: tuple[Item, ...], settings: Settings,
             heart: Heart = Heart()) -> Nudge | None:
        self.roll(plan_day(now))
        ts = now.timestamp()
        self._follow(ts, activity)
        here = activity.idle < 120 or (activity.display_on and activity.idle < WATCHING)
        if not here or activity.busy or ts < settings.paused_until or abs(ts - self.state["last"]) < GAP:
            return None
        nudge = self._timed(now, items, activity) or self._sit(ts, activity, settings) or \
            self._heart(ts, activity, settings, heart)
        if nudge:
            self.state["last"] = self.state["done"][nudge.key] = ts
        return nudge

    def _timed(self, now: datetime, items: tuple[Item, ...], activity: Activity) -> Nudge | None:
        done, snoozed = self.state["done"], self.state["snoozed"]
        for item in items:
            if item.key in self.state["muted"] or (activity.fullscreen and item.key not in ("bed", "late")):
                continue
            again = snoozed.get(item.key)
            if again is not None:  # 选过"稍后提醒"的，只看约好的时间
                ready = again and now.timestamp() >= again
                if ready:
                    snoozed[item.key] = 0
            else:
                ready = item.key not in done and item.at <= now < item.until
                if ready and item.after:
                    earlier = done.get(item.after[0])
                    ready = earlier is not None and now.timestamp() - earlier >= item.after[1] * 60
            if ready:
                return Nudge(item.key, item.title, item.text, "sleep", again is None)
        return None

    def _sit(self, ts: float, activity: Activity, settings: Settings) -> Nudge | None:
        if not settings.sit_minutes or self.since is None or activity.fullscreen or "sit" in self.state["muted"]:
            return None
        due = self.next_sit or self.since + settings.sit_minutes * 60
        if ts < due:
            return None
        self.next_sit = ts + settings.sit_minutes * 60
        self.state["sits"] += 1
        first = "sit" not in self.state["snoozed"]
        if not first:
            self.state["snoozed"].pop("sit")
        return Nudge("sit", tr("连续用电脑 {hours}了", hours=hours((ts - self.since) / 60)),
                     tr("起来走 5 分钟，接杯水，看看远处。离开键鼠满 5 分钟会自动重新计时。"), "screen", first)

    def _heart(self, ts: float, activity: Activity, settings: Settings, heart: Heart) -> Nudge | None:
        if (not settings.remind_heart or "heart" in self.state["muted"] or activity.idle >= 120
                or activity.fullscreen or self.since is None or ts - self.since < 15 * 60
                or ts - self.state["done"].get("heart", 0) < HEART_AGAIN):
            return None
        average = heart.high(ts)
        if average is None:
            return None
        usual = tr("平时坐着约 {usual}", usual=heart.usual) if heart.usual else tr("静息心率是 {resting}", resting=heart.resting)
        return Nudge("heart", tr("坐着时心率偏高"),
                     tr("最近 10 分钟平均 {average:.0f} 次/分，{usual}。停下来慢慢呼吸 5 分钟，吸气短、呼气长。"
                             "\n如果还有胸闷、气短或头晕，请及时就医。",
                             average=average, usual=usual), "heart", False)

    # ---- 用户的选择 ----
    def snooze(self, key: str, now: datetime) -> None:
        self.state["snoozed"][key] = now.timestamp() + SNOOZE
        if key == "sit":
            self.next_sit = now.timestamp() + SNOOZE

    def mute(self, key: str) -> None:
        if key not in self.state["muted"]:
            self.state["muted"].append(key)

    def status(self, item: Item, now: datetime) -> str:
        if item.key in self.state["muted"]:
            return tr("今天不再提醒")
        again = self.state["snoozed"].get(item.key)
        if again:
            return tr("{again:%H:%M} 再提醒", again=datetime.fromtimestamp(again))
        if ts := self.state["done"].get(item.key):
            return tr("{ts:%H:%M} 已提醒", ts=datetime.fromtimestamp(ts))
        return tr("已过时间") if now >= item.until else tr("待提醒")
