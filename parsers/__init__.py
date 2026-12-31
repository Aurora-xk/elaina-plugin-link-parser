"""平台路由与链接识别。"""

from .router import (
    extract_supported_url,
    is_supported_url,
    parse_url,
    platform_for_url,
)

__all__ = [
    'extract_supported_url',
    'is_supported_url',
    'parse_url',
    'platform_for_url',
]
