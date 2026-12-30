# date: 2026-12-30 16:16
# author: cody
# description: 微信 4.x 本地数据库读取：解密缓存、会话/联系人/消息查询

"""微信 4.x 本地数据库读取层。

负责把 SQLCipher 加密库按需解密到缓存目录（带 stamp 增量重建与 WAL 合并），
再通过 sqlite3 做只读查询：会话、联系人、群成员、消息、语音数据。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .account import Account
from .crypto import (
    WAL_HEADER_SIZE,
    check_database,
    decrypt_file,
    merge_wal,
)
from .dbfiles import DbFile, collect_db_files
from .keys import AccountKeys


class MissingKeyError(RuntimeError):
    """某个数据库没有可用密钥。"""


def _sqlite_text_factory(data: bytes):
    """sqlite TEXT 列解码：合法 UTF-8 返回 str，否则原样返回 bytes。"""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data


def default_cache_dir(account: Account) -> Path:
    return Path.home() / ".wechat_message" / "cache" / account.name


class Database:
    """解密并查询某个账号的微信数据库。"""

    def __init__(self, account: Account, keys: AccountKeys,
                 cache_dir: Optional[str | Path] = None):
        self.account = account
        self.keys = keys
        self.cache_dir = Path(cache_dir) if cache_dir else default_cache_dir(account)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._db_files = collect_db_files(account.db_dir)
        self._path_by_rel = {f.rel: f.path for f in self._db_files}
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # ------------------------------------------------------------------
    # 解密缓存
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        """重新扫描磁盘上的数据库文件（可能新增了 message 分片等）。"""
        self._db_files = collect_db_files(self.account.db_dir)
        self._path_by_rel = {f.rel: f.path for f in self._db_files}

    def db_files(self) -> list[DbFile]:
        return list(self._db_files)

    def _lock_for(self, rel: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(rel)
            if lock is None:
                lock = self._locks[rel] = threading.Lock()
            return lock

    def open(self, rel: str) -> sqlite3.Connection:
        """返回解密后的只读连接（调用方负责 close）。"""
        key = self.keys.db_keys.get(rel)
        if not key:
            raise MissingKeyError(
                f"数据库无可用密钥: {rel}。请确认微信已登录并重新提取密钥。")
        with self._lock_for(rel):
            dst = self._ensure_decrypted(rel, key)
        conn = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.text_factory = _sqlite_text_factory
        return conn

    def _ensure_decrypted(self, rel: str, key: bytes) -> Path:
        src = self._path_by_rel[rel]
        dst = self.cache_dir / rel.replace("/", "__")
        wal = src.with_name(src.name + "-wal")
        has_wal = wal.exists()
        try:
            st = src.stat()
            sig = [
                str(st.st_mtime_ns), str(st.st_size),
                str(wal.stat().st_mtime_ns) if has_wal else "0",
                str(wal.stat().st_size) if has_wal else "0",
            ]
        except OSError:
            sig = ["0", "0", "0", "0"]
            has_wal = False
        stamp = dst.with_name(dst.name + ".stamp")
        if dst.exists() and stamp.exists():
            try:
                if stamp.read_text(encoding="utf-8").split(",") == sig:
                    return dst
            except OSError:
                pass

        tmp = dst.with_name(f"{dst.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            ok = False
            for _ in range(4):
                decrypt_file(str(src), str(tmp), key)
                if check_database(str(tmp)):
                    ok = True
                    break
                time.sleep(0.35)
            if not ok:
                if dst.exists() and check_database(str(dst)):
                    return dst
                raise RuntimeError(f"数据库解密结果校验失败: {rel}")

            if has_wal:
                try:
                    if wal.stat().st_size > WAL_HEADER_SIZE:
                        merged = tmp.with_name(tmp.name + ".wal")
                        shutil.copyfile(tmp, merged)
                        for _ in range(2):
                            try:
                                merge_wal(str(merged), str(wal), key)
                                if check_database(str(merged)):
                                    os.replace(merged, tmp)
                                    break
                            except Exception:
                                time.sleep(0.3)
                        if merged.exists():
                            try:
                                merged.unlink()
                            except OSError:
                                pass
                except OSError:
                    pass

            os.replace(tmp, dst)
            try:
                stamp.write_text(",".join(sig), encoding="utf-8")
            except OSError:
                pass
            return dst
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------------
    # 基础查询
    # ------------------------------------------------------------------
    def sessions(self, limit: Optional[int] = None) -> list[dict]:
        """会话列表（session.db SessionTable，按 sort_timestamp 倒序）。"""
        if "session/session.db" not in self._path_by_rel:
            return []
        conn = self.open("session/session.db")
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT username, type, unread_count, summary, last_timestamp, "
                "sort_timestamp, last_msg_sender, last_sender_display_name, "
                "last_msg_type, last_msg_locald_id, draft, is_hidden "
                "FROM SessionTable WHERE is_hidden=0 "
                "ORDER BY sort_timestamp DESC")]
        finally:
            conn.close()
        return rows[:limit] if limit else rows

    def contacts(self) -> dict[str, dict]:
        """contact.db 中的全部联系人（username -> 字段）。"""
        if "contact/contact.db" not in self._path_by_rel:
            return {}
        conn = self.open("contact/contact.db")
        out: dict[str, dict] = {}
        try:
            for r in conn.execute(
                    "SELECT username, alias, nick_name, remark, local_type, "
                    "delete_flag, description, big_head_url, small_head_url "
                    "FROM contact"):
                username = r["username"]
                if username:
                    out[username] = dict(r)
        finally:
            conn.close()
        return out

    def self_info(self) -> dict:
        """当前账号资料（来自 contact.db）。"""
        conn = self.open("contact/contact.db")
        try:
            row = conn.execute(
                "SELECT username, nick_name, remark FROM contact "
                "WHERE username=? LIMIT 1", (self.account.wxid,)).fetchone()
        finally:
            conn.close()
        if row:
            return dict(row)
        return {"username": self.account.wxid, "nick_name": "", "remark": ""}

    def group_members(self, chatroom: str) -> list[dict]:
        """群成员列表。"""
        if "contact/contact.db" not in self._path_by_rel:
            return []
        conn = self.open("contact/contact.db")
        try:
            room = conn.execute(
                "SELECT id, owner FROM chat_room WHERE username=? LIMIT 1",
                (chatroom,)).fetchone()
            if not room:
                return []
            rows = conn.execute(
                "SELECT c.username, c.nick_name, c.remark "
                "FROM chatroom_member m LEFT JOIN contact c ON c.id = m.member_id "
                "WHERE m.room_id=? AND c.username IS NOT NULL",
                (room["id"],)).fetchall()
        finally:
            conn.close()
        return [{
            "username": r["username"],
            "nickname": r["nick_name"] or "",
            "remark": r["remark"] or "",
            "is_owner": r["username"] == room["owner"],
        } for r in rows]

    # ------------------------------------------------------------------
    # 消息
    # ------------------------------------------------------------------
    def message_shards(self) -> list[str]:
        return sorted(
            rel for rel in self._path_by_rel
            if re.match(r"^message/message_\d+\.db$", rel))

    def media_shards(self) -> list[str]:
        return sorted(
            rel for rel in self._path_by_rel
            if os.path.basename(rel).startswith("media_") and rel.endswith(".db"))

    _MSG_COLUMNS = (
        "local_id", "server_id", "local_type", "sort_seq", "real_sender_id",
        "create_time", "status", "upload_status", "download_status",
        "server_seq", "origin_source", "source", "message_content",
        "compress_content", "packed_info_data", "WCDB_CT_message_content",
    )

    def messages(self, username: str) -> list[dict]:
        """读取某会话的全部消息（跨分片合并，按时间正序）。

        每条消息 dict 含数据库原始字段，外加 ``shard``（分片库文件名）、
        ``shard_rel``（分片相对路径）、``sender_username``（本分片 Name2Id
        解析出的发送者 wxid）。
        """
        table = "Msg_" + hashlib.md5(username.encode("utf-8")).hexdigest()
        out: list[dict] = []
        for rel in self.message_shards():
            conn = self.open(rel)
            try:
                found = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (table,)).fetchone()
                if not found:
                    continue
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")}
                select = [c for c in self._MSG_COLUMNS if c in cols]
                name2id: dict[int, str] = {}
                try:
                    for rid, uname in conn.execute(
                            "SELECT rowid, user_name FROM Name2Id"):
                        name2id[int(rid)] = uname or ""
                except sqlite3.Error:
                    pass
                shard = rel.rsplit("/", 1)[-1]
                for r in conn.execute(
                        f"SELECT {', '.join(select)} FROM {table} "
                        f"ORDER BY sort_seq ASC, local_id ASC"):
                    d = dict(r)
                    for c in self._MSG_COLUMNS:
                        d.setdefault(c, None)
                    d["shard"] = shard
                    d["shard_rel"] = rel
                    d["sender_username"] = name2id.get(
                        int(d.get("real_sender_id") or 0), "")
                    out.append(d)
            finally:
                conn.close()
        out.sort(key=lambda d: (d.get("sort_seq") or 0, d.get("local_id") or 0))
        return out

    def voice_blob(self, username: str, server_id: int) -> Optional[bytes]:
        """读取语音消息的 SILK 原始字节（media_*.db VoiceInfo.voice_data）。"""
        if not server_id:
            return None
        for rel in self.media_shards():
            conn = self.open(rel)
            try:
                try:
                    row = conn.execute(
                        "SELECT rowid FROM Name2Id WHERE user_name=? LIMIT 1",
                        (username,)).fetchone()
                    if not row:
                        continue
                    v = conn.execute(
                        "SELECT voice_data FROM VoiceInfo "
                        "WHERE chat_name_id=? AND svr_id=? "
                        "ORDER BY create_time DESC LIMIT 1",
                        (row[0], server_id)).fetchone()
                    if v is not None and v["voice_data"]:
                        return bytes(v["voice_data"])
                except sqlite3.Error:
                    continue
            finally:
                conn.close()
        return None
