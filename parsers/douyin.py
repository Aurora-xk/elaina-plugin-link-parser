"""抖音分享链接解析：分享页 _ROUTER_DATA / slidesinfo / detail 接口"""

import json
import re
import time
from urllib.parse import parse_qs, urlparse

from .common import (
    MediaItem,
    ParseError,
    ParseResult,
    fetch_text,
    pick_image_urls,
    request_headers,
    resolve_redirects,
)

_PLATFORM = '抖音'
_SHORT_HOSTS = ('v.douyin.com', 'jx.douyin.com')
_SHARE_URLS = (
    'https://www.iesdouyin.com/share/{kind}/{aweme_id}/',
    'https://m.douyin.com/share/{kind}/{aweme_id}/',
)
_SLIDES_API = 'https://www.iesdouyin.com/web/api/v2/aweme/slidesinfo/'
_DETAIL_API = 'https://www.douyin.com/aweme/v1/web/aweme/detail/'
_TTWID_API = 'https://ttwid.bytedance.com/ttwid/union/register/'
_ttwid_cookie = ''
_ttwid_at = 0.0


async def _resolve_cookie(client, cfg):
    configured = str(cfg.get('douyin_cookie') or '').strip()
    if configured:
        return configured
    global _ttwid_cookie, _ttwid_at
    now = time.time()
    if _ttwid_cookie and now - _ttwid_at < 6 * 3600:
        return _ttwid_cookie
    try:
        headers = request_headers(cfg, mobile=True, referer='https://www.iesdouyin.com/')
        headers['Content-Type'] = 'application/json'
        payload = {
            'region': 'cn',
            'aid': 1768,
            'needFid': False,
            'service': 'www.iesdouyin.com',
            'union': True,
            'fid': '',
        }
        response = await client.post(_TTWID_API, json=payload, headers=headers)
        if response.status_code >= 400:
            return ''
        cookies = {}
        for item in response.cookies.jar:
            cookies[item.name] = item.value
        try:
            data = response.json()
        except Exception:
            data = {}
        redirect_url = data.get('redirect_url') if isinstance(data, dict) else ''
        if isinstance(redirect_url, str) and redirect_url:
            try:
                callback = await client.get(
                    redirect_url,
                    headers=request_headers(cfg, mobile=True, referer='https://www.iesdouyin.com/'),
                )
                for item in callback.cookies.jar:
                    cookies.setdefault(item.name, item.value)
            except Exception:
                pass
        if cookies.get('ttwid'):
            _ttwid_cookie = '; '.join(f'{key}={value}' for key, value in cookies.items())
            _ttwid_at = now
            return _ttwid_cookie
    except Exception:
        pass
    return ''


def extract_aweme_id(url):
    patterns = (
        r'/(?:video|note|slides)/(\d+)',
        r'/share/(?:video|note|slides)/(\d+)',
        r'/m/(?:video|note|slides)/(\d+)',
        r'[?&](?:aweme_id|modal_id|vid)=(\d+)',
        r'/(\d{18,20})(?:[/?#]|$)',
    )
    for pattern in patterns:
        matched = re.search(pattern, url)
        if matched:
            return matched.group(1)
    return None


def _url_kind(url):
    matched = re.search(r'/(video|note|slides)(?:/|$)', url)
    return matched.group(1) if matched else ''


def _extract_router_data(html):
    matched = re.search(r'window\._ROUTER_DATA\s*=\s*(?=\{)', html)
    if not matched:
        raise ParseError('未找到抖音页面数据')
    end = html.find('</script>', matched.end())
    raw = html[matched.end():end if end >= 0 else None]
    try:
        data, _ = json.JSONDecoder().raw_decode(raw)
    except json.JSONDecodeError as exc:
        raise ParseError(f'抖音页面数据解析失败：{exc}') from exc
    if not isinstance(data, dict):
        raise ParseError('抖音页面数据格式异常')
    return data


