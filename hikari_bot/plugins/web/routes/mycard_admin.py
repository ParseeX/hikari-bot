"""MyCard 管理后台：独立密码登录和主卡组分类映射。"""
from pathlib import Path
import asyncio
import hashlib
import sqlite3
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from hikari_bot.core.config import settings
from hikari_bot.services.card_catalog import CardCatalog
from hikari_bot.services.mycard_archive.admin_auth import (
    AdminAuth, LoginLimited, LoginRejected, SESSION_SECONDS,
)
from hikari_bot.services.mycard_archive.rule_admin import RuleAdmin, StaleRules, representative_cards
from hikari_bot.services.mycard_archive.art import card_art
from hikari_bot.services.mycard_archive.manual_decks import ManualDecks, StaleManualDecks
from hikari_bot.services.mycard_archive.presentation import deck_url
from hikari_bot.services.mycard_archive.replay import Deck
from hikari_bot.services.mycard_archive.sorting import sort_sections
from hikari_bot.services.mycard_archive.profile import card_image_code
from hikari_bot.services.mycard_archive.full_image import load_disk_image
from hikari_bot.services.mycard_archive import account_admin
from hikari_bot.services.mycard_archive.spectator import CredentialError


router = APIRouter()
COOKIE = '__Host-mc_admin'
ORIGIN = 'https://ygo.xyk.one'
STATIC = Path(__file__).parents[1] / 'static'
HEADERS = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
           'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
           'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; "
                                      "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}


def auth():
    return AdminAuth(settings.mycard_archive_dir)


def same_origin(request: Request):
    if request.headers.get('origin') != ORIGIN:
        raise HTTPException(403, '请求来源不允许')


def admin(request: Request, response: Response):
    response.headers.update(HEADERS)
    if request.method != 'GET':
        same_origin(request)
    try:
        valid = auth().valid(request.cookies.get(COOKIE))
    except (OSError, ValueError, sqlite3.Error):
        raise HTTPException(503, '管理登录暂不可用') from None
    if not valid:
        raise HTTPException(401, '请先登录')


def rules():
    return RuleAdmin(settings.mycard_archive_dir / 'deck-rules.json')


def catalog():
    return CardCatalog(settings.card_catalog_path)


async def refresh_series(request: Request):
    cache = getattr(request.app.state, 'mc_series_cache', None)
    if cache is not None:
        cache.request_refresh()


def manual_decks():
    return ManualDecks(settings.mycard_archive_dir / 'manual-decks.json')


def collector():
    runtime = account_admin.active_runtime
    if runtime is None:
        raise HTTPException(503, '采集器未运行，请检查服务状态')
    return runtime.account_admin


