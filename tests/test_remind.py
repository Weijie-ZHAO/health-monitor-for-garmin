"""提醒规则：用假的时钟和电脑状态走完整的一天。"""

from datetime import date, datetime, time, timedelta

import pytest

from garmin_monitor.activity import Activity
from garmin_monitor.config import Settings
from garmin_monitor.remind import Heart, Reminders, make_plan, plan_day, review_night, usual_bedtime

MONDAY = date(2026, 12, 28)
HERE, AWAY = Activity(idle=1), Activity(idle=1200)


def add_night(store, day, minutes, score=80, bed=time(23, 30)):
    evening = day if bed < time(12) else day - timedelta(days=1)
    start = datetime.combine(evening, bed).timestamp()
    with store.conn:
        store.conn.execute("INSERT OR REPLACE INTO sleep (day, start_ts, end_ts, sleep_min, sleep_score) VALUES (?,?,?,?,?)",
                           (day.isoformat(), start, start + minutes * 60, minutes, score))


def history(store, day=MONDAY, minutes=450, bed=time(23, 30)):
    for i in range(1, 29):
        add_night(store, day - timedelta(days=i), minutes, bed=bed)


def test_nights_abroad_do_not_move_the_usual_bedtime(store):
    history(store)
    rows = store.days(MONDAY - timedelta(days=28), MONDAY)
    here = usual_bedtime(rows, MONDAY - timedelta(days=1))
    offset = datetime.combine(MONDAY, time()).astimezone().utcoffset().total_seconds() / 60
    for i, row in enumerate(rows.values()):  # 一半以上的晚上在早 6 小时的地方，当地同样 23:30 睡
        row["tz"] = offset + 360 if i < 16 else offset
        row["start_ts"] -= 6 * 3600 if i < 16 else 0
    assert usual_bedtime(rows, MONDAY - timedelta(days=1)) == here


def at(hour, minute=0, day=MONDAY):
    return datetime.combine(day, time(hour, minute))


def run(plan, settings, start, end, activity=lambda now: HERE, reminders=None, heart=Heart()):
    """每 15 秒走一步，返回 [(时间, 提醒)]。"""
    reminders, seen, now = reminders or Reminders(), [], start
    while now < end:
        if nudge := reminders.tick(now, activity(now), plan.items, settings, heart):
            seen.append((now, nudge))
        now += timedelta(seconds=15)
    return seen


def keys(seen):
    return [(f"{now:%H:%M}", nudge.key) for now, nudge in seen]


@pytest.mark.parametrize("minutes, score, level", [
    (450, 82, 0), (410, 82, 0), (390, 75, 1), (450, 59, 2), (450, 60, 0), (359, 80, 2), (299, 40, 3), (450, None, 0)])
def test_night_levels(store, minutes, score, level):
    history(store)
    add_night(store, MONDAY, minutes, score)
    assert make_plan(store, Settings(), MONDAY).night.level == level


def test_poor_recovery_counts_even_with_enough_sleep(store):
    rows = {(MONDAY - timedelta(days=i)).isoformat(): {"sleep_min": 450, "hrv": 50 + i % 3, "resting_hr": 55 + i % 2}
            for i in range(1, 29)}
    rows[MONDAY.isoformat()] = {"sleep_min": 450, "hrv": 30, "resting_hr": 66}
    night = review_night(rows, MONDAY, 420)
    assert night.level == 2 and any("HRV" in r and "静息心率" in r for r in night.reasons)


def test_usual_bedtime_across_midnight(store):
    for i in range(1, 11):
        add_night(store, MONDAY - timedelta(days=i), 420, bed=time(23, 40) if i % 2 else time(0, 20))
    rows = store.days(MONDAY - timedelta(days=30), MONDAY)
    assert usual_bedtime(rows, MONDAY) == 12 * 60  # 正好零点
    assert usual_bedtime({}, MONDAY) is None


