"""发现 OF 商品、比对中文图、备份后发布；不写卡片主库或卡组历史。"""
import asyncio
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
import uuid

import aiohttp

from hikari_bot.core.constants import DATA_DIR
from hikari_bot.services.card_catalog import CardCatalog
from hikari_bot.services.card_image_cache import write_card_image
from . import full_image
from .overframe import OVERFRAME_IMAGES
from .overframe_match import ALGORITHM, features, is_overframe, match_images, name_key
from .overframe_state import read_approved


ROOT = Path(DATA_DIR) / 'overframe'
REFERENCE_URL = 'https://files.cardrush.media/yugioh/ocha_products/{code}.webp'
MAX_BYTES = 4 * 1024 * 1024


def save_json(path, data):
    write_card_image(path, json.dumps(data, ensure_ascii=False, indent=2).encode())


@contextmanager
def sync_lock(root):
    """CLI 和后台任务共享进程锁；进程退出后操作系统自动释放。"""
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'sync.lock').open('a+b') as file:
        if os.name == 'nt':
            import msvcrt
            if file.tell() == 0:
                file.write(b'0'); file.flush()
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if os.name == 'nt':
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file, fcntl.LOCK_UN)


def parse_metadata(text):
    result = {}
    for line in text.splitlines():
        match = re.fullmatch(r'(\d+)\.webp:(\d+),(\d+),([a-f0-9]{32})', line)
        if match:
            result[int(match[1])] = match[4]
    if len(result) < 1000:
        raise ValueError('图源目录不完整，停止自动更新')
    return result


