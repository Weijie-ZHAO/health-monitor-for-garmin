"""界面语言。

源码里直接写中文原文，外面包一层 tr()；其他语言的译文在 locales/ 里，一种语言一个 JSON，键就是中文原文。
要加一种语言，复制 locales/en.json，改名并翻译即可，不用改代码。语言在启动时确定，改了设置要重启才生效。

同一个中文词要有两种译法时，在原文后面加 # 和说明，例如"次/分#呼吸"；显示中文时 # 后面的部分会去掉。
译文里可以用 {n:day|days} 按数量选单数或复数，n 是原文里的占位名；{name:lower} 把插进句子中间的词改成小写。
"""

from __future__ import annotations

import json
import locale
import os
import string
import sys
from datetime import date
from pathlib import Path
from typing import Any

from . import config

FOLDER = Path(__file__).with_name("locales")
SOURCE = "zh"
CALENDAR = {  # 日期写法；其他语言写在 JSON 的 "_calendar" 里
    "months": [f"{m} 月" for m in range(1, 13)], "weekdays": [f"周{d}" for d in "一二三四五六日"],
    "date": "{month} {day} 日", "year": "{year} 年 {date}", "weekday": "{date} {weekday}",
    "month_year": "{year} 年 {month}", "months_span": "{first}–{last} 月",
}


def languages() -> dict[str, str]:
    """能选的语言：代码 → 用它自己写的名字。"""
    found = {SOURCE: "中文"}
    for path in sorted(FOLDER.glob("*.json")):
        found[path.stem] = json.loads(path.read_text(encoding="utf-8"))["_name"]
    return found


def system_language() -> str:
    """系统界面用的语言，例如 zh、en、de。"""
    if sys.platform == "win32":
        import ctypes

        name = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
    else:
        name = locale.getlocale()[0] or ""
    return name.split("_")[0]


def _choose() -> str:
    have = {SOURCE, *(p.stem for p in FOLDER.glob("*.json"))}
    for wanted in (os.environ.get("GARMIN_MONITOR_LANG"), config.Settings.load().language, system_language()):
        if wanted in have:
            return wanted
    return "en" if "en" in have else SOURCE


class _Formatter(string.Formatter):
    def format_field(self, value: Any, spec: str) -> str:
        if "|" in spec:
            one, many = spec.split("|")
            return one if str(value) == "1" else many
        if spec == "lower":
            return " ".join(w if w[1:] != w[1:].lower() or w in _keep else w.lower() for w in str(value).split(" "))
        return super().format_field(value, spec)


LANGUAGE = _choose()
_texts: dict[str, Any] = {} if LANGUAGE == SOURCE else json.loads((FOLDER / f"{LANGUAGE}.json").read_text(encoding="utf-8"))
_calendar: dict[str, Any] = _texts.get("_calendar", CALENDAR)
_keep = set(_texts.get("_keep", ()))  # 句子中间也要大写的专有名词
_formatter = _Formatter()


def tr(text: str, /, **values: Any) -> str:
    """中文原文 → 当前语言。没有译文时用原文。"""
    found = _texts.get(text) or text.partition("#")[0]
    if LANGUAGE == SOURCE:
        return found.format(**values) if values else found
    return _formatter.vformat(found, (), values) if values else found


def sentence(text: str) -> str:
    """句首字母大写；中文不受影响。"""
    return text[:1].upper() + text[1:]


def month_name(month: int) -> str:
    return _calendar["months"][month - 1]


def weekday_name(day: int) -> str:
    """0 是周一。"""
    return _calendar["weekdays"][day]


def date_text(day: date, weekday: bool = False, year: bool = False) -> str:
    text = _calendar["date"].format(month=month_name(day.month), day=day.day)
    if year:
        text = _calendar["year"].format(date=text, year=day.year)
    return _calendar["weekday"].format(date=text, weekday=weekday_name(day.weekday())) if weekday else text


def month_year(day: date) -> str:
    return _calendar["month_year"].format(month=month_name(day.month), year=day.year)


def month_span(first: date, last: date) -> str:
    if (first.year, first.month) == (last.year, last.month):
        return month_name(first.month)
    if LANGUAGE == SOURCE:
        return _calendar["months_span"].format(first=first.month, last=last.month)
    return _calendar["months_span"].format(first=month_name(first.month), last=month_name(last.month))