def test_a_whole_bad_day(store):
    history(store)
    add_night(store, MONDAY, 280, 45)
    settings = Settings(sit_minutes=0)
    plan = make_plan(store, settings, MONDAY)
    seen = run(plan, settings, at(8, 30), at(0, 0, MONDAY + timedelta(days=1)))
    assert keys(seen) == [
        ("08:30", "morning"), ("13:00", "nap"), ("13:20", "caffeine"), ("16:30", "wrap"), ("17:00", "leave"),
        ("18:30", "overtime"), ("19:30", "winddown"), ("22:00", "bed"), ("23:00", "late")]
    texts = {nudge.key: nudge.title + nudge.text for _, nudge in seen}
    assert "4 小时 40 分" in texts["morning"] and "17:00 下班" in texts["morning"] and "22:30 睡觉" in texts["morning"]
    assert "开车" in texts["morning"] and "开车" in texts["leave"]
    assert "13:40 以后" in texts["caffeine"]


def test_good_day_is_quiet(store):
    history(store)
    add_night(store, MONDAY, 450, 85)
    settings = Settings(sit_minutes=0)
    seen = run(make_plan(store, settings, MONDAY), settings, at(8, 30), at(23, 50))
    assert [k for _, k in keys(seen)] == ["morning", "bed"]
    assert "平时睡觉的时间" in seen[-1][1].text and f"{seen[-1][0]:%H:%M}" == "23:00"


def test_no_leave_reminder_on_days_off(store):
    sunday = MONDAY - timedelta(days=1)
    history(store, sunday)
    add_night(store, sunday, 280)
    plan = make_plan(store, Settings(), sunday)
    assert not {"wrap", "leave", "overtime"} & {i.key for i in plan.items}
    assert "下班" not in plan.items[0].text


def test_switches_and_fixed_times(store):
    history(store)
    add_night(store, MONDAY, 280)
    plan = make_plan(store, Settings(remind_sleep=False, remind_bed=False), MONDAY)
    assert [i.key for i in plan.items] == ["morning"]
    plan = make_plan(store, Settings(bedtime="00:30", work_end="17:30"), MONDAY)
    when = {i.key: i.when for i in plan.items}
    assert when["bed"] == at(23, 30) and when["leave"] == at(16, 30)


def test_missing_sleep_says_nothing_about_sleep(store):
    history(store)
    plan = make_plan(store, Settings(), MONDAY)
    assert plan.night is None and {i.key for i in plan.items} == {"bed", "late"}


def test_after_midnight_still_belongs_to_yesterday(store):
    assert plan_day(at(3, 59)) == MONDAY - timedelta(days=1) and plan_day(at(4)) == MONDAY
    history(store, bed=time(0, 30))
    add_night(store, MONDAY, 450, bed=time(0, 30))
    settings, night = Settings(sit_minutes=0), MONDAY + timedelta(days=1)
    seen = run(make_plan(store, settings, MONDAY), settings, at(23, 0), at(3, 0, night))
    assert keys(seen) == [("00:00", "bed"), ("01:00", "late")]


def test_catch_up_hint_before_a_day_off(store):
    friday = MONDAY + timedelta(days=4)
    history(store, friday, minutes=370)
    add_night(store, friday, 370)
    bed = {i.key: i for i in make_plan(store, Settings(), friday).items}["bed"]
    assert "明天不上班" in bed.text
    assert "明天不上班" not in {i.key: i for i in make_plan(store, Settings(work_days=[0, 1, 2, 3, 4, 5]), friday).items}["bed"].text


# ---- 久坐 ----
def empty(store):
    return make_plan(store, Settings(remind_bed=False), MONDAY)


