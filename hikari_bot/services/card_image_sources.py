"""卡图与完整卡面共用的源地址、有效性检查和有界重试。"""
import asyncio
from dataclasses import dataclass

import aiohttp

from hikari_bot.services.card_image_cache import valid_card_image


IMAGE_ORIGIN = 'https://images.ygoprodeck.com/images/cards_cropped/'
IMAGE_FULL = 'https://images.ygoprodeck.com/images/cards/'
IMAGE_CHINESE = 'https://cdn.233.momobako.com/ygopro/pics/'
IMAGE_CHINESE_WEBP = 'https://cdn.233.momobako.com/ygoimg/ygopro/'
IMAGE_PRE_RELEASE = 'https://cdncf.moecube.com/ygopro-super-pre/data/pics/'
# 各来源请求单独限时；调用入口另设整体超时，取消后不再尝试备用源。
IMAGE_TIMEOUT = aiohttp.ClientTimeout(total=4, connect=2, sock_read=3)


@dataclass(frozen=True)
class ImageSource:
    name: str
    url: str
    full_card: bool = True
    retries: int = 0


def image_sources(code, *, artwork=False, half=False, pre_release_code=None):
    """完整卡面优先新中文源；插画仍优先裁切源。先行源使用登记的旧编号。"""
    webp = ImageSource('IMAGE_CHINESE_WEBP', f'{IMAGE_CHINESE_WEBP}{code}.webp')
    chinese = ImageSource('IMAGE_CHINESE', f'{IMAGE_CHINESE}{code}.jpg' + ('!half' if half and not artwork else ''))
    backups = []
    if pre_release_code and int(pre_release_code) != int(code):
        backups.append(ImageSource('IMAGE_PRE_RELEASE', f'{IMAGE_PRE_RELEASE}{int(pre_release_code)}.jpg'))
    backups.append(ImageSource('IMAGE_PRE_RELEASE', f'{IMAGE_PRE_RELEASE}{code}.jpg', retries=1))
    if artwork:
        return (ImageSource('IMAGE_ORIGIN', f'{IMAGE_ORIGIN}{code}.jpg', full_card=False), webp, chinese, *backups)
    return (webp, chinese, ImageSource('IMAGE_FULL', f'{IMAGE_FULL}{code}.jpg'), *backups)


async def download_image(session, source, *, log_message):
    """只重试暂时性网络/服务故障；404 和无效图直接交给下一个源。"""
    for attempt in range(source.retries + 1):
        try:
            async with session.get(source.url, timeout=IMAGE_TIMEOUT) as response:
                if response.status == 200:
                    return await asyncio.to_thread(valid_card_image, await response.read())
                retryable = response.status in (408, 429) or response.status >= 500
                await log_message(f'[card_image] {source.name} status={response.status}')
        except (aiohttp.ClientError, TimeoutError) as error:
            retryable = True
            await log_message(f'[card_image] {source.name} error={type(error).__name__}')
        except (OSError, ValueError) as error:
            retryable = False
            await log_message(f'[card_image] {source.name} invalid={type(error).__name__}')
        if not retryable or attempt == source.retries:
            break
        await asyncio.sleep(0.1)
    return None
