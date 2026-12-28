"""路径、设置和密钥。数据都放在用户主目录下的 .garmin-monitor 里。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from datetime import time
from pathlib import Path

KEYRING_SERVICE = "garmin-monitor"
REGIONS = {
    "com": "https://personal.connectapi.garmin.com",
    "cn": "https://personal.connectapi.garmin.cn",
}


def home() -> Path:
    path = Path(os.environ.get("GARMIN_MONITOR_HOME") or Path.home() / ".garmin-monitor")
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Settings:
    source: str = "demo"  # demo 或 garmin
    region: str = "com"  # com（国际区）或 cn（国区）
    sync_minutes: int = 30
    live_address: str = ""  # 选定的蓝牙心率设备；空表示没选过，demo 是模拟手表
    live_name: str = ""
    live_on: bool = False  # 启动时自动连接
    sit_minutes: int = 60  # 连续用电脑多久提醒起身；0 表示不提醒
    remind_heart: bool = True  # 静坐心率偏高
    remind_sleep: bool = True  # 没睡好时的咖啡、小睡、下班、放松提醒
    remind_bed: bool = True  # 就寝
    work_end: str = "18:00"
    work_days: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])  # 0 是周一
    sleep_goal: int = 420  # 睡眠目标（分钟）
    bedtime: str = ""  # 空表示按最近的入睡时间自动推算
    paused_until: float = 0.0  # 暂停提醒到什么时候
    map_online: bool = False  # 地图是否联网加载底图
    language: str = "auto"  # 界面语言：auto 跟随系统，zh、en 等见 i18n.py

    @classmethod
    def load(cls) -> Settings:
        try:
            raw = json.loads((home() / "settings.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        known = {f.name for f in fields(cls)}
        settings = cls(**{"language": "zh"} | {k: v for k, v in raw.items() if k in known})  # 旧版本只有中文，升级后不变
        if settings.source not in ("demo", "garmin"):
            settings.source = "demo"
        if settings.region not in REGIONS:
            settings.region = "com"
        if not isinstance(settings.sync_minutes, int) or settings.sync_minutes < 15:
            settings.sync_minutes = 30
        settings._repair()
        return settings

    def _repair(self) -> None:
        """设置文件可能被手工改坏，不合理的值换回默认。"""
        default = Settings()
        for name, low, high in (("sit_minutes", 0, 240), ("sleep_goal", 300, 600), ("paused_until", 0, 1e11)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                setattr(self, name, getattr(default, name))
        if not isinstance(self.language, str):
            self.language = "auto"
        if not isinstance(self.map_online, bool):
            self.map_online = False
        if not isinstance(self.work_days, list) or not all(d in range(7) for d in self.work_days):
            self.work_days = default.work_days
        for name in ("work_end", "bedtime"):
            value = getattr(self, name)
            try:
                if value != "" or name == "work_end":
                    time.fromisoformat(value)
            except (TypeError, ValueError):
                setattr(self, name, getattr(default, name))

    def save(self) -> None:
        target = home() / "settings.json"
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(target)


def db_path(source: str) -> Path:
    """模拟数据和真实数据各用一个数据库，永远不混在一起。"""
    return home() / ("demo.db" if source == "demo" else "garmin.db")


def token_cache_path() -> Path:
    return home() / "token-cache.json"


def load_api_key(region: str) -> str | None:
    import keyring

    return keyring.get_password(KEYRING_SERVICE, f"api-key-{region}")


def save_api_key(region: str, key: str) -> None:
    import keyring

    keyring.set_password(KEYRING_SERVICE, f"api-key-{region}", key.strip())
