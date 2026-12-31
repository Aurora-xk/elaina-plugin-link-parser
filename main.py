"""自动解析抖音、B站、快手、小红书分享链接并发送视频或图片"""

from core.plugin.decorators import on_load

from .config import load_config
from . import handlers  # noqa: F401

__plugin_meta__ = {
    'name': '媒体链接解析',
    'author': 'ElainaBot',
    'description': '自动识别抖音、B站、快手、小红书分享链接，解析并发送视频或图片',
    'version': '1.0.0',
    'license': 'MIT',
}


@on_load
def _on_load():
    load_config()
