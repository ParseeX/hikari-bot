"""每日基础更新必须同步异画，即使百鸽资料未变化。"""
import json
import sqlite3
import sys
import urllib.error

import pytest

from hikari_bot.services.card_catalog import CardCatalog
from scripts.card_catalog import catalog as cat


@pytest.fixture
def setup_catalog(tmp_path, monkeypatch):
    path = tmp_path / 'catalog.sqlite3'
    with cat.connect(path) as db:
        cat.import_cards(db, {'13174': {
            'cid': 13174, 'id': 57312333, 'cn_name': '亚马逊的叫声',
            'data': {'type': 65538, 'ot': 3},
        }}, {})
        db.execute('INSERT INTO sync_state VALUES (?,?,?,?)',
                   ('ygocdb', '0' * 32, cat.now(), cat.now()))
    mc = tmp_path / 'mc.cdb'
    with sqlite3.connect(mc) as source:
        source.executescript('CREATE TABLE datas(id INTEGER,alias INTEGER,type INTEGER);'
                             'CREATE TABLE texts(id INTEGER,name TEXT);')
        source.executemany('INSERT INTO datas VALUES (?,?,65538)',
                           [(57312333, 0), (57312334, 57312333)])
        source.executemany('INSERT INTO texts VALUES (?,?)',
                           [(57312333, '亚马逊的叫声'), (57312334, '亚马逊的叫声')])
    values = {
        cat.BASE_URL + 'cards.zip.md5': json.dumps('0' * 32).encode(),
        cat.BASE_URL + 'idChangelog.jsonp': b'{}',
        cat.BASE_URL + 'releaseDates.json': b'[]',
    }
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        return values[url] if url in values else mc.read_bytes()

    monkeypatch.setattr(cat, 'fetch', fetch)
    monkeypatch.setattr(sys, 'argv', ['catalog.py', '--db', str(path), 'sync-base'])
    return path, mc, calls


def test_daily_entrypoint_imports_new_artwork_when_base_unchanged(setup_catalog):
    path, mc, calls = setup_catalog
    assert CardCatalog(path).image_ids('亚马逊的叫声') == [57312333]
    cat.main()
    assert CardCatalog(path).image_ids('亚马逊的叫声') == [57312333, 57312334]
    cat.main()
    assert CardCatalog(path).image_ids('57312334') == [57312333, 57312334]
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT COUNT(*) FROM card_artwork_ids').fetchone()[0] == 1
    assert calls.count(cat.MC_ARTWORK_URL) == 2


@pytest.mark.parametrize('failure', ['download', 'invalid_database'])
def test_failed_artwork_refresh_preserves_existing_mappings(setup_catalog, monkeypatch, failure):
    path, mc, calls = setup_catalog
    cat.main()
    with sqlite3.connect(path) as db:
        state = db.execute("SELECT * FROM sync_state WHERE source='mc:artworks'").fetchall()
    original_fetch = cat.fetch

    def fail(url, **kwargs):
        if url == cat.MC_ARTWORK_URL:
            if failure == 'download':
                raise urllib.error.URLError('unavailable')
            return b'<html>upstream unavailable</html>'
        return original_fetch(url, **kwargs)

    monkeypatch.setattr(cat, 'fetch', fail)
    with pytest.raises((urllib.error.URLError, sqlite3.DatabaseError)):
        cat.main()
    assert CardCatalog(path).image_ids('57312333') == [57312333, 57312334]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM sync_state WHERE source='mc:artworks'").fetchall() == state


def test_conflict_rolls_back_all_artwork_additions(setup_catalog):
    path, mc, calls = setup_catalog
    with cat.connect(path) as db:
        cat.import_cards(db, {'4007': {'cid': 4007, 'id': 89631139,
                         'cn_name': '青眼白龙', 'data': {'type': 17, 'ot': 3}}}, {})
        other = db.execute('SELECT id FROM cards WHERE konami_cid=4007').fetchone()[0]
        db.execute('INSERT INTO card_artwork_ids VALUES (?,?,?)', (57312335, other, 'mc:alias'))
    with sqlite3.connect(mc) as source:
        source.execute('INSERT INTO datas VALUES (57312335,57312333,65538)')
        source.execute("INSERT INTO texts VALUES (57312335,'亚马逊的叫声')")
    with pytest.raises(ValueError, match='已关联其他卡片'):
        cat.main()
    assert CardCatalog(path).image_ids('57312333') == [57312333]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM sync_state WHERE source='mc:artworks'").fetchone()[0] == 0


def test_unchanged_mc_snapshot_retries_newly_known_base_card(setup_catalog):
    path, mc, calls = setup_catalog
    with sqlite3.connect(mc) as source:
        source.executemany('INSERT INTO datas VALUES (?,?,17)',
                           [(89631139, 0), (89631140, 89631139)])
        source.executemany('INSERT INTO texts VALUES (?,?)',
                           [(89631139, '青眼白龙'), (89631140, '青眼白龙')])
    cat.main()
    with cat.connect(path) as db:
        cat.import_cards(db, {'4007': {'cid': 4007, 'id': 89631139,
                         'cn_name': '青眼白龙', 'data': {'type': 17, 'ot': 3}}}, {})
    cat.main()
    assert CardCatalog(path).image_ids('89631139') == [89631139, 89631140]
