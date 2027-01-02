"""公共工具：请求头、重定向、链接提取与媒体下载"""

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpx

PC_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/131.0.0.0 Safari/537.36'
)
MOBILE_UA = (
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) '
    'AppleWebKit/605.1.15 (KHTML, like Gecko) '
    'Version/17.2 Mobile/15E148 Safari/604.1'
)
ANDROID_UA = (
    'Mozilla/5.0 (Linux; Android 13; Pixel 7) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/131.0.0.0 Mobile Safari/537.36'
)

_URL_RE = re.compile(r'https?://[^\s<>"\'\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]+', re.IGNORECASE)
_TRAILING_CHARS = '.,;:!?)]}>"\'，。；：！？、）》】」』'


class ParseError(Exception):
    """链接解析失败。"""


class MediaDownloadError(Exception):
    """媒体下载失败。"""


@dataclass(slots=True)
class MediaItem:
    kind: str  # image / video / audio
    urls: list[str]
    headers: dict[str, str] = field(default_factory=dict)
    name: str = ''

    def __post_init__(self):
        cleaned = []
        seen = set()
        for url in self.urls or []:
            if not isinstance(url, str):
                continue
            url = url.strip()
            if url.startswith('//'):
                url = f'https:{url}'
            if url.startswith('http://') and 'xhscdn.com' in url:
                url = 'https://' + url[len('http://'):]
            if url and url not in seen:
                seen.add(url)
                cleaned.append(url)
        self.urls = cleaned


@dataclass(slots=True)
class ParseResult:
    platform: str
    url: str = ''
    title: str = ''
    author: str = ''
    avatar: str = ''
    items: list[MediaItem] = field(default_factory=list)


def default_ua(cfg):
    return str((cfg or {}).get('user_agent') or PC_UA).strip() or PC_UA


def request_headers(cfg, *, mobile=False, android=False, referer='', cookie='', extra=None):
    ua = default_ua(cfg)
    if mobile:
        ua = MOBILE_UA
    elif android:
        ua = ANDROID_UA
    headers = {
        'User-Agent': ua,
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    }
    if referer:
        headers['Referer'] = referer
    if cookie:
        headers['Cookie'] = cookie
    if extra:
        headers.update(extra)
    return headers


def make_client(cfg):
    timeout = float((cfg or {}).get('timeout') or 20)
    kwargs = {
        'timeout': httpx.Timeout(timeout, connect=min(timeout, 10.0)),
        'follow_redirects': True,
    }
    proxy = str((cfg or {}).get('proxy') or '').strip()
    if proxy:
        kwargs['proxy'] = proxy
    return httpx.AsyncClient(**kwargs)


def extract_urls(text):
    return [clean_url(item) for item in _URL_RE.findall(text or '') if clean_url(item)]


def clean_url(url):
    url = (url or '').strip()
    while url and url[-1] in _TRAILING_CHARS:
        url = url[:-1]
    return url


async def resolve_redirects(client, url, headers=None, *, max_hops=5):
    """跟随重定向并返回最终地址与最终响应。"""
    current = url
    response = None
    for _ in range(max_hops + 1):
        response = await client.get(current, headers=headers, follow_redirects=False)
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get('location')
            if not location:
                break
            current = urljoin(current, location)
            continue
        break
    return current, response


async def fetch_text(client, url, headers=None, **kwargs):
    response = await client.get(url, headers=headers, **kwargs)
    if response.status_code >= 400:
        raise ParseError(f'请求页面失败（HTTP {response.status_code}）')
    return response.text


def pick_image_urls(urls):
    """图片地址按 jpeg/jpg 优先排序，其余作为备用。"""
    cleaned = []
    for url in urls or []:
        if not isinstance(url, str) or not url:
            continue
        if url.startswith('//'):
            url = f'https:{url}'
        if url.startswith('http://') and 'xhscdn.com' in url:
            url = 'https://' + url[len('http://'):]
        cleaned.append(url)
    jpeg = [url for url in cleaned if '.jpeg' in url.lower() or '.jpg' in url.lower()]
    others = [url for url in cleaned if url not in jpeg]
    return jpeg + others


def first_url_list(value):
    """兼容 [{url: ...}] / [url, ...] / {url_list: [...]} 结构。"""
    result = []
    if isinstance(value, dict):
        value = value.get('url_list') or value.get('urlList') or []
    if not isinstance(value, list):
        return result
    for item in value:
        if isinstance(item, str) and item:
            result.append(item)
        elif isinstance(item, dict):
            url = item.get('url') or item.get('src') or item.get('urlDefault')
            if isinstance(url, str) and url:
                result.append(url)
    return result


async def download_media(client, item, max_bytes, cfg):
    headers = {'User-Agent': default_ua(cfg), 'Accept-Language': 'zh-CN,zh;q=0.9'}
    headers.update(item.headers or {})
    last_error = ''
    for url in item.urls:
        try:
            async with client.stream('GET', url, headers=headers, follow_redirects=True) as response:
                if response.status_code not in (200, 206):
                    last_error = f'HTTP {response.status_code}'
                    continue
                length = response.headers.get('content-length')
                if length and length.isdigit() and int(length) > max_bytes:
                    raise MediaDownloadError(f'文件超过大小限制（{int(length) / 1024 / 1024:.1f}MB）')
                chunks = []
                total = 0
                async for chunk in response.aiter_bytes(64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise MediaDownloadError(f'文件超过大小限制（{max_bytes / 1024 / 1024:.0f}MB）')
                    chunks.append(chunk)
                data = b''.join(chunks)
                if data:
                    return data
                last_error = '响应内容为空'
        except MediaDownloadError as exc:
            last_error = str(exc)
        except httpx.HTTPError as exc:
            last_error = str(exc) or type(exc).__name__
        except Exception as exc:
            last_error = str(exc) or type(exc).__name__
    raise MediaDownloadError(last_error or '媒体下载失败')
