# date: 2026-12-30 17:42
# author: cody
# description: crypto 模块测试：密钥校验、页解密

from __future__ import annotations

import os

from helpers import make_page1, make_plain_page1

from wechat_message.crypto import (
    PAGE_SIZE,
    SQLITE_HEADER,
    decrypt_file,
    decrypt_page,
    derive_key,
    merge_wal,
    split_key,
    verify_key,
)


def test_verify_key_roundtrip():
    key = os.urandom(32)
    salt = os.urandom(16)
    page1 = make_page1(make_plain_page1(), key, salt)
    assert verify_key(key, page1) is True
    assert verify_key(os.urandom(32), page1) is False


def test_verify_key_with_explicit_salt():
    key = os.urandom(32)
    salt = os.urandom(16)
    other_salt = os.urandom(16)
    page1 = make_page1(make_plain_page1(), key, salt)
    assert verify_key(key, page1, salt=salt) is True
    assert verify_key(key, page1, salt=other_salt) is False


def test_split_key():
    key = os.urandom(32)
    assert split_key(key) == (key, None)
    salt = os.urandom(16)
    assert split_key(key + salt) == (key, salt)


def test_decrypt_page1_restores_sqlite_header():
    key = os.urandom(32)
    salt = os.urandom(16)
    page1 = make_page1(make_plain_page1(), key, salt)
    plain = decrypt_page(key, page1, 1)
    assert plain[:16] == SQLITE_HEADER
    assert len(plain) == PAGE_SIZE


def test_derive_key_deterministic():
    master = os.urandom(32)
    salt = os.urandom(16)
    a = derive_key(master, salt)
    b = derive_key(master, salt)
    assert a == b and len(a) == 32
    assert derive_key(master, os.urandom(16)) != a


def test_decrypt_file_roundtrip(tmp_path):
    key = os.urandom(32)
    salt = os.urandom(16)
    page1 = make_page1(make_plain_page1(), key, salt)
    src = tmp_path / "enc.db"
    dst = tmp_path / "plain.db"
    # 两页：第 1 页带 HMAC，第 2 页用普通 CBC 加密
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    iv = os.urandom(16)
    plain2 = bytes([5]) * 100 + b"\x00" * (PAGE_SIZE - 100)
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    enc2 = enc.update(plain2[:PAGE_SIZE - 80]) + enc.finalize() + iv + b"\x00" * 64
    src.write_bytes(page1 + enc2)

    decrypt_file(str(src), str(dst), key)
    out = dst.read_bytes()
    assert len(out) == 2 * PAGE_SIZE
    assert out[:16] == SQLITE_HEADER
    assert out[PAGE_SIZE] == 5


def test_merge_wal_noop_when_no_wal(tmp_path):
    path = tmp_path / "x.db"
    path.write_bytes(b"\x00" * PAGE_SIZE)
    assert merge_wal(str(path), str(tmp_path / "missing-wal"), os.urandom(32)) == 0
