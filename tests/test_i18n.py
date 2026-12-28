"""译文是否齐全，以及英文界面里有没有漏译、截断或拼错的句子。

直接运行本文件时，会用环境变量 GARMIN_MONITOR_LANG 指定的语言画出全部页面，把看得见的文字写成 JSON 交给测试检查。
"""

import ast
import html
import json
import os
import re
import string
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "garmin_monitor"
LOCALES = sorted((PACKAGE / "locales").glob("*.json"))
CHINESE = re.compile(r"[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]")
STORED = {  # 存在数据库里、显示时才翻译的原因
    "热身之后要有 30 分钟以上才能算", "没有功率数据，而骑行的速度受风、坡和红绿灯影响太大", "没有连续的速度或功率", "速度变化大，不是匀速运动",
}


def calls():
    """源码里每个 tr() 的第一个参数。"""
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr":
                yield path.name, node


def names(text):
    return {field for _, field, _, _ in string.Formatter().parse(text) if field is not None}


@pytest.mark.parametrize("path", LOCALES, ids=lambda p: p.stem)
def test_translation_is_complete(path):
    texts = json.loads(path.read_text(encoding="utf-8"))
    keys = {node.args[0].value for _, node in calls() if isinstance(node.args[0], ast.Constant)} | STORED
    found = {k for k in texts if not k.startswith("_")}
    assert keys - found == set(), "没有译文"
    assert found - keys == set(), "源码里已经没有的原文"
    assert [k for k in found if names(k) != names(texts[k])] == [], "占位名和原文不一致"
    assert all(texts[k].strip() or not k.strip() for k in found)


@pytest.mark.parametrize("path", LOCALES, ids=lambda p: p.stem)
def test_calendar_is_complete(path):
    calendar = json.loads(path.read_text(encoding="utf-8"))["_calendar"]
    assert len(calendar["months"]) == 12 and len(calendar["weekdays"]) == 7
    assert {"date", "year", "weekday", "month_year", "months_span"} <= calendar.keys()


def test_tr_gets_plain_texts():
    """f-string 会先填好数字再去查译文，永远查不到；变量只允许数据库里存的原因。"""
    others = [(name, ast.unparse(node)) for name, node in calls() if not isinstance(node.args[0], ast.Constant)]
    assert others == [("workouts.py", "tr(why)")]


def test_language_choice(monkeypatch, tmp_path):
    from garmin_monitor import config, i18n

    monkeypatch.delenv("GARMIN_MONITOR_LANG")
    monkeypatch.setattr(i18n, "system_language", lambda: "zh")
    assert i18n._choose() == "zh"  # 新安装，跟随系统
    monkeypatch.setattr(i18n, "system_language", lambda: "de")
    assert i18n._choose() == "en"  # 没有这种语言的译文
    settings = config.home() / "settings.json"
    settings.write_text('{"source": "garmin"}', encoding="utf-8")
    assert i18n._choose() == "zh"  # 只有中文的旧版本留下的设置
    config.Settings(language="en").save()
    assert i18n._choose() == "en"
    settings.write_text('{"language": 3}', encoding="utf-8")
    assert i18n._choose() == "en" and config.Settings.load().language == "auto"
    monkeypatch.setenv("GARMIN_MONITOR_LANG", "zh")
    assert i18n._choose() == "zh"


def test_settings_offer_every_language(monkeypatch):
    from PySide6.QtWidgets import QApplication, QDialog

    from garmin_monitor import config
    from garmin_monitor.ui import window as module

    _app = QApplication.instance() or QApplication([])
    window = module.MainWindow(config.Settings(language="zh"), today=lambda: date(2026, 12, 27))

    def choose(dialog):
        assert [dialog.language.itemData(i) for i in range(dialog.language.count())] == ["auto", "zh", *(p.stem for p in LOCALES)]
        assert dialog.language.currentData() == "zh" and dialog.later.isHidden()
        dialog.language.setCurrentIndex(dialog.language.findData("en"))
        assert not dialog.later.isHidden()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(module.SettingsDialog, "exec", choose)
    window.open_settings()
    assert config.Settings.load().language == "en"
    window.keep_running = False
    window.close()


@pytest.fixture(scope="module")
def english(tmp_path_factory):
    """英文界面上所有看得见的文字，以及画不下的文字。语言在导入时确定，所以要另开一个进程。"""
    env = os.environ | {"GARMIN_MONITOR_LANG": "en", "GARMIN_MONITOR_HOME": str(tmp_path_factory.mktemp("english")),
                        "PYTHONPATH": str(ROOT)}
    if sys.platform == "win32":
        env.pop("QT_QPA_PLATFORM", None)  # 虚拟屏幕的字体偏宽，量不准；窗口本来就不会显示出来
    done = subprocess.run([sys.executable, "-X", "utf8", __file__], env=env, capture_output=True, encoding="utf-8", timeout=180)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_english_pages_have_no_chinese(english):
    assert len(english["texts"]) > 400
    assert [t for t in english["texts"] if CHINESE.search(t.replace("中文", "").replace("\u3000", ""))] == []


def test_english_sentences_are_joined_properly(english):
    """中文句子之间不用空格，英文要；拼接时最容易出错。"""
    glued = re.compile(r"[a-z)%][.;,!?:][A-Za-z(]| [.,;:]|[a-z] {2,}[a-z]|\.\.|\{|\}")
    plain = (html.unescape(re.sub(r"<[^>]+>|https?://\S+|\S+\.(?:com|cn|bat|csv|py)\b", "", t)) for t in english["texts"])
    assert [t for t in plain if glued.search(t)] == []