def test_sitting_resets_only_after_a_real_break(store):
    def activity(now):
        if at(9, 30) <= now < at(9, 33):  # 离开 3 分钟，不算休息
            return Activity(idle=(now - at(9, 30)).total_seconds())
        if at(10, 10) <= now < at(10, 17):  # 离开 7 分钟，重新计时
            return Activity(idle=(now - at(10, 10)).total_seconds())
        return HERE

    seen = run(empty(store), Settings(), at(9), at(12), activity)
    assert keys(seen) == [("10:00", "sit"), ("11:17", "sit")]


def test_sitting_repeats_when_ignored_and_can_be_off(store):
    assert keys(run(empty(store), Settings(sit_minutes=30), at(9), at(10, 45))) == [
        ("09:30", "sit"), ("10:00", "sit"), ("10:30", "sit")]
    assert not run(empty(store), Settings(sit_minutes=0), at(9), at(12))


def test_video_counts_as_sitting_but_not_forever(store):
    reminders = Reminders()
    video = lambda now: Activity(idle=(now - at(9)).total_seconds(), display_on=True)
    assert keys(run(empty(store), Settings(sit_minutes=45), at(9), at(9, 50), video, reminders)) == [("09:45", "sit")]
    run(empty(store), Settings(sit_minutes=45), at(9, 50), at(10, 5), video, reminders)
    assert reminders.since is None


def test_computer_sleep_counts_as_a_break(store):
    reminders = Reminders()
    run(empty(store), Settings(), at(9), at(9, 50), reminders=reminders)
    assert keys(run(empty(store), Settings(), at(11), at(12, 1), reminders=reminders)) == [("12:00", "sit")]


# ---- 什么时候不打扰 ----
@pytest.mark.parametrize("quiet", [AWAY, Activity(idle=1, busy="正在使用麦克风"), Activity(idle=1, fullscreen=True)])
def test_holds_until_the_user_is_free(store, quiet):
    history(store)
    add_night(store, MONDAY, 330)
    settings = Settings(sit_minutes=0)
    seen = run(make_plan(store, settings, MONDAY), settings, at(8), at(9), lambda now: quiet if now < at(8, 40) else HERE)
    assert keys(seen) == [("08:40", "morning")]


def test_bedtime_shows_over_fullscreen_video_but_not_calls(store):
    history(store)
    settings = Settings(sit_minutes=0)
    plan = make_plan(store, settings, MONDAY)
    assert keys(run(plan, settings, at(23), at(23, 30), lambda n: Activity(idle=1, fullscreen=True))) == [("23:00", "bed")]
    assert not run(plan, settings, at(23), at(23, 30), lambda n: Activity(idle=1, fullscreen=True, busy="正在演示"))


def test_expired_reminders_are_dropped_and_gap_is_kept(store):
    history(store)
    add_night(store, MONDAY, 330)
    settings = Settings(sit_minutes=0)
    seen = run(make_plan(store, settings, MONDAY), settings, at(15, 30), at(17, 0))
    assert keys(seen) == [("15:30", "caffeine")]  # 简报和小睡已经过时
    seen = run(make_plan(store, settings, MONDAY), settings, at(14, 35), at(15, 0))
    assert keys(seen) == [("14:35", "morning"), ("14:45", "caffeine")]


def test_pause(store):
    settings = Settings(sit_minutes=30, paused_until=at(10).timestamp())
    assert keys(run(empty(store), settings, at(9), at(10, 5))) == [("10:00", "sit")]


def test_snooze_once_then_mute(store):
    history(store)
    settings, reminders = Settings(sit_minutes=0), Reminders()
    plan = make_plan(store, settings, MONDAY)
    first = run(plan, settings, at(23, 15), at(23, 16), reminders=reminders)
    assert first[0][1].can_snooze
    reminders.snooze("bed", at(23, 16))
    bed = next(i for i in plan.items if i.key == "bed")
    assert reminders.status(bed, at(23, 17)) == "23:26 再提醒"
    second = run(plan, settings, at(23, 16), at(23, 40), reminders=reminders)
    assert keys(second) == [("23:26", "bed")] and not second[0][1].can_snooze
    assert reminders.status(bed, at(23, 41)) == "23:26 已提醒"
    reminders.mute("late")
    assert not run(plan, settings, at(23, 40), at(1, 0, MONDAY + timedelta(days=1)), reminders=reminders)


