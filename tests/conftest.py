import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["GARMIN_MONITOR_LANG"] = "zh"  # 断言写的是中文原文；英文界面在 test_i18n.py 里另外检查

HISTORY = 120  # 测试里只回填这么多天，跑得快；整整一年的回填另有专门的测试
NOW = datetime(2026, 12, 27, 16, 0)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """测试不碰真实的数据目录。"""
    monkeypatch.setenv("GARMIN_MONITOR_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("garmin_monitor.sync.BACKFILL_DAYS", HISTORY)


@pytest.fixture
def store():
    from garmin_monitor.db import Store

    with Store(":memory:") as s:
        yield s


@pytest.fixture
def demo():
    from garmin_monitor.sources import DemoSource

    return DemoSource(NOW)
