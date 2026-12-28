"""日志页：每天勾选做过的事，看它们和第二天早上的 HRV、静息心率有没有关系。"""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..db import Store
from ..facts import Facts
from ..habits import MIN_EACH, TAGS, impacts
from ..i18n import tr
from .sleep import cn_date
from .widgets import Table, card, label, scroll_page, title_row


class HabitPage(QWidget):
    moved = Signal()
    saved = Signal(object, object)  # 日期、{标签: 0 或 1}

    def __init__(self) -> None:
        super().__init__()
        self.day: date | None = None
        self.today: date | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area, layout = scroll_page()
        outer.addWidget(area)

        frame, inside = card()
        row = QHBoxLayout()
        self.title = label("", 13, bold=True)
        self.state = label("", 12, muted=True)
        self.previous, self.following = QPushButton(tr("前一天")), QPushButton(tr("后一天"))
        self.previous.clicked.connect(lambda: self._move(-1))
        self.following.clicked.connect(lambda: self._move(1))
        row.addWidget(self.title)
        row.addSpacing(8)
        row.addWidget(self.state)
        row.addStretch()
        row.addWidget(self.previous)
        row.addWidget(self.following)
        inside.addLayout(row)
        grid = QGridLayout()
        grid.setVerticalSpacing(8)
        self.boxes = {key: QCheckBox(name) for key, name in TAGS}
        for i, box in enumerate(self.boxes.values()):
            grid.addWidget(box, i // 3, i % 3)
        inside.addLayout(grid)
        row = QHBoxLayout()
        self.save = QPushButton(tr("保存这一天"))
        self.save.clicked.connect(self._save)
        row.addWidget(self.save)
        row.addWidget(label(tr("没勾选的算作没做。没保存过的日子不参与比较。"), 12, muted=True))
        row.addStretch()
        inside.addLayout(row)
        layout.addWidget(frame)

        frame, inside = card()
        inside.addLayout(title_row(tr("对恢复的影响"), tr("最近 90 天，比较第二天早上的数值"))[0])
        self.empty = label("", 13, muted=True)
        self.empty.setWordWrap(True)
        self.table = Table([tr("习惯"), tr("做了"), tr("没做"), "HRV", tr("静息心率"), tr("判断")])
        inside.addWidget(self.empty)
        inside.addWidget(self.table)
        note = label(tr("数值已减去各自近 28 天的水平。这只是相关，不代表因果：例如压力大的日子可能也喝了酒。"
                     "同时比较的习惯越多，越容易碰巧出现差别，这里已经做了校正。"), 12, muted=True)
        note.setWordWrap(True)
        inside.addWidget(note)
        layout.addWidget(frame)
        layout.addStretch()

    def _move(self, step: int) -> None:
        if self.today is None:
            return
        self.day = min((self.day or self.today) + timedelta(days=step), self.today)
        self.moved.emit()

    def _save(self) -> None:
        self.saved.emit(self.day or self.today, {key: int(box.isChecked()) for key, box in self.boxes.items()})

    def refresh(self, _store: Store, facts: Facts) -> None:
        self.today = facts.today
        day = self.day or facts.today
        self.following.setEnabled(day < facts.today)
        self.previous.setEnabled(day > facts.today - timedelta(days=89))
        saved = facts.tags.get(day.isoformat())
        self.title.setText(tr("{day}做过什么", day=cn_date(day)))
        self.state.setText(tr("已保存") if saved is not None else tr("还没有记录"))
        for key, box in self.boxes.items():
            box.setChecked(bool(saved and saved.get(key)))
        found = impacts(facts.rows, facts.all_tags())
        self.table.setVisible(bool(found))
        self.empty.setVisible(not found)
        self.empty.setText(tr("还不能比较：每个习惯，做了和没做的晚上都至少要有 {MIN_EACH} 个。运动、晚睡、步数由手表数据自动判断，不用勾选。",
                MIN_EACH=MIN_EACH))
        self.table.fill([[i.label, tr("{yes} 晚", yes=i.yes), tr("{no} 晚", no=i.no), f"{i.hrv:+.0f}%",
                          tr("{pulse:+.1f} 次/分", pulse=i.pulse) if i.pulse is not None else "", tr("差别较可靠") if i.clear else tr("可能是碰巧")] for i in found])
