import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from hikari_bot.services.mycard_archive import admin_auth
from hikari_bot.services.mycard_archive.admin_auth import AdminAuth, LoginLimited, LoginRejected, password_record
from hikari_bot.services.mycard_archive.presentation import classify, read_rules
from hikari_bot.services.mycard_archive.replay import Deck
from hikari_bot.services.mycard_archive.rule_admin import RuleAdmin, StaleRules


PASSWORD = 'test-only-password'


def test_collector_requires_login_origin_valid_settings_and_handles_conflict(web, monkeypatch):
    module, client = web
    endpoint = '/mc/admin/api/collector'
    assert client.get(endpoint).status_code == 401
    assert client.post(endpoint + '/accounts', json={}).status_code == 401
    assert client.post(endpoint + '/register', json={}).status_code == 401
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    monkeypatch.setattr(module.account_admin, 'active_runtime', None)
    assert client.get(endpoint).status_code == 503
    class Manager:
        def snapshot(self):
            return {'accounts': [], 'revision': 'a' * 64}
        async def register(self, revision, username, email, server, request_id):
            return {'registration': {'created': True, 'added': True}}
        async def configure(self, revision, concurrency):
            if revision != 'a' * 64:
                raise module.account_admin.StaleAccounts('请刷新')
            return {'concurrency': concurrency}
    monkeypatch.setattr(module.account_admin, 'active_runtime', SimpleNamespace(account_admin=Manager()))
    assert client.get(endpoint).json()['accounts'] == []
    body = {'revision': 'a' * 64, 'concurrency': 2}
    assert client.post(endpoint + '/settings', json=body, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    for invalid in (True, 0, 10, '2'):
        assert client.post(endpoint + '/settings', json={**body, 'concurrency': invalid}).status_code == 422
    assert client.post(endpoint + '/settings', json={**body, 'revision': 'b' * 64}).status_code == 409
    assert client.post(endpoint + '/settings', json=body).json() == {'concurrency': 2}
    registration = {'revision': 'a' * 64, 'username': 'new', 'email': 'new@example.com', 'server': 'backup', 'request_id': 'b' * 32}
    assert client.post(endpoint + '/register', json=registration, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert client.post(endpoint + '/register', json={**registration, 'server': 'arbitrary-host'}).status_code == 422
    assert client.post(endpoint + '/register', json=registration).json()['registration']['created']


def test_pie_center_auth_save_conflict_clear_and_rule_removal(web, root):
    module, client = web
    endpoint = '/mc/admin/api/pie-center'
    assert client.post(endpoint, json={}).status_code == 401
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    manager = RuleAdmin(root/'deck-rules.json')
    _, revision = manager.read()
    manager.change(revision, rule={'label': '测试系列', 'cards': [123]})
    state = client.get('/mc/admin/api/rules').json()
    assert state['pie_center_series'] is None
    body = {'revision': state['revision'], 'label': '测试系列'}
    assert client.post(endpoint, json=body, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert client.post(endpoint, json={**body, 'label': '不存在'}).status_code == 400
    assert client.post(endpoint, json={**body, 'label': True}).status_code == 422
    assert client.post(endpoint, json=body).status_code == 200
    assert client.post(endpoint, json=body).status_code == 409
    assert RuleAdmin(manager.path).read()[0]['pie_center_series'] == '测试系列'
    state = client.get('/mc/admin/api/rules').json()
    assert state['pie_center_series'] == '测试系列'
    assert client.post(endpoint, json={'revision': state['revision'], 'label': None}).status_code == 200
    assert 'pie_center_series' not in manager.read()[0]
    _, revision = manager.read()
    manager.pie_center(revision, '测试系列')
    _, revision = manager.read()
    manager.representative(revision, '测试系列', 456)
    data, revision = manager.read()
    assert data['pie_center_series'] == '测试系列'
    manager.change(revision, index=0)
    assert 'pie_center_series' not in manager.read()[0]
    assert json.loads(manager.path.with_suffix('.json.bak').read_text('utf-8'))['pie_center_series'] == '测试系列'


@pytest.mark.parametrize('legacy', [False, True])
def test_manual_deck_admin_auth_edit_and_refresh(web, root, monkeypatch, legacy):
    from hikari_bot.services.mycard_archive.presentation import deck_url
    module, client = web
    endpoint = '/mc/admin/api/manual-decks'
    assert client.get(endpoint).status_code == 401
    assert client.post(endpoint, json={}).status_code == 401
    assert client.post('/mc/admin/api/login', json={'password': PASSWORD}).status_code == 200
    refreshes = []
    client.app.state.mc_series_cache = SimpleNamespace(request_refresh=lambda: refreshes.append(True))
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(by_id=lambda code: {'id': code}))
    initial = client.get(endpoint).json()
    assert initial['decks'] == []
    link = deck_url(Deck('分享者', tuple(range(1, 41)), (101,), (102,)))
    if legacy:
        link = ('http://deck.ourygo.top/ydk/show.html?ygotype=deck&v=0&'
                'main=33396948_7902349_70903634_8124921_44519536_70368879*35&extra=&side=&name=test')
    body = {'revision': initial['revision'], 'player': '我的账号', 'link': link}
    assert client.post(endpoint, json=body, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert client.post(endpoint, json={**body, 'link': 'https://invalid.test/'}).status_code == 400
    assert client.post(endpoint, json=body).status_code == 200
    assert refreshes == [True]
    assert client.post(endpoint, json=body).status_code == 409
    saved = client.get(endpoint).json()
    row = saved['decks'][0]
    assert (row['main_count'], row['extra_count'], row['side_count']) == ((40, 0, 0) if legacy else (40, 1, 1))
    if legacy:
        from hikari_bot.services.mycard_archive.manual_decks import parse_link
        assert parse_link('我的账号', row['link']).main.count(70368879) == 35
    assert client.post(endpoint, json={'revision': saved['revision'], 'id': row['id'],
                                     'player': '修改后的用户名', 'link': None}).status_code == 200
    renamed = client.get(endpoint).json()['decks'][0]
    assert renamed['player'] == '修改后的用户名'
    assert renamed['updated_at'] == row['updated_at']
    assert len(refreshes) == 2
    assert not (root / 'archive.sqlite3').exists()


@pytest.fixture
def root(tmp_path):
    (tmp_path / 'admin-password.json').write_text(json.dumps(password_record(PASSWORD)))
    (tmp_path / 'deck-rules.json').write_text('{"version":1,"rules":[]}')
    return tmp_path


def test_auth_limits_failed_attempts_and_revokes_session_on_reset(root, monkeypatch):
    auth = AdminAuth(root)
    for _ in range(5):
        with pytest.raises(LoginRejected):
            auth.login('wrong', 'client')
    with pytest.raises(LoginLimited):
        auth.login(PASSWORD, 'client')
    token = auth.login(PASSWORD, 'another-client')
    assert auth.valid(token)
    assert token.encode() not in auth.db_path.read_bytes()
    now = admin_auth.time.time()
    monkeypatch.setattr(admin_auth.time, 'time', lambda: now + 29 * 24 * 3600)
    assert auth.valid(token)
    monkeypatch.setattr(admin_auth.time, 'time', lambda: now + 31 * 24 * 3600)
    assert not auth.valid(token)
    monkeypatch.setattr(admin_auth.time, 'time', lambda: now)
    assert auth.valid(token)
    auth.password_path.write_text(json.dumps(password_record('changed-password')))
    assert not auth.valid(token)


@pytest.fixture
def web(root, monkeypatch):
    spec = importlib.util.spec_from_file_location('mc_admin_test', Path('hikari_bot/plugins/web/routes/mycard_admin.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'settings', SimpleNamespace(mycard_archive_dir=root, card_catalog_path=root/'cards.db'))
    cards = {123: {'id': 123, 'cn_name': '主卡甲', 'data': {'type': 0x21}},
             456: {'id': 456, 'cn_name': '主卡乙', 'data': {'type': 2}}}
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(
        by_id=lambda code: cards.get(code), search_many=lambda query, **kwargs: [c for c in cards.values() if query in c['cn_name']]))
    app = FastAPI()
    app.include_router(module.router)
    with TestClient(app, base_url='https://ygo.xyk.one', headers={'Origin': module.ORIGIN}) as client:
        yield module, client


def test_admin_page_is_public_but_all_data_and_mutations_require_login(web):
    module, client = web
    assert client.get('/mc/admin').status_code == 200
    for path in ['rules', 'cards?q=主卡甲']:
        assert client.get('/mc/admin/api/' + path).status_code == 401
    for path in ['rules', 'rules/delete', 'logout']:
        assert client.post('/mc/admin/api/' + path, json={}).status_code == 401
    assert client.post('/mc/admin/api/login', json={'password': PASSWORD}, headers={'Origin': 'https://evil.invalid'}).status_code == 403


def test_effect_text_search_is_only_enabled_for_recognition_cards(web, monkeypatch):
    module, client = web
    requests = []

    def search_many(query, *, include_effect=False):
        requests.append((query, include_effect))
        if not include_effect:
            return []
        return [
            {'id': 111, 'cn_name': '效果命中的主卡组卡', 'data': {'type': 0x21}},
            {'id': 222, 'cn_name': '效果命中的额外卡组卡', 'data': {'type': 0x41}},
        ]

    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(search_many=search_many))
    assert client.post('/mc/admin/api/login', json={'password': PASSWORD}).status_code == 200
    result = client.get('/mc/admin/api/cards?q=特殊召唤').json()['cards']
    assert [card['id'] for card in result] == [111]
    assert client.get('/mc/admin/api/cards?q=特殊召唤&purpose=representative').json()['cards'] == []
    assert requests == [('特殊召唤', True), ('特殊召唤', False)]


def test_classification_search_only_returns_main_deck_cards(web, monkeypatch):
    module, client = web
    # 主卡灵摆、仪式保留；额外灵摆仍要排除，数字卡号查询也不能绕过筛选。
    types = [0x11, 0x21, 0x81, 0x1000021, 2, 4,
             0x41, 0x2001, 0x800001, 0x4000001, 0x1000041, 0x1002001, 0x1800001, 0x4001, None]
    cards = [{'id': i + 1, 'cn_name': f'系列{i}', 'data': {'type': kind}}
             for i, kind in enumerate(types)]
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(
        search_many=lambda query, **kwargs: [c for c in cards if str(c['id']) == query] if query.isdigit() else cards))
    assert client.post('/mc/admin/api/login', json={'password': PASSWORD}).status_code == 200
    result = client.get('/mc/admin/api/cards', params={'q': '系列'}).json()
    assert [c['id'] for c in result['cards']] == [1, 2, 3, 4, 5, 6]
    assert result['card'] == result['cards'][0]
    assert client.get('/mc/admin/api/cards?q=7').json() == {'cards': [], 'card': None}


def test_edit_rules_multilabel_main_only_conflict_and_logout(web, root):
    module, client = web
    response = client.post('/mc/admin/api/login', json={'password': PASSWORD})
    assert response.status_code == 200
    cookie = response.headers['set-cookie'].lower()
    assert 'secure' in cookie and 'httponly' in cookie and 'samesite=strict' in cookie
    assert f'max-age={admin_auth.SESSION_SECONDS}' in cookie
    assert client.get('/mc/admin/api/cards?q=主卡甲').json()['cards'][0]['id'] == 123
    assert len(client.get('/mc/admin/api/cards?q=主卡').json()['cards']) == 2
    assert client.get('/mc/admin/api/cards?q=不存在').json()['cards'] == []
    state = client.get('/mc/admin/api/rules').json()
    original = state['revision']
    body = {'revision': original, 'label': '分类甲', 'cards': [123], 'match': 'any'}
    assert client.post('/mc/admin/api/rules', json={**body, 'match':'all'}).status_code == 422
    assert client.post('/mc/admin/api/rules', json=body).status_code == 200
    assert client.post('/mc/admin/api/rules', json=body).status_code == 409
    state = client.get('/mc/admin/api/rules').json()
    body.update(revision=state['revision'], label='分类乙', cards=[456])
    assert client.post('/mc/admin/api/rules', json=body, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert client.post('/mc/admin/api/rules', json=body).status_code == 200
    rules = read_rules(root/'deck-rules.json')
    assert classify(Deck('甲', (123, 456), (), ()), rules)['labels'] == ['分类甲', '分类乙']
    assert classify(Deck('甲', (123,), (456,), (456,)), rules)['labels'] == ['分类甲']
    state = client.get('/mc/admin/api/rules').json()
    assert client.post('/mc/admin/api/rules', json={**body, 'revision':state['revision'], 'index':1, 'label':'新分类'}).status_code == 200
    state = client.get('/mc/admin/api/rules').json()
    assert client.post('/mc/admin/api/rules/delete', json={'revision':state['revision'],'index':0}).status_code == 200
    assert read_rules(root/'deck-rules.json')[0]['label'] == '新分类'
    assert len(read_rules(root/'deck-rules.json.bak')) == 2
    assert client.post('/mc/admin/api/logout', json={}).status_code == 200
    assert client.get('/mc/admin/api/rules').status_code == 401


def test_unconfigured_password_fails_closed(web, root):
    module, client = web
    (root/'admin-password.json').unlink()
    assert client.post('/mc/admin/api/login', json={'password':PASSWORD}).status_code == 503
    assert client.get('/mc/admin/api/rules').status_code == 401


def test_rule_can_save_more_than_twenty_selected_cards(web, root, monkeypatch):
    module, client = web
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(by_id=lambda code: {'id':code}))
    assert client.post('/mc/admin/api/login', json={'password':PASSWORD}).status_code == 200
    revision = client.get('/mc/admin/api/rules').json()['revision']
    cards = list(range(100, 130))
    assert client.post('/mc/admin/api/rules', json={
        'revision': revision, 'label':'系列', 'cards':cards, 'match':'any',
    }).status_code == 200
    assert read_rules(root/'deck-rules.json')[0]['cards'] == cards


def test_atomic_rule_changes_preserve_old_rules_and_reject_stale_input(root):
    manager = RuleAdmin(root/'deck-rules.json')
    _, revision = manager.read()
    manager.change(revision, rule={'label':'甲','cards':[123],'match':'any'})
    saved = manager.path.read_bytes()
    with pytest.raises(StaleRules):
        manager.change(revision, index=0)
    _, revision = manager.read()
    with pytest.raises(ValueError):
        manager.change(revision, rule={'label':'坏规则','cards':[]})
    assert manager.path.read_bytes() == saved


def test_representative_persistence_conflicts_clear_and_shared_label(web, root):
    module, client = web
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    manager = RuleAdmin(root/'deck-rules.json')
    for code in (123, 456):
        _, rev = manager.read()
        manager.change(rev, rule={'label': '混合', 'cards': [code]})
    state = client.get('/mc/admin/api/rules').json()
    assert state['effective_representatives'] == {'混合': 123}
    assert state['representatives'] == {}
    body = {'revision': state['revision'], 'label': '混合', 'card_id': 456}
    assert client.post('/mc/admin/api/representatives', json=body,
                       headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert client.post('/mc/admin/api/representatives', json={**body, 'card_id': 999}).status_code == 400
    assert client.post('/mc/admin/api/representatives', json={**body, 'card_id': True}).status_code == 422
    assert client.post('/mc/admin/api/representatives', json=body).status_code == 200
    assert client.post('/mc/admin/api/representatives', json=body).status_code == 409
    assert RuleAdmin(manager.path).read()[0]['representatives'] == {'混合': 456}
    state = client.get('/mc/admin/api/rules').json()
    assert state['representatives'] == {'混合': 456} and state['names']['456'] == '主卡乙'
    assert state['effective_representatives'] == {'混合': 456}
    manager.change(state['revision'], index=0)
    data, rev = manager.read()
    assert data['representatives'] == {'混合': 456}
    assert client.post('/mc/admin/api/representatives', json={**body, 'revision': rev, 'card_id': 123}).status_code == 200
    data, rev = manager.read()
    assert data['representatives'] == {'混合': 123}
    assert client.post('/mc/admin/api/representatives', json={**body, 'revision': rev, 'card_id': None}).status_code == 200
    assert manager.read()[0]['representatives'] == {}
    assert client.get('/mc/admin/api/rules').json()['effective_representatives'] == {'混合': 456}
    assert json.loads(manager.path.with_suffix('.json.bak').read_text('utf-8'))['representatives'] == {'混合': 123}



def test_home_art_visibility_is_per_category_revocable_and_pruned(web, root):
    module, client = web
    endpoint = '/mc/admin/api/home-art-visibility'
    manager = RuleAdmin(root / 'deck-rules.json')
    for code in (123, 456):
        _, rev = manager.read()
        manager.change(rev, rule={'label': 'FTK', 'cards': [code]})

    state = client.get('/mc/admin/api/rules')
    assert state.status_code == 401
    assert client.post(endpoint, json={}).status_code == 401
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    state = client.get('/mc/admin/api/rules').json()
    assert state['hidden_home_art'] == []
    body = {'revision': state['revision'], 'label': 'FTK', 'hidden': True}
    assert client.post(endpoint, json=body, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert client.post(endpoint, json={**body, 'hidden': 1}).status_code == 422
    assert client.post(endpoint, json={**body, 'label': '不存在'}).status_code == 400
    assert client.post(endpoint, json=body).status_code == 200
    assert client.post(endpoint, json=body).status_code == 409
    assert manager.read()[0]['hidden_home_art'] == ['FTK']
    assert client.get('/mc/admin/api/rules').json()['effective_representatives'] == {'FTK': 123}

    _, rev = manager.read()
    manager.change(rev, index=0)
    assert manager.read()[0]['hidden_home_art'] == ['FTK']
    _, rev = manager.read()
    manager.change(rev, index=0)
    assert 'hidden_home_art' not in manager.read()[0]

    _, rev = manager.read()
    manager.change(rev, rule={'label': 'FTK', 'cards': [123]})
    state = client.get('/mc/admin/api/rules').json()
    assert state['hidden_home_art'] == []  # 新建同名分类不能继承已删除的设置。
    body = {'revision': state['revision'], 'label': 'FTK', 'hidden': True}
    assert client.post(endpoint, json=body).status_code == 200
    body['revision'] = client.get('/mc/admin/api/rules').json()['revision']
    body['hidden'] = False
    assert client.post(endpoint, json=body).status_code == 200
    assert client.get('/mc/admin/api/rules').json()['hidden_home_art'] == []


def test_subject_box_roundtrip_shared_image_legacy_client_and_validation(web, root):
    module, client = web
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    manager = RuleAdmin(root/'deck-rules.json')
    _, revision = manager.read()
    manager.change(revision, rule={'label': '主体测试', 'cards': [123]})
    subject = {'x': .2, 'y': .1, 'width': .6, 'height': .7}
    def save(**changes):
        state = client.get('/mc/admin/api/rules').json()
        return client.post('/mc/admin/api/representatives', json={
            'revision': state['revision'], 'label': '主体测试', 'card_id': 123, **changes})
    assert save(subject=subject).status_code == 200
    assert client.get('/mc/admin/api/rules').json()['art_subjects'] == {'123': subject}
    assert save().status_code == 200  # 旧页面不会清除主体设置。
    assert save(card_id=456).status_code == 200
    assert save(card_id=123).status_code == 200
    assert manager.read()[0]['art_subjects'] == {'123': subject}
    before = manager.path.read_bytes()
    for invalid in [[], {}, {**subject, 'x': True}, {**subject, 'width': -1},
                    {**subject, 'width': 1}, {**subject, 'extra': 1}]:
        assert save(subject=invalid).status_code in (400, 422)
        assert manager.path.read_bytes() == before
    state = client.get('/mc/admin/api/rules').json()
    assert save(subject=None).status_code == 200
    assert manager.read()[0]['art_subjects'] == {}
    stale = {'revision': state['revision'], 'label': '主体测试', 'card_id': 123, 'subject': subject}
    assert client.post('/mc/admin/api/representatives', json=stale).status_code == 409
    client.post('/mc/admin/api/logout')
    assert client.post('/mc/admin/api/representatives', json=stale).status_code == 401


def test_representative_search_includes_extra_deck(web, monkeypatch):
    module, client = web
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(search_many=lambda q, **kwargs: [
        {'id': 888, 'cn_name': '额外代表卡', 'data': {'type': 0x41}}]))
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    assert client.get('/mc/admin/api/cards?q=额外').json()['cards'] == []
    assert client.get('/mc/admin/api/cards?q=额外&purpose=representative').json()['cards'][0]['id'] == 888


@pytest.mark.parametrize('classified', [False, True])
def test_private_player_history_preserves_manual_changes(web, root, monkeypatch, classified):
    from hikari_bot.services.mycard_archive.presentation import deck_url
    module, client = web
    if classified:
        (root / 'deck-rules.json').write_text(json.dumps({'version': 1, 'rules': [
            {'label': '同系列', 'cards': [2]},
        ]}), encoding='utf-8')
    endpoint = '/mc/admin/api/player-decks'
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint + '?player=甲').status_code == 401
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(
        by_id=lambda code: {'id': code}, deck_sort_data=lambda codes: {}))
    manual = '/mc/admin/api/manual-decks'
    for main in [tuple(range(1, 41)), tuple(reversed(range(1, 41))), tuple(range(2, 42)), tuple(range(1, 41))]:
        state = client.get(manual).json()
        body = {'revision': state['revision'], 'player': '甲',
                'link': deck_url(Deck('甲', main, (), ()))}
        if state['decks']:
            body['id'] = state['decks'][0]['id']
        assert client.post(manual, json=body).status_code == 200
    result = client.get(endpoint + '?player=甲').json()
    assert len(result['versions']) == (1 if classified else 2)
    assert result['versions'][0]['main'] == list(range(1, 41))
    if not classified:
        assert result['versions'][1]['main'] == list(range(2, 42))
    assert client.get(endpoint).json()['players'] == ['甲']


def test_admin_player_decks_sort_ygopro_without_changing_saved_cards(web, root, monkeypatch):
    from hikari_bot.services.mycard_archive.presentation import deck_url

    module, client = web
    assert client.post('/mc/admin/api/login', json={'password': PASSWORD}).status_code == 200
    # 怪兽、魔法卡先于资料未知的卡号；主/额外/副卡组各自整理。
    sort_data = {39: (33, 4, 1000, 1000), 40: (2, 0, 0, 0)}
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(
        by_id=lambda code: {'id': code},
        deck_sort_data=lambda codes: {code: sort_data[code] for code in codes if code in sort_data},
    ))
    endpoint = '/mc/admin/api/manual-decks'
    state = client.get(endpoint).json()
    original = Deck('甲', tuple(range(1, 41)), (38, 39, 40), (38, 40, 40))
    response = client.post(endpoint, json={
        'revision': state['revision'], 'player': '甲', 'link': deck_url(original),
    })
    assert response.status_code == 200

    saved = json.loads((root / 'manual-decks.json').read_text(encoding='utf-8'))
    before = (root / 'manual-decks.json').read_bytes()
    assert saved['decks'][0]['main'] == list(range(1, 41))
    assert saved['decks'][0]['extra'] == [38, 39, 40]
    assert saved['decks'][0]['side'] == [38, 40, 40]

    result = client.get('/mc/admin/api/player-decks', params={'player': '甲'})
    assert result.status_code == 200
    version = result.json()['versions'][0]
    assert version['main'] == [39, 40, *range(1, 39)]
    assert version['extra'] == [39, 40, 38]
    assert version['side'] == [40, 40, 38]
    assert (root / 'manual-decks.json').read_bytes() == before


