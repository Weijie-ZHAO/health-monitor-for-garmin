"""用本机的假服务器跑官方库，检查令牌、路径和错误处理。"""

import base64
import json
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import NOW

from garmin_monitor.sources import AuthError, DemoSource, GarminSource, RateLimited, SourceError
from garmin_monitor.sync import sync

DAY = date(2026, 12, 26)


def jwt(serial, lifetime=86400):
    body = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + lifetime, "n": serial}).encode())
    return f"h.{body.decode().rstrip('=')}.s"


class FakeGarmin:
    def __init__(self):
        self.tokens, self.paths, self.revoked = [], [], set()
        self.token_status, self.data_status = 200, 200
        demo, fake = DemoSource(NOW), self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status, body=b""):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if fake.token_status != 200 or self.headers["Authorization"] != "ApiKey good-key":
                    return self.reply(fake.token_status if fake.token_status != 200 else 401)
                fake.tokens.append(jwt(len(fake.tokens)))
                self.reply(200, fake.tokens[-1].encode())

            def do_GET(self):
                fake.paths.append(self.path)
                token = self.headers["Authorization"].removeprefix("Bearer ")
                if token in fake.revoked or token not in fake.tokens:
                    return self.reply(401)
                if fake.data_status != 200:
                    return self.reply(fake.data_status)
                path, _, query = self.path.partition("?")
                q = dict(p.split("=") for p in query.split("&") if p)
                parts = path.split("/")
                if path.endswith("/dailyHeartRate"):
                    name, a, b = "heart_rate", q["date"], q["date"]
                elif path == "/usersummary-service/usersummary/daily":
                    name, a, b = "detail", q["calendarDate"], q["calendarDate"]
                elif path.startswith("/download-service/files/activity/"):
                    file = demo.fetch("track", parts[-1], parts[-1])
                    return self.reply(200, file) if file else self.reply(404)
                elif path == "/activitylist-service/activities/search/activities":
                    found = demo.fetch("activities", date.fromisoformat(q["startDate"]), date.fromisoformat(q["endDate"]))
                    first = int(q["start"])
                    return self.reply(200, json.dumps(found[::-1][first:first + int(q["limit"])]).encode())
                elif path == "/biometric-service/heartRateZones/v2":
                    name, a, b = "zones", DAY.isoformat(), DAY.isoformat()
                elif path.startswith("/fitnessage-service/fitnessage/v2/"):
                    name, a, b = "fitness_age", parts[-1], parts[-1]
                elif path.startswith("/metrics-service/metrics/maxmet/daily/"):
                    name, a, b = "fitness", parts[-2], parts[-1]
                elif path.startswith("/hrv-service/hrv/daily/"):
                    name, a, b = "hrv", parts[-2], parts[-1]
                elif path.startswith("/hrv-service/hrv/"):
                    name, a, b = "hrv_night", parts[-1], parts[-1]
                else:
                    name = {"/usersummary-service/v2/dailysummaries": "daily",
                            "/sleep-service/sleep/dailySleepSummariesByDate": "sleep",
                            "/wellness-service/wellness/bodyBattery/reports/daily": "body_battery"}[path]
                    a, b = q["startDate"], q["endDate"]
                self.reply(200, json.dumps(
                    demo.fetch(name, date.fromisoformat(a), date.fromisoformat(b))).encode())

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def garmin(monkeypatch):
    monkeypatch.setenv("GARMIN_PERSONAL_API_BASE_URL", "unset")  # 测试后自动还原
    fake = FakeGarmin()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def source(fake, tmp_path, key="good-key"):
    built = GarminSource(key, fake.url, tmp_path / "token.json")
    built.throttle = 0
    return built


def test_full_sync_matches_demo(garmin, tmp_path, store, demo):
    from garmin_monitor.db import Store

    assert sync(store, source(garmin, tmp_path), NOW.date()).ok
    with Store(":memory:") as direct:
        sync(direct, demo, NOW.date())
        span = (date(2026, 1, 1), NOW.date())
        assert store.days(*span) == direct.days(*span)
        assert store.samples("heart_rate", DAY) == direct.samples("heart_rate", DAY)
        assert store.activities(*span) == direct.activities(*span) and store.activities(*span)
        assert store.track_versions() == direct.track_versions() and len(store.track_versions()) == 20
        assert store.get_state("zones") == direct.get_state("zones") and store.get_state("fitness_age")
    assert len(garmin.tokens) == 1, "令牌应该复用"


def test_revoked_token_is_refreshed_once(garmin, tmp_path):
    api = source(garmin, tmp_path)
    api.fetch("sleep", DAY, DAY)
    garmin.revoked.add(garmin.tokens[-1])
    assert api.fetch("sleep", DAY, DAY)
    assert len(garmin.tokens) == 2


def test_bad_key(garmin, tmp_path):
    with pytest.raises(AuthError):
        source(garmin, tmp_path, key="wrong").fetch("daily", DAY, DAY)
    assert garmin.paths == []


@pytest.mark.parametrize("status,error", [(429, RateLimited), (500, SourceError), (404, SourceError)])
def test_error_mapping(garmin, tmp_path, status, error):
    garmin.data_status = status
    with pytest.raises(error) as caught:
        source(garmin, tmp_path).fetch("daily", DAY, DAY)
    assert not isinstance(caught.value, AuthError)


def test_activity_pages_are_joined(garmin, tmp_path, demo, monkeypatch):
    monkeypatch.setattr("garmin_monitor.sources.PAGE", 7)
    start = date(2026, 9, 1)
    found = source(garmin, tmp_path).fetch("activities", start, DAY)
    expected = demo.fetch("activities", start, DAY)
    assert len(expected) > 14
    assert sorted(a["activityId"] for a in found) == [a["activityId"] for a in expected]


def test_activity_without_a_file_is_not_an_error(garmin, tmp_path):
    garmin.data_status = 404
    assert source(garmin, tmp_path).fetch("track", "123", "123") is None
    garmin.data_status = 429
    with pytest.raises(RateLimited):
        source(garmin, tmp_path).fetch("track", "123", "123")


def test_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("GARMIN_PERSONAL_API_BASE_URL", "unset")
    api = GarminSource("good-key", "http://127.0.0.1:9", tmp_path / "token.json")
    with pytest.raises(SourceError, match="网络"):
        api.fetch("daily", DAY, DAY)
