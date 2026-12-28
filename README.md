# Garmin Health Monitor

**English** · [简体中文](README.zh-CN.md)

A Windows desktop program that syncs your Garmin watch data to your own computer and compares it with your own usual level: daily recovery and strain, sleep, an assessment of every workout, how habits affect recovery, patterns over a year, and maps of your routes. After a bad night it reminds you to stop coffee early, leave work on time and go to bed earlier. It can also show live heart rate over Bluetooth.

Everything is stored locally. There is no server and no account of its own.

![Today: recovery, strain, sleep and the timeline of one day](docs/en/today.png)

<details>
<summary>More screenshots (all with demo data)</summary>

![Exercise: assessment, route and heart rate of one run](docs/en/exercise.png)
![Patterns: each day compared with your usual, year calendar, fitness on regular routes](docs/en/patterns.png)
![Sleep: score, sleep debt and assessment with sources](docs/en/sleep.png)

</details>

> [!NOTE]
> This is an independent project. It is not affiliated with or endorsed by Garmin, WHOOP or Strava; their names are trademarks of their owners and are used only to say what the program works with or is compared to.
> It is not a medical device and does not diagnose anything. If you feel unwell, or your sleep or heart rate stays abnormal, see a doctor.

## Start

You need Windows and Python 3.12 or newer. It was developed on Windows 11.

1. Download or clone this repository.
2. Double-click `start.bat`. The first start installs the components, so it needs a network connection.

The program opens with demo data, so you can try it without a watch. Closing the window keeps it running in the tray, where it syncs every 30 minutes. To quit, right-click the tray icon and choose Quit.

To update, quit from the tray, replace the files and double-click `start.bat` again. It installs new components by itself.

On the command line, `start.bat sync` syncs once and `start.bat brief` prints the morning brief.

**Language:** the program follows the language of Windows and falls back to English. You can choose English or Chinese in Settings.

## Use your own data

1. Sign in to Garmin Connect on the web and create a Personal API Key in the settings. For international accounts the page is <https://connect.garmin.com/app/settings/personalApiToken>.
2. In the program, open Settings, choose "My Garmin account" and your region, paste the key and save.

The program uses Garmin's official Personal API. The first sync fetches one year of daily summaries, sleep, HRV, Body Battery, activities and VO₂ max. All-day heart rate, overnight HRV curves, sitting time and original activity files have to be downloaded one by one, so each sync adds up to 40 days and 20 activity files. A full year takes about 10 syncs for the daily data, and more for the routes if you train often.

Garmin does not always return a full year of heart rate and Body Battery curves. In one test it returned about five months; older days had only the lowest and highest values.

## Pages

| Page | What it shows |
|---|---|
| Today | Rings for recovery, strain and sleep, the strain range that suits today, the morning brief, six metrics, and a timeline of one day: heart rate, Body Battery, overnight HRV, sleep, exercise, stress and rest on one time axis |
| Sleep | Garmin's sleep score and its parts, sleep sufficiency, regularity, efficiency and sleep stress, sleep debt over 7 nights, suggested bedtime, and an assessment |
| Exercise | Weekly summary, fitness and fatigue, and for every workout: strain, heart rate zones, assessment, curves for heart rate, pace or speed and elevation, splits, and a route map colored by heart rate or speed. Routes you have done at least 5 times are compared with earlier times |
| Body | Whether resting heart rate, HRV, breathing rate and SpO₂ are outside your usual range, recovery and strain over time, stress, a slow breathing exercise, VO₂ max and fitness age |
| Patterns | Seven metrics compared with your usual, day by day; a year calendar; fitness on regular routes; sleep times and hourly heart rate over 90 days; which values change together |
| Journal | Tick habits such as alcohol, coffee or screen time before bed, and see how HRV and resting heart rate differ the next morning |
| Reminders | Today's plan with the study behind each piece of advice, and all reminder settings |
| Live | Live heart rate from the watch over Bluetooth |
| Trends, Data table | Curves and all daily values, with CSV export |

Click "Source" under an assessment to open the study. "The limit is set by this program" means that research supports the direction, but the exact number is a judgment call. [How the scores are calculated](docs/METHODS.md) explains every formula.

## Reminders

While the program runs, also in the tray, reminders appear at the bottom right of the screen and never take the keyboard focus.

| Reminder | When |
|---|---|
| Morning brief | After last night's sleep has synced; after a bad night it also gives today's time to leave work and go to bed |
| Nap | 13:00 on the day after a bad night |
| Last coffee | After a bad night: 8.8 hours before tonight's bedtime, announced 20 minutes earlier |
| Wrap up, leave work | On work days after a bad night: 30 minutes earlier than usual, or 1 hour after less than 5 hours of sleep. Once more if you are still at the computer half an hour after the end of work |
| Dim the lights | 3 hours before bed after a short or bad night |
| Go to bed | Every day, 30 minutes ahead; once more if you are still at the computer later |
| Get up | After 60 minutes at the computer (adjustable); 5 minutes away from keyboard and mouse restarts the timer |
| High heart rate while sitting | With the watch connected, when it stays clearly above your usual sitting heart rate for 10 minutes |

