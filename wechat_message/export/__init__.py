# date: 2026-12-30 17:06
# author: cody
# description: 导出入口：组织数据并调用 JSON / Markdown / HTML 导出器

"""导出入口。

一次遍历所有会话：读取消息、导出媒体、组装数据集，然后按请求的格式写出：

- ``data/*.json`` + ``data/messages/<key>.json`` —— 原始结构化数据；
- ``markdown/<key>.md`` —— 每个会话一份 Markdown；
- ``index.html`` + ``assets/`` + ``data/index.js`` / ``data/messages/<key>.js``
  —— 可离线浏览的 Web 版微信查看器。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from ..account import Account
from ..media import MediaExporter, safe_name
from ..models import Message, Session

ALL_FORMATS = ("json", "markdown", "html")
ALL_MEDIA = ("image", "video", "voice", "file")


@dataclass
class ExportResult:
    output: Path
    formats: list[str] = field(default_factory=list)
    sessions: int = 0
    messages: int = 0
    media_exported: int = 0


def session_key(username: str) -> str:
    """会话的导出文件名 key（安全字符 + 8 位 md5 防冲突）。"""
    digest = hashlib.md5(username.encode("utf-8")).hexdigest()[:8]
    return f"{safe_name(username)}_{digest}"


def _to_unix(value) -> Optional[int]:
    from ..client import _to_unix as client_to_unix
    return client_to_unix(value)


def _normalize_formats(formats: Iterable[str]) -> list[str]:
    out = [f.strip().lower() for f in formats if f and f.strip()]
    bad = [f for f in out if f not in ALL_FORMATS]
    if bad:
        raise ValueError(f"未知导出格式: {', '.join(bad)}（可选: {', '.join(ALL_FORMATS)}）")
    return out


def _normalize_media(media: bool | Iterable[str]) -> set[str]:
    if media is True:
        return set(ALL_MEDIA)
    if not media:
        return set()
    out = {m.strip().lower() for m in media if m and str(m).strip()}
    bad = out - set(ALL_MEDIA)
    if bad:
        raise ValueError(f"未知媒体类型: {', '.join(sorted(bad))}")
    return out


def export_chats(client, output: str | Path,
                 usernames: Optional[Iterable[str]] = None,
                 formats: Iterable[str] = ("json", "markdown", "html"),
                 media: bool | Iterable[str] = True,
                 start=None, end=None, progress=None) -> ExportResult:
    """导出会话数据到 ``output`` 目录，返回 :class:`ExportResult`。"""
    from . import html as html_exporter
    from . import json_export
    from . import markdown as markdown_exporter

    out_dir = Path(output)
    out_dir.mkdir(parents=True, exist_ok=True)
    formats = _normalize_formats(formats)
    media_kinds = _normalize_media(media)
    start_ts = _to_unix(start)
    end_ts = _to_unix(end)

    result = ExportResult(output=out_dir, formats=list(formats))

    contacts = client.contacts()
    self_contact = client.self_contact()
    all_sessions = {s.username: s for s in client.list_sessions()}

    if usernames is None:
        targets = list(all_sessions.values())
    else:
        targets = []
        for u in dict.fromkeys(usernames):
            s = all_sessions.get(u)
            if s is None:
                s = Session(username=u, display_name=client.display_name(u),
                            is_group=u.endswith("@chatroom"))
            targets.append(s)

    exporter = None
    if media_kinds:
        exporter = MediaExporter(
            client.account, client.db, client.keys, out_dir,
            image="image" in media_kinds, video="video" in media_kinds,
            voice="voice" in media_kinds, file="file" in media_kinds)

    dataset = {
        "account": {
            "wxid": client.account.wxid,
            "nickname": self_contact.nickname,
            "account_dir": str(client.account.account_dir),
            "export_time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "export_time_unix": int(time.time()),
        },
        "self": {
            "username": client.username,
            "display_name": self_contact.display_name,
        },
        "contacts": {u: c.to_dict() for u, c in contacts.items()},
        "sessions": [],
        "messages": {},
    }

    total = len(targets)
    for idx, session in enumerate(targets, 1):
        if progress:
            progress(idx - 1, total, session.username)
        messages: list[Message] = client.get_messages(
            session.username, start=start_ts, end=end_ts)
        msg_dicts: list[dict] = []
        for m in messages:
            if exporter is not None:
                if exporter.export_message(m) is not None:
                    result.media_exported += 1
            d = m.to_dict()
            d["sender_name"] = (client.display_name(m.sender)
                                if m.sender else "")
            msg_dicts.append(d)
        key = session_key(session.username)
        sdict = session.to_dict()
        sdict["key"] = key
        sdict["message_count"] = len(msg_dicts)
        dataset["sessions"].append(sdict)
        dataset["messages"][session.username] = {
            "username": session.username,
            "display_name": session.display_name,
            "key": key,
            "messages": msg_dicts,
        }
        result.sessions += 1
        result.messages += len(msg_dicts)
        if progress:
            progress(idx, total, session.username)

    if "json" in formats:
        json_export.export_json(out_dir, dataset)
    if "markdown" in formats:
        markdown_exporter.export_markdown(out_dir, dataset)
    if "html" in formats:
        html_exporter.export_html(out_dir, dataset)
    return result


__all__ = ["ExportResult", "export_chats", "session_key",
           "ALL_FORMATS", "ALL_MEDIA"]
