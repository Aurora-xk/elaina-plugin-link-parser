"""插件配置"""

import core.plugin.context as plugin_context

ctx = plugin_context.ctx

DEFAULTS = {
    'enabled': True,
    'send_caption': True,
    'reply_on_error': True,
    'max_images': 9,
    'max_video_mb': 80,
    'max_image_mb': 20,
    'timeout': 20,
    'proxy': '',
    'user_agent': '',
    'enable_douyin': True,
    'enable_bilibili': True,
    'enable_kuaishou': True,
    'enable_xiaohongshu': True,
    'bilibili_cookie': '',
    'bilibili_quality': 64,
    'douyin_cookie': '',
    'kuaishou_cookie': '',
    'xhs_cookie': '',
}

COMMENTS = {
    'enabled': '是否启用链接自动解析',
    'send_caption': '发送媒体时是否附带标题和作者说明',
    'reply_on_error': '解析或发送失败时是否回复错误提示',
    'max_images': '单条图文最多发送的图片数量',
    'max_video_mb': '视频下载大小上限（MB）',
    'max_image_mb': '单张图片下载大小上限（MB）',
    'timeout': '网络请求超时时间（秒）',
    'proxy': 'HTTP 代理，例如 http://127.0.0.1:7890；留空不使用',
    'user_agent': 'PC 端请求 User-Agent；留空使用内置 Chrome UA',
    'enable_douyin': '是否解析抖音链接',
    'enable_bilibili': '是否解析 B站链接',
    'enable_kuaishou': '是否解析快手链接',
    'enable_xiaohongshu': '是否解析小红书链接',
    'bilibili_cookie': 'B站 Cookie（可选，用于高画质或接口风控时）',
    'bilibili_quality': 'B站请求清晰度 qn（64=720P，80=1080P，需登录 Cookie）',
    'douyin_cookie': '抖音 Cookie（可选，分享页失败时使用）',
    'kuaishou_cookie': '快手 Cookie（可选）',
    'xhs_cookie': '小红书 Cookie（可选，部分笔记需要登录态才能访问）',
}


def load_config():
    if ctx is None:
        return dict(DEFAULTS)
    return ctx.ensure_config(DEFAULTS, comments=COMMENTS)