class AccountEdit(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    username: str = Field(min_length=1, max_length=100)


class AccountRemove(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    id: str = Field(min_length=32, max_length=32)


class AccountRegister(AccountEdit):
    email: str = Field(min_length=3, max_length=254)
    server: Literal['primary', 'backup']
    request_id: str = Field(pattern=r'^[a-f0-9]{32}$')


class CollectorSettings(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    concurrency: StrictInt = Field(ge=1, le=9)


async def change_collector(operation):
    try:
        return await account_admin.finish_change(operation)
    except account_admin.StaleAccounts as exc:
        raise HTTPException(409, str(exc)) from None
    except (ValueError, CredentialError) as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, '账号配置保存失败，请稍后重试') from None


@router.get('/mc/admin/api/collector', dependencies=[Depends(admin)])
async def collector_status():
    return collector().snapshot()


@router.post('/mc/admin/api/collector/accounts', dependencies=[Depends(admin)])
async def add_collector_account(body: AccountEdit):
    return await change_collector(collector().add(body.revision, body.username))


@router.post('/mc/admin/api/collector/register', dependencies=[Depends(admin)])
async def register_collector_account(body: AccountRegister):
    return await change_collector(collector().register(body.revision, body.username, body.email,
                                                       body.server, body.request_id))


@router.post('/mc/admin/api/collector/remove', dependencies=[Depends(admin)])
async def remove_collector_account(body: AccountRemove):
    return await change_collector(collector().remove(body.revision, body.id))


@router.post('/mc/admin/api/collector/settings', dependencies=[Depends(admin)])
async def collector_settings(body: CollectorSettings):
    return await change_collector(collector().configure(body.revision, body.concurrency))


@router.get('/mc/admin/api/manual-decks', dependencies=[Depends(admin)])
def list_manual_decks():
    try:
        entries, revision = manual_decks().read()
        return {'revision': revision, 'decks': [
            {'id': entry['id'], 'player': entry['player'], 'updated_at': entry['updated_at'],
             'main_count': len(entry['main']), 'extra_count': len(entry['extra']),
             'side_count': len(entry['side']),
             'link': deck_url(Deck(entry['player'], tuple(entry['main']),
                                   tuple(entry['extra']), tuple(entry['side'])))}
            for entry in entries]}
    except (OSError, ValueError, sqlite3.Error):
        raise HTTPException(503, '手动卡组读取失败') from None


@router.get('/mc/admin/api/player-decks', dependencies=[Depends(admin)])
def player_decks(player: str = Query('', max_length=100)):
    from hikari_bot.services.mycard_archive.library import DeckLibrary
    library = DeckLibrary(settings.mycard_archive_dir / 'archive.sqlite3')
    try:
        entries, _ = manual_decks().read()
        if not player.strip():
            players = {saved['player'] for entry in entries for saved in [*entry.get('history', []), entry]}
            if library.path.exists():
                with library.connect() as db:
                    players.update(row[0] for row in db.execute('SELECT DISTINCT player FROM deck_observations'))
            return {'players': sorted(players)}
        observations = []
        if library.path.exists():
            with library.connect() as db:
                observations = [dict(row) for row in db.execute(
                    'SELECT * FROM deck_observations WHERE player=? ORDER BY observed_at,match_id', (player,))]
        import json
        for entry in entries:
            for saved in [*entry.get('history', []), entry]:
                if saved['player'] == player:
                    observations.append({'player': player, 'observed_at': saved['updated_at'],
                                         'updated_at': saved['updated_at'],
                                         **{key: json.dumps(saved[key]) for key in ('main', 'extra', 'side')}})
        observations.sort(key=lambda row: (row['observed_at'], row.get('match_id', '')))
        versions = library._versions(observations)
        card_catalog = catalog()
        # 九位先行卡号须有明确映射才替换；仅改变展示地址，避开旧图的浏览器缓存。
        image_codes = {code: card_image_code(code, card_catalog.by_id(code))
                       for code in {code for version in versions
                                    for code in (*version.deck.main, *version.deck.extra, *version.deck.side)}
                       if code >= 100000000}
        displayed_versions = []
        image_versions = {}
        for version in reversed(versions):
            # 排序仅用于后台展示，不能改变归档原始卡序或版本判定。
            main, extra, side = sort_sections(
                version.deck.main, version.deck.extra, version.deck.side, catalog=card_catalog)
            sections = {key: [image_codes.get(code, code) for code in codes]
                        for key, codes in (('main', main), ('extra', extra), ('side', side))}
            codes = set(sections['main'] + sections['extra'] + sections['side'])
            for code in codes - image_versions.keys():
                image, _ = load_disk_image(code, 'thumb')
                image_versions[code] = hashlib.sha256(image).hexdigest() if image else None
            displayed_versions.append({
                'updated_at': version.updated_at, 'first_seen': version.first_seen,
                **sections,
                'image_versions': {str(code): image_versions[code] for code in codes if image_versions[code]},
            })
        return {'player': player, 'versions': displayed_versions}
    except (OSError, ValueError, sqlite3.Error):
        raise HTTPException(503, '玩家卡组读取失败') from None


class ManualDeckEdit(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    id: str | None = Field(default=None, min_length=32, max_length=32)
    player: str = Field(min_length=1, max_length=100)
    link: str | None = Field(default=None, min_length=1, max_length=8192)


@router.post('/mc/admin/api/manual-decks', dependencies=[Depends(admin)])
async def save_manual_deck(body: ManualDeckEdit, request: Request):
    try:
        await asyncio.to_thread(manual_decks().save, body.revision, entry_id=body.id,
                                player=body.player, link=body.link, catalog=catalog())
    except StaleManualDecks as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, '保存失败，请稍后重试') from None
    await refresh_series(request)
    return {'ok': True}


@router.get('/mc/admin', include_in_schema=False)
def page():
    return FileResponse(STATIC / 'mycard-admin.html', headers=HEADERS)


@router.get('/mc/admin/app.js', include_in_schema=False)
def javascript():
    return FileResponse(STATIC / 'mycard-admin.js', media_type='text/javascript', headers=HEADERS)


@router.get('/mc/admin/style.css', include_in_schema=False)
def stylesheet():
    return FileResponse(STATIC / 'mycard-admin.css', media_type='text/css', headers=HEADERS)


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


@router.post('/mc/admin/api/login', dependencies=[Depends(same_origin)])
def login(body: Login, request: Request, response: Response):
    response.headers.update(HEADERS)
    try:
        token = auth().login(body.password, request.client.host if request.client else 'unknown')
    except LoginLimited as exc:
        raise HTTPException(429, str(exc), headers={'Retry-After': '900'}) from None
    except LoginRejected as exc:
        raise HTTPException(401, str(exc)) from None
    except FileNotFoundError:
        raise HTTPException(503, '管理员密码尚未设置') from None
    except (OSError, ValueError, sqlite3.Error):
        raise HTTPException(503, '管理登录暂不可用') from None
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, secure=True,
                        httponly=True, samesite='strict', path='/')
    return {'ok': True}


@router.post('/mc/admin/api/logout', dependencies=[Depends(admin)])
def logout(request: Request, response: Response):
    auth().logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite='strict', path='/')
    return {'ok': True}


