"""蓝牙心率读取进程。

界面把它作为子进程启动，避免蓝牙和界面的线程模型互相影响。每行输出一个 JSON：
  {"type": "found", "address": ..., "name": ..., "rssi": ...}
  {"type": "state", "state": "searching|connecting|error", "text": ...}
  {"type": "beat", "ts": ..., "bpm": ...}   bpm 为 null 表示手表没贴紧皮肤
标准输入被关闭时，先正常断开手表再退出。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from .i18n import tr

HEART_RATE_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb"
HEART_RATE_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
DEMO_ADDRESS, DEMO_NAME = "demo", tr("模拟手表")

SCAN_SECONDS = 10.0
SILENCE_SECONDS = 15.0  # 连着却收不到数据，就当作断开重连
EAGER_SECONDS = 300.0  # 找了这么久还没找到，就放慢节奏
SHORT_PAUSE, LONG_PAUSE = 1.0, 30.0

Emit = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class Device:
    address: str
    name: str
    rssi: int
    handle: Any = None


class RadioError(Exception):
    """蓝牙出错，文字直接给用户看。"""


class Radio(Protocol):
    async def scan(self, seconds: float, found: Callable[[Device], bool]) -> None:
        """每发现一个心率设备就调用 found，返回 True 时提前结束。"""

    async def listen(self, device: Device, on_data: Callable[[bytes], None], done: asyncio.Event) -> None:
        """连接并订阅心率，直到 done 被设置；断开时自己设置 done。"""


def parse_measurement(data: bytes) -> int | None:
    """标准心率数据包 → 心率；没贴紧皮肤或数值不合理时返回 None。"""
    if len(data) < 2:
        return None
    flags = data[0]
    if flags & 0b100 and not flags & 0b010:  # 支持接触检测，但没有接触
        return None
    if flags & 1:
        if len(data) < 3:
            return None
        bpm = int.from_bytes(data[1:3], "little")
    else:
        bpm = data[1]
    return bpm if 25 <= bpm <= 250 else None


class BleakRadio:
    def __init__(self) -> None:
        try:
            import bleak
        except ImportError as exc:
            raise RadioError(tr("缺少蓝牙组件，请退出程序后重新运行 start.bat")) from exc
        self._bleak = bleak

    async def scan(self, seconds: float, found: Callable[[Device], bool]) -> None:
        stop = asyncio.Event()

        def seen(device, advertisement) -> None:
            if HEART_RATE_SERVICE in advertisement.service_uuids:
                name = advertisement.local_name or device.name or ""
                if found(Device(device.address, name, advertisement.rssi, device)):
                    stop.set()

        try:
            async with self._bleak.BleakScanner(seen):
                await _wait(stop, seconds)
        except (self._bleak.BleakError, OSError) as exc:
            raise self._explain(exc) from exc

    async def listen(self, device: Device, on_data: Callable[[bytes], None], done: asyncio.Event) -> None:
        try:
            async with self._bleak.BleakClient(
                device.handle, disconnected_callback=lambda _: done.set(), timeout=20
            ) as client:
                await client.start_notify(HEART_RATE_MEASUREMENT, lambda _, data: on_data(bytes(data)))
                await done.wait()
        except TimeoutError as exc:
            raise RadioError(tr("连接手表超时，正在重试")) from exc
        except (self._bleak.BleakError, OSError) as exc:
            raise self._explain(exc) from exc

    @staticmethod
    def _explain(exc: Exception) -> RadioError:
        from bleak.exc import (
            BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason as Reason,
            BleakCharacteristicNotFoundError, BleakGATTProtocolError, BleakGATTProtocolErrorCode as Code,
        )

        if isinstance(exc, BleakBluetoothNotAvailableError):
            if exc.reason in (Reason.NO_BLUETOOTH, Reason.NO_BLE_CENTRAL_ROLE):
                return RadioError(tr("这台电脑没有可用的低功耗蓝牙"))
            if exc.reason in (Reason.DENIED_BY_USER, Reason.DENIED_BY_SYSTEM, Reason.DENIED_BY_UNKNOWN):
                return RadioError(tr("Windows 不允许使用蓝牙，请在隐私设置里打开"))
            return RadioError(tr("电脑蓝牙没有打开"))
        if isinstance(exc, BleakCharacteristicNotFoundError):
            return RadioError(tr("这个设备没有提供心率数据"))
        if isinstance(exc, BleakGATTProtocolError) and exc.code in (
            Code.INSUFFICIENT_AUTHENTICATION, Code.INSUFFICIENT_ENCRYPTION,
            Code.INSUFFICIENT_ENCRYPTION_KEY_SIZE, Code.INSUFFICIENT_AUTHORIZATION,
        ):
            return RadioError(tr("手表要求先配对：请在 Windows 设置的蓝牙页面里添加这块手表"))
        return RadioError(tr("蓝牙连接中断，正在重试"))


class DemoRadio:
    """模拟手表：同样发送标准心率数据包。"""

    interval = 1.0

    async def scan(self, seconds: float, found: Callable[[Device], bool]) -> None:
        await asyncio.sleep(min(seconds, 0.5))
        found(Device(DEMO_ADDRESS, DEMO_NAME, -58))

    async def listen(self, device: Device, on_data: Callable[[bytes], None], done: asyncio.Event) -> None:
        drift = 0.0
        while not done.is_set():
            drift = 0.95 * drift + random.gauss(0, 0.7)
            on_data(bytes([0b110, round(74 + 6 * math.sin(time.time() / 70) + drift)]))
            await _wait(done, self.interval)


async def _wait(event: asyncio.Event, seconds: float) -> bool:
    try:
        await asyncio.wait_for(event.wait(), seconds)
    except TimeoutError:
        return False
    return True


async def scan_forever(radio: Radio, emit: Emit) -> None:
    """列出附近的心率设备，直到被取消。"""
    names: dict[str, str] = {}

    def found(device: Device) -> bool:
        if names.get(device.address) in (None, "") and names.get(device.address) != device.name:
            names[device.address] = device.name
            emit({"type": "found", "address": device.address, "name": device.name, "rssi": device.rssi})
        return False

    while True:
        try:
            await radio.scan(SCAN_SECONDS, found)
        except RadioError as exc:
            emit({"type": "state", "state": "error", "text": str(exc)})
            await asyncio.sleep(5)


async def read_forever(
    radio: Radio, address: str, name: str, emit: Emit,
    sleep: Callable[[float], Any] = asyncio.sleep, silence: float = SILENCE_SECONDS,
    now: Callable[[], float] = time.monotonic,
) -> None:
    """找到指定的手表并读取心率；断开后自动重连，直到被取消。"""
    searching_since = now()
    while True:
        emit({"type": "state", "state": "searching", "text": tr("正在找 {value}…", value=name or address)})
        error = None
        try:
            device = await _find(radio, address, name)
            if device is not None:
                emit({"type": "state", "state": "connecting", "text": tr("正在连接 {value}…", value=name or address)})
                if await _listen(radio, device, emit, silence):
                    searching_since = now()
        except RadioError as exc:
            error = exc
            emit({"type": "state", "state": "error", "text": str(exc)})
        eager = error is None and now() - searching_since < EAGER_SECONDS
        await sleep(SHORT_PAUSE if eager else LONG_PAUSE if error is None else 5.0)


async def _find(radio: Radio, address: str, name: str) -> Device | None:
    match: list[Device] = []

    def found(device: Device) -> bool:
        # 有些手表会更换蓝牙地址，所以名称相同也算。
        if device.address == address or (name and device.name == name):
            match.append(device)
        return bool(match)

    await radio.scan(SCAN_SECONDS, found)
    return match[0] if match else None


async def _listen(radio: Radio, device: Device, emit: Emit, silence: float) -> bool:
    """返回这次连接有没有收到过数据。"""
    done, fresh = asyncio.Event(), asyncio.Event()
    received = False

    def on_data(data: bytes) -> None:
        nonlocal received
        received = True
        fresh.set()
        emit({"type": "beat", "ts": round(time.time(), 2), "bpm": parse_measurement(data)})

    async def watchdog() -> None:
        while await _wait(fresh, silence):
            fresh.clear()
        done.set()

    listening = asyncio.ensure_future(radio.listen(device, on_data, done))
    # 连接本身可能要十几秒，所以收到第一条数据或连接结束后才开始计时。
    first = asyncio.ensure_future(_wait(fresh, silence * 2 + 20))
    guard = None
    try:
        await asyncio.wait({listening, first}, return_when=asyncio.FIRST_COMPLETED)
        if not listening.done():
            if not received:
                done.set()
            else:
                guard = asyncio.ensure_future(watchdog())
        await listening
    finally:
        for task in (first, guard, listening):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(*(t for t in (first, guard, listening) if t is not None), return_exceptions=True)
    return received


def _emit_line(event: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _cancel_when_parent_leaves(loop: asyncio.AbstractEventLoop, task: asyncio.Task) -> None:
    def watch() -> None:
        try:
            while os.read(0, 256):
                pass
        except OSError:
            pass
        try:
            loop.call_soon_threadsafe(task.cancel)
        except RuntimeError:  # 事件循环已经结束
            pass

    threading.Thread(target=watch, daemon=True).start()


async def _run(args: argparse.Namespace) -> None:
    _cancel_when_parent_leaves(asyncio.get_running_loop(), asyncio.current_task())
    try:
        radio: Radio = DemoRadio() if args.address == DEMO_ADDRESS else BleakRadio()
    except RadioError as exc:
        _emit_line({"type": "state", "state": "error", "text": str(exc)})
        return
    if args.scan:
        await scan_forever(radio, _emit_line)
    else:
        await read_forever(radio, args.address, args.name, _emit_line)


def main() -> int:
    parser = argparse.ArgumentParser(prog="garmin_monitor.live")
    parser.add_argument("--scan", action="store_true", help=tr("只列出附近的心率设备"))
    parser.add_argument("--address", default="")
    parser.add_argument("--name", default="")
    args = parser.parse_args()
    if not args.scan and not args.address:
        parser.error(tr("需要 --scan 或 --address"))
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        asyncio.run(_run(args))
    except (asyncio.CancelledError, KeyboardInterrupt, BrokenPipeError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
