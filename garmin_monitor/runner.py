"""按当前设置选数据源并同步一次。界面和命令行共用。"""

from __future__ import annotations

from collections.abc import Callable

from . import config
from .db import Store
from .i18n import tr
from .sources import DemoSource, GarminSource, Source
from .sync import SyncResult, sync


class MissingKey(Exception):
    pass


def build_source(settings: config.Settings) -> Source:
    if settings.source == "demo":
        return DemoSource()
    key = config.load_api_key(settings.region)
    if not key:
        raise MissingKey(tr("还没有保存密钥，请在设置里填写"))
    return GarminSource(key, config.REGIONS[settings.region], config.token_cache_path())


def run_sync(settings: config.Settings, **hooks: Callable) -> SyncResult:
    source = build_source(settings)
    with Store(config.db_path(settings.source)) as store:
        result = sync(store, source, **hooks)
        if isinstance(source, DemoSource) and not store.get_state("demo_journal"):
            for day, tags in source.journal(90).items():
                store.save_tags(day, tags)
            store.set_state("demo_journal", True)
        return result