def test_admin_deck_display_uses_official_id_without_rewriting_history(web, root, monkeypatch):
    import hashlib
    from hikari_bot.services.mycard_archive.presentation import deck_url
    module, client = web
    info = {100268010: {'id': 99522650, 'temporary_id': '100268010'},
            24203750: {'id': 24203749, 'temporary_id': '101306027'}}
    monkeypatch.setattr(module, 'catalog', lambda: SimpleNamespace(
        by_id=lambda code: info.get(code, {'id': code}), deck_sort_data=lambda codes: {}))
    client.post('/mc/admin/api/login', json={'password': PASSWORD})
    endpoint = '/mc/admin/api/manual-decks'
    original = Deck('甲', (100268010, 24203750) + (123,) * 38, (), (100268010,))
    response = client.post(endpoint, json={'revision': client.get(endpoint).json()['revision'],
        'player': '甲', 'link': deck_url(original)})
    assert response.status_code == 200
    before = (root / 'manual-decks.json').read_bytes()
    monkeypatch.setattr(module, 'load_disk_image', lambda code, size:
                        (b'new-chinese-image', 'zh') if code == 99522650 else (None, None))
    result = client.get('/mc/admin/api/player-decks', params={'player': '甲'})
    assert result.status_code == 200
    deck = result.json()['versions'][0]
    assert 100268010 not in deck['main'] and 99522650 in deck['main']
    assert 24203750 in deck['main']
    assert deck['side'] == [99522650]
    assert deck['image_versions'] == {'99522650': hashlib.sha256(b'new-chinese-image').hexdigest()}
    assert (root / 'manual-decks.json').read_bytes() == before
