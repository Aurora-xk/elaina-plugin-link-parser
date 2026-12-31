"""小红书链接解析：短链重定向 + __INITIAL_STATE__ 数据"""

import json
import re
from urllib.parse import parse_qs, unquote, urlparse

from .common import MediaItem, ParseError, ParseResult, request_headers, resolve_redirects

_PLATFORM = '小红书'
_SHORT_HOSTS = ('xhslink.com', 'xhslink.cn')


def _extract_note_id(url):
    patterns = (
        r'/user/profile/[0-9a-zA-Z]+/([0-9a-zA-Z]+)',
        r'/(?:explore|discovery/item|notes?)/([0-9a-zA-Z]+)',
        r'[?&](?:noteId|note_id)=([0-9a-zA-Z]+)',
    )
    for pattern in patterns:
        matched = re.search(pattern, url)
        if matched:
            return matched.group(1)
    return None


def _normalize_js_literal(raw):
    pattern = r'"[^"\\]*(?:\\.[^"\\]*)*"|\bundefined\b|\bnew\s+Set\s*\(\s*(?=\[)|\]\s*\)'
    open_sets = 0

    def replace(match):
        nonlocal open_sets
        token = match.group()
        if token == 'undefined':
            return 'null'
        if token.startswith('new'):
            open_sets += 1
            return ''
        if token.startswith(']') and open_sets:
            open_sets -= 1
            return ']'
        return token

    normalized = re.sub(pattern, replace, raw)
    if open_sets:
        raise ParseError('小红书页面状态解析失败')
    return normalized


def _extract_initial_state(html):
    matched = re.search(r'window\.__INITIAL_STATE__\s*=\s*(?=\{)', html)
    if not matched:
        raise ParseError('小红书页面中没有笔记数据')
    end = html.find('</script>', matched.end())
    raw = html[matched.end():end if end >= 0 else None]
    decoder = json.JSONDecoder()
    try:
        state, _ = decoder.raw_decode(raw)
    except json.JSONDecodeError:
        try:
            state, _ = decoder.raw_decode(_normalize_js_literal(raw))
        except json.JSONDecodeError as exc:
            raise ParseError(f'小红书页面数据解析失败：{exc}') from exc
    if not isinstance(state, dict):
        raise ParseError('小红书页面数据格式异常')
    return state


def _select_note(state, note_id):
    note_container = state.get('noteData')
    mobile = note_container.get('data') if isinstance(note_container, dict) else None
    note_data = mobile.get('noteData') if isinstance(mobile, dict) else None
    if isinstance(note_data, dict) and note_data:
        found_id = note_data.get('noteId') or note_data.get('note_id') or note_data.get('id')
        if found_id and str(found_id) != str(note_id):
            raise ParseError('小红书返回了其他笔记的数据')
        return note_data

    note = state.get('note')
    note_map = note.get('noteDetailMap') if isinstance(note, dict) else None
    if isinstance(note_map, dict) and note_map:
        wrapper = note_map.get(note_id)
        if wrapper is None and len(note_map) == 1:
            wrapper = next(iter(note_map.values()))
        note_data = wrapper.get('note') if isinstance(wrapper, dict) else None
        if isinstance(note_data, dict) and note_data:
            found_id = note_data.get('noteId') or note_data.get('note_id') or note_data.get('id')
            if found_id and str(found_id) != str(note_id):
                raise ParseError('小红书返回了其他笔记的数据')
            return note_data
    raise ParseError('小红书页面中没有目标笔记数据')


def _clean_topic_tags(text):
    return re.sub(r'#([^#\[]+)\[话题\]#', r'#\1', text or '')


def _video_urls(video):
    if not isinstance(video, dict):
        return []
    media = video.get('media')
    stream = media.get('stream') if isinstance(media, dict) else video.get('stream')
    if not isinstance(stream, dict):
        return []
    urls = []
    for codec in ('h264', 'h265', 'av1', 'h266'):
        streams = stream.get(codec)
        if isinstance(streams, dict):
            streams = [streams]
        if not isinstance(streams, list):
            continue
        for stream_item in streams:
            if not isinstance(stream_item, dict):
                continue
            master = stream_item.get('masterUrl') or stream_item.get('master_url') or stream_item.get('url')
            if isinstance(master, str) and master:
                urls.append(master)
            for backup in stream_item.get('backupUrl') or stream_item.get('backup_url') or []:
                if isinstance(backup, str) and backup:
                    urls.append(backup)
        if urls:
            break
    return urls


