"""B站视频链接解析：bvid/av 号 + 官方 web 接口"""

import html
import re
import time
from urllib.parse import parse_qs, urlparse

from .common import MediaItem, ParseError, ParseResult, request_headers, resolve_redirects

_PLATFORM = '哔哩哔哩'
_VIEW_API = 'https://api.bilibili.com/x/web-interface/view'
_PLAY_API = 'https://api.bilibili.com/x/player/playurl'
_SPI_API = 'https://api.bilibili.com/x/frontend/finger/spi'
_SEARCH_ALL_API = 'https://api.bilibili.com/x/web-interface/search/all/v2'
_SEARCH_TYPE_API = 'https://api.bilibili.com/x/web-interface/search/type'
_BV_RE = re.compile(r'BV[0-9A-Za-z]{10}')
_AV_RE = re.compile(r'(?:/av|[?&]aid=)(\d+)', re.IGNORECASE)
_buvid_cookie = ''
_buvid_at = 0.0


async def _resolve_cookie(client, cfg):
    configured = str(cfg.get('bilibili_cookie') or '').strip()
    if configured:
        return configured
    global _buvid_cookie, _buvid_at
    now = time.time()
    if _buvid_cookie and now - _buvid_at < 6 * 3600:
        return _buvid_cookie
    try:
        headers = request_headers(cfg, referer='https://www.bilibili.com/')
        response = await client.get(_SPI_API, headers=headers)
        data = response.json().get('data') if response.status_code == 200 else None
        if isinstance(data, dict):
            parts = []
            if data.get('b_3'):
                parts.append(f'buvid3={data["b_3"]}')
            if data.get('b_4'):
                parts.append(f'buvid4={data["b_4"]}')
            if parts:
                _buvid_cookie = '; '.join(parts)
                _buvid_at = now
                return _buvid_cookie
    except Exception:
        pass
    return ''


def _extract_ids(url):
    matched = _BV_RE.search(url)
    bvid = matched.group(0) if matched else ''
    matched = _AV_RE.search(url)
    aid = matched.group(1) if matched else ''
    return bvid, aid


def _extract_page(url):
    query = parse_qs(urlparse(url).query)
    values = query.get('p') or query.get('page')
    if values:
        try:
            return max(1, int(values[0]))
        except (TypeError, ValueError):
            pass
    return 1


def _api_headers(cfg, cookie=''):
    return request_headers(
        cfg,
        referer='https://www.bilibili.com/',
        cookie=cookie,
        extra={
            'Origin': 'https://www.bilibili.com',
            'Accept': 'application/json, text/plain, */*',
        },
    )


def _check_response(response, action):
    if response.status_code == 412:
        raise ParseError('B站接口触发风控（HTTP 412），请在插件配置中填写 bilibili_cookie 或更换网络环境')
    try:
        data = response.json()
    except Exception as exc:
        raise ParseError(f'B站{action}返回异常（HTTP {response.status_code}）') from exc
    if not isinstance(data, dict):
        raise ParseError(f'B站{action}返回格式异常')
    if data.get('code') != 0:
        message = data.get('message') or data.get('msg') or f'code={data.get("code")}'
        raise ParseError(f'B站{action}失败：{message}')
    return data


def _normalize_title(value):
    text = html.unescape(re.sub(r'<[^>]+>', '', str(value or '')))
    return re.sub(r'\s+', '', text).lower()


def _collect_search_videos(result):
    videos = []
    if not isinstance(result, list):
        return videos
    for item in result:
        if not isinstance(item, dict) or not item.get('bvid'):
            continue
        videos.append(item)
    return videos


async def search_bvid_by_title(client, title, cfg):
    keyword = re.sub(r'\s+', ' ', str(title or '')).strip()
    if not keyword:
        raise ParseError('B站卡片标题为空')
    cookie = await _resolve_cookie(client, cfg)
    headers = _api_headers(cfg, cookie)
    headers['Referer'] = 'https://search.bilibili.com/'
    candidates = []
    errors = []

    try:
        response = await client.get(
            _SEARCH_ALL_API,
            params={'keyword': keyword, 'page': 1},
            headers=headers,
        )
        data = _check_response(response, '搜索接口')
        payload = data.get('data') if isinstance(data.get('data'), dict) else {}
        for module in payload.get('result') or []:
            if isinstance(module, dict) and module.get('result_type') == 'video':
                candidates.extend(_collect_search_videos(module.get('data')))
    except Exception as exc:
        errors.append(str(exc))

    if not candidates:
        try:
            response = await client.get(
                _SEARCH_TYPE_API,
                params={'search_type': 'video', 'keyword': keyword, 'page': 1},
                headers=headers,
            )
            data = _check_response(response, '搜索接口')
            payload = data.get('data') if isinstance(data.get('data'), dict) else {}
            candidates.extend(_collect_search_videos(payload.get('result')))
        except Exception as exc:
            errors.append(str(exc))

    if not candidates:
        detail = errors[-1] if errors else '未找到相关视频'
        raise ParseError(f'B站卡片搜索失败：{detail}')

    target = _normalize_title(keyword)
    for item in candidates:
        if _normalize_title(item.get('title')) == target:
            return str(item['bvid'])
    return str(candidates[0]['bvid'])


