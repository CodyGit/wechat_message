# date: 2026-12-30 16:32
# author: cody
# description: 按平台选择密钥提取后端

"""平台后端选择。"""

from __future__ import annotations

import sys

from .base import ExtractionResult, PlatformBackend


def get_backend() -> PlatformBackend:
    if sys.platform == "win32":
        from .windows import WindowsBackend
        return WindowsBackend()
    if sys.platform == "darwin":
        from .macos import MacOSBackend
        return MacOSBackend()
    raise RuntimeError(f"不支持的平台: {sys.platform}（仅支持 Windows 与 macOS）")


__all__ = ["ExtractionResult", "PlatformBackend", "get_backend"]
