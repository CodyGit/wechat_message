# date: 2026-12-30 17:47
# author: cody
# description: keys 模块测试：KeyStore 存取、图片密钥派生与校验

from __future__ import annotations

import hashlib
import os
import struct

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from wechat_message.keys import (
    AccountKeys,
    KeyStore,
    derive_image_key,
    validate_image_key,
)


def _v2_probe(aes_key: str) -> bytes:
    """用 AES 加密 16 字节明文（JPEG 头）构造 V2 图片探针块。"""
    plain = (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00").ljust(16, b"\x00")
    assert len(plain) == 16
    enc = Cipher(algorithms.AES(aes_key.encode("latin-1")),
                 modes.ECB()).encryptor()
    return enc.update(plain) + enc.finalize()


def test_derive_image_key():
    dword = 1243440780
    aes, xor = derive_image_key(dword, "DXdanxing")
    assert aes == hashlib.md5(b"1243440780DXdanxing").hexdigest()[:16]
    assert xor == dword & 0xFF == 140


def test_validate_image_key():
    aes, xor = derive_image_key(1243440780, "DXdanxing")
    probe = _v2_probe(aes)
    assert validate_image_key(aes, probe) is True
    assert validate_image_key("0000000000000000", probe) is False
    assert validate_image_key(aes, b"") is False


def test_find_image_key_from_kvcomm_macos_layout(tmp_path):
    """macOS kvcomm 目录 + 归一化 wxid 应能反验出图片密钥。"""
    from wechat_message.account import Account
    from wechat_message.keys import _find_image_key_from_kvcomm

    docs = tmp_path / "Documents"
    root = docs / "xwechat_files"
    account_dir = root / "wxid_abc_def"
    db_dir = account_dir / "db_storage"
    msg_dir = account_dir / "msg"
    kvcomm = docs / "app_data" / "net" / "kvcomm"
    for d in (db_dir, msg_dir, kvcomm):
        d.mkdir(parents=True)

    code = 2400272161
    (kvcomm / f"key_{code}_1_test.statistic").write_bytes(b"")
    aes, xor = derive_image_key(code, "wxid_abc")
    probe = _v2_probe(aes)

    account = Account(
        name="wxid_abc_def", wxid="wxid_abc", root=root,
        account_dir=account_dir, db_dir=db_dir, msg_dir=msg_dir,
    )
    found = _find_image_key_from_kvcomm(account, account.wxid, probe)
    assert found == (aes, xor)
    # 传入的 wxid 不匹配时，仍会尝试 account.wxid / 账号目录名变体
    assert _find_image_key_from_kvcomm(account, "other", probe) == (aes, xor)
    assert derive_image_key(code, "other") != (aes, xor)


def test_keystore_roundtrip(tmp_path):
    path = tmp_path / "keys.json"
    store = KeyStore(path)
    keys = AccountKeys(
        db_keys={"contact/contact.db": os.urandom(32), "message/message_0.db": os.urandom(32)},
        master_key="ab" * 32,
        cfg_dword=1243440780,
        image_aes="2a6b8ea041c870ad",
        image_xor=140,
        wxid="DXdanxing",
        updated_at="2026-12-30T17:00:00",
    )
    store.put("DXdanxing_7beb", keys)
    store.save()

    store2 = KeyStore(path)
    got = store2.get("DXdanxing_7beb")
    assert got is not None
    assert got.db_keys == keys.db_keys
    assert got.master_key == keys.master_key
    assert got.cfg_dword == keys.cfg_dword
    assert got.image_aes == keys.image_aes and got.image_xor == keys.image_xor
    assert got.wxid == "DXdanxing"
    assert store2.get("missing") is None


def test_resolve_keys_uses_cache_without_extraction(tmp_path, monkeypatch):
    """缓存密钥有效时，resolve_keys 不应触发平台内存扫描（同账号只取一次密钥）。"""
    from helpers import make_page1, make_plain_page1

    from wechat_message import keys as keys_mod
    from wechat_message.account import Account
    from wechat_message.keys import resolve_keys

    key = os.urandom(32)
    salt = os.urandom(16)
    account_dir = tmp_path / "acct_abcd"
    db_dir = account_dir / "db_storage" / "contact"
    db_dir.mkdir(parents=True)
    (db_dir / "contact.db").write_bytes(make_page1(make_plain_page1(), key, salt))
    (account_dir / "msg").mkdir()
    account = Account(name="acct_abcd", wxid="acct", root=tmp_path,
                      account_dir=account_dir,
                      db_dir=account_dir / "db_storage",
                      msg_dir=account_dir / "msg")

    store_path = tmp_path / "keys.json"
    store = KeyStore(store_path)
    store.put("acct_abcd", AccountKeys(db_keys={"contact/contact.db": key},
                                       wxid="acct"))
    store.save()

    def boom():
        raise AssertionError("cache hit should not call platform backend")

    monkeypatch.setattr(keys_mod, "_platform_backend", boom)
    got = resolve_keys(account, KeyStore(store_path))
    assert got.db_keys["contact/contact.db"] == key
