"""parser 2.6.6 的入口规则快照；无需在官方进程加载旧插件。"""
from html import unescape
import re
from urllib.parse import urlsplit

# 规则来自各 parser 的 @handle；升级插件时由契约测试核对。
RULES = (
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), 'b23.tv', re.compile('b23\\.tv/[0-9a-zA-Z._?%&+-=/#]+')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), 'bili2233', re.compile('bili2233\\.cn/[0-9a-zA-Z._?%&+-=/#]+')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), 'BV', re.compile('^(?P<bvid>BV[0-9a-zA-Z]{10})(?:\\s)?(?P<page_num>\\d{1,3})?$')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), '/BV', re.compile('bilibili\\.com(?:/video)?/(?P<bvid>BV[0-9A-Za-z]{10})(?:.*?[?&]p=(?P<page_num>\\d{1,3}))?')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), 'av', re.compile('^av(?P<avid>\\d{6,})(?:\\s)?(?P<page_num>\\d{1,3})?$')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), '/av', re.compile('bilibili\\.com(?:/video)?/av(?P<avid>\\d{6,})(?:.*?[?&]p=(?P<page_num>\\d{1,3}))?')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), '/dynamic/', re.compile('bilibili\\.com/dynamic/(?P<dynamic_id>\\d+)')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), '/opus/', re.compile('bilibili\\.com/opus/(?P<dynamic_id>\\d+)')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), 't.bili', re.compile('t\\.bilibili\\.com/(?P<dynamic_id>\\d+)')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), 'live.bili', re.compile('live\\.bilibili\\.com/(?P<room_id>\\d+)')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), '/favlist', re.compile('favlist\\?fid=(?P<fav_id>\\d+)')),
    (('bilibili.com', 'b23.tv', 'bili2233.cn'), '/read/', re.compile('bilibili\\.com/read/cv(?P<read_id>\\d+)')),
    (('douyin.com', 'iesdouyin.com'), 'v.douyin', re.compile('v\\.douyin\\.com/[a-zA-Z0-9_\\-]+')),
    (('douyin.com', 'iesdouyin.com'), 'jx.douyin', re.compile('jx\\.douyin\\.com/[a-zA-Z0-9_\\-]+')),
    (('douyin.com', 'iesdouyin.com'), 'douyin', re.compile('douyin\\.com/(?P<ty>video|note)/(?P<vid>\\d+)')),
    (('douyin.com', 'iesdouyin.com'), 'iesdouyin', re.compile('iesdouyin\\.com/share/(?P<ty>slides|video|note)/(?P<vid>\\d+)')),
    (('douyin.com', 'iesdouyin.com'), 'm.douyin', re.compile('m\\.douyin\\.com/share/(?P<ty>slides|video|note)/(?P<vid>\\d+)')),
    (('douyin.com', 'iesdouyin.com'), 'jingxuan.douyin', re.compile('jingxuan\\.douyin.com/m/(?P<ty>slides|video|note)/(?P<vid>\\d+)')),
    (('kuaishou.com', 'chenzhongtech.com'), 'v.kuaishou', re.compile('v\\.kuaishou\\.com/[A-Za-z\\d._?%&+\\-=/#]+')),
    (('kuaishou.com', 'chenzhongtech.com'), 'kuaishou', re.compile('(?:www\\.)?kuaishou\\.com/[A-Za-z\\d._?%&+\\-=/#]+')),
    (('kuaishou.com', 'chenzhongtech.com'), 'chenzhongtech', re.compile('(?:v\\.m\\.)?chenzhongtech\\.com/fw/[A-Za-z\\d._?%&+\\-=/#]+')),
    (('weibo.com', 'weibo.cn'), 'weibo.com/tv', re.compile('weibo\\.com/tv/show/\\d{4}:\\d+\\?mid=(?P<mid>\\d+)')),
    (('weibo.com', 'weibo.cn'), 'video.weibo', re.compile('video\\.weibo\\.com/show\\?fid=(?P<fid>\\d+:\\d+)')),
    (('weibo.com', 'weibo.cn'), 'm.weibo.cn', re.compile('weibo\\.cn/(?:status|detail|\\d+)/(?P<wid>[0-9a-zA-Z]+)')),
    (('weibo.com', 'weibo.cn'), 'weibo.com', re.compile('weibo\\.com/\\d+/(?P<wid>[0-9a-zA-Z]+)')),
    (('weibo.com', 'weibo.cn'), 'mapp.api.weibo', re.compile('mapp\\.api\\.weibo\\.cn/fx/[0-9A-Za-z]+\\.html')),
    (('weibo.com', 'weibo.cn'), 'weibo.com/ttarticle', re.compile('id=(?P<id>\\d+)')),
    (('weibo.com', 'weibo.cn'), 'weibo.com/article', re.compile('/id/(?P<id>\\d+)')),
    (('xiaohongshu.com', 'xhslink.com'), 'xhslink.com', re.compile('xhslink\\.com/[A-Za-z0-9._?%&+=/#@-]+')),
    (('xiaohongshu.com', 'xhslink.com'), 'xiaohongshu.com', re.compile('(explore|discovery/item)/(?P<query>(?P<xhs_id>[0-9a-zA-Z]+)\\?[A-Za-z0-9._%&+=/#@-]+)')),
    (('youtube.com', 'youtu.be'), 'youtu', re.compile('youtu\\.be/[A-Za-z\\d\\._\\?%&\\+\\-=/#]+')),
    (('youtube.com', 'youtu.be'), 'youtube', re.compile('youtube\\.com/(?:watch|shorts)(?:/[A-Za-z\\d_\\-]+|\\?v=[A-Za-z\\d_\\-]+)')),
    (('tiktok.com',), 'tiktok', re.compile('(www|vt|vm)\\.tiktok\\.com/[A-Za-z0-9._?%&+\\-=/#@]*')),
    (('x.com',), 'x.com', re.compile('x.com/[0-9-a-zA-Z_]{1,20}/status/([0-9]+)')),
    (('acfun.cn',), 'acfun.cn', re.compile('(?:ac=|/ac)(?P<acid>\\d+)')),
    (('nga.cn', 'ngabbs.com', 'nga.178.com'), 'nga', re.compile('tid=(?P<tid>\\d+)')),
)

