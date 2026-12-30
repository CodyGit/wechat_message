# date: 2026-12-30 16:12
# author: cody
# description: 数据模型：Contact / Session / Message 等 dataclass

"""对外数据结构定义。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class Contact:
    username: str  # 唯一 id（wxid / 群 id / 公众号 id）
    nickname: str = ""
    remark: str = ""
    alias: str = ""
    local_type: int = 0
    delete_flag: int = 0
    description: str = ""
    big_head_url: str = ""
    small_head_url: str = ""

    @property
    def display_name(self) -> str:
        return self.remark or self.nickname or self.username

    def to_dict(self) -> dict:
        d = asdict(self)
        d["display_name"] = self.display_name
        return d


@dataclass
class Session:
    username: str  # 会话唯一 id
    display_name: str = ""
    type: int = 0
    is_group: bool = False
    unread_count: int = 0
    summary: str = ""
    last_time: int = 0
    sort_time: int = 0
    last_sender: str = ""
    last_sender_display: str = ""
    last_msg_type: int = 0
    last_msg_local_id: int = 0
    draft: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Message:
    local_id: int
    server_id: int
    shard: str  # 消息分片库文件名，如 message_0.db
    username: str  # 会话 username（唯一 id）
    sender: str  # 发送者 wxid/username（唯一 id；不随备注变化）
    timestamp: int
    type: str  # 归一化类型：text/image/voice/video/file/link/quote/...
    type_code: int  # 原始 local_type
    content: str  # 展示文本
    raw: str  # 原始内容（解压后的文本/XML）
    data: dict[str, Any] = field(default_factory=dict)
    media: Optional[dict[str, Any]] = None  # 媒体引用（导出时补上 path）
    is_self: bool = False

    @property
    def id(self) -> str:
        """消息唯一 id（跨分片唯一）。"""
        return f"{self.username}:{self.shard}:{self.local_id}"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "local_id": self.local_id,
            "server_id": self.server_id,
            "shard": self.shard,
            "username": self.username,
            "sender": self.sender,
            "timestamp": self.timestamp,
            "type": self.type,
            "type_code": self.type_code,
            "content": self.content,
            "raw": self.raw,
            "data": self.data,
            "media": self.media,
            "is_self": self.is_self,
        }
