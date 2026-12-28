import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import NOW
from PySide6.QtCore import QBuffer, QPointF
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from garmin_monitor import config, track
from garmin_monitor.sync import sync
from garmin_monitor.ui import map as maps

ROUTE = [[(10 + i / 1000, 20 + i / 2000, i % 5) for i in range(40)]]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class TileServer:
    """本机的假地图服务器，测试不访问外网。"""

    def __init__(self, status=200):
        self.asked, self.agents, outer = [], set(), self
        image, buffer = QPixmap(256, 256), QBuffer()
        image.fill(QColor("#ff0000"))
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        body = bytes(buffer.data())

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.asked.append(self.path)
                outer.agents.add(self.headers["User-Agent"])
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "max-age=600")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/{{z}}/{{x}}/{{y}}.png"


def shown(app, url, online=True):
    widget = maps.RouteMap(380, maps.Tiles(url))
    widget.resize(700, 380)
    widget.set_online(online)
    widget.show_paths(ROUTE)
    return widget


def paint(app, widget, until, seconds=5):
    stop = time.monotonic() + seconds
    while time.monotonic() < stop:
        image = widget.grab().toImage()
        app.processEvents()
        if until():
            break
        time.sleep(0.01)
    return image


def test_projection_matches_known_tiles():
    assert maps.project(0, 0, 1) == QPointF(256, 256)
    spot = maps.project(51.5, -0.12, 10)  # 伦敦
    assert (int(spot.x() // 256), int(spot.y() // 256)) == (511, 340)


def test_nothing_is_requested_until_switched_on(app):
    server = TileServer()
    widget = shown(app, server.url, online=False)
    paint(app, widget, lambda: False, 0.2)
    assert not server.asked and widget.tiles.network is None


def test_only_visible_tiles_are_requested_once(app):
    server = TileServer()
    widget = shown(app, server.url)
    wanted = {f"/{z}/{x}/{y}.png" for z, x, y in widget.visible_tiles()}
    paint(app, widget, lambda: len(widget.tiles.kept) == len(wanted))
    assert set(server.asked) == wanted and len(server.asked) == len(wanted) <= 12
    assert all(a.startswith("GarminMonitor/") for a in server.agents)
    image = widget.grab().toImage()
    assert image.pixelColor(int(5 * image.devicePixelRatio()), int(60 * image.devicePixelRatio())).red() > 200
    # 换一个控件：用本机缓存，不再请求。
    again = shown(app, server.url)
    paint(app, again, lambda: len(again.tiles.kept) == len(wanted))
    assert len(server.asked) == len(wanted) and again.tiles.kept


def test_failed_tiles_are_not_hammered(app):
    server = TileServer(status=500)
    widget = shown(app, server.url)
    count = len(widget.visible_tiles())
    paint(app, widget, lambda: len(widget.tiles.failed) == count)
    paint(app, widget, lambda: False, 0.3)
    assert len(server.asked) == count


def test_zoom_keeps_the_place_under_the_mouse(app):
    widget = shown(app, "", online=False)
    before, place = widget.zoom, widget._at(10.01, 20.01)
    widget._zoom_to(before + 2, place)
    after = widget._at(10.01, 20.01)
    assert widget.zoom == before + 2 and abs(after.x() - place.x()) < 0.01 and abs(after.y() - place.y()) < 0.01
    widget.reset()
    assert widget.zoom == before
    assert all(0 <= widget._at(*p[:2]).x() <= 700 and 0 <= widget._at(*p[:2]).y() <= 380 for p in ROUTE[0])


def test_recoloring_keeps_the_view(app):
    widget = shown(app, "", online=False)
    widget.zoom_by(1)
    zoom = widget.zoom
    widget.show_paths([[(a, b, 0) for a, b, _ in ROUTE[0]]])
    assert widget.zoom == zoom
    widget.show_paths([[(50, 8, 0), (50.01, 8, 0)]])
    assert widget.zoom != zoom or widget.fitted


def test_far_trip_does_not_shrink_the_overview(app):
    widget = shown(app, "", online=False)
    near = [[(10 + i / 1000, 20, -1) for i in range(100)]] * 30
    widget.show_paths([*near, [(40 + i / 1000, 90, -1) for i in range(100)]], single=False)
    assert widget.zoom >= 10


def test_path_from_a_real_fit_file(demo, store):
    sync(store, demo, NOW.date())
    item = next(a for a in store.activities(NOW.date().replace(month=11), NOW.date()) if a.get("distance"))
    path = store.track(item["id"])["path"]
    assert 100 < len(path) <= track.PATH_POINTS + 2 and all(9 < p[1] < 11 and 19 < p[2] < 21 for p in path)
    length = sum(((a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5 for a, b in zip(path, path[1:])) * 111_000
    assert 0.7 * item["distance"] < length < 1.4 * item["distance"]
    assert store.paths() and all(len(p) > 1 for p in store.paths())


def test_placeholder_positions_are_dropped():
    assert track._place(0, 0) == (None, None) and track._place(None, 5) == (None, None)
    assert track._place(2 ** 30, 2 ** 30) == (None, None)  # 北纬 90 度
    assert track._path([(0, 100, 0, None, None)]) == []


def test_map_switch_is_remembered(app):
    settings = config.Settings()
    assert settings.map_online is False
    settings.map_online = True
    settings.save()
    assert config.Settings.load().map_online is True
