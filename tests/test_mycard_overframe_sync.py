import asyncio
import hashlib
import io
import sqlite3
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageOps
import pytest

from hikari_bot.services.card_catalog import CardCatalog
from hikari_bot.services.mycard_archive import overframe_state as state
from hikari_bot.services.mycard_archive import overframe_sync as sync
from hikari_bot.services.mycard_archive.overframe import image_card_info
from hikari_bot.services.mycard_archive.overframe_match import features, is_overframe, match_images, name_key
from hikari_bot.services.mycard_archive.profile import card_image_code


def vector(*values):
    return (values,) * 3


def test_matching_requires_absolute_score_and_clear_margin():
    a, b = vector(1, 0), vector(0, 1)
    assert match_images({10: a, 11: b}, {1: a})['image'] == 10
    assert match_images({11: b, 12: vector(0, -1)}, {1: a})['image'] is None
    assert match_images({10: a, 11: a}, {1: a})['reason'] == 'ambiguous_candidates'
    assert match_images({10: a}, {1: a})['image'] is None
    assert match_images({10: a, 11: b}, {})['image'] is None
    assert match_images({10: a, 11: b}, {1: a, 2: b})['image'] is None


def test_new_of_rarity_and_fullwidth_names():
    assert is_overframe('OFシークレット') and is_overframe('グランドマスター')
    assert not is_overframe('シークレット')
    assert name_key('GDロボ・オービタル ７') == name_key('GDロボオービタル7')


