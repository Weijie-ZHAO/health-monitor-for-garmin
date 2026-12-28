"""各页面共用的小部件。"""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..evidence import SOURCES, Finding
from ..i18n import sentence, tr
from . import theme


def label(text: str = "", px: int = 13, bold: bool = False, muted: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setFont(theme.font(px, bold))
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if muted:
        widget.setObjectName("muted")
    return widget


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(6)
    return frame, layout


def scroll_page() -> tuple[QScrollArea, QVBoxLayout]:
    """内容高过窗口时可以上下滚动的页面。"""
    area, page = QScrollArea(), QWidget()
    page.setObjectName("page")
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(page)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 12, 6, 12)
    layout.setSpacing(12)
    return area, layout


def title_row(title: str, note: str = "") -> tuple[QHBoxLayout, QLabel]:
    row, muted = QHBoxLayout(), label(note, 12, muted=True)
    row.addWidget(label(title, 13, bold=True))
    row.addSpacing(6)
    row.addWidget(muted)
    row.addStretch()
    return row, muted


class Ring(QWidget):
    """圆环加中间的数字。颜色只是辅助，旁边一定有文字说明。"""

    def __init__(self, name: str, size: int = 112) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setFixedSize(size, size)
        self.share, self.text, self.color = 0.0, "—", "series"

    def show_value(self, share: float | None, text: str, color: str = "series") -> None:
        self.share, self.text, self.color = min(1.0, max(0.0, share or 0.0)), text, color
        self.setAccessibleDescription(text)
        self.update()

    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width() * 0.09
        box = QRectF(self.rect()).adjusted(width, width, -width, -width)
        p.setPen(QPen(t.color("grid"), width))
        p.drawEllipse(box)
        if self.share:
            p.setPen(QPen(t.color(self.color), width, c=Qt.PenCapStyle.RoundCap))
            p.drawArc(box, 90 * 16, -round(self.share * 360 * 16))
        p.setPen(t.color("ink"))
        p.setFont(theme.font(round(self.width() * 0.23), bold=True))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, self.text)


class ZoneBar(QWidget):
    """五个心率区间的时长，从轻到重排成一条。"""

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName(tr("心率区间时长"))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.minutes: list[float] = []

    def sizeHint(self) -> QSize:
        return QSize(300, 44)

    def show_minutes(self, minutes: list[float] | None) -> None:
        self.minutes = minutes or []
        self.setVisible(bool(minutes))
        self.setToolTip("\n".join(tr("第 {i} 区：{m:.0f} 分钟", i=i, m=m) for i, m in enumerate(self.minutes, 1)))
        self.setAccessibleDescription(self.toolTip())
        self.update()

    def paintEvent(self, _event) -> None:
        total = sum(self.minutes)
        if not total:
            return
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(theme.font(11))
        metrics, used = QFontMetricsF(p.font()), [(i, m) for i, m in enumerate(self.minutes, 1) if m / total >= 0.005]
        space, left, free = self.width() - 2 * (len(used) - 1), 0.0, -1.0
        for i, minutes in used:
            width = minutes / total * space
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.color(f"z{i}"))
            p.drawRoundedRect(QRectF(left, 0, width, 16), 3, 3)
            text = tr("{i} 区 {minutes:.0f} 分", i=i, minutes=minutes)
            if minutes >= 0.5 and left > free and metrics.horizontalAdvance(text) <= self.width() - left:  # 太窄的段不写字，悬停可以看到
                p.setPen(t.color("ink2"))
                p.drawText(QRectF(left, 20, 90, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
                free = left + metrics.horizontalAdvance(text) + 6
            left += width + 2


TONES = {"good": ("✓", "good"), "warn": ("!", "serious"), "info": ("·", "ink2")}


def basis_html(finding: Finding, color: str) -> str:
    """依据写成可以点开原文的链接。"""
    parts = []
    if finding.why:
        text, link = SOURCES[finding.why]
        parts.append(tr('依据：{text} <a href="{link}" style="color:{color}">原文</a>', text=escape(text), link=escape(link), color=color))
    if finding.own:
        parts.append(tr("界限是本程序定的"))
    return sentence(tr("；").join(parts))


class FindingList(QWidget):
    """评价列表：图标、一句话、依据。"""

    def __init__(self) -> None:
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(1)
        self.grid.setColumnStretch(1, 1)
        self.findings: list[Finding] = []

    def show_findings(self, findings: list[Finding]) -> None:
        self.findings = findings
        while self.grid.count():
            old = self.grid.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        t = theme.current()
        for i, finding in enumerate(findings):
            icon, color = TONES[finding.tone]
            mark, text = label(icon, 14, bold=True), label(finding.text, 13)
            mark.setStyleSheet(f"color: {t.color(color).name()};")
            text.setWordWrap(True)
            self.grid.addWidget(mark, 2 * i, 0, Qt.AlignmentFlag.AlignTop)
            self.grid.addWidget(text, 2 * i, 1)
            html = basis_html(finding, t.series)
            if not html:
                text.setContentsMargins(0, 0, 0, 7)
                continue
            basis = label("", 11, muted=True)
            basis.setTextFormat(Qt.TextFormat.RichText)
            basis.setText(html)
            basis.setOpenExternalLinks(True)
            basis.setWordWrap(True)
            basis.setContentsMargins(0, 0, 0, 7)
            self.grid.addWidget(basis, 2 * i + 1, 1)


class Fact(QWidget):
    """小标题、数值、说明。"""

    def __init__(self, title: str) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        self.value, self.note = label("—", 18, bold=True), label("", 11, muted=True)
        self.note.setWordWrap(True)
        self.title = label(title, 12, muted=True)
        for widget in (self.title, self.value, self.note):
            layout.addWidget(widget)
        layout.addStretch()

    def show_fact(self, value: str, note: str = "") -> None:
        self.value.setText(value or "—")
        self.note.setText(note)


class Table(QTableWidget):
    """只读表格，按内容定高，不出现内部滚动条。"""

    def __init__(self, titles: list[str], select: bool = False) -> None:
        super().__init__(0, len(titles))
        self.setHorizontalHeaderLabels(titles)
        self.verticalHeader().hide()
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection if select else QTableWidget.SelectionMode.NoSelection)
        self.setShowGrid(False)
        self.setFont(theme.font(12))
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.horizontalHeaderItem(0).setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.verticalHeader().setDefaultSectionSize(28)

    def fill(self, rows: list[list[str]], fit: bool = True) -> None:
        self.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignLeft if c == 0 else Qt.AlignmentFlag.AlignRight))
                self.setItem(r, c, item)
        if fit:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.ensurePolished()
            self.setFixedHeight(28 * len(rows) + self.horizontalHeader().sizeHint().height() + 4)
