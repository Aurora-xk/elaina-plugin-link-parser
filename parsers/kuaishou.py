"""快手分享链接解析：移动端页面 window.INIT_STATE"""

import json
import re

from .common import MediaItem, ParseError, ParseResult, fetch_text, request_headers, resolve_redirects

_PLATFORM = '快手'


def _extract_init_state(html):
    matched = re.search(r'window\.INIT_STATE\s*=\s*(?=\{)', html)
    if not matched:
        raise ParseError('未找到快手页面数据')
    end = html.find('</script>', matched.end())
    raw = html[matched.end():end if end >= 0 else None]
    try:
        data, _ = json.JSONDecoder().raw_decode(raw)
    except json.JSONDecodeError:
        try:
            data, _ = json.JSONDecoder().raw_decode(re.sub(r'\bundefined\b', 'null', raw))
        except json.JSONDecodeError as exc:
            raise ParseError(f'快手页面数据解析失败：{exc}') from exc
    if not isinstance(data, dict):
        raise ParseError('快手页面数据格式异常')
    return data


def _looks_like_photo(value):
    return isinstance(value, dict) and any(key in value for key in ('mainMvUrls', 'caption', 'ext_params', 'photoId'))


def _find_photo(data, depth=0):
    if depth > 5:
        return None
    if isinstance(data, dict):
        photo = data.get('photo')
        if isinstance(photo, str):
            try:
                photo = json.loads(photo)
            except Exception:
                photo = None
        if _looks_like_photo(photo):
            return photo
        if depth > 0 and _looks_like_photo(data):
            return data
        for value in data.values():
            found = _find_photo(value, depth + 1)
            if found:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _find_photo(value, depth + 1)
            if found:
                return found
    return None


def _cdn_urls(value):
    urls = []
    if isinstance(value, dict):
        url = value.get('url') or value.get('src')
        if isinstance(url, str) and url:
            urls.append(url)
    elif isinstance(value, list):
        for item in value:
            urls.extend(_cdn_urls(item))
    elif isinstance(value, str) and value:
        urls.append(value)
    return urls


def _load_json_field(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return None
    return value


def _atlas_images(photo, html):
    ext_params = _load_json_field(photo.get('ext_params'))
    atlas = _load_json_field(ext_params.get('atlas')) if isinstance(ext_params, dict) else None
    images = []
    if isinstance(atlas, dict):
        cdns = []
        for item in atlas.get('cdnList') or []:
            if isinstance(item, dict):
                cdn = item.get('cdn') or item.get('url')
                if cdn:
                    cdns.append(str(cdn).strip('/'))
            elif isinstance(item, str) and item:
                cdns.append(item.strip('/'))
        for path in atlas.get('list') or []:
            if not isinstance(path, str) or not path:
                continue
            path = path.lstrip('/')
            variants = [path]
            if path.lower().endswith('.webp'):
                variants.insert(0, path[:-5] + '.jpg')
            urls = []
            for variant in variants:
                urls.extend(f'https://{cdn}/{variant}' for cdn in cdns)
            if urls:
                images.append(urls)
    if images:
        return images

    paths = re.findall(r'"(/ufile/atlas/[^"]+?\.(?:jpg|jpeg|png|webp))"', html, re.IGNORECASE)
    cdns = re.findall(r'"cdn"\s*:\s*"([^"]+)"', html)
    if paths and cdns:
        return [[f'https://{cdns[0].strip("/")}/{path.lstrip("/")}' for path in paths]]
    if paths:
        return [['https://v.m.chenzhongtech.com' + path for path in paths]]
    return []


def _single_picture(photo):
    value = _load_json_field(photo.get('singlePicture'))
    if isinstance(value, str) and value.startswith(('http://', 'https://')):
        return [[value]]
    if isinstance(value, dict):
        urls = _cdn_urls(value)
        if urls:
            return [urls]
    return []


async def parse(url, cfg, client):
    headers = request_headers(
        cfg,
        mobile=True,
        referer='https://v.kuaishou.com/',
        cookie=str(cfg.get('kuaishou_cookie') or ''),
    )
    final_url, response = await resolve_redirects(client, url, headers=headers)
    real_url = final_url.replace('/fw/long-video/', '/fw/photo/')
    if (
        response is not None
        and response.status_code == 200
        and real_url == final_url
        and 'INIT_STATE' in response.text
    ):
        html = response.text
    else:
        html = await fetch_text(client, real_url, headers=headers)

    state = _extract_init_state(html)
    photo = _find_photo(state)
    if not photo:
        error_msg = ''
        for value in state.values():
            if isinstance(value, dict) and value.get('result') not in (None, 1):
                error_msg = str(value.get('error_msg') or '').strip()
                if error_msg:
                    break
        detail = f'（{error_msg}）' if error_msg else ''
        raise ParseError(f'快手作品数据为空或已删除{detail}')

    caption = str(photo.get('caption') or '').strip()
    author = str(photo.get('userName') or '').replace('\u3164', '').strip()
    avatar = str(photo.get('headUrl') or '')

    media_headers = request_headers(cfg, mobile=True, referer='https://v.kuaishou.com/')
    images = _atlas_images(photo, html) or _single_picture(photo)
    video_urls = _cdn_urls(photo.get('mainMvUrls'))
    items = []
    if images:
        for urls in images:
            items.append(MediaItem('image', urls, dict(media_headers)))
    elif video_urls:
        items.append(MediaItem('video', video_urls, dict(media_headers)))
    else:
        raise ParseError('快手作品没有可发送的视频或图片')

    return ParseResult(
        platform=_PLATFORM,
        url=url,
        title=caption,
        author=author,
        avatar=avatar,
        items=items,
    )
