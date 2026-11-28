"""网页、卡组生成及平台卡面共用的编号选择与中文缓存顺序。"""
from pathlib import Path

from .mycard_archive.overframe import preferred_image


def card_image_code(code, info):
    """仅旧先行编号使用默认出框图，正式卡密和明确异画保持原编号。"""
    code = int(code)
    temporary = (info or {}).get('temporary_id')
    canonical = (info or {}).get('id')
    if temporary and canonical and int(temporary) == code and 0 < int(canonical) < 100000000:
        return preferred_image(int(canonical), info)
    return code


def chinese_cache_paths(directory, code, *, half=True):
    """优先已修复的完整中文缓存，再兼容旧的小图；不读取英文回退目录。"""
    root = Path(directory)
    paths = [root / 'full' / f'{code}.jpg']
    if half:
        paths += [root / 'web-thumbs' / f'{code}.jpg', root / f'{code}.jpg']
    return paths
