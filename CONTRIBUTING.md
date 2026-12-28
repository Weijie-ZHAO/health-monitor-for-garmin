# Contributing

Issues and pull requests are welcome in English or Chinese. The comments in the source code are in Chinese.

## Run it from source

You need Windows and Python 3.12 or newer.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt pytest
.venv\Scripts\python -m garmin_monitor
```

The program starts with demo data, so you need neither a watch nor a Garmin account.
To keep your own data out of the way while developing, set `GARMIN_MONITOR_HOME` to an empty folder.

## Run the tests

```powershell
.venv\Scripts\python -m pytest tests
```

The tests use demo data in a temporary folder. They never touch your real data and need no network.

## Texts and translations

- Every text in the source is written in Chinese and wrapped in `tr("…")`. Values go in by name: `tr("睡了 {hours}", hours=…)`, not with an f-string.
- Translations are in `garmin_monitor/locales/<language>.json`. The key is the Chinese text.
- When you add or change a text, update `en.json` too. `tests/test_i18n.py` fails if a translation is missing or unused, if a placeholder differs, if Chinese shows up on an English page, or if a label does not fit.
- `{n:day|days}` picks singular or plural. `{name:lower}` puts a word in lower case in the middle of a sentence.
- If one Chinese word needs two translations, add a note after `#`, as in `tr("次/分#呼吸")`. The note is not shown.

To add a language, copy `en.json` to, for example, `de.json`, change `_name` and `_calendar`, and translate the values. It then appears in Settings. `GARMIN_MONITOR_LANG=de` starts the program in that language once.

## Health advice

- Every piece of advice needs a published source. Add it to `garmin_monitor/evidence.py` with a link to the paper.
- If the research supports the direction but not the exact number, mark the finding with `own=True`. The page then says that the limit is set by this program.
- Do not claim that a score equals the one from Garmin, WHOOP or Strava, and do not copy their texts or code.
- If a value is not available, say so on the page. Do not fill it with an estimate that looks measured.

## Privacy

Never commit real health data, activity files, keys or tokens, and check screenshots before you attach them to an issue: routes often start at home. Use demo data to reproduce a problem where you can.
