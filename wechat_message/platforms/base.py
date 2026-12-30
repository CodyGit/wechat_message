# date: 2026-12-30 16:30
# author: cody
# description: 平台密钥提取后端抽象基类

"""平台后端抽象：各平台实现数据库密钥提取与图片密钥扫描。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

from ..account import Account
from ..dbfiles import DbFile


@dataclass
class ExtractionResult:
    db_keys: dict[str, bytes] = field(default_factory=dict)  # rel -> key bytes
    master_key: Optional[str] = None  # hex
    cfg_dword: Optional[int] = None
    wxid: Optional[str] = None


class PlatformBackend(ABC):
    name = ""

    @abstractmethod
    def extract_db_keys(self, account: Account,
                        db_files: list[DbFile]) -> ExtractionResult:
        """从运行中的微信进程提取数据库密钥（首次需要，结果会被缓存）。"""

    def scan_image_key(self, account: Account,
                       probe: bytes) -> Optional[tuple[str, int]]:
        """扫描进程内存寻找图片 AES 密钥；不支持时返回 None。"""
        return None
