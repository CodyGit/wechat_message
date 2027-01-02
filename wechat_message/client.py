# date: 2026-12-30 17:00
# author: cody
# description: 高层客户端 API：账号/会话/联系人/消息查询与导出

"""微信聊天记录读取与导出的高层入口。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Optional

from .account import Account, get_account, list_accounts
from .db import Database
from .keys import KeyStore, resolve_keys
from .models import Contact, Message, Session
from .parser import parse_message


def _to_unix(value, *, end_of_day: bool = False) -> Optional[int]:
    """把 int / datetime / "YYYY-MM-DD[ HH:MM[:SS]]" 转成 unix 秒。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, datetime):
        return int(value.timestamp())
    s = str(value).strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if end_of_day and fmt == "%Y-%m-%d":
            # 消息时间精确到秒。按本地日历取次日零点，兼容夏令时切换。
            return int((parsed + timedelta(days=1)).timestamp()) - 1
        return int(parsed.timestamp())
    raise ValueError(f"无法解析时间: {value!r}")


def _time_range(start, end) -> tuple[Optional[int], Optional[int]]:
    start_ts = _to_unix(start)
    end_ts = _to_unix(end, end_of_day=True)
    if start_ts is not None and end_ts is not None and start_ts > end_ts:
        raise ValueError("起始时间不能晚于结束时间")
    return start_ts, end_ts


class WeChatClient:
    """微信 4.x 本地聊天记录客户端。"""

    def __init__(self, account: Optional[str] = None, root: Optional[str | Path] = None,
                 keys_file: Optional[str | Path] = None,
                 cache_dir: Optional[str | Path] = None,
                 refresh_keys: bool = False):
        self.account: Account = get_account(account, root)
        self.key_store = KeyStore(keys_file)
        self.keys = resolve_keys(self.account, self.key_store, refresh=refresh_keys)
        self.db = Database(self.account, self.keys, cache_dir=cache_dir)
        self._contacts: Optional[dict[str, Contact]] = None
        self.username = self.account.wxid

    # ------------------------------------------------------------------
    # 基础数据
    # ------------------------------------------------------------------
    @staticmethod
    def available_accounts(root: Optional[str | Path] = None) -> list[Account]:
        return list_accounts(root)

    def contacts(self, refresh: bool = False) -> dict[str, Contact]:
        if self._contacts is None or refresh:
            raw = self.db.contacts()
            self._contacts = {
                u: Contact(
                    username=u,
                    nickname=r.get("nick_name") or "",
                    remark=r.get("remark") or "",
                    alias=r.get("alias") or "",
                    local_type=int(r.get("local_type") or 0),
                    delete_flag=int(r.get("delete_flag") or 0),
                    description=r.get("description") or "",
                    big_head_url=r.get("big_head_url") or "",
                    small_head_url=r.get("small_head_url") or "",
                )
                for u, r in raw.items()
            }
        return self._contacts

    def display_name(self, username: str) -> str:
        c = self.contacts().get(username)
        if c is not None:
            return c.display_name
        return username

    def self_contact(self) -> Contact:
        info = self.db.self_info()
        return Contact(username=info.get("username") or self.account.wxid,
                       nickname=info.get("nick_name") or "",
                       remark=info.get("remark") or "")

    def list_sessions(self, limit: Optional[int] = None) -> list[Session]:
        out: list[Session] = []
        for r in self.db.sessions(limit=limit):
            u = r.get("username") or ""
            if not u:
                continue
            out.append(Session(
                username=u,
                display_name=self.display_name(u),
                type=int(r.get("type") or 0),
                is_group=u.endswith("@chatroom"),
                unread_count=int(r.get("unread_count") or 0),
                summary=r.get("summary") or "",
                last_time=int(r.get("last_timestamp") or 0),
                sort_time=int(r.get("sort_timestamp") or 0),
                last_sender=r.get("last_msg_sender") or "",
                last_sender_display=r.get("last_sender_display_name") or "",
                last_msg_type=int(r.get("last_msg_type") or 0),
                last_msg_local_id=int(r.get("last_msg_locald_id") or 0),
                draft=r.get("draft") or "",
            ))
        return out

    def get_messages(self, username: str,
                     start: Optional[int | str | datetime] = None,
                     end: Optional[int | str | datetime] = None) -> list[Message]:
        start_ts, end_ts = _time_range(start, end)
        selfw = self.username
        out: list[Message] = []
        for row in self.db.messages(username):
            ts = int(row.get("create_time") or 0)
            if start_ts is not None and ts < start_ts:
                continue
            if end_ts is not None and ts > end_ts:
                continue
            out.append(parse_message(row, username, selfw))
        return out

    def group_members(self, chatroom: str) -> list[dict]:
        return self.db.group_members(chatroom)

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------
    def export(self, output: str | Path, usernames: Optional[Iterable[str]] = None,
               formats: Iterable[str] = ("json", "markdown", "html"),
               media: bool | Iterable[str] = True,
               start=None, end=None, progress=None):
        """导出会话数据到目录。

        Args:
            output: 新目录或空目录。已有文件时拒绝写入。
            usernames: 要导出的会话 username 列表；None 表示全部会话。
            formats: 包含 ``json`` / ``markdown`` / ``html``。
            media: True/False，或媒体种类集合（image/video/voice/file）。
            start / end: 含首尾的时间范围，结束日期未指定时间时包含当天。
            progress: 可选回调 ``progress(done, total, label)``。
        """
        from .export import export_chats
        return export_chats(self, output, usernames=usernames, formats=formats,
                            media=media, start=start, end=end, progress=progress)
