"""自动解析只消费本次分享，引用和无关聊天不能启动下载。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from hikari_bot.qq_official.business import Queries
from hikari_bot.qq_official.commands import is_group_request, parse_command
from hikari_bot.qq_official.events import request_from_event
from hikari_bot.services.link_parser import LinkParser
from hikari_bot.services.platform import Result
from test_official_shared_video import shared_event, URL


@pytest.mark.parametrize('kind', ['group', 'group_at', 'c2c'])
@pytest.mark.parametrize('quoted', [
    dict(content=URL, message_type=0, msg_idx='old'),
    dict(content='', message_type=3, msg_idx='old', ark_data=dict(fields=dict(
        tag='哔哩哔哩', title='某个视频', jump_url=URL))),
    dict(content='', message_type=3, msg_idx='old', ark_data=dict(fields=dict(
        tag='哔哩哔哩', title='找不到的视频'))),
])
def test_reply_does_not_parse_old_link_card_or_title(kind, quoted):
    event = shared_event(kind, message_type=103, content='这个真好笑',
                         ark_data=None, msg_elements=[quoted])
    req = request_from_event(SimpleNamespace(self_id='app'), event)
    links = SimpleNamespace(parse=AsyncMock(return_value=Result()))
    asyncio.run(Queries(None, links=links).handle(req, *parse_command(req.text)))
    links.parse.assert_not_awaited()
    assert req.shared_video is None and not req.shared_video_title


@pytest.mark.parametrize('text', ['随便说句话', '这个翻译挺好的', 'BV不是命令', 'https://example.com/help',
    'https://bilibili.com.evil.invalid/video/BV1xx411c7mD',
    'https://example.com/?next=https://b23.tv/example',
    'https://www.bilibili.com/', '这个 BV1xx411c7mD 是什么'])
def test_unrelated_text_does_not_start_worker_or_report_busy(text, monkeypatch):
    process = AsyncMock(side_effect=AssertionError('不应启动解析进程'))
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', process)
    async def run():
        parser = LinkParser()
        assert await parser.parse(text) == Result()
        async with parser.lock:
            assert await parser.parse(text) == Result()
    asyncio.run(run())
    process.assert_not_awaited()
    assert not is_group_request(text)
    from hikari_bot.qq_official.availability import unavailable_reply
    assert unavailable_reply(parse_command(text)[0], text) is None


@pytest.mark.parametrize('text', ['av170001', 'av170001 2', 'BV1xx411c7mD 2',
    '看看 b23.tv/example', 'www.bilibili.com/video/BV1xx411c7mD',
    'v.douyin.com/example/', 'xhslink.com/a/example', 'youtu.be/abcdefghijk'])
def test_legacy_link_formats_reach_query_parser(text):
    assert is_group_request(text)
    links = SimpleNamespace(parse=AsyncMock(return_value=Result()))
    req = request_from_event(SimpleNamespace(self_id='app'),
        shared_event(message_type=0, content=text, ark_data=None))
    asyncio.run(Queries(None, links=links).handle(req, *parse_command(text)))
    links.parse.assert_awaited_once()


@pytest.mark.parametrize('url', ['https://v.douyin.com/example/',
    'https://xhslink.com/a/example', 'https://www.bilibili.com/opus/123456',
    'https://www.youtube.com/watch?v=abcdefghijk'])
def test_non_bili_video_cards_reach_original_parser(url):
    links = SimpleNamespace(parse=AsyncMock(return_value=Result()))
    req = request_from_event(SimpleNamespace(self_id='app'), shared_event(
        ark_data=dict(fields=dict(jump_url=url))))
    asyncio.run(Queries(None, links=links).handle(req, '', ''))
    links.parse.assert_awaited_once_with(url)


def test_reply_with_new_link_parses_only_new_body():
    fresh = 'https://v.douyin.com/example/'
    req = request_from_event(SimpleNamespace(self_id='app'), shared_event(
        message_type=103, content=fresh, ark_data=None,
        msg_elements=[dict(content=URL, message_type=0, msg_idx='old')]))
    links = SimpleNamespace(parse=AsyncMock(return_value=Result()))
    asyncio.run(Queries(None, links=links).handle(req, *parse_command(req.text)))
    links.parse.assert_awaited_once_with(fresh)


def test_flattened_quote_with_missing_sdk_fields_does_not_drop_current_command():
    req = request_from_event(SimpleNamespace(self_id='app'), shared_event(
        message_type=103, content='翻译 ' + URL, ark_data=None,
        msg_elements=[dict(content=URL)]))
    assert req.shared_video is None
    assert parse_command(req.text) == ('翻译', URL)


def test_rule_snapshot_matches_installed_parser_without_importing_it():
    import ast
    from importlib.util import find_spec
    from pathlib import Path
    from hikari_bot.services.link_targets import RULES
    root = Path(find_spec('nonebot_plugin_parser').origin).parent / 'parsers'
    actual = set()
    for path in root.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'handle':
                actual.add(tuple(ast.literal_eval(arg) for arg in node.args))
    assert {(key, pattern.pattern) for _, key, pattern in RULES} == actual


@pytest.mark.parametrize('url', [
    'https://www.bilibili.com/video/av170001?p=2',
    'https://t.bilibili.com/123456', 'https://live.bilibili.com/123456',
    'https://www.bilibili.com/read/cv123456',
    'https://space.bilibili.com/123/favlist?fid=123456',
    'https://www.douyin.com/video/123456', 'https://jx.douyin.com/example/',
    'https://www.iesdouyin.com/share/video/123456',
    'https://m.douyin.com/share/slides/123456',
    'https://jingxuan.douyin.com/m/note/123456',
    'https://v.kuaishou.com/example',
    'https://v.m.chenzhongtech.com/fw/photo/example',
    'https://weibo.com/123456/AbCd1234', 'https://m.weibo.cn/status/123456',
    'https://mapp.api.weibo.cn/fx/abcdef.html',
    'https://weibo.com/tv/show/1034:123456?mid=123456',
    'https://video.weibo.com/show?fid=1034:123456',
    'https://weibo.com/ttarticle/p/show?id=123456',
    'https://card.weibo.com/article/m/show/id/123456',
    'https://www.xiaohongshu.com/explore/abcdef?xsec_token=synthetic',
    'https://www.youtube.com/shorts/abcdefghijk',
    'https://vt.tiktok.com/example/', 'https://x.com/example/status/123456',
    'https://www.acfun.cn/v/ac123456', 'https://nga.178.com/read.php?tid=123456',
])
def test_supported_platform_paths_keep_legacy_patterns(url):
    from hikari_bot.services.link_targets import link_target
    assert link_target(url) == url
    assert is_group_request(url)


def test_real_matcher_keeps_chatter_and_quotes_silent_but_handles_new_links():
    import subprocess
    import sys
    script = r'''
import asyncio,sys
sys.path.insert(0, 'tests')
import nonebot
nonebot.logger.remove(); nonebot.init(driver='~aiohttp', _env_file=[], log_level='ERROR')
from unittest.mock import AsyncMock
from types import SimpleNamespace
from hikari_bot.qq_official.plugin import register
from hikari_bot.qq_official.config import PilotConfig
from hikari_bot.qq_official.business import Queries
from hikari_bot.services.platform import Result
from test_official_shared_video import shared_event,URL
from test_history_markdown import transport
from test_qq_alias_choices import messages
async def run():
    links=SimpleNamespace(parse=AsyncMock(return_value=Result('parsed')))
    config=PilotConfig('synthetic-app','fake',users=frozenset({'u'}),accept_joined_groups=True)
    handler=register(config,queries=Queries(None,links=links)).handlers[0].call
    for kind in ('group','group_at','c2c'):
        for i,body in enumerate(('随便聊聊','这个翻译挺好的','https://example.com/help')):
            for quoted in (False,True):
                client=transport()
                event=shared_event(kind,id=f'{kind}-{i}-{quoted}',content=body,ark_data=None,
                    message_type=103 if quoted else 0,
                    msg_elements=[{'content':URL}] if quoted else None)
                await handler(client,event)
                assert not messages(client), (kind,body,quoted)
        client=transport()
        event=shared_event(kind,id=kind+'new',content='v.douyin.com/example/',ark_data=None,
            message_type=103,msg_elements=[{'content':URL}])
        await handler(client,event); await handler(client,event)
        assert len(messages(client))==1
        links.parse.assert_awaited_with('https://v.douyin.com/example/')
    assert links.parse.await_count==3
asyncio.run(run())
'''
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-3000:] + result.stdout[-1500:]
