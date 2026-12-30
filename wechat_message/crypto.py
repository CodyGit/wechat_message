# date: 2026-12-30 16:05
# author: cody
# description: SQLCipher 4 页面解密、密钥校验与 WAL 合并（微信 4.x 本地数据库）

"""SQLCipher 4 页级解密工具。

微信 4.x 的本地数据库使用 SQLCipher 4 加密（AES-256-CBC + HMAC-SHA512，4096 字节页，
页尾保留 80 字节：16 字节 IV + 64 字节 HMAC）。本模块只做解密与校验，不修改原库。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import struct
from typing import Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PAGE_SIZE = 4096
RESERVE_SIZE = 80  # IV(16) + HMAC(64)
SALT_SIZE = 16
KEY_SIZE = 32
KDF_ITERATIONS = 256000  # 微信魔改 WCDB：PBKDF2-HMAC-SHA512 迭代次数
WAL_HEADER_SIZE = 32  # WCDB WAL 文件头
WAL_FRAME_HEADER_SIZE = 24
WAL_FRAME_SIZE = WAL_FRAME_HEADER_SIZE + PAGE_SIZE
SQLITE_HEADER = b"SQLite format 3\x00"


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return dec.update(data) + dec.finalize()


def pbkdf2_sha512(password: bytes, salt: bytes, iterations: int,
                  length: int = KEY_SIZE) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", password, salt, iterations, dklen=length)


def split_key(key: bytes) -> tuple[bytes, Optional[bytes]]:
    """拆分密钥形态。

    - 32 字节：标准裸 key，salt 用文件头前 16 字节；
    - 48 字节：SQLCipher 4 "Raw Key with Explicit Salt"（前 32B key + 后 16B salt），
      用于 ``cipher_plaintext_header_size`` 明文头模式。
    """
    if len(key) == 48:
        return key[:32], key[32:]
    return key, None


def derive_key(master_key: bytes, salt: bytes,
               iterations: int = KDF_ITERATIONS) -> bytes:
    """主密钥 + 库头 salt 派生单库密钥（微信 4.x：单一主密钥 + 每库随机 salt）。"""
    return pbkdf2_sha512(master_key, salt, iterations, KEY_SIZE)


def verify_key(enc_key: bytes, page1: bytes, salt: Optional[bytes] = None) -> bool:
    """用 SQLCipher 4 页 1 的 HMAC-SHA512 校验 ``enc_key`` 是否正确。"""
    if not page1 or len(page1) < PAGE_SIZE:
        return False
    key, ksalt = split_key(enc_key)
    if ksalt is not None and salt is None:
        salt = ksalt
    if salt is None:
        salt = page1[:SALT_SIZE]
    elif len(salt) != SALT_SIZE:
        return False
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = pbkdf2_sha512(key, mac_salt, 2)
    hmac_data = page1[SALT_SIZE: PAGE_SIZE - RESERVE_SIZE + 16]
    stored_hmac = page1[PAGE_SIZE - 64:PAGE_SIZE]
    hm = hmac.new(mac_key, hmac_data, hashlib.sha512)
    hm.update(struct.pack("<I", 1))
    return hmac.compare_digest(hm.digest(), stored_hmac)


def decrypt_page(enc_key: bytes, page: bytes, pgno: int) -> bytes:
    """解密一页。页 1 有明文头，其余页直接解密数据区。"""
    iv = page[PAGE_SIZE - RESERVE_SIZE: PAGE_SIZE - RESERVE_SIZE + 16]
    key, _ = split_key(enc_key)
    if pgno == 1:
        enc = page[SALT_SIZE: PAGE_SIZE - RESERVE_SIZE]
        plain = _aes_cbc_decrypt(key, iv, enc)
        if len(enc_key) == 48:
            # 明文头模式：页 1 前 16 字节是明文头
            return page[:SALT_SIZE] + plain + b"\x00" * RESERVE_SIZE
        return SQLITE_HEADER + plain + b"\x00" * RESERVE_SIZE
    enc = page[:PAGE_SIZE - RESERVE_SIZE]
    return _aes_cbc_decrypt(key, iv, enc) + b"\x00" * RESERVE_SIZE


def decrypt_file(src: str, dst: str, key: bytes) -> None:
    """整库解密到 ``dst``（每页单独解密）。"""
    size = os.path.getsize(src)
    pages = size // PAGE_SIZE + (1 if size % PAGE_SIZE else 0)
    parent = os.path.dirname(os.path.abspath(dst))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        for pgno in range(1, pages + 1):
            page = fin.read(PAGE_SIZE)
            if not page:
                break
            if len(page) < PAGE_SIZE:
                page = page + b"\x00" * (PAGE_SIZE - len(page))
            fout.write(decrypt_page(key, page, pgno))


def merge_wal(dst: str, wal_path: str, key: bytes) -> int:
    """把 ``-wal`` 中的加密帧按页号覆盖进已解密的主库文件，返回已读帧数。

    帧结构（WCDB，全部大端）：``[0:4]`` 页号、``[4:8]`` 提交标记、``[8:16]`` salt、
    ``[16:24]`` 校验，后接 4096 字节加密页。只合并 salt 与当前 WAL 头一致的帧。
    """
    if not os.path.exists(dst) or not os.path.exists(wal_path):
        return 0
    out = open(dst, "r+b")
    try:
        max_pgno = 0
        last = 0
        with open(wal_path, "rb") as wal:
            wal_hdr = wal.read(WAL_HEADER_SIZE)
            if len(wal_hdr) < WAL_HEADER_SIZE:
                return 0
            wal_salt = wal_hdr[16:24]
            wal_size = os.path.getsize(wal_path)
            n = (wal_size - WAL_HEADER_SIZE) // WAL_FRAME_SIZE
            for i in range(n):
                wal.seek(WAL_HEADER_SIZE + i * WAL_FRAME_SIZE)
                hdr = wal.read(WAL_FRAME_HEADER_SIZE)
                page = wal.read(PAGE_SIZE)
                if len(page) < PAGE_SIZE:
                    break
                pgno = struct.unpack(">I", hdr[:4])[0]
                last = i + 1
                if hdr[8:16] != wal_salt:
                    continue
                pt = decrypt_page(key, page, pgno)
                if pgno == 1:
                    if len(key) == 48:
                        if len(pt) < PAGE_SIZE or pt[16:18] != b"\x01\x01":
                            continue
                    elif pt[:16] != SQLITE_HEADER:
                        continue
                elif pt[0] not in (0, 2, 5, 10, 13):
                    continue
                out.seek((pgno - 1) * PAGE_SIZE)
                out.write(pt)
                max_pgno = max(max_pgno, pgno)
            out.flush()
            db_pages = (os.path.getsize(dst) + PAGE_SIZE - 1) // PAGE_SIZE
            out.seek(0)
            page1 = out.read(PAGE_SIZE)
            if len(page1) >= 32:
                hdr_pages = struct.unpack(">I", page1[28:32])[0]
                new_pages = max(hdr_pages, max_pgno, db_pages)
                if new_pages != hdr_pages:
                    page1 = page1[:28] + struct.pack(">I", new_pages) + page1[32:]
                    out.seek(0)
                    out.write(page1)
                    out.flush()
        return last
    finally:
        out.close()


def check_database(path: str) -> bool:
    """PRAGMA quick_check 校验解密结果可完整读取（含数据页与索引页）。"""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = conn.execute("PRAGMA quick_check").fetchall()
        finally:
            conn.close()
        return bool(rows) and all(str(r[0]) == "ok" for r in rows)
    except sqlite3.Error:
        return False
