"""消息处理器：识别分享链接并发送媒体"""

import asyncio
import re

import core.plugin.context as plugin_context
from core.message.event import MESSAGE_TYPES
from core.plugin.decorators import handler

from .config import load_config

ctx = plugin_context.ctx
from .image_merge import merge_images
from .parsers import bilibili
from .parsers.router import extract_supported_url, parse_url
from .parsers.common import MediaDownloadError, ParseError, download_media, make_client

_URL_PATTERN = (
    r'https?://(?:[A-Za-z0-9-]+\.)*'
    r'(?:douyin\.com|iesdouyin\.com|bilibili\.com|b23\.tv|bili2233\.cn|'
    r'kuaishou\.com|chenzhongtech\.com|gifshow\.com|'
    r'xiaohongshu\.com|rednote\.com|xhslink\.com|xhslink\.cn)'
    r'(?![A-Za-z0-9.-])'
    r'(?:[/?#][^\s<>"\']*)?'
)
_CARD_PATTERN = r'^\[卡片消息\]'


def _as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _iter_strings(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)
    elif isinstance(value, str):
        yield value


def _extract_card_url(event, cfg):
    payload = {
        'ark_data': getattr(event, 'ark_data', None),
        'msg_elements': getattr(event, 'msg_elements', None),
    }
    for text in _iter_strings(payload):
        url = extract_supported_url(text, cfg)
        if url:
            return url
    return None


def _bilibili_card_title(event):
    ark = getattr(event, 'ark_data', None)
    if not isinstance(ark, dict):
        return ''
    ark_type = str(ark.get('ark_type') or '').lower()
    if ark_type and ark_type not in ('miniapp', 'news', 'detail_1'):
        return ''
    fields = ark.get('fields')
    if not isinstance(fields, dict):
        return ''
    source = str(fields.get('source') or '').strip().lower()
    if '哔哩哔哩' not in source and 'bilibili' not in source and 'b站' not in source:
        return ''
    return str(fields.get('title') or '').strip()


def _build_caption(result, cfg, suffix=''):
    if not cfg.get('send_caption', True):
        return ''
    parts = []
    if result.platform:
        parts.append(result.platform)
    if result.author:
        parts.append(f'@{result.author}')
    head = ' '.join(parts)
    title = re.sub(r'\s+', ' ', result.title or '').strip()
    caption = f'{head}：{title}' if title else head
    if suffix:
        caption += suffix
    return caption[:200]


async def _send_payload(event, item, data, content):
    if item.kind == 'video':
        return await event.reply_video(data, content)
    if item.kind == 'audio':
        file_name = item.name or 'music.m4a'
        if '.' not in file_name:
            file_name += '.m4a'
        try:
            response = await event.reply_voice(data, content)
        except Exception:
            response = None
        if response is None:
            response = await event.reply_file(data, content, file_name=file_name)
        return response
    return await event.reply_image(data, content)