def _pick_router_item(data):
    loader = data.get('loaderData') or {}
    if isinstance(loader, dict):
        for page in loader.values():
            if not isinstance(page, dict):
                continue
            info = page.get('videoInfoRes')
            if not isinstance(info, dict):
                continue
            items = info.get('item_list') or []
            if items and isinstance(items[0], dict):
                return items[0]
            filter_list = info.get('filter_list') or []
            if isinstance(filter_list, list):
                for entry in filter_list:
                    if not isinstance(entry, dict):
                        continue
                    notice = str(entry.get('notice') or entry.get('detail_msg') or '').strip()
                    if notice:
                        raise ParseError(f'抖音作品不可访问：{notice}')
    errors = data.get('errors')
    if errors:
        raise ParseError('抖音作品不可访问或已删除')
    raise ParseError('抖音作品数据为空')


def _avatar_url(author):
    for key in ('avatar_thumb', 'avatar_medium', 'avatar_larger'):
        value = author.get(key)
        urls = value.get('url_list') if isinstance(value, dict) else None
        if urls:
            return urls[0]
    return ''


def _build_video_urls(video):
    urls = []
    play_addr = video.get('play_addr') if isinstance(video.get('play_addr'), dict) else {}
    uri = play_addr.get('uri')
    if not uri:
        for url in play_addr.get('url_list') or []:
            query = parse_qs(urlparse(url).query)
            if query.get('video_id'):
                uri = query['video_id'][0]
                break
    if uri:
        for ratio in ('1080p', '720p', '540p', '360p'):
            urls.append(f'https://aweme.snssdk.com/aweme/v1/play/?video_id={uri}&ratio={ratio}&line=0')
    for url in play_addr.get('url_list') or []:
        if isinstance(url, str):
            urls.append(url.replace('playwm', 'play'))
    bit_rates = video.get('bit_rate')
    if isinstance(bit_rates, list):
        ordered = sorted(
            (item for item in bit_rates if isinstance(item, dict)),
            key=lambda item: int(item.get('bit_rate') or 0),
            reverse=True,
        )
        for bit_rate in ordered:
            addr = bit_rate.get('play_addr')
            if isinstance(addr, dict):
                for url in addr.get('url_list') or []:
                    if isinstance(url, str):
                        urls.append(url.replace('playwm', 'play'))
    return urls


def _build_audio_urls(item):
    urls = []
    music = item.get('music') if isinstance(item.get('music'), dict) else {}
    play_url = music.get('play_url')
    if isinstance(play_url, dict):
        for url in play_url.get('url_list') or []:
            if isinstance(url, str) and url:
                urls.append(url)
    elif isinstance(play_url, str) and play_url:
        urls.append(play_url)

    video = item.get('video') if isinstance(item.get('video'), dict) else {}
    play_addr = video.get('play_addr') if isinstance(video.get('play_addr'), dict) else {}
    uri = play_addr.get('uri')
    if isinstance(uri, str) and uri.startswith(('http://', 'https://')):
        urls.append(uri)
    for url in play_addr.get('url_list') or []:
        if isinstance(url, str) and url.startswith(('http://', 'https://')):
            if 'aweme/v1/play' not in url:
                urls.append(url)
    cleaned = []
    for url in urls:
        if 'images_no_sound_volume_audio_file' in url:
            continue
        if url not in cleaned:
            cleaned.append(url)
    return cleaned


def _build_result(item, cfg, original_url):
    author = item.get('author') if isinstance(item.get('author'), dict) else {}
    title = str(item.get('desc') or '').strip()
    author_name = str(author.get('nickname') or '').strip()
    avatar = _avatar_url(author)
    media_headers = request_headers(cfg, mobile=True, referer='https://www.iesdouyin.com/')
    music = item.get('music') if isinstance(item.get('music'), dict) else {}
    music_title = str(music.get('title') or '').strip()

    images = item.get('images')
    if not isinstance(images, list) or not images:
        images = item.get('image_infos') if isinstance(item.get('image_infos'), list) else []
    result_items = []
    if images:
        for image in images:
            if not isinstance(image, dict):
                continue
            raw_urls = image.get('url_list') or image.get('urlList') or []
            urls = pick_image_urls(raw_urls)
            if urls:
                result_items.append(MediaItem('image', urls, dict(media_headers)))
        audio_urls = _build_audio_urls(item)
        if audio_urls:
            result_items.append(
                MediaItem('audio', audio_urls, dict(media_headers), name=music_title or '原声')
            )

    if not result_items:
        video = item.get('video') if isinstance(item.get('video'), dict) else {}
        urls = _build_video_urls(video)
        if urls:
            result_items.append(MediaItem('video', urls, dict(media_headers)))

    if not result_items:
        raise ParseError('抖音作品没有可发送的视频或图片')

    return ParseResult(
        platform=_PLATFORM,
        url=original_url,
        title=title,
        author=author_name,
        avatar=avatar,
        items=result_items,
    )


