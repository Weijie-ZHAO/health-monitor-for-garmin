"""浅色和深色两套颜色。取值来自一套验证过色盲可读性的参考色板。"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication

from ..i18n import tr

FONTS = ["Segoe UI", "Microsoft YaHei UI"]


@dataclass(frozen=True)
class Theme:
    plane: str
    surface: str
    ink: str
    ink2: str
    grid: str
    axis: str
    series: str
    deep: str
    rem: str
    light: str
    awake: str
    second: str  # 第二条曲线
    z1: str  # 心率区间：同一色相由浅到深（深色主题相反）
    z2: str
    z3: str
    z4: str
    z5: str
    good: str = "#0aac23"
    warning: str = "#fbb315"
    serious: str = "#f18a59"
    critical: str = "#dc3c3d"

    def color(self, name: str, alpha: float = 1.0) -> QColor:
        color = QColor(getattr(self, name))
        color.setAlphaF(alpha)
        return color


LIGHT = Theme(plane="#f9f9f9", surface="#ffffff", ink="#191919", ink2="#666666",
              grid="#e7e7e7", axis="#c2c2c2", series="#257de0",
              deep="#0e3d7e", rem="#257de0", light="#84b9f3", awake="#c2c2c2", second="#f47230",
              z1="#84b9f3", z2="#519ced", z3="#257de0", z4="#1b64be", z5="#0e3d7e")
DARK = Theme(plane="#0b0b0b", surface="#191919", ink="#efefef", ink2="#9c9c9c",
             grid="#303030", axis="#474747", series="#338ced",
             deep="#1b64be", rem="#519ced", light="#b6d5f8", awake="#6b6b6b", second="#e76624",
             z1="#1757ac", z2="#2370cd", z3="#338ced", z4="#84b9f3", z5="#cce3fd")


def current() -> Theme:
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


def font(px: int, bold: bool = False) -> QFont:
    result = QFont()
    result.setFamilies(FONTS)
    result.setPixelSize(px)
    result.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return result


def stylesheet(t: Theme) -> str:
    return f"""
    QWidget {{ color: {t.ink}; }}
    QMainWindow, QDialog, QWidget#page {{ background: {t.plane}; }}
    QScrollArea, QTabWidget::pane {{ border: none; background: {t.plane}; }}
    QFrame#card {{ background: {t.surface}; border: 1px solid {t.grid}; border-radius: 10px; }}
    QLabel#muted {{ color: {t.ink2}; }}
    QLabel#badge {{ color: #0b0b0b; background: {t.warning}; border-radius: 9px; padding: 2px 10px; }}
    QPushButton, QLineEdit {{
        background: {t.surface}; border: 1px solid {t.axis}; border-radius: 6px; padding: 5px 12px; }}
    QPushButton:hover {{ background: {t.grid}; }}
    QPushButton:focus, QLineEdit:focus {{ border: 1px solid {t.series}; }}
    QPushButton:checked {{ background: {t.grid}; font-weight: 600; }}
    QPushButton:disabled {{ color: {t.ink2}; }}
    QTabBar {{ background: transparent; }}
    QTabBar::tab {{ background: transparent; color: {t.ink2}; padding: 8px 14px; border: none; }}
    QTabBar::tab:selected {{ color: {t.ink}; border-bottom: 2px solid {t.series}; }}
    QCheckBox {{ spacing: 8px; }}
    QTableWidget::item:selected {{ background: {t.grid}; color: {t.ink}; }}
    QTableWidget {{ background: {t.surface}; border: 1px solid {t.grid}; gridline-color: {t.grid}; }}
    QHeaderView::section {{ background: {t.surface}; color: {t.ink2}; border: none;
        border-bottom: 1px solid {t.axis}; padding: 6px; }}
    QTableCornerButton::section {{ background: {t.surface}; border: none; }}
    """