def card_info(card):
    return {'id': card['id'], 'name': card.get('cn_name') or card.get('sc_name') or
            card.get('jp_name') or str(card['id'])}


def main_deck_card(card):
    card_type = (card.get('data') or {}).get('type') or 0
    # 融合、同调、超量、连接及衍生物均不能作为主卡组分类条件。
    excluded = 0x40 | 0x2000 | 0x800000 | 0x4000000 | 0x4000
    return bool(card_type & 0x7) and not card_type & excluded


@router.get('/mc/admin/api/cards', dependencies=[Depends(admin)])
def search_card(q: str = Query(min_length=1, max_length=100), purpose: Literal['rule', 'representative'] = 'rule'):
    try:
        cards = [card_info(card) for card in catalog().search_many(
            q.strip(), include_effect=purpose == 'rule')
                 if purpose == 'representative' or main_deck_card(card)]
    except (OSError, sqlite3.Error):
        raise HTTPException(503, '卡片资料暂不可用') from None
    # 保留首项字段，让部署前已打开的旧页面仍能查卡；新页面使用完整列表。
    return {'cards': cards, 'card': cards[0] if cards else None}


@router.get('/mc/admin/api/rules', dependencies=[Depends(admin)])
def list_rules():
    try:
        data, revision = rules().read()
        effective = representative_cards(data, catalog())
        names = {}
        for rule in data['rules']:
            for code in rule['cards']:
                if code not in names:
                    card = catalog().by_id(code)
                    names[code] = card_info(card)['name'] if card else str(code)
        for code in effective.values():
            card = catalog().by_id(code)
            names[code] = card_info(card)['name'] if card else str(code)
    except (OSError, ValueError, sqlite3.Error):
        raise HTTPException(503, '规则或卡片资料读取失败') from None
    return {'revision': revision, 'rules': data['rules'], 'names': names,
            'representatives': data.get('representatives', {}), 'effective_representatives': effective,
            'art_subjects': data.get('art_subjects', {}), 'pie_center_series': data.get('pie_center_series'),
            'hidden_home_art': data.get('hidden_home_art', [])}


