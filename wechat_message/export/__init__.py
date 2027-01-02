# date: 2026-12-30 17:06
# author: cody
# description: 导出入口：组织数据并调用 JSON / Markdown / HTML 导出器

"""导出入口。

逐个会话写出消息与媒体，最后生成索引。

- ``data/*.json`` + ``data/messages/<key>.json`` —— 原始结构化数据；
- ``markdown/<key>.md`` —— 每个会话一份 Markdown；
- ``index.html`` + ``assets/`` + ``data/index.js`` / ``data/messages/<key>.js``
  —— 可离线浏览的 Web 版微信查看器。
"""

from __future__ import annotations

import hashlib
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from ..client import _time_range
from ..media import MediaExporter, safe_name
from ..models import Message, Session
from . import html, json_export, markdown

ALL_FORMATS = ("json", "markdown", "html")
ALL_MEDIA = ("image", "video", "voice", "file")


@dataclass
class ExportResult:
    output: Path
    formats: list[str] = field(default_factory=list)
    sessions: int = 0
    messages: int = 0
    media_exported: int = 0
    empty_sessions: int = 0


def session_key(username: str) -> str:
    """会话的导出文件名 key（安全字符 + 8 位 md5 防冲突）。"""
    digest = hashlib.md5(username.encode("utf-8")).hexdigest()[:8]
    return f"{safe_name(username)}_{digest}"


def _normalize_formats(formats: Iterable[str]) -> list[str]:
    out = [f.strip().lower() for f in formats if f and f.strip()]
    if not out:
        raise ValueError("请至少选择一种导出格式")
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


def check_output_dir(path: Path) -> None:
    if path.is_symlink() or (path.exists() and (not path.is_dir() or any(path.iterdir()))):
        raise FileExistsError(f"请选择新目录或空目录，已有文件不会被覆盖: {path}")


@contextmanager
def _staged_output(path: Path):
    """只清理本次创建的临时目录，保留用户原有文件。"""
    check_output_dir(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = path.resolve()
    with tempfile.TemporaryDirectory(dir=path, prefix=".export-") as tmp:
        stage = Path(tmp)
        yield stage
        # 导出期间若其他程序写入文件，避免混合两份数据。
        if any(entry != stage for entry in path.iterdir()):
            raise FileExistsError("导出目录内容已变化，请另选空目录")
        for item in list(stage.iterdir()):
            item.rename(path / item.name)


def _session_index(session: Session, key: str, messages: list[dict]) -> dict:
    # 只使用本次导出的消息构建摘要，不复制原始会话的草稿和最近活动。
    last = messages[-1] if messages else {}
    return {
        "username": session.username,
        "display_name": session.display_name,
        "type": session.type,
        "is_group": session.is_group,
        "key": key,
        "message_count": len(messages),
        "summary": (last.get("content") or "")[:120],
        "last_time": last.get("timestamp", 0),
        "sort_time": last.get("timestamp", 0),
        "last_sender": last.get("sender", ""),
        "last_sender_display": last.get("sender_name", ""),
        "last_msg_type": last.get("type_code", 0),
        "last_msg_local_id": last.get("local_id", 0),
    }


def _write_session(client, session: Session, messages: list[Message], out_dir: Path,
                   exporter: Optional[MediaExporter], index: dict, result: ExportResult) -> None:
    def include_contact(username: str) -> str:
        if not username:
            return ""
        if username == client.username:
            return index["self"]["display_name"]
        contacts = index["contacts"]
        if username not in contacts:
            contacts[username] = {"username": username,
                                  "display_name": client.display_name(username)}
        return contacts[username]["display_name"]

    include_contact(session.username)
    rows = []
    for msg in messages:
        if exporter is not None and exporter.export_message(msg) is not None:
            result.media_exported += 1
        row = msg.to_dict()
        row["sender_name"] = include_contact(msg.sender)
        rows.append(row)

    key = session_key(session.username)
    payload = {"username": session.username, "display_name": session.display_name,
               "key": key, "messages": rows}
    if "json" in result.formats:
        json_export.write_messages(out_dir, payload)
    if "markdown" in result.formats:
        markdown.write_messages(out_dir, payload, index["account"]["export_time"])
    if "html" in result.formats:
        html.write_messages(out_dir, payload)
    index["sessions"].append(_session_index(session, key, rows))
    result.sessions += 1
    result.messages += len(rows)


def export_chats(client, output: str | Path,
                 usernames: Optional[Iterable[str]] = None,
                 formats: Iterable[str] = ("json", "markdown", "html"),
                 media: bool | Iterable[str] = True,
                 start=None, end=None, progress=None) -> ExportResult:
    """逐会话导出。目标必须为空，指定会话无法匹配时不发布部分结果。"""
    result = ExportResult(output=Path(output), formats=_normalize_formats(formats))
    media_kinds = _normalize_media(media)
    start_ts, end_ts = _time_range(start, end)
    with _staged_output(result.output) as out_dir:
        sessions = {s.username: s for s in client.list_sessions()}
        if usernames is None:
            targets = list(sessions)
        else:
            if isinstance(usernames, str):
                usernames = [usernames]
            targets = list(dict.fromkeys(u.strip() for u in usernames))
            if not targets or not all(targets):
                raise ValueError("请选择有效的会话，用户名不能为空")

        exporter = None
        if media_kinds:
            exporter = MediaExporter(
                client.account, client.db, client.keys, out_dir,
                image="image" in media_kinds, video="video" in media_kinds,
                voice="voice" in media_kinds, file="file" in media_kinds)

        self_contact = client.self_contact()
        index = {
            "account": {
                "wxid": client.account.wxid,
                "nickname": self_contact.nickname,
                "export_time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "export_time_unix": int(time.time()),
            },
            "self": {"username": client.username, "display_name": self_contact.display_name},
            "contacts": {},
            "sessions": [],
        }

        filter_all = usernames is None and (start_ts is not None or end_ts is not None)
        for idx, username in enumerate(targets, 1):
            if progress:
                progress(idx - 1, len(targets), username)
            messages = client.get_messages(username, start=start_ts, end=end_ts)
            session = sessions.get(username)
            if session is None:
                # 一些有历史记录的旧会话不在当前会话列表中。
                if not messages:
                    raise ValueError(f"未找到会话或指定范围内没有消息: {username}")
                session = Session(username=username, display_name=client.display_name(username),
                                  is_group=username.endswith("@chatroom"))
            if not messages:
                result.empty_sessions += 1
            # 按时间筛选全部会话时，不附带在此期间没有消息的联系人。
            if messages or not filter_all:
                _write_session(client, session, messages, out_dir, exporter, index, result)
            del messages
            if progress:
                progress(idx, len(targets), username)

        if filter_all:
            index["sessions"].sort(key=lambda s: s["sort_time"], reverse=True)
        if "json" in result.formats:
            json_export.write_index(out_dir, index)
        if "html" in result.formats:
            html.write_index(out_dir, index)
    return result


__all__ = ["ExportResult", "export_chats", "session_key",
           "ALL_FORMATS", "ALL_MEDIA"]
