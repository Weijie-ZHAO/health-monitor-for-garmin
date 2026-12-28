"""python -m garmin_monitor [gui|sync|brief]"""

from __future__ import annotations

import argparse
import sys
from datetime import date

from . import config
from .analysis import morning_brief
from .db import Store
from .i18n import tr
from .runner import MissingKey, run_sync


def main() -> int:
    parser = argparse.ArgumentParser(prog="garmin_monitor", description=tr("佳明健康监控"))
    parser.add_argument("command", nargs="?", default="gui", choices=("gui", "sync", "brief"),
                        help=tr("gui 打开界面（默认）；sync 同步一次；brief 打印晨间简报"))
    command = parser.parse_args().command
    if command == "gui":
        from .ui.app import run

        return run()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    settings = config.Settings.load()
    if settings.source == "demo":
        print(tr("【模拟数据】"))
    if command == "sync":
        try:
            result = run_sync(settings, progress=print)
        except MissingKey as exc:
            print(exc)
            return 1
        print(result.message())
        return 0 if result.ok else 1
    with Store(config.db_path(settings.source)) as store:
        brief = morning_brief(store, date.today())
    print(f"{brief.day or ''} {brief.headline}".strip())
    for line in brief.lines:
        print(f"  {line}")
    print(brief.advice)
    return 0


if __name__ == "__main__":
    sys.exit(main())