How a night is judged:

- **A little short:** more than 15 minutes below your sleep goal (7 hours by default). Bedtime moves 30 minutes earlier.
- **Bad:** under 6 hours, or a sleep score below 60, or at least two of HRV, resting heart rate and Body Battery peak worse than usual. Bedtime moves 45 minutes earlier.
- **Far too short:** under 5 hours. Bedtime moves 1 hour earlier, and the program advises against driving.

Reminders wait while the microphone is in use, during presentations and full-screen programs, while Windows Do Not Disturb is on, and when nobody is at the computer. There are at least 10 minutes between two reminders. You can snooze each one once, turn one off for the day, or pause them all.

For this the program only reads how long keyboard and mouse have been idle and the system states above. It does not record keys or which programs you use.

## Live heart rate

1. Turn on broadcasting on the watch: hold the menu button → Sensors & Accessories → Wrist Heart Rate → Broadcast Heart Rate, then press Start. Names vary by model.
2. On the Live page, click "Find watch" and pick your watch.

The tray icon then shows the current heart rate, and the program reconnects by itself.

- Some models broadcast only over ANT+ from the menu. Start the broadcast from an activity such as Indoor Bike or Virtual Run to use Bluetooth.
- Older models support ANT+ only and do not work with this program.
- If the watch asks to be paired first, add it on the Bluetooth page of Windows Settings.
- Broadcasting uses more battery. In demo mode you can choose a demo watch instead.

## Route map

The map is offline by default and draws only the shape of the route. If you tick "Load background map (online)", the program requests the map tiles you are looking at from OpenStreetMap.

- OpenStreetMap then sees your IP address and roughly which area you look at. Routes often start near home. The route itself, your heart rate and your account are never sent.
- Viewed tiles are kept in `map-cache`, 100 MB at most. You can delete the folder at any time.
- The program follows the [tile usage policy](https://operations.osmfoundation.org/policies/tiles/): it loads only the visible area and never downloads in bulk. Map data © OpenStreetMap contributors.

## Your data

Everything is in `%USERPROFILE%\.garmin-monitor\` and is not uploaded anywhere. The program connects only to Garmin and, if you turn on the background map, to OpenStreetMap.

| File | Content |
|---|---|
| `garmin.db` | Your real data (SQLite): original JSON, activity files with full routes, journal and live heart rate |
| `demo.db` | Demo data, completely separate |
| `settings.json` | Settings, without the key |
| `token-cache.json` | Garmin's temporary token, valid for 24 hours. Do not share it |
| `map-cache\` | Viewed map tiles, only if you turned the background map on |
| `venv\` | Components used by the program |

The key is stored in Windows Credential Manager under the name `garmin-monitor`. The database is not encrypted, so anyone who can use your Windows account can read it.

## What it does not do

Skin temperature (not in the official API), ECG, blood pressure, AI coaching, social features, menstrual cycle, food and weight. It does not use the acute:chronic workload ratio, because there is no good evidence that it helps to prevent injuries.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to run the tests and add a language. The comments in the source code are in Chinese.

| File | Purpose |
|---|---|
| `garmin_monitor/sources.py`, `parse.py`, `sync.py`, `db.py` | Personal API and demo data, extracting values, incremental sync, SQLite |
| `garmin_monitor/analysis.py`, `recovery.py`, `load.py` | Personal baseline, recovery, strain and fitness |
| `garmin_monitor/sleep.py`, `workouts.py`, `habits.py`, `insight.py`, `day.py`, `track.py` | Calculations behind the pages; `track.py` reads the original activity files |
| `garmin_monitor/evidence.py` | All studies and links |
| `garmin_monitor/remind.py`, `activity.py` | Reminder rules; idle, meeting and full-screen detection |
| `garmin_monitor/live.py` | Bluetooth heart rate, in a separate process |
| `garmin_monitor/i18n.py`, `locales/` | Languages |
| `garmin_monitor/ui/` | Pages, charts, map, tray |

## License

The code in this repository is under the [MIT License](LICENSE).

`start.bat` installs the components below from PyPI. They are not part of this repository and keep their own licenses:

| Component | License |
|---|---|
| [PySide6 (Qt)](https://doc.qt.io/qtforpython) | LGPL-3.0, GPL-2.0 or GPL-3.0 |
| [garmin-connect-personal-api-python](https://github.com/garmin/connect-personal-api-python) | Apache-2.0 |
| [garmin-fit-sdk](https://github.com/garmin/fit-python-sdk) | FIT Protocol License Agreement. This is Garmin's own agreement, not an open source license; by using the package you accept its terms |
| [bleak](https://github.com/hbldh/bleak), [keyring](https://github.com/jaraco/keyring) | MIT |

The day timeline, the comparison with your usual level and the hourly heart rate were inspired by the dashboards of [garmin-grafana](https://github.com/arpanghosh8453/garmin-grafana) (BSD-3-Clause). The code was written from scratch.