@pytest.mark.skipif(sys.platform != "win32", reason="字宽按 Windows 的字体量")
def test_english_labels_fit(english):
    assert english["cut"] == []


def draw_everything() -> None:
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QRect, QRectF, Qt
    from PySide6.QtGui import QFontMetricsF, QPainter
    from PySide6.QtWidgets import (
        QAbstractButton, QApplication, QComboBox, QLabel, QLineEdit, QScrollArea, QTableWidget, QTabWidget, QWidget,
    )

    from garmin_monitor import config, sync
    from garmin_monitor.analysis import morning_brief
    from garmin_monitor.db import Store
    from garmin_monitor.remind import make_plan
    from garmin_monitor.sources import DemoSource
    from garmin_monitor.ui import body, charts, live, map as maps, overview, theme, widgets
    from garmin_monitor.ui.live import FindDialog, LiveLink
    from garmin_monitor.ui.remind import PREVIEW, NudgeWindow
    from garmin_monitor.ui.window import MainWindow, SettingsDialog

    texts, cut, now = set(), set(), datetime(2026, 12, 27, 16)

    class Spy(QPainter):
        """记下画出来的文字；给了方框的，再看放不放得下。"""

        def drawText(self, *args):
            text = next(a for a in args if isinstance(a, str))
            texts.add(text)
            if isinstance(args[0], (QRect, QRectF)) and QFontMetricsF(self.font()).horizontalAdvance(text) > args[0].width() + 1 or "…" in text:
                cut.add(text)
            super().drawText(*args)

    for module in (body, charts, live, maps, overview, widgets):
        if hasattr(module, "QPainter"):
            module.QPainter = Spy

    def read(root):
        for w in [root, *root.findChildren(QWidget)]:
            texts.update((w.toolTip(), w.accessibleName(), w.accessibleDescription()))
            if w.isWindow():
                texts.add(w.windowTitle())
            if isinstance(w, (QLabel, QAbstractButton)):
                texts.add(w.text())
            elif isinstance(w, QLineEdit):
                texts.add(w.placeholderText())
            elif isinstance(w, QComboBox):
                texts.update(w.itemText(i) for i in range(w.count()))
            elif isinstance(w, QTabWidget):
                texts.update(w.tabText(i) for i in range(w.count()))
            elif isinstance(w, QTableWidget):
                cells = [w.horizontalHeaderItem(c) for c in range(w.columnCount())]
                cells += [w.item(r, c) for r in range(min(w.rowCount(), 40)) for c in range(w.columnCount())]
                texts.update(cell.text() for cell in cells if cell)
            if isinstance(w, (charts.Chart, charts.CalendarChart)):
                for i in range(0, w.count(), 1 if w.count() < 60 else 7):
                    if w.has_value(i):
                        tip = w.tip(i)
                        texts.update((tip.title, *(part for row in tip.rows for part in row[:2])))

    sync.BACKFILL_DAYS = 120
    app = QApplication([])
    app.setFont(theme.font(13))
    source = DemoSource(now)
    with Store(config.db_path("demo")) as store:
        for _ in range(4):
            sync.sync(store, source, now.date())
        for day, tags in source.journal(90).items():
            store.save_tags(day, tags)
        settings = config.Settings(language="en")
        window = MainWindow(settings, today=lambda: now.date(), now=lambda: now)
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        window.resize(1160, 820)
        window.show()
        window.refresh()
        for i in range(window.tabs.count()):
            window.tabs.setCurrentIndex(i)
            app.processEvents()
            window.grab()
            page = window.tabs.widget(i)
            (page.widget() if isinstance(page, QScrollArea) else page).grab()  # 滚动区以外的也要画出来
            read(page)
        read(window)
        for back in range(1, 7):  # 不同的日子会说不同的话
            day = now.date() - timedelta(days=back * 3)
            window.sleep_page.night = window.heart_day = day
            window.workouts.week_back = back
            window.refresh()
            for page in (window.sleep_page, window.workouts, window.tabs.widget(0)):
                read(page)
        rows = store.activities(now.date() - timedelta(days=119), now.date())
        for row in rows[-14:]:
            window.workouts.chosen = row["id"]
            window._refresh_page(window.workouts)
            read(window.workouts)
        for back in range(30):
            day = now.date() - timedelta(days=back)
            brief = morning_brief(store, day)
            texts.update((brief.headline, brief.advice, *brief.lines))
            for item in make_plan(store, settings, day).items:
                texts.update((item.title, item.text))
    link = LiveLink()
    link.start = lambda *_: None  # 不去找真的设备
    nudge = NudgeWindow()
    texts.update((PREVIEW.title, PREVIEW.text))
    if nudge.layout().minimumSize().width() > nudge.width():
        cut.add(f"NudgeWindow {nudge.layout().minimumSize().width()}")
    for dialog in (SettingsDialog(settings), FindDialog(True, link=link), nudge):
        read(dialog)
    window.keep_running = False
    window.close()
    print(json.dumps({"texts": sorted(filter(None, texts)), "cut": sorted(cut)}))


if __name__ == "__main__":
    draw_everything()
