"""电脑使用状态：多久没动键鼠、是否在放视频、是否在开会或全屏。

只读取"最后一次键鼠操作的时间"和几个系统开关，不记录按了什么键、开了什么程序，也不保存。
任何一项读取失败都按"没有这种情况"处理，提醒照常工作。
"""

from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import dataclass

from .i18n import tr

log = logging.getLogger(__name__)

MIC_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
_reported: set[str] = set()


@dataclass(frozen=True)
class Activity:
    idle: float = 0.0  # 距离上次动键鼠的秒数
    display_on: bool = False  # 有程序要求屏幕常亮，通常是在放视频
    fullscreen: bool = False
    busy: str = ""  # 不该打扰的原因；空表示可以提醒


def _safe(check, default):
    try:
        return check()
    except Exception:  # 系统接口因版本而异，读不到就跳过，同一个错误只记一次
        if check.__name__ not in _reported:
            _reported.add(check.__name__)
            log.exception(tr("读取电脑状态失败：%s"), check.__name__)
        return default


def _idle() -> float:
    class LastInput(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_ulong)]

    info = LastInput(ctypes.sizeof(LastInput))
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        raise ctypes.WinError()
    # 两个计数都是 32 位，约 49.7 天归零一次，按位取余后仍然正确。
    return ((ctypes.windll.kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) / 1000


def _display_on() -> bool:
    flags = ctypes.c_ulong()
    status = ctypes.windll.powrprof.CallNtPowerInformation(16, None, 0, ctypes.byref(flags), 4)
    return status == 0 and bool(flags.value & 0x2)


def _notification_state() -> int:
    """2 全屏，3 全屏游戏，4 演示模式，5 可以通知。"""
    state = ctypes.c_int()
    return state.value if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 else 5


def _do_not_disturb() -> bool:
    """Windows 没有公开的"请勿打扰"接口，这里用开源项目通行的读法。"""
    name, stamp = ctypes.c_uint64(0xD83063EA3BF1C75), ctypes.c_ulong()
    value, size = ctypes.c_ulong(), ctypes.c_ulong(4)
    status = ctypes.windll.ntdll.NtQueryWnfStateData(
        ctypes.byref(name), None, None, ctypes.byref(stamp), ctypes.byref(value), ctypes.byref(size))
    return status == 0 and value.value in (1, 2)


def _microphone() -> bool:
    """有程序正在用麦克风，多半是在开会或通话。"""
    import winreg

    def used(path: str) -> bool:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            try:
                started = winreg.QueryValueEx(key, "LastUsedTimeStart")[0]
                if started and winreg.QueryValueEx(key, "LastUsedTimeStop")[0] == 0:
                    return True
            except FileNotFoundError:
                pass
            children = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
        return any(used(f"{path}\\{child}") for child in children)

    return used(MIC_KEY)


def read() -> Activity:
    if sys.platform != "win32":
        return Activity()
    state = _safe(_notification_state, 5)
    busy = (tr("正在使用麦克风") if _safe(_microphone, False) else
            tr("正在演示") if state == 4 else
            tr("正在全屏游戏") if state == 3 else
            tr("已开启请勿打扰") if _safe(_do_not_disturb, False) else "")
    return Activity(_safe(_idle, 0.0), _safe(_display_on, False), state == 2, busy)
