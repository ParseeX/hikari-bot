"""别名列表完整性、卡片身份和两种平台入口回归。"""
import asyncio
import hashlib
import subprocess
import sys

import pytest
from nonebot.adapters.onebot.v11 import Message
from nonebot.exception import FinishedException

from hikari_bot.services import ygocard
from hikari_bot.services.card_aliases import query_alias_reply
from hikari_bot.services.card_catalog import CardCatalog
from test_catalog_service import catalog
from test_ygocard_query import matchers


@pytest.mark.parametrize('target', ['青眼白龙', '白龙青眼', 'Blue-Eyes White Dragon',
                                  '1234', '００００１２３４', '1235', '100000001', '社长的龙'])
def test_query_lists_all_aliases_for_canonical_card_without_writes(catalog, target):
    aliases = ['社长的龙', '小白龙', 'Blue dragon'] + [f'昵称{i}' for i in range(25)]
    for alias in aliases:
        catalog.add_alias('1234', alias)
    catalog.add_alias('1234', 'Ｂｌｕｅ dragon')
    catalog.add_alias('2000', '其他卡昵称')
    before = hashlib.sha256(catalog.path.read_bytes()).digest()
    reply = asyncio.run(query_alias_reply(catalog, target))
    assert reply.splitlines()[0] == '青眼白龙的别名：'
    assert set(reply.splitlines()[1:]) == set(aliases)
    assert len(reply.splitlines()) == len(aliases) + 1
    assert hashlib.sha256(catalog.path.read_bytes()).digest() == before


def test_empty_missing_ambiguous_and_temporary_cards(catalog, tmp_path):
    assert asyncio.run(query_alias_reply(catalog, '1234')) == '青眼白龙暂无别名。'
    assert '用法' in asyncio.run(query_alias_reply(catalog, '  '))
    assert '过长' in asyncio.run(query_alias_reply(catalog, '龙' * 201))
    assert '未找到' in asyncio.run(query_alias_reply(catalog, '99999999'))
    assert '暂不可用' in asyncio.run(query_alias_reply(None, '1234'))
    missing = tmp_path / 'missing.sqlite3'
    assert '查询失败' in asyncio.run(query_alias_reply(CardCatalog(missing), '1234'))
    assert not missing.exists()
    for code in ['1234', '2000']:
        catalog.add_alias(code, '共同昵称')
    reply = asyncio.run(query_alias_reply(catalog, '共同昵称'))
    assert '多张卡' in reply and '00001234' in reply and '00002000' in reply
    catalog.add_alias('100000002', '新卡昵称')
    assert asyncio.run(query_alias_reply(catalog, '100000002')) == '待发行卡的别名：\n新卡昵称'


def test_onebot_registration_and_reply(catalog, matchers, monkeypatch):
    monkeypatch.setattr(ygocard, 'catalog', catalog)
    catalog.add_alias('1234', '小白龙')
    matcher = matchers['查询别名']
    assert matcher.options['aliases'] == {'别名查询', '别名'}
    with pytest.raises(FinishedException):
        asyncio.run(matcher.callback(None, None, Message(' 青眼白龙 ')))
    assert matcher.messages == ['青眼白龙的别名：\n小白龙']


def test_official_dispatch_all_commands_and_conversations(catalog):
    catalog.add_alias('1234', '小白龙')
    script = r'''
import asyncio, sys
from pathlib import Path
sys.path.insert(0, 'tests')
import nonebot
nonebot.logger.remove(); nonebot.init(driver='~aiohttp', _env_file=[], log_level='ERROR')
from hikari_bot.qq_official.plugin import register
from hikari_bot.qq_official.business import Queries
from hikari_bot.qq_official.config import PilotConfig
from hikari_bot.qq_official.commands import is_group_request
from hikari_bot.services.card_catalog import CardCatalog
from test_history_markdown import transport
from test_qq_alias_choices import source, messages
catalog = CardCatalog(Path(sys.argv[1]))
config = PilotConfig('synthetic-app', 'fake', users=frozenset({'only-user'}),
                     accept_joined_groups=True, catalog_path=catalog.path)
async def run():
    handler = register(config, queries=Queries(catalog)).handlers[0].call
    for kind in ['c2c', 'group', 'group-no-at']:
        for command in ['查询别名', '别名查询', '别名']:
            for prefix in ['', '/']:
                client = transport()
                incoming = source(kind)
                incoming.id = kind + command + prefix
                incoming.content = prefix + command + ' 青眼白龙'
                assert is_group_request(incoming.content)
                await handler(client, incoming)
                assert len(messages(client)) == 1
                assert messages(client)[0].json['content'] == '青眼白龙的别名：\n小白龙'
    assert not is_group_request('别名青眼白龙')
asyncio.run(run())
'''
    result = subprocess.run([sys.executable, '-c', script, str(catalog.path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-3000:] + result.stdout[-1500:]