@pytest.fixture
def data():
    image = Image.new('RGB', (240, 348), 'navy')
    draw = ImageDraw.Draw(image)
    for i in range(0, 240, 20):
        draw.rectangle((i, i // 2, i + 10, 300 - i // 3), fill=(i, 255 - i, 100))
    output = io.BytesIO(); image.save(output, 'JPEG')
    return output.getvalue()


def test_features_reject_placeholder_and_non_card():
    output = io.BytesIO(); Image.new('RGB', (240, 348), 'white').save(output, 'PNG')
    with pytest.raises(ValueError): features(output.getvalue())
    output = io.BytesIO(); Image.effect_noise((300, 300), 60).save(output, 'PNG')
    with pytest.raises(ValueError): features(output.getvalue())


def test_discovery_rejects_other_card_ids_and_ambiguous_names(tmp_path):
    catalog_path = tmp_path / 'catalog.db'
    with sqlite3.connect(catalog_path) as db:
        db.executescript('''
            CREATE TABLE cards(id,passcode,temporary_id,konami_cid);
            CREATE TABLE card_names(card_id,name,language,source);
            CREATE TABLE card_artwork_ids(image_id,card_id);
            INSERT INTO cards VALUES(1,'00000100','100000100',1),(2,'00000101',NULL,2),
                                    (3,'00000200','100000200',3),(4,'00000300','100000300',4);
            INSERT INTO card_names VALUES(1,'試験・７','ja','ygocdb:jp_name'),
                (2,'別カード','ja','ygocdb:jp_name'),(3,'重複','ja','ygocdb:jp_name'),
                (4,'重複','ja','ygocdb:jp_name');
            INSERT INTO card_artwork_ids VALUES(102,2);
        ''')
    price_path = tmp_path / 'price.db'
    with sqlite3.connect(price_path) as db:
        db.executescript('''CREATE TABLE card_price_history(id,product_id,name,rarity,model_number);
            INSERT INTO card_price_history VALUES(1,1,'試験7','OFシークレット','SET-001'),
                (2,2,'重複','OFウルトラ','SET-002');''')
    cases, unmatched = sync.discover(CardCatalog(catalog_path), price_path,
                                     {100: '', 101: '', 102: '', 103: '', 201: ''})
    assert len(cases) == 1 and cases[0]['base'] == 100
    assert cases[0]['candidates'] == [100, 103]
    assert unmatched == [2]


def test_automatic_state_only_changes_verified_temporary_identity(tmp_path, monkeypatch):
    monkeypatch.setattr(state, 'STATE_PATH', tmp_path / 'approved.json')
    info = {'id': 100, 'temporary_id': '100000100', 'catalog_id': 1, 'cid': 2}
    sync.save_json(state.STATE_PATH, {'schema': 1, 'mappings': {'100': {'image': 103, 'catalog_id': 1, 'cid': 2}}})
    assert card_image_code(100000100, info) == 103
    assert card_image_code(100, info) == 100
    assert card_image_code(101, info) == 101
    assert card_image_code(100000100, {**info, 'cid': 9}) == 100
    assert image_card_info(SimpleNamespace(by_id={100: info}.get), 103) == info
    assert image_card_info(SimpleNamespace(by_id={100: info}.get), 104) is None
    state.STATE_PATH.write_text('broken')
    assert card_image_code(100000100, info) == 100
    with pytest.raises(ValueError): state.read_approved(state.STATE_PATH)
    state.STATE_PATH.write_text('[]')
    assert card_image_code(100000100, info) == 100


def test_incomplete_candidates_never_auto_accept(data):
    class Downloads:
        async def get(self, url, key=None):
            return None if '/102.webp' in url else data
    case = {'base': 100, 'candidates': [100, 101, 102], 'references': [{'product_id': 1}], 'blocked': None}
    result = asyncio.run(sync.evaluate_case(case, Downloads(), {100: '', 101: '', 102: ''}))
    assert result['reason'] == 'incomplete_candidates' and result['image'] is None


@pytest.mark.parametrize('failure', [None, 'identity', 'source_changed', 'write'])
def test_publish_backs_up_and_only_exposes_complete_verified_images(tmp_path, monkeypatch, data, failure):
    root, run = tmp_path / 'state', tmp_path / 'run'
    root.mkdir(); run.mkdir()
    monkeypatch.setattr(sync.full_image, 'IMAGE_DIR', tmp_path / 'pics')
    image_path = sync.full_image.IMAGE_DIR / 'full/103.jpg'
    sync.write_card_image(image_path, b'old-cache')
    formal_path = sync.full_image.IMAGE_DIR / 'full/100.jpg'
    sync.write_card_image(formal_path, b'formal-unchanged')
    info = {'id': 100, 'temporary_id': '100000100', 'catalog_id': 1, 'cid': 2}
    catalog = SimpleNamespace(by_id=lambda code: (info if code == 100 else
                              {'catalog_id': 3} if failure == 'identity' else None))
    class Downloads:
        async def get(self, url, *args):
            if '/100.webp' in url:
                out = io.BytesIO()
                ImageOps.invert(Image.open(io.BytesIO(data))).save(out, 'JPEG')
                return out.getvalue()
            return data
    result = {'base': 100, 'image': 103, 'catalog_id': 1, 'cid': 2,
              'reference_images': [1], 'references': [], 'scores': [], 'candidates': [100, 103]}
    if failure == 'write':
        def broken(*args): raise OSError('disk full')
        monkeypatch.setattr(sync.full_image, 'persist_image', broken)
    operation = sync.publish([result], catalog, Downloads(),
                             {100: '', 103: 'wrong' if failure == 'source_changed' else hashlib.md5(data).hexdigest()}, root, run)
    if failure == 'write':
        with pytest.raises(OSError): asyncio.run(operation)
    else:
        assert asyncio.run(operation) == ([] if failure else [100])
    assert formal_path.read_bytes() == b'formal-unchanged'
    if failure:
        assert not (root / 'approved.json').exists()
    else:
        assert state.read_approved(root / 'approved.json')[100]['image'] == 103
        assert (run / 'backup/files/full/103.jpg').read_bytes() == b'old-cache'
        assert sync.full_image.load_disk_image(103)[1] == 'zh'
        assert sync.full_image.load_disk_image(103, 'thumb')[1] == 'zh'


def test_sync_lock_cannot_be_acquired_twice(tmp_path):
    with sync.sync_lock(tmp_path):
        with pytest.raises(OSError):
            with sync.sync_lock(tmp_path):
                pytest.fail('第二个发布进程不应获得锁')