async def _parse_share_page(client, aweme_id, kind, cfg, original_url):
    cookie = await _resolve_cookie(client, cfg)
    headers = request_headers(
        cfg,
        mobile=True,
        referer='https://www.iesdouyin.com/',
        cookie=cookie,
    )
    errors = []
    for template in _SHARE_URLS:
        url = template.format(kind=kind, aweme_id=aweme_id)
        try:
            html = await fetch_text(client, url, headers=headers)
            return _build_result(_pick_router_item(_extract_router_data(html)), cfg, original_url)
        except Exception as exc:
            errors.append(str(exc))
    raise ParseError(errors[-1] if errors else '抖音分享页解析失败')


async def _parse_slides_api(client, aweme_id, cfg, original_url):
    cookie = await _resolve_cookie(client, cfg)
    headers = request_headers(
        cfg,
        android=True,
        referer='https://www.iesdouyin.com/',
        cookie=cookie,
    )
    response = await client.get(
        _SLIDES_API,
        params={'aweme_ids': f'[{aweme_id}]', 'request_source': '200'},
        headers=headers,
    )
    if response.status_code >= 400:
        raise ParseError(f'抖音图集接口请求失败（HTTP {response.status_code}）')
    data = response.json()
    details = data.get('aweme_details') if isinstance(data, dict) else None
    if not isinstance(details, list) or not details:
        raise ParseError('抖音图集数据为空')
    return _build_result(details[0], cfg, original_url)


async def _parse_detail_api(client, aweme_id, cfg, original_url):
    cookie = await _resolve_cookie(client, cfg)
    headers = request_headers(
        cfg,
        mobile=True,
        referer='https://www.douyin.com/',
        cookie=cookie,
    )
    response = await client.get(
        _DETAIL_API,
        params={'aweme_id': aweme_id, 'aid': '6383'},
        headers=headers,
    )
    if response.status_code >= 400:
        raise ParseError(f'抖音详情接口请求失败（HTTP {response.status_code}）')
    data = response.json()
    detail = data.get('aweme_detail') if isinstance(data, dict) else None
    if not isinstance(detail, dict):
        raise ParseError('抖音详情接口未返回作品数据')
    return _build_result(detail, cfg, original_url)


async def parse(url, cfg, client):
    original_url = url
    final_url = url
    final_response = None
    host = (urlparse(url).hostname or '').lower()
    cookie = await _resolve_cookie(client, cfg)
    if host in _SHORT_HOSTS or not extract_aweme_id(url):
        headers = request_headers(
            cfg,
            mobile=True,
            referer='https://www.douyin.com/',
            cookie=cookie,
        )
        final_url, final_response = await resolve_redirects(client, url, headers=headers)
    aweme_id = extract_aweme_id(final_url) or extract_aweme_id(url)
    if not aweme_id:
        raise ParseError('无法从链接中提取抖音作品 ID')

    kind = _url_kind(final_url) or _url_kind(url)
    if kind == 'slides':
        kinds = ('slides', 'note', 'video')
    elif kind == 'note':
        kinds = ('note', 'video')
    else:
        kinds = ('video', 'note')

    errors = []
    for index, candidate_kind in enumerate(kinds):
        if (
            index == 0
            and final_response is not None
            and final_response.status_code == 200
            and '_ROUTER_DATA' in final_response.text
        ):
            html = final_response.text
            try:
                return _build_result(_pick_router_item(_extract_router_data(html)), cfg, original_url)
            except ParseError as exc:
                errors.append(str(exc))
        try:
            return await _parse_share_page(client, aweme_id, candidate_kind, cfg, original_url)
        except Exception as exc:
            errors.append(str(exc))

    for fallback in (_parse_slides_api, _parse_detail_api):
        try:
            return await fallback(client, aweme_id, cfg, original_url)
        except Exception as exc:
            errors.append(str(exc))

    detail = '；'.join(dict.fromkeys(errors[-3:])) if errors else '未知错误'
    raise ParseError(f'抖音解析失败：{detail}')
