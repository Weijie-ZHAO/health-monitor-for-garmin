import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from garmin_monitor import live
from garmin_monitor.live import Device, RadioError, parse_measurement, read_forever, scan_forever


@pytest.mark.parametrize("data,bpm", [
    (b"\x00\x48", 72),  # 最简单的格式
    (b"\x01\x48\x00", 72),  # 16 位心率
    (b"\x06\x48", 72),  # 支持接触检测，已贴紧
    (b"\x04\x48", None),  # 支持接触检测，没贴紧
    (b"\x02\x48", 72),  # 不支持接触检测，忽略接触位
    (b"\x18\x48\x10\x00\x00\x04", 72),  # 后面带能量和 RR 间期
    (b"\x00\x00", None), (b"\x01\x48", None), (b"", None), (b"\x01\xff\xff", None),
])
def test_parse_measurement(data, bpm):
    assert parse_measurement(data) == bpm


class FakeRadio:
    """按脚本依次给出每次扫描和连接的结果。"""

    def __init__(self, scans, sessions=()):
        self.scans, self.sessions, self.connected = list(scans), list(sessions), []

    async def scan(self, seconds, found):
        step = self.scans.pop(0) if self.scans else []
        if isinstance(step, Exception):
            raise step
        for device in step:
            if found(device):
                return

    async def listen(self, device, on_data, done):
        self.connected.append(device)
        step = self.sessions.pop(0)
        if isinstance(step, Exception):
            raise step
        for packet in step["packets"]:
            on_data(packet)
            await asyncio.sleep(0)
        if step.get("hang"):
            await done.wait()


def run_reader(radio, rounds, **options):
    """跑 rounds 轮后停止，返回事件和每轮的等待时间。"""
    events, pauses = [], []

    async def sleep(seconds):
        pauses.append(seconds)
        if len(pauses) >= rounds:
            raise asyncio.CancelledError
        await asyncio.sleep(0)

    async def main():
        with pytest.raises(asyncio.CancelledError):
            await read_forever(radio, "AA", "Forerunner", events.append, sleep=sleep, **options)

    asyncio.run(asyncio.wait_for(main(), 10))
    return events, pauses


WATCH, OTHER = Device("AA", "Forerunner", -50), Device("BB", "别人的心率带", -40)


def test_reads_only_the_chosen_watch_and_reconnects():
    radio = FakeRadio([[OTHER, WATCH], [OTHER], [WATCH]],
                      [{"packets": [b"\x00\x48", b"\x04\x00"]}, {"packets": [b"\x00\x50"]}])
    events, _ = run_reader(radio, 3)
    assert [e["bpm"] for e in events if e["type"] == "beat"] == [72, None, 80]
    assert radio.connected == [WATCH, WATCH]


def test_watch_with_new_address_is_matched_by_name():
    moved = Device("CC", "Forerunner", -50)
    radio = FakeRadio([[moved]], [{"packets": [b"\x00\x48"]}])
    run_reader(radio, 1)
    assert radio.connected == [moved]


def test_unnamed_device_is_not_matched_by_empty_name():
    radio = FakeRadio([[Device("ZZ", "", -50)]])

    async def main():
        return await live._find(radio, "AA", "")

    assert asyncio.run(main()) is None


@pytest.mark.parametrize("packets", [[b"\x00\x48"], []])
def test_silent_connection_is_dropped(monkeypatch, packets):
    radio = FakeRadio([[WATCH]], [{"packets": packets, "hang": True}])
    original = live._wait
    monkeypatch.setattr(live, "_wait", lambda event, seconds: original(event, min(seconds, 0.05)))
    events, _ = run_reader(radio, 1, silence=0.05)
    assert len([e for e in events if e["type"] == "beat"]) == len(packets)


def test_errors_are_reported_and_retried():
    radio = FakeRadio([RadioError("电脑蓝牙没有打开"), [WATCH], [WATCH]],
                      [RadioError("连接手表超时，正在重试"), {"packets": [b"\x00\x48"]}])
    events, pauses = run_reader(radio, 3)
    assert [e["text"] for e in events if e.get("state") == "error"] == ["电脑蓝牙没有打开", "连接手表超时，正在重试"]
    assert pauses == [5.0, 5.0, live.SHORT_PAUSE]
    assert events[-1]["bpm"] == 72


def test_search_slows_down_when_watch_is_away():
    clock = iter(range(0, 10_000, 120))
    _, pauses = run_reader(FakeRadio([]), 5, now=lambda: next(clock))
    assert pauses == [1.0, 1.0, 30.0, 30.0, 30.0]


def test_scan_reports_each_device_once_and_updates_late_names():
    events = []

    class OneScan(FakeRadio):
        async def scan(self, seconds, found):
            if not self.scans:
                raise asyncio.CancelledError
            await super().scan(seconds, found)

    radio = OneScan([[Device("AA", "", -50), WATCH, WATCH], [WATCH, OTHER]])
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(scan_forever(radio, events.append))
    assert [(e["address"], e["name"]) for e in events] == [("AA", ""), ("AA", "Forerunner"), ("BB", "别人的心率带")]


def test_bleak_errors_have_plain_explanations():
    from bleak.exc import (
        BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason, BleakError, BleakGATTProtocolError,
        BleakGATTProtocolErrorCode,
    )

    explain = live.BleakRadio._explain
    off = BleakBluetoothNotAvailableError("x", BleakBluetoothNotAvailableReason.POWERED_OFF)
    assert "没有打开" in str(explain(off))
    locked = BleakGATTProtocolError(BleakGATTProtocolErrorCode.INSUFFICIENT_AUTHENTICATION)
    assert "配对" in str(explain(locked))
    assert "重试" in str(explain(BleakError("whatever")))


def test_real_process_streams_and_stops_when_parent_closes_stdin():
    process = subprocess.Popen(
        [sys.executable, "-m", "garmin_monitor.live", "--address=demo", "--name=模拟手表"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=Path(__file__).resolve().parents[1],
    )
    try:
        lines = [json.loads(process.stdout.readline()) for _ in range(4)]
        assert [e["type"] for e in lines] == ["state", "state", "beat", "beat"]
        assert "模拟手表" in lines[0]["text"] and 40 < lines[2]["bpm"] < 120
        started = time.monotonic()
        _, errors = process.communicate(timeout=5)  # 关闭标准输入并等待退出
        assert process.returncode == 0 and errors == b"" and time.monotonic() - started < 3
    finally:
        process.kill()