def discover(catalog, price_path, available, *, codes=None):
    """名称精确规范化匹配；数字邻近只用于找候选，不表示身份相同。"""
    with sqlite3.connect(Path(price_path).resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        products = [dict(row) for row in db.execute(
            'SELECT product_id,name,rarity,model_number FROM card_price_history '
            'WHERE id IN (SELECT MAX(id) FROM card_price_history GROUP BY product_id)')
                    if is_overframe(row['rarity'] or '')]
    names, records, owners, aliases = defaultdict(set), {}, defaultdict(set), defaultdict(set)
    with catalog.connect() as db:
        for row in db.execute('SELECT id,passcode,temporary_id,konami_cid FROM cards WHERE passcode IS NOT NULL'):
            if row['passcode']:
                base = int(row['passcode'])
                records[row['id']] = dict(row)
                owners[base].add(row['id'])
        for row in db.execute("SELECT card_id,name FROM card_names WHERE language='ja' AND source!='manual:alias'"):
            if name_key(row['name']):
                names[name_key(row['name'])].add(row['card_id'])
        for row in db.execute('SELECT image_id,card_id FROM card_artwork_ids'):
            owners[row['image_id']].add(row['card_id'])
            aliases[row['card_id']].add(row['image_id'])
    refs = defaultdict(list)
    unmatched = []
    for product in products:
        identity = names.get(name_key(product['name']), set())
        if len(identity) == 1 and next(iter(identity)) in records:
            refs[next(iter(identity))].append(product)
        else:
            unmatched.append(product['product_id'])
    cases = []
    for identity, record in records.items():
        base = int(record['passcode'])
        if codes is not None:
            if base not in codes:
                continue
        elif not record['temporary_id'] or int(record['temporary_id']) < 100000000 or not refs[identity]:
            continue
        candidates = sorted(code for code in (set(range(base, base + 17)) | aliases[identity]) & available.keys()
                            if not owners[code] or owners[code] == {identity})
        references = sorted(refs[identity], key=lambda r: (r['rarity'] != 'OFウルトラ',
                            r['rarity'] != 'OFプリズマティックシークレット', r['product_id']))
        reason = None
        if len(references) > 3 or len(candidates) > 64:
            reason = 'too_many_variants'
        cases.append({'base': base, 'catalog_id': identity, 'cid': record['konami_cid'],
                      'temporary_id': record['temporary_id'], 'references': references[:3],
                      'candidates': candidates[:64], 'blocked': reason})
    return cases, unmatched


class Downloads:
    def __init__(self, session, root):
        self.session, self.root = session, root
        self.limit = asyncio.Semaphore(3)

    async def get(self, url, key=None):
        path = self.root / key if key else None
        if path and path.exists() and time.time() - path.stat().st_mtime < 86400:
            return path.read_bytes()
        async with self.limit:
            try:
                async with self.session.get(url) as response:
                    response.raise_for_status()
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(32768):
                        data.extend(chunk)
                        if len(data) > MAX_BYTES:
                            raise ValueError('响应过大')
                if path:
                    # 图片必须可解码，避免将错误页缓存一整天。
                    await asyncio.to_thread(features, bytes(data))
                    write_card_image(path, data)
                return bytes(data)
            except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
                return None
            finally:
                await asyncio.sleep(.15)


async def evaluate_case(case, downloads, metadata):
    if case['blocked']:
        return {**case, 'image': None, 'reason': case['blocked'], 'scores': []}
    candidates, references = {}, {}
    missing_candidates = []
    missing_references = []
    for code in case['candidates']:
        data = await downloads.get(f'{full_image.CHINESE_WEBP}{code}.webp!/format/webp/fw/240/quality/85',
                                   f'cn-{code}-{metadata[code]}.webp')
        if data:
            candidates[code] = await asyncio.to_thread(features, data)
        else:
            missing_candidates.append(code)
    for ref in case['references']:
        code = ref['product_id']
        data = await downloads.get(REFERENCE_URL.format(code=code), f'jp-{code}.webp')
        if data:
            references[code] = await asyncio.to_thread(features, data)
        else:
            missing_references.append(code)
    result = match_images(candidates, references)
    if missing_candidates:
        result.update(image=None, reason='incomplete_candidates')
    elif missing_references:
        result.update(image=None, reason='incomplete_references')
    return {**case, **result, 'reference_images': sorted(references),
            'missing_candidates': missing_candidates, 'missing_references': missing_references}


def backup_file(source, destination):
    if not source.exists():
        return None
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
        raise OSError('备份校验失败')
    return digest


async def publish(results, catalog, downloads, metadata, root, run):
    state_path = root / 'approved.json'
    # 已有文件损坏时停止发布，不能把读取失败当成空映射覆盖。
    mappings = read_approved(state_path) if state_path.exists() else {}
    backup = run / 'backup'
    manifest = {'state': backup_file(state_path, backup / 'approved.json'),
                'image_root': str(full_image.IMAGE_DIR), 'files': {}}
    save_json(backup / 'manifest.json', manifest)
    added = []
    for result in results:
        base, image = result['base'], result['image']
        if image is None or image == base or base in OVERFRAME_IMAGES or base in mappings:
            continue
        info = catalog.by_id(base)
        owner = catalog.by_id(image)
        if (not info or not info.get('temporary_id') or int(info['temporary_id']) < 100000000
                or info.get('cid') is None or info['catalog_id'] != result['catalog_id']
                or info['cid'] != result['cid'] or owner and owner['catalog_id'] != info['catalog_id']
                or image in OVERFRAME_IMAGES.values() or any(e['image'] == image for e in mappings.values())):
            continue
        raw = await downloads.get(f'{full_image.CHINESE_WEBP}{image}.webp')
        if not raw or hashlib.md5(raw).hexdigest() != metadata[image]:
            result['publish_error'] = 'source_changed_or_unavailable'
            continue
        # 原图再次用同一判定器核验，避免缩略图与原图不一致。
        full_feature = await asyncio.to_thread(features, raw)
        refs = {}
        for product in result['reference_images']:
            data = await downloads.get(REFERENCE_URL.format(code=product), f'jp-{product}.webp')
            if data:
                refs[product] = await asyncio.to_thread(features, data)
        candidates = {image: full_feature}
        for other in result['candidates']:
            if other == image:
                continue
            data = await downloads.get(f'{full_image.CHINESE_WEBP}{other}.webp!/format/webp/fw/240/quality/85',
                                       f'cn-{other}-{metadata[other]}.webp')
            if data:
                candidates[other] = await asyncio.to_thread(features, data)
        if (len(refs) != len(result['reference_images']) or len(candidates) != len(result['candidates'])
                or match_images(candidates, refs)['image'] != image):
            result['publish_error'] = 'full_image_not_confirmed'
            continue
        data = await asyncio.to_thread(full_image.normalize_image, raw)
        for sub, suffix in (('full', '.jpg'), ('web-thumbs', '.jpg'), ('web-recovery', '.json')):
            relative = f'{sub}/{image}{suffix}'
            manifest['files'][relative] = backup_file(full_image.IMAGE_DIR / relative, backup / 'files' / relative)
        save_json(backup / 'manifest.json', manifest)
        full_image.persist_image(image, (data, 'zh'), info)
        if (full_image.load_disk_image(image) != (data, 'zh')
                or full_image.load_disk_image(image, 'thumb') != (full_image.resize_thumbnail(data), 'zh')):
            raise OSError('卡图写入验证失败')
        mappings[base] = {'image': image, 'catalog_id': info['catalog_id'], 'cid': info['cid'],
                          'algorithm': ALGORITHM, 'references': result['references'],
                          'scores': result['scores'], 'source_md5': metadata[image], 'run': run.name}
        added.append(base)
    if added:
        save_json(state_path, {'schema': 1, 'mappings': mappings})
        if read_approved(state_path) != mappings:
            raise OSError('映射回读验证失败')
    return added


async def sync(catalog_path, *, price_path=None, root=ROOT, apply=False, codes=None):
    root = Path(root)
    with sync_lock(root):
        run = root / 'runs' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8])
        run.mkdir(parents=True)
        catalog = CardCatalog(catalog_path)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25, connect=5)) as session:
            downloads = Downloads(session, root / 'downloads')
            raw = await downloads.get(f'{full_image.CHINESE_WEBP}metadata')
            if not raw:
                raise OSError('无法取得中文图源目录')
            metadata = parse_metadata(raw.decode())
            cases, unmatched = await asyncio.to_thread(discover, catalog,
                price_path or Path(DATA_DIR) / 'cardrush_prices.db', metadata, codes=codes)
            results = []
            # 每次仅三个卡片并发，下载器另限制总请求并发。
            for offset in range(0, len(cases), 3):
                results.extend(await asyncio.gather(*(evaluate_case(case, downloads, metadata)
                                                      for case in cases[offset:offset + 3])))
            save_json(run / 'decisions.json', results)
            added = await publish(results, catalog, downloads, metadata, root, run) if apply else []
            save_json(run / 'decisions.json', results)
            summary = {'algorithm': ALGORITHM, 'checked': len(cases),
                       'accepted': sum(r['image'] is not None for r in results),
                       'abstained': sum(r['image'] is None for r in results),
                       'added': added, 'unmatched_products': unmatched, 'completed_at': time.time(),
                       'apply': apply, 'run': str(run)}
            save_json(run / 'summary.json', summary)
            save_json(root / 'last-run.json', summary)
            return summary
