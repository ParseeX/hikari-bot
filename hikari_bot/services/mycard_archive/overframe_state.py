"""自动确认结果的只读快照；损坏时退回人工映射，禁止影响正式卡密。"""
import json
import os
from pathlib import Path

from hikari_bot.core.constants import DATA_DIR


STATE_PATH = Path(os.environ.get('HIKARI_SHARED_CARD_POLICY',
                                str(Path(DATA_DIR) / 'overframe' / 'approved.json')))
_cached = (None, {})


def read_approved(path=None):
    path = Path(path or STATE_PATH)
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('mappings'), dict):
        raise ValueError('无效出框映射格式')
    result = {}
    images = set()
    for key, entry in data['mappings'].items():
        base = int(key)
        if (not 0 < base < 100000000 or not isinstance(entry, dict)
                or type(entry.get('image')) is not int or not 0 < entry['image'] < 100000000
                or base == entry['image'] or type(entry.get('catalog_id')) is not int or entry['catalog_id'] <= 0
                or type(entry.get('cid')) is not int or entry['cid'] <= 0 or entry['image'] in images):
            raise ValueError('无效出框卡片身份')
        images.add(entry['image'])
        result[base] = entry
    return result


def approved():
    global _cached
    try:
        stat = STATE_PATH.stat()
        stamp = (str(STATE_PATH), stat.st_mtime_ns, stat.st_size)
        if _cached[0] != stamp:
            _cached = stamp, read_approved()
        return _cached[1]
    except (OSError, ValueError, TypeError):
        return {}


def same_card(entry, info):
    return bool(info and entry['catalog_id'] == info.get('catalog_id') and entry['cid'] == info.get('cid'))


def automatic_image(base, info):
    entry = approved().get(base)
    return entry['image'] if entry and same_card(entry, info) else base


def automatic_card_info(catalog, image):
    for base, entry in approved().items():
        if entry['image'] == image:
            info = catalog.by_id(base)
            if same_card(entry, info):
                return info
    return None