class HomeArtVisibility(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    label: str = Field(min_length=1, max_length=60)
    hidden: StrictBool


@router.post('/mc/admin/api/home-art-visibility', dependencies=[Depends(admin)])
async def home_art_visibility(body: HomeArtVisibility, request: Request, background_tasks: BackgroundTasks):
    try:
        rules().set_home_art_hidden(body.revision, body.label, body.hidden)
    except StaleRules as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, '保存失败，请稍后重试') from None
    background_tasks.add_task(refresh_series, request)
    return {'ok': True}


class PieCenterEdit(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    label: str | None = Field(min_length=1, max_length=60)


@router.post('/mc/admin/api/pie-center', dependencies=[Depends(admin)])
def save_pie_center(body: PieCenterEdit):
    try:
        manager = rules()
        data, _ = manager.read()
        if body.label is not None and body.label not in representative_cards(data, catalog()):
            raise ValueError('请选择有代表卡的系列')
        manager.pie_center(body.revision, body.label)
    except StaleRules as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, '保存失败，请稍后重试') from None
    return {'ok': True}


class RepresentativeEdit(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    label: str = Field(min_length=1, max_length=60)
    card_id: StrictInt | None = Field(default=None, gt=0, lt=2**27)
    subject: dict | None = None


@router.post('/mc/admin/api/representatives', dependencies=[Depends(admin)])
def save_representative(body: RepresentativeEdit, request: Request, background_tasks: BackgroundTasks):
    try:
        if body.card_id is not None and catalog().by_id(body.card_id) is None:
            raise ValueError('请选择有效卡片')
        # 未携带主体字段的旧页面保持已有设置；显式 null 才清除当前图片的框。
        options = {'subject': body.subject} if 'subject' in body.model_fields_set else {}
        rules().representative(body.revision, body.label, body.card_id, **options)
    except StaleRules as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, '保存失败，请稍后重试') from None
    background_tasks.add_task(refresh_series, request)
    return {'ok': True}


@router.get('/mc/admin/api/art/{code}', dependencies=[Depends(admin)])
async def preview_art(code: int):
    if not 0 < code < 2**27:
        raise HTTPException(404, '卡片不存在')
    data = await card_art(code)
    if not data:
        raise HTTPException(404, '图片暂不可用')
    return Response(data, media_type='image/jpeg', headers=HEADERS)


class RuleEdit(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    index: int | None = Field(default=None, ge=0)
    label: str = Field(min_length=1, max_length=60)
    cards: list[StrictInt] = Field(min_length=1)
    match: Literal['any'] = 'any'


@router.post('/mc/admin/api/rules', dependencies=[Depends(admin)])
def save_rule(body: RuleEdit, request: Request, background_tasks: BackgroundTasks):
    label = body.label.strip()
    if not label or any(ord(c) < 32 for c in label):
        raise HTTPException(400, '分类名称无效')
    try:
        for code in body.cards:
            if not 0 < code < 2**27 or catalog().by_id(code) is None:
                raise ValueError('请选择有效卡片')
        rules().change(body.revision, index=body.index,
                       rule={'label': label, 'cards': list(dict.fromkeys(body.cards)), 'match': body.match})
    except StaleRules as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, '保存失败，请稍后重试') from None
    background_tasks.add_task(refresh_series, request)
    return {'ok': True}


class RuleDelete(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    index: int = Field(ge=0)


@router.post('/mc/admin/api/rules/delete', dependencies=[Depends(admin)])
def delete_rule(body: RuleDelete, request: Request, background_tasks: BackgroundTasks):
    try:
        rules().change(body.revision, index=body.index)
    except StaleRules as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, '保存失败，请稍后重试') from None
    background_tasks.add_task(refresh_series, request)
    return {'ok': True}