def test_snoozed_sitting(store):
    reminders = Reminders()
    run(empty(store), Settings(), at(9), at(10, 0, MONDAY) + timedelta(seconds=30), reminders=reminders)
    reminders.snooze("sit", at(10, 1))
    seen = run(empty(store), Settings(), at(10, 1), at(11, 30), reminders=reminders)
    assert keys(seen) == [("10:11", "sit"), ("11:11", "sit")]
    assert [n.can_snooze for _, n in seen] == [False, True]


def test_state_survives_restart_and_resets_next_day(store):
    history(store)
    add_night(store, MONDAY, 330)
    settings, first = Settings(sit_minutes=0), Reminders()
    plan = make_plan(store, settings, MONDAY)
    run(plan, settings, at(8), at(8, 1), reminders=first)
    store.set_state("reminders", first.state)
    again = Reminders(store.get_state("reminders"))
    assert not run(plan, settings, at(8, 30), at(9), reminders=again)
    again.roll(MONDAY + timedelta(days=1))
    assert again.state["done"] == {}


# ---- 静坐心率 ----
def beats(now, bpm, seconds=600):
    return tuple((now.timestamp() - seconds + i, bpm) for i in range(seconds))


def test_heart_needs_a_full_ten_minutes():
    now = at(10)
    assert Heart(beats(now, 100), 58, 72).high(now.timestamp()) == 100
    assert Heart(beats(now, 100), 58, 72).limit == 87 and Heart(resting=58).limit == 88
    assert Heart(beats(now, 80), 58, 72).high(now.timestamp()) is None
    assert Heart(beats(now, 100, 400), 58, 72).high(now.timestamp()) is None  # 只有 7 分钟
    holes = tuple(p for p in beats(now, 100) if not 200 < p[0] - now.timestamp() + 600 < 300)
    assert Heart(holes, 58, 72).high(now.timestamp()) is None  # 中间断过
    assert Heart(beats(now, 100), None, 72).high(now.timestamp()) is None


def test_heart_reminder_only_when_seated_and_not_too_often(store):
    plan, settings, reminders, seen = empty(store), Settings(sit_minutes=0), Reminders(), []
    now = at(9)
    while now < at(11):
        idle = 1 if now < at(10, 0) or now >= at(10, 6) else 400
        if n := reminders.tick(now, Activity(idle=idle), plan.items, settings, Heart(beats(now, 100), 58, 72)):
            seen.append((now, n))
        now += timedelta(seconds=15)
    assert keys(seen) == [("09:15", "heart"), ("10:45", "heart")]
    assert "平时坐着约 72" in seen[0][1].text and "就医" in seen[0][1].text
    settings.remind_heart = False
    assert not run(plan, settings, at(12), at(13), heart=Heart(beats(at(13), 100), 58, 72))


def test_usual_live_hr(store):
    assert store.usual_live_hr(0, 1e10) is None
    store.save_live([(i, 70 if i % 3 else 90, "x") for i in range(4000)])
    assert store.usual_live_hr(0, 1e10) == 70
    assert store.usual_live_hr(5000, 1e10) is None


def test_bad_settings_are_repaired():
    from garmin_monitor import config

    (config.home() / "settings.json").write_text(
        '{"sit_minutes": "x", "work_end": "25:99", "work_days": [9], "bedtime": 5, "sleep_goal": 1, "paused_until": null}',
        encoding="utf-8")
    s, d = Settings.load(), Settings()
    assert (s.sit_minutes, s.work_end, s.work_days, s.bedtime, s.sleep_goal, s.paused_until) == (
        d.sit_minutes, d.work_end, d.work_days, d.bedtime, d.sleep_goal, d.paused_until)
