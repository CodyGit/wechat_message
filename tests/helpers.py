# date: 2026-12-30 17:40
# author: cody
# description: 测试用 SQLCipher 4 加密页构造工具

"""测试辅助：构造 SQLCipher 4 加密页，用于验证 crypto 模块。"""

from __future__ import annotations

import hashlib
import hmac
import struct

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from wechat_message.crypto import (
    PAGE_SIZE,
    RESERVE_SIZE,
    SALT_SIZE,
    SQLITE_HEADER,
    pbkdf2_sha512,
)


def _cbc_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(data) + enc.finalize()


def make_page1(plain_page: bytes, enc_key: bytes, salt: bytes,
               iv: bytes = bytes(range(16))) -> bytes:
    """把明文第 1 页加密成 SQLCipher 4 页（含 IV 与 HMAC-SHA512）。"""
    assert len(plain_page) == PAGE_SIZE
    assert len(enc_key) == 32 and len(salt) == SALT_SIZE
    body = bytearray(plain_page)
    body[:16] = salt
    enc = _cbc_encrypt(enc_key, iv, bytes(body[SALT_SIZE:PAGE_SIZE - RESERVE_SIZE]))
    page = bytearray(salt + enc + iv)
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = pbkdf2_sha512(enc_key, mac_salt, 2)
    hm = hmac.new(mac_key, bytes(page[SALT_SIZE:PAGE_SIZE - RESERVE_SIZE + 16]),
                  hashlib.sha512)
    hm.update(struct.pack("<I", 1))
    page += hm.digest()
    assert len(page) == PAGE_SIZE
    return bytes(page)


def make_plain_page1() -> bytes:
    """构造一页合法的明文页 1（SQLite 头 + 零填充）。"""
    data = bytearray(PAGE_SIZE)
    data[:16] = SQLITE_HEADER
    # 页大小字段（大端）
    data[16:18] = struct.pack(">H", PAGE_SIZE)
    return bytes(data)