async def parse_title(client, title, cfg, original_url=''):
    bvid = await search_bvid_by_title(client, title, cfg)
    result = await parse(f'https://www.bilibili.com/video/{bvid}', cfg, client)
    if original_url:
        result.url = original_url
    return result


async def parse(url, cfg, client):
    original_url = url
    final_url = url
    host = (urlparse(url).hostname or '').lower()
    bvid, aid = _extract_ids(url)
    cookie = await _resolve_cookie(client, cfg)
    if host in ('b23.tv', 'bili2233.cn') or (not bvid and not aid):
        headers = _api_headers(cfg, cookie)
        final_url, _ = await resolve_redirects(client, url, headers=headers)
        bvid, aid = _extract_ids(final_url)
    if not bvid and not aid:
        raise ParseError('无法从链接中提取 B站 BV 号或 av 号')

    headers = _api_headers(cfg, cookie)
    params = {'bvid': bvid} if bvid else {'aid': aid}
    response = await client.get(_VIEW_API, params=params, headers=headers)
    data = _check_response(response, '视频信息接口')
    info = data.get('data') if isinstance(data.get('data'), dict) else {}
    if not info:
        raise ParseError('B站视频信息为空')

    bvid = info.get('bvid') or bvid
    pages = info.get('pages') if isinstance(info.get('pages'), list) else []
    cid = info.get('cid')
    title = str(info.get('title') or '').strip()
    page_num = _extract_page(final_url) if final_url != original_url else _extract_page(original_url)
    if pages:
        index = min(max(page_num - 1, 0), len(pages) - 1)
        page = pages[index] if isinstance(pages[index], dict) else {}
        cid = page.get('cid') or cid
        if len(pages) > 1:
            part = str(page.get('part') or '').strip()
            if part:
                title = f'{title} - {part}'
    if not cid:
        raise ParseError('B站未返回视频 cid')

    configured_quality = 64
    try:
        configured_quality = int(cfg.get('bilibili_quality') or 64)
    except (TypeError, ValueError):
        pass

    urls = []
    last_error = ''
    for quality in dict.fromkeys((configured_quality, 64, 32, 16)):
        play_params = {
            'bvid': bvid,
            'cid': cid,
            'qn': quality,
            'fnval': 1,
            'fnver': 0,
            'fourk': 1,
            'otype': 'json',
            'platform': 'html5',
            'high_quality': 1,
        }
        response = await client.get(_PLAY_API, params=play_params, headers=headers)
        try:
            play_data = _check_response(response, '播放地址接口')
        except ParseError as exc:
            last_error = str(exc)
            continue
        play_info = play_data.get('data') if isinstance(play_data.get('data'), dict) else {}
        durl = play_info.get('durl') if isinstance(play_info.get('durl'), list) else []
        if durl:
            first = durl[0] if isinstance(durl[0], dict) else {}
            for candidate in [first.get('url'), *(first.get('backup_url') or [])]:
                if isinstance(candidate, str) and candidate:
                    urls.append(candidate)
        if urls:
            break
        last_error = '未返回可播放的视频地址'

    if not urls:
        raise ParseError(f'B站获取播放地址失败：{last_error or "可能需要配置 Cookie"}')

    owner = info.get('owner') if isinstance(info.get('owner'), dict) else {}
    media_headers = request_headers(
        cfg,
        referer='https://www.bilibili.com/',
        extra={'Accept': '*/*'},
    )
    item = MediaItem('video', urls, media_headers)
    return ParseResult(
        platform=_PLATFORM,
        url=f'https://www.bilibili.com/video/{bvid}' if bvid else original_url,
        title=title,
        author=str(owner.get('name') or '').strip(),
        avatar=str(owner.get('face') or ''),
        items=[item],
    )
