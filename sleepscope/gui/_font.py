"""跨平台 CJK 字体名选择：按运行平台选最合适的中文字体族。"""
from __future__ import annotations

import sys

_CJK_FONT = {"win32": "Microsoft YaHei", "darwin": "PingFang SC"}.get(sys.platform, "Noto Sans CJK SC")


def cjk_font() -> str:
    """返回当前平台下合适的中文界面字体族名（Windows/macOS/Linux）。"""
    return _CJK_FONT
