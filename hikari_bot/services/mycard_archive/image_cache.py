"""提前缓存已归档卡组的单卡图片，队列可从卡组库和磁盘缓存重建。"""
import asyncio
from functools import partial
from pathlib import Path
import time
import sqlite3

from nonebot import logger

from hikari_bot.services.card_image_cache import read_card_image
from hikari_bot.services.ygocard import CARD_PICS, get_ygopic
from hikari_bot.services.card_image_policy import card_image_code, chinese_cache_paths


class CardImageCache:
    def __init__(self, library, *, directory=None, download=None, scan_interval=30,
                 download_interval=0.25, retry_interval=300, clock=time.monotonic):
        self.library = library
        self.directory = Path(directory or CARD_PICS)
        self.download = download or partial(get_ygopic, refresh=True)
        self.scan_interval = scan_interval
        self.download_interval = download_interval
        self.retry_interval = retry_interval
        self.clock = clock
        self.queue = asyncio.Queue()
        self.pending = set()
        self.retries = {}
        self.validated = {}
        self.tasks = []
        self.downloaded = 0
        self.last_status = None
        self.image_codes = {}

    def cached(self, code):
        code = self.image_codes.get(code, code)
        if any(self.valid_file(path) for path in chinese_cache_paths(self.directory, code)):
            return True
        for folder in ('fallback', 'fallback-identified', 'full/fallback'):
            path = self.directory / folder / f'{code}.jpg'
            try:
                if time.time() - path.stat().st_mtime < 86400 and self.valid_file(path):
                    return True
            except OSError:
                pass
        return False

    def valid_file(self, path):
        try:
            stat = path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            if self.validated.get(path) == signature:
                return True
            if not read_card_image(path):
                raise ValueError('无效卡图')
            self.validated[path] = signature
            return True
        except (OSError, ValueError):
            self.validated.pop(path, None)
            return False

    def inventory(self):
        if not self.library.path.is_file():
            return [], []
        cards = self.library.card_ids()
        from hikari_bot.services.ygocard import catalog
        try:
            info = catalog.cards_by_id(cards)
            self.image_codes = {code: card_image_code(code, info.get(code)) for code in cards}
        except (OSError, sqlite3.Error):
            # 资料库暂不可用时维持上一次解析，不能重新接受已知错误的旧编号缓存。
            pass
        return cards, [code for code in cards if not self.cached(code)]

    async def scan_once(self):
        cards, missing = await asyncio.to_thread(self.inventory)
        now = self.clock()
        for code in missing:
            if code not in self.pending and self.retries.get(code, (0, 0))[1] <= now:
                self.pending.add(code)
                self.queue.put_nowait(code)
        status = (len(cards), len(cards) - len(missing), len(self.pending))
        if status != self.last_status:
            logger.info(f'[mycard_image_cache] 卡片 {status[0]}，已缓存 {status[1]}，待下载 {status[2]}')
            self.last_status = status
        return status

    async def scan(self):
        while True:
            try:
                await self.scan_once()
            except Exception as exc:
                logger.warning(f'[mycard_image_cache] 扫描失败：{type(exc).__name__}')
            await asyncio.sleep(self.scan_interval)

    async def worker(self):
        while True:
            code = await self.queue.get()
            try:
                # 排队期间查询可能已经下载过；不重复发起请求。
                if not await asyncio.to_thread(self.cached, code):
                    await self.download(code)
                    # 中文源仍缺图时下载入口会复用有效备用图；记录本次检查，
                    # 保留图片内容，下一天再检查中文源，避免按旧时间反复报失败。
                    for folder in ('fallback', 'fallback-identified', 'full/fallback'):
                        fallback = self.directory / folder / f'{self.image_codes.get(code, code)}.jpg'
                        if await asyncio.to_thread(self.valid_file, fallback):
                            await asyncio.to_thread(fallback.touch)
                    if not await asyncio.to_thread(self.cached, code):
                        raise ValueError('卡图待刷新')
                    self.downloaded += 1
                self.retries.pop(code, None)
            except Exception as exc:
                attempts = self.retries.get(code, (0, 0))[0] + 1
                delay = min(3600, self.retry_interval * 2 ** min(attempts - 1, 4))
                self.retries[code] = (attempts, self.clock() + delay)
                logger.warning(f'[mycard_image_cache] 卡图 {code} 延后重试：{type(exc).__name__}')
            finally:
                self.pending.discard(code)
                self.queue.task_done()
            await asyncio.sleep(self.download_interval)

    def start(self):
        if self.tasks:
            return
        self.tasks = [asyncio.create_task(self.scan(), name='mycard-image-cache-scan')]
        self.tasks.extend(asyncio.create_task(self.worker(), name=f'mycard-image-cache-{i}') for i in range(2))

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        while not self.queue.empty():
            self.queue.get_nowait()
            self.queue.task_done()
        self.pending.clear()