async def _send_media(event, result, cfg, client):
    max_images = max(1, _as_int(cfg.get('max_images'), 9))
    max_video_bytes = int(max(1.0, _as_float(cfg.get('max_video_mb'), 80)) * 1024 * 1024)
    max_image_bytes = int(max(1.0, _as_float(cfg.get('max_image_mb'), 20)) * 1024 * 1024)

    total_images = sum(1 for item in result.items if item.kind == 'image')
    suffix = ''
    if total_images > max_images:
        suffix = f'（共 {total_images} 张，仅发送前 {max_images} 张）'
    caption = _build_caption(result, cfg, suffix)

    image_items = [item for item in result.items if item.kind == 'image'][:max_images]
    other_items = [item for item in result.items if item.kind != 'image']

    sent = 0
    errors = []

    image_payloads = []
    for item in image_items:
        try:
            image_payloads.append(await download_media(client, item, max_image_bytes, cfg))
        except MediaDownloadError as exc:
            errors.append(str(exc))

    merged = None
    merge_min = max(2, _as_int(cfg.get('merge_min_images'), 2))
    if cfg.get('merge_images', True) and len(image_payloads) >= merge_min:
        merge_bytes = int(max(1.0, _as_float(cfg.get('merge_max_mb'), 9)) * 1024 * 1024)
        merged = await asyncio.to_thread(
            merge_images,
            image_payloads,
            width=_as_int(cfg.get('merge_width'), 1080),
            max_height=_as_int(cfg.get('merge_max_height'), 12000),
            max_bytes=merge_bytes,
        )

    if merged:
        try:
            response = await event.reply_image(merged, caption)
        except Exception as exc:
            errors.append(str(exc))
            response = None
        if response is not None:
            sent += 1
        else:
            errors.append(str(getattr(event, 'error', None) or '长图发送失败'))
            merged = None

    if not merged:
        for data in image_payloads:
            content = caption if sent == 0 else ''
            try:
                response = await event.reply_image(data, content)
            except Exception as exc:
                errors.append(str(exc))
                continue
            if response is not None:
                sent += 1
            else:
                errors.append(str(getattr(event, 'error', None) or '平台发送失败'))

    for item in other_items:
        max_bytes = max_video_bytes if item.kind in ('video', 'audio') else max_image_bytes
        try:
            data = await download_media(client, item, max_bytes, cfg)
        except MediaDownloadError as exc:
            errors.append(str(exc))
            continue
        content = caption if sent == 0 else ''
        try:
            response = await _send_payload(event, item, data, content)
        except Exception as exc:
            errors.append(str(exc))
            continue
        if response is not None:
            sent += 1
        else:
            errors.append(str(getattr(event, 'error', None) or '平台发送失败'))

    if sent == 0:
        raise MediaDownloadError(errors[-1] if errors else '媒体发送失败')
    return sent


@handler(
    _URL_PATTERN,
    name='媒体链接解析',
    desc='自动解析抖音/B站/快手/小红书分享链接并发送视频或图片',
    priority=5,
    block=True,
    ignore_at_check=True,
    event_types=MESSAGE_TYPES,
)
async def parse_media_link(event, match):
    cfg = load_config()
    if not cfg.get('enabled', True):
        return
    if getattr(event, 'is_bot', False):
        return
    url = extract_supported_url(match.group(0), cfg)
    if not url:
        return

    log = ctx.log if ctx else None
    try:
        async with make_client(cfg) as client:
            result = await parse_url(url, cfg, client)
            if not result.items:
                raise ParseError('未解析到可发送的媒体')
            await _send_media(event, result, cfg, client)
    except (ParseError, MediaDownloadError) as exc:
        if log:
            log.warning('链接解析失败 %s: %s', url, exc)
        if cfg.get('reply_on_error', True):
            await event.reply(f'解析失败：{exc}')
    except Exception:
        if log:
            log.exception('链接解析异常 %s', url)
        if cfg.get('reply_on_error', True):
            await event.reply('解析失败：处理链接时出现异常')


@handler(
    _CARD_PATTERN,
    name='B站卡片解析',
    desc='解析 QQ 哔哩哔哩小程序卡片并发送视频',
    priority=4,
    ignore_at_check=True,
    event_types=MESSAGE_TYPES,
)
async def parse_bilibili_card(event, match):
    cfg = load_config()
    if not cfg.get('enabled', True):
        return
    if getattr(event, 'is_bot', False):
        return
    if extract_supported_url(getattr(event, 'content', '') or '', cfg):
        return
    url = _extract_card_url(event, cfg)
    title = _bilibili_card_title(event)
    if not url and not title:
        return
    if not url and not cfg.get('enable_bilibili', True):
        return

    log = ctx.log if ctx else None
    label = url or title
    try:
        async with make_client(cfg) as client:
            if url:
                result = await parse_url(url, cfg, client)
            else:
                result = await bilibili.parse_title(client, title, cfg)
            if not result.items:
                raise ParseError('未解析到可发送的媒体')
            await _send_media(event, result, cfg, client)
    except (ParseError, MediaDownloadError) as exc:
        if log:
            log.warning('卡片解析失败 %s: %s', label, exc)
        if cfg.get('reply_on_error', True):
            await event.reply(f'解析失败：{exc}')
    except Exception:
        if log:
            log.exception('卡片解析异常 %s', label)
        if cfg.get('reply_on_error', True):
            await event.reply('解析失败：处理卡片时出现异常')