# 先按完整地址切分，再核验域名，不能从其他网站的 query/path 中捞出视频地址。
URL = re.compile(r'(?:https?://|(?<![\w./:@?=&%+-])(?:[a-z0-9-]+\.)+[a-z]{2,}/)[^\s<>"\[\]{}]+', re.I)


def link_target(text):
    """返回旧插件可识别的首个分享；普通聊天、主页和不支持的网址返回 None。"""
    if not isinstance(text, str) or len(text) > 16000:
        return None
    text = unescape(text.replace(r'\/', '/')).strip()
    for _, keyword, pattern in RULES:
        if keyword in {'BV', 'av'} and pattern.fullmatch(text):
            return text
    for match in URL.finditer(text):
        raw = re.split(r'[，。；！）\u3000]', match[0], maxsplit=1)[0].rstrip(').,;!')
        url = raw if raw.lower().startswith(('https://', 'http://')) else 'https://' + raw
        try:
            parts = urlsplit(url)
            if parts.username or parts.password or parts.port not in (None, 80, 443):
                continue
        except ValueError:
            continue
        host = (parts.hostname or '').lower()
        # 仅规范化 scheme/host，不改大小写敏感的视频编号及查询参数。
        url = parts._replace(scheme=parts.scheme.lower(), netloc=host).geturl()
        for domains, keyword, pattern in RULES:
            if (any(host == domain or host.endswith('.' + domain) for domain in domains)
                    and keyword in url and pattern.search(url)):
                return url
    return None
