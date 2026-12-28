"""路线地图。路线在本机画；底图默认不加载，打开后才向 OpenStreetMap 请求看得见的那几块。

遵守 tile.openstreetmap.org 的使用规定：写明程序名、按服务器给的有效期缓存在本机、
只取正在看的区域、不预先批量下载，并一直显示来源。
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import __version__, config
from ..i18n import tr
from . import theme

URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
CREDIT = "© OpenStreetMap contributors"
AGENT = f"GarminMonitor/{__version__} (+https://github.com/Weijie-ZHAO/health-monitor-for-garmin)"
TILE, MIN_ZOOM, MAX_ZOOM = 256, 2, 18
KEPT = 200  # 内存里最多留这么多块
DISK = 100 * 1024 * 1024
RETRY = 60  # 失败的块隔这么多秒才再试
STEPS = ("z1", "z2", "z3", "z4", "z5")


def project(lat: float, lon: float, zoom: int) -> QPointF:
    """经纬度 → 这个缩放级别下的像素位置（网络墨卡托投影）。"""
    size = TILE * 2 ** zoom
    lat = math.radians(max(-85.0, min(85.0, lat)))
    return QPointF((lon + 180) / 360 * size, (1 - math.asinh(math.tan(lat)) / math.pi) / 2 * size)


class Tiles(QObject):
    """取底图。画到哪块才要哪块。"""

    ready = Signal()

    def __init__(self, url: str = URL, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.url = url
        self.kept: OrderedDict[tuple[int, int, int], QPixmap] = OrderedDict()
        self.asked: dict[tuple[int, int, int], QNetworkReply] = {}
        self.failed: dict[tuple[int, int, int], float] = {}
        self.network: QNetworkAccessManager | None = None

    def _connect(self) -> QNetworkAccessManager:
        if self.network is None:
            self.network = QNetworkAccessManager(self)
            cache = QNetworkDiskCache(self.network)
            cache.setCacheDirectory(str(config.home() / "map-cache"))
            cache.setMaximumCacheSize(DISK)
            self.network.setCache(cache)
        return self.network

    def get(self, key: tuple[int, int, int]) -> QPixmap | None:
        if key in self.kept:
            self.kept.move_to_end(key)
            return self.kept[key]
        if key not in self.asked and time.monotonic() - self.failed.get(key, -RETRY) >= RETRY:
            zoom, x, y = key
            request = QNetworkRequest(QUrl(self.url.format(z=zoom, x=x, y=y)))
            request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, AGENT)
            request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute, QNetworkRequest.CacheLoadControl.PreferCache)
            request.setTransferTimeout(15_000)
            reply = self._connect().get(request)
            self.asked[key] = reply
            reply.finished.connect(lambda: self._arrived(key, reply))
        return None

    def _arrived(self, key: tuple[int, int, int], reply: QNetworkReply) -> None:
        self.asked.pop(key, None)
        image = QPixmap()
        if reply.error() == QNetworkReply.NetworkError.NoError and image.loadFromData(reply.readAll()):
            self.kept[key] = image
            self.failed.pop(key, None)
            while len(self.kept) > KEPT:
                self.kept.popitem(last=False)
        else:
            self.failed[key] = time.monotonic()
        reply.deleteLater()
        self.ready.emit()


class RouteMap(QWidget):
    """滚轮或加减键缩放，拖动或方向键移动，双击或按 0 回到整条路线。"""

    def __init__(self, height: int = 380, tiles: Tiles | None = None) -> None:
        super().__init__()
        self.setAccessibleName(tr("路线地图"))
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tiles = tiles or Tiles()
        self.tiles.setParent(self)
        self.tiles.ready.connect(self.update)
        self.online = False
        self.paths: list[list[tuple[float, float, int]]] = []  # 每个点：纬度、经度、颜色档（-1 表示没有）
        self.single = True
        self.mark: tuple[float, float] | None = None
        self.zoom, self.center = MIN_ZOOM, QPointF()
        self.fitted = True
        self.grabbed: QPointF | None = None

    def sizeHint(self) -> QSize:
        return QSize(600, self.minimumHeight())

    def show_paths(self, paths: list[list[tuple[float, float, int]]], single: bool = True) -> None:
        """换颜色时路线没变，保留正在看的位置。"""
        same = [[p[:2] for p in path] for path in paths] == [[p[:2] for p in path] for path in self.paths]
        self.paths, self.single, self.mark = paths, single, None
        if not same:
            self.fit()
        self.update()

    def set_online(self, on: bool) -> None:
        self.online = on
        self.update()

    def show_mark(self, place: tuple[float, float] | None) -> None:
        if place != self.mark:
            self.mark = place
            self.update()

    # ---- 视野 ----
    def fit(self) -> None:
        """放下整条路线。看很多条时去掉最偏远的，否则一次旅行就会把视野拉到全国。"""
        self.fitted = True
        points = [p for path in self.paths for p in path]
        if not points:
            return
        lats, lons = sorted(p[0] for p in points), sorted(p[1] for p in points)
        cut = 0 if self.single else len(points) // 20
        south, north, west, east = lats[cut], lats[-1 - cut], lons[cut], lons[-1 - cut]
        for zoom in range(MAX_ZOOM - 1, MIN_ZOOM - 1, -1):
            a, b = project(north, west, zoom), project(south, east, zoom)
            if b.x() - a.x() <= self.width() - 60 and b.y() - a.y() <= self.height() - 60:
                break
        self.zoom, self.center = zoom, (a + b) / 2

    def _zoom_to(self, zoom: int, at: QPointF) -> None:
        """鼠标指着的地方保持不动。"""
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if zoom == self.zoom:
            return
        away, scale = at - QPointF(self.width() / 2, self.height() / 2), 2.0 ** (zoom - self.zoom)
        self.center = (self.center + away) * scale - away
        self.zoom, self.fitted = zoom, False
        self.update()

    def _move(self, by: QPointF) -> None:
        self.center, self.fitted = self.center + by, False
        self.update()

    def _at(self, lat: float, lon: float) -> QPointF:
        return project(lat, lon, self.zoom) - self.center + QPointF(self.width() / 2, self.height() / 2)

    # ---- 绘制 ----
    def paintEvent(self, _event) -> None:
        t, p = theme.current(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.setFont(theme.font(11))
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(self.rect()), 6, 6)
        p.setClipPath(frame)
        p.fillRect(self.rect(), t.color("plane"))
        if not self.paths:
            p.setPen(t.color("ink2"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("没有位置数据"))
            return
        dark = t is theme.DARK
        if self.online:
            self._draw_tiles(p)
            if dark:  # 底图只有浅色的，压暗以后浅色路线才看得清
                p.fillRect(self.rect(), t.color("plane", 0.6))
        if self.single:
            for path in self.paths:
                self._draw_route(p, t, path)
        else:
            self._draw_all(p, t)
        if self.mark:
            p.setPen(QPen(t.color("surface"), 3))
            p.setBrush(t.color("second"))
            p.drawEllipse(self._at(*self.mark), 8, 8)
        self._draw_scale(p, t)
        if self.online:
            self._words(p, t, CREDIT, right=True)
        if self.hasFocus():
            p.setPen(QPen(t.color("series"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)

    def visible_tiles(self) -> list[tuple[int, int, int]]:
        left, top = self.center.x() - self.width() / 2, self.center.y() - self.height() / 2
        count = 2 ** self.zoom
        return [(self.zoom, x, y) for x in range(math.floor(left / TILE), math.floor((left + self.width() - 1) / TILE) + 1)
                for y in range(math.floor(top / TILE), math.floor((top + self.height() - 1) / TILE) + 1) if 0 <= x < count and 0 <= y < count]

    def _draw_tiles(self, p: QPainter) -> None:
        shift, ratio = QPointF(self.width() / 2, self.height() / 2) - self.center, self.devicePixelRatioF()

        def edge(value: float) -> float:  # 对齐到屏幕像素，否则两块之间会露出细缝
            return round(value * ratio) / ratio

        for key in self.visible_tiles():
            if image := self.tiles.get(key):
                left, top = key[1] * TILE + shift.x(), key[2] * TILE + shift.y()
                spot = QRectF(QPointF(edge(left), edge(top)), QPointF(edge(left + TILE), edge(top + TILE)))
                p.drawPixmap(spot, image, QRectF(image.rect()))

    def _draw_route(self, p: QPainter, t: theme.Theme, path: list[tuple[float, float, int]]) -> None:
        spots = [self._at(lat, lon) for lat, lon, _ in path]
        line = QPainterPath(spots[0])
        for spot in spots[1:]:
            line.lineTo(spot)
        round_ = {"c": Qt.PenCapStyle.RoundCap, "j": Qt.PenJoinStyle.RoundJoin}
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(t.color("surface"), 8, **round_))
        p.drawPath(line)
        i = 0
        while i < len(path) - 1:  # 颜色相同的连续几段一起画
            j, color = i + 1, path[i + 1][2]
            part = QPainterPath(spots[i])
            part.lineTo(spots[j])
            while j < len(path) - 1 and path[j + 1][2] == color:
                j += 1
                part.lineTo(spots[j])
            p.setPen(QPen(t.color(STEPS[color] if color >= 0 else "axis"), 4.5, **round_))
            p.drawPath(part)
            i = j
        near = math.hypot(spots[0].x() - spots[-1].x(), spots[0].y() - spots[-1].y()) < 22
        for spot, name in (((spots[0], tr("起终")),) if near else ((spots[0], tr("起")), (spots[-1], tr("终")))):
            width = 30 if len(name) > 1 else 19
            p.setPen(QPen(t.color("surface"), 2))
            p.setBrush(t.color("ink"))
            p.drawRoundedRect(QRectF(spot.x() - width / 2, spot.y() - 9.5, width, 19), 9.5, 9.5)
            p.setPen(t.color("surface"))
            p.drawText(QRectF(spot.x() - width / 2, spot.y() - 9.5, width, 19), Qt.AlignmentFlag.AlignCenter, name)

    def _draw_all(self, p: QPainter, t: theme.Theme) -> None:
        """每条都是半透明的，走得越多颜色越实。"""
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(t.color("series", 0.22), 3, c=Qt.PenCapStyle.RoundCap, j=Qt.PenJoinStyle.RoundJoin))
        for path in self.paths:
            line = QPainterPath(self._at(*path[0][:2]))
            for lat, lon, _ in path[1:]:
                line.lineTo(self._at(lat, lon))
            p.drawPath(line)

    def _draw_scale(self, p: QPainter, t: theme.Theme) -> None:
        """比例尺：100 像素左右的整数长度。"""
        size = TILE * 2 ** self.zoom
        lat = math.atan(math.sinh(math.pi * (1 - 2 * self.center.y() / size)))
        metres = 40_075_017 * math.cos(lat) / size
        if metres <= 0:
            return
        length = next((n for power in range(1, 8) for n in (m * 10 ** power for m in (1, 2, 5)) if n / metres >= 50), 10 ** 7)
        text = tr("{value:g} 公里", value=length / 1000) if length >= 1000 else tr("{length} 米", length=length)
        box = self._words(p, t, text, right=False)
        p.setPen(QPen(t.color("ink"), 2))
        p.drawLine(QPointF(10, box.top() - 5), QPointF(10 + length / metres, box.top() - 5))

    def _words(self, p: QPainter, t: theme.Theme, text: str, right: bool) -> QRectF:
        width = QFontMetricsF(p.font()).horizontalAdvance(text) + 10
        box = QRectF(self.width() - width - 5 if right else 5, self.height() - 23, width, 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.color("surface", 0.85))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(t.color("ink"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        return box

    # ---- 交互 ----
    def wheelEvent(self, event) -> None:
        if not self.hasFocus():  # 没点过地图时滚轮用来翻页，免得滚到这里就卡住
            event.ignore()
            return
        self._zoom_to(self.zoom + (1 if event.angleDelta().y() > 0 else -1), event.position())
        event.accept()

    def mousePressEvent(self, event) -> None:
        self.grabbed = event.position()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if self.grabbed is not None:
            self._move(self.grabbed - event.position())
            self.grabbed = event.position()

    def mouseReleaseEvent(self, _event) -> None:
        self.grabbed = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, _event) -> None:
        self.reset()

    def reset(self) -> None:
        self.fit()
        self.update()

    def zoom_by(self, step: int) -> None:
        self._zoom_to(self.zoom + step, QPointF(self.width() / 2, self.height() / 2))

    def keyPressEvent(self, event) -> None:
        moves = {Qt.Key.Key_Left: (-80, 0), Qt.Key.Key_Right: (80, 0), Qt.Key.Key_Up: (0, -80), Qt.Key.Key_Down: (0, 80)}
        if event.key() in moves:
            self._move(QPointF(*moves[event.key()]))
        elif event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by(1)
        elif event.key() == Qt.Key.Key_Minus:
            self.zoom_by(-1)
        elif event.key() == Qt.Key.Key_0:
            self.reset()
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        if self.fitted:
            self.fit()
        super().resizeEvent(event)