def _image_urls(image):
    if not isinstance(image, dict):
        return []
    urls = []
    for key in ('urlDefault', 'url', 'urlSizeLarge', 'urlPre'):
        value = image.get(key)
        if isinstance(value, str) and value:
            urls.append(value)
    info_list = image.get('infoList')
    if isinstance(info_list, list):
        for info in info_list:
            if not isinstance(info, dict):
                continue
            if info.get('imageScene') in ('WB_DFT', 'WB_PRV', None):
                value = info.get('url')
                if isinstance(value, str) and value:
                    urls.append(value)
    cleaned = []
    for url in urls:
        if 'picasso-static' in url or 'fe-platform' in url:
            continue
        if url.startswith('//'):
            url = f'https:{url}'
        if url.startswith('http://'):
            url = 'https://' + url[len('http://'):]
        if url and url not in cleaned:
            cleaned.append(url)
    return cleaned


def _build_result(note, cfg, note_id, original_url):
    user = note.get('user') if isinstance(note.get('user'), dict) else {}
    title = str(note.get('title') or '').strip()
    desc = _clean_topic_tags(str(note.get('desc') or '').strip())
    author = str(user.get('nickname') or user.get('nickName') or '').strip()
    avatar = str(user.get('avatar') or user.get('avatarUrl') or user.get('image') or '')
    media_headers = request_headers(
        cfg,
        referer='https://www.xiaohongshu.com/',
        extra={'Accept': '*/*'},
    )

    items = []
    video_urls = _video_urls(note.get('video'))
    if video_urls:
        items.append(MediaItem('video', video_urls, dict(media_headers)))
    else:
        image_list = note.get('imageList') or note.get('images') or []
        if isinstance(image_list, list):
            for image in image_list:
                urls = _image_urls(image)
                if urls:
                    items.append(MediaItem('image', urls, dict(media_headers)))

    if not items:
        raise ParseError('小红书笔记没有可发送的视频或图片')

    return ParseResult(
        platform=_PLATFORM,
        url=original_url,
        title=title or desc[:80],
        author=author,
        avatar=avatar,
        items=items,
    )


def _recover_original_url(url):
    query = parse_qs(urlparse(url).query)
    for value in query.get('originalUrl') or []:
        candidate = unquote(value)
        if any(domain in candidate for domain in ('xiaohongshu.com', 'xhslink.com', 'xhslink.cn')):
            return candidate
    return url


async def parse(url, cfg, client):
    original_url = url
    final_url = url
    host = (urlparse(url).hostname or '').lower()
    cookie = str(cfg.get('xhs_cookie') or '').strip()
    if host in _SHORT_HOSTS:
        headers = request_headers(cfg, mobile=True, referer='https://www.xiaohongshu.com/', cookie=cookie)
        final_url, _ = await resolve_redirects(client, url, headers=headers)
        final_url = _recover_original_url(final_url)
    note_id = _extract_note_id(final_url) or _extract_note_id(url)
    if not note_id:
        raise ParseError('无法从链接中提取小红书笔记 ID')

    parsed = urlparse(final_url)
    query = parsed.query
    suffix = f'?{query}' if query else ''
    explore_url = f'https://www.xiaohongshu.com/explore/{note_id}{suffix}'
    discovery_url = f'https://www.xiaohongshu.com/discovery/item/{note_id}{suffix}'

    errors = []
    pc_headers = request_headers(
        cfg,
        cookie=cookie,
        extra={
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
        },
    )
    mobile_headers = request_headers(
        cfg,
        mobile=True,
        cookie=cookie,
        extra={
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Origin': 'https://www.xiaohongshu.com',
            'X-Requested-With': 'XMLHttpRequest',
        },
    )

    for page_url, headers in ((explore_url, pc_headers), (discovery_url, mobile_headers)):
        try:
            response = await client.get(page_url, headers=headers)
            if response.status_code >= 400:
                raise ParseError(f'小红书页面请求失败（HTTP {response.status_code}）')
            state = _extract_initial_state(response.text)
            note = _select_note(state, note_id)
            return _build_result(note, cfg, note_id, original_url)
        except Exception as exc:
            errors.append(str(exc))

    detail = errors[-1] if errors else '未知错误'
    if '暂时无法浏览' in detail or '404' in detail or '没有目标笔记数据' in detail:
        raise ParseError('小红书笔记无法访问，可能需要在配置中填写 xhs_cookie')
    raise ParseError(f'小红书解析失败：{detail}')
