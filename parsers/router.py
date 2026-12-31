"""平台路由与链接识别"""

from urllib.parse import urlparse

from . import bilibili, douyin, kuaishou, xiaohongshu
from .common import ParseError, clean_url, extract_urls

_PLATFORMS = {
    'douyin': ('enable_douyin', ('douyin.com', 'iesdouyin.com'), douyin.parse),
    'bilibili': ('enable_bilibili', ('bilibili.com', 'b23.tv', 'bili2233.cn'), bilibili.parse),
    'kuaishou': ('enable_kuaishou', ('kuaishou.com', 'chenzhongtech.com', 'gifshow.com'), kuaishou.parse),
    'xiaohongshu': (
        'enable_xiaohongshu',
        ('xiaohongshu.com', 'rednote.com', 'xhslink.com', 'xhslink.cn'),
        xiaohongshu.parse,
    ),
}


def _host_matches(host, domain):
    host = (host or '').lower().rstrip('.')
    return host == domain or host.endswith(f'.{domain}')


def platform_for_url(url):
    host = (urlparse(url).hostname or '').lower()
    if not host:
        return None
    for name, (_, domains, _) in _PLATFORMS.items():
        if any(_host_matches(host, domain) for domain in domains):
            return name
    return None


def is_supported_url(url, cfg=None):
    name = platform_for_url(url)
    if not name:
        return False
    if cfg is not None:
        flag = _PLATFORMS[name][0]
        if flag in cfg and not cfg.get(flag):
            return False
    return True


def extract_supported_url(text, cfg=None):
    for raw in extract_urls(text):
        url = clean_url(raw)
        if is_supported_url(url, cfg):
            return url
    return None


async def parse_url(url, cfg, client):
    name = platform_for_url(url)
    if not name:
        raise ParseError('不支持的链接平台')
    flag, _, parser = _PLATFORMS[name]
    if flag in cfg and not cfg.get(flag):
        raise ParseError('该平台解析已在配置中关闭')
    return await parser(url, cfg, client)
