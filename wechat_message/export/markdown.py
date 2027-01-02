# date: 2026-12-30 17:13
# author: cody
# description: Markdown 导出：每个会话一份 .md 文件

"""Markdown 导出。"""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import quote


def _fmt_time(ts: int) -> str:
    if not ts:
        return ""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _md_path(path: str) -> str:
    """Markdown 位于 markdown/ 子目录，媒体路径从导出根目录起算，需加 ../ 前缀。

    文件名可能含空格、括号（()）或中文，按 URL 规则转义，避免破坏 Markdown 链接。
    """
    return "../" + quote(path, safe="/")


def _msg_lines(msg: dict) -> list[str]:
    t = msg.get("type")
    content = msg.get("content") or ""
    media = msg.get("media") or {}
    path = media.get("path")
    lines: list[str] = []
    if t == "image" and path:
        lines.append(f"![图片]({_md_path(path)})")
    elif t == "video" and path:
        lines.append(f"[视频]({_md_path(path)})")
    elif t == "voice" and path:
        lines.append(f"[语音]({_md_path(path)})")
    elif t == "file" and path:
        lines.append(f"[文件: {media.get('name') or content}]({_md_path(path)})")
    elif t == "quote":
        lines.append(content)
        quote = (msg.get("data") or {}).get("quote") or {}
        if quote.get("content"):
            lines.append(f"> 引用 {quote.get('displayname') or quote.get('sender') or ''}: "
                         f"{quote.get('content')}")
    else:
        lines.append(content)
    return lines


def write_messages(out_dir: Path, payload: dict, export_time: str,
                   contacts: dict | None = None) -> None:
    contacts = contacts or {}
    md_dir = out_dir / "markdown"
    md_dir.mkdir(parents=True, exist_ok=True)
    username = payload["username"]
    display = payload.get("display_name") or contacts.get(username, {}).get("display_name") or username
    with (md_dir / f"{payload['key']}.md").open("w", encoding="utf-8") as f:
        f.write(f"# {display}\n\n")
        f.write(f"- 会话 id: `{username}`\n")
        f.write(f"- 消息数: {len(payload['messages'])}\n")
        f.write(f"- 导出时间: {export_time}\n\n---\n")
        for msg in payload["messages"]:
            ts = _fmt_time(int(msg.get("timestamp") or 0))
            user = msg.get("sender") or ""
            sender = msg.get("sender_name") or contacts.get(user, {}).get("display_name") or user
            if msg.get("is_self"):
                sender = "我"
            f.write(f"\n**{sender}** ({ts}, `{msg.get('id')}`)\n\n")
            for line in _msg_lines(msg):
                f.write(line + "\n")


def export_markdown(out_dir: Path, dataset: dict) -> None:
    """兼容直接传入完整数据集的调用方。"""
    for username, payload in dataset["messages"].items():
        write_messages(out_dir, {**payload, "username": username},
                       dataset["account"]["export_time"], dataset.get("contacts"))
