# How the scores are calculated

**English** · [简体中文](METHODS.zh-CN.md)

WHOOP and Strava do not publish their complete formulas. The scores here follow published research and **cannot be compared directly with theirs**. Weights and conversions are at the top of `garmin_monitor/recovery.py` and `garmin_monitor/load.py`; you can change them.

None of this is a medical diagnosis. It only shows how you change.

## Your usual level

- The median of the previous 28 days, without the current day. With less than 7 days of history nothing is compared.
- "Worse than usual" or "better than usual" appears only when the difference is more than 1.5 times your normal variation and also above a minimum.
- If there is no recovery score, the brief reports poor recovery when at least two of sleep, HRV, resting heart rate and Body Battery peak are worse than usual.

## Recovery and strain

- **Recovery (0–100%):** HRV (half of the weight), resting heart rate, sleep sufficiency and breathing rate, each compared with your last 30 nights and combined. 50% is your own usual level. Green is 67% and above, yellow 34–66%, red 33% and below, the same bands WHOOP publishes. It needs overnight HRV and at least 14 nights of history.
- **Effort:** minutes in heart rate zones 1 to 5, multiplied by 1 to 5 (Edwards' method). If your watch has separate zones for cycling, running or swimming, each sport uses its own; so do the colors on the route map.
- **Strain (0–21):** the effort of a whole day, compressed to 0–21, so it gets harder to raise the higher it is. Outside recorded activities, only heart rate above 40% of heart rate reserve counts.
- **Fitness and fatigue:** exponential averages of daily effort over 42 and 7 days. The difference between them is form.

## Exercise

- **Same route:** start and finish each less than 300 m apart and distance less than 10% different. Moving speed is compared, so waiting at traffic lights does not count. If heart rate is at least 25 bpm below your usual on that route at about the same speed, the program says that the measurement is probably wrong.
- **Duplicate records:** if two activities overlap by more than half, only the one with heart rate counts.

## Sleep

- **Sleep score:** Garmin's own score and bands. Sleep need and suggested bedtime also come from Garmin.
- **Regularity index:** how often you are in the same state, asleep or awake, at two moments 24 hours apart. It uses only the times you fell asleep and woke up, so it is slightly higher than in the study.
- **Time zones:** sleep and activities are shown in the local time of the place. The regularity index uses elapsed time, so jet lag lowers it.

## Journal

The labels are shuffled 2,000 times to see how often such a difference appears by chance, and the result is corrected for comparing several habits. This shows correlation, not cause.

## The timeline of one day

- **Body Battery:** the official API gives only a few turning points a day, drawn as dots. The lines between them are straight, so the values in the tooltip are approximate.
- **Time zone:** the whole day uses the time zone Garmin assigned to it. On travel days and when the clocks change, the zone is shown next to the title.
- **Stress, rest and naps:** the periods Garmin marks in the Body Battery data. The number after a bar is the change in Body Battery. The official API has no all-day stress curve, no hourly steps and no order of sleep stages, so these cannot be drawn.

## Patterns

- **Each day compared with your usual:** each metric against its own median of the previous 28 days. Dark cells use the same limit as "worse than usual" on the Today page, pale cells start at half of it. Garmin rounds the breathing rate to whole numbers, so a difference has to be above 1.5 to count as clear.
- **Heart rate by hour:** the median of each hour, in five steps with about the same number of cells. Hours with fewer than 5 values stay blank.
- **Fitness on regular routes:** only routes done at least 15 times. Heart rate is adjusted to one speed, and a 95% interval comes from resampling whole weeks 1,000 times. If the interval includes 0, the page says there is no clear change. The first and second half are also calculated separately, to show whether progress is still going on.
- **Sleep times:** mid-sleep before work days and before days off, in local time.
- **Daytime stress:** the share of waking time at medium or high stress. Garmin's daily average includes sleep and falls when you sleep longer, so it must not be compared with sleep.
- **What changes together:** the median of the 14 days before and after and the effect of the day of the week are taken off first, because commuting and late weekends repeat every week and would link unrelated values. Then come the rank correlation and the probability of chance from shuffling whole weeks 2,000 times, corrected for comparing many pairs.
  - *Reliable:* below 1% after correction, and a correlation of at least 0.1 in the same direction in each of three periods.
  - *Some sign:* below 5% after correction but only in part of the time; or visible in all three periods but below 5% only before correction.
  - *Unclear:* everything else.
  - Pairs with fewer than 60 days are not compared, and jet-lagged days away from home are left out. These limits are set by this program.

## Reminders

Research supports the direction and some of the numbers: 8.8 hours for coffee, 10 minutes for a nap, 3 hours for dim light, 7 hours of sleep. How much earlier to leave work or go to bed, and how high a sitting heart rate counts as high, are choices made by this program. They are at the top of `garmin_monitor/remind.py`.

All studies, with links, are in [`garmin_monitor/evidence.py`](../garmin_monitor/evidence.py).
