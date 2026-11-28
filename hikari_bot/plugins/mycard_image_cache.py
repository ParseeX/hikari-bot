"""Bot 启动后在后台预缓存卡组库缺失的卡图。"""
import asyncio
import json
import logging
import time

from nonebot import get_driver, require

from hikari_bot.core.config import settings
from hikari_bot.services.mycard_archive.image_cache import CardImageCache
from hikari_bot.services.mycard_archive.library import DeckLibrary
from hikari_bot.services.mycard_archive.full_image import start_image_recovery, stop_image_recovery
from hikari_bot.services.mycard_archive.overframe_sync import ROOT, sync

require('nonebot_plugin_apscheduler')
from nonebot_plugin_apscheduler import scheduler


cache = CardImageCache(DeckLibrary(settings.mycard_archive_dir / 'archive.sqlite3'))
driver = get_driver()
_overframe_task = None


async def update_overframe():
    """复用既有卡价快照，每天最多完成一轮；失败不替换当前图片。"""
    try:
        try:
            last = json.loads((ROOT / 'last-run.json').read_text())
        except (OSError, ValueError):
            last = {}
        if last.get('apply') and time.time() - last.get('completed_at', 0) < 86400:
            return
        result = await sync(settings.card_catalog_path, apply=True)
        logging.getLogger(__name__).info('出框图检查：%s 张，确认 %s 张，新增映射 %s 张',
                                        result['checked'], result['accepted'], len(result['added']))
    except Exception:
        logging.getLogger(__name__).exception('出框图检查失败，保留现有映射')


@scheduler.scheduled_job('interval', hours=1, id='mycard_overframe_sync',
                         max_instances=1, coalesce=True, misfire_grace_time=600)
async def scheduled_overframe():
    await update_overframe()


async def delayed_overframe():
    await asyncio.sleep(60)
    await update_overframe()


@driver.on_startup
async def start_cache():
    global _overframe_task
    cache.start()
    await start_image_recovery()
    _overframe_task = asyncio.create_task(delayed_overframe())


@driver.on_shutdown
async def stop_cache():
    if _overframe_task is not None:
        _overframe_task.cancel()
        await asyncio.gather(_overframe_task, return_exceptions=True)
    await cache.close()
    await stop_image_recovery()
