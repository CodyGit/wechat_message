# date: 2026-12-30 17:55
# author: cody
# description: media 模块测试：图片解密、扩展名识别、语音转码工具

from __future__ import annotations

import struct

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from wechat_message.media import (
    V2_MAGIC,
    decrypt_image_bytes,
    image_ext,
    pcm_to_mp3,
    safe_name,
)


def _make_v2_image(plain: bytes, aes_key: str, xor_key: int) -> bytes:
    """构造一个 V2 .dat 容器：头部 + AES 密文 + raw + XOR 密文。"""
    # 按 16 字节对齐的明文，加密为 AES-ECB 并做 PKCS7 填充
    pad = 16 - (len(plain) % 16)
    padded = plain + bytes([pad]) * pad
    enc = Cipher(algorithms.AES(aes_key.encode("latin-1")),
                 modes.ECB()).encryptor()
    aes_data = enc.update(padded) + enc.finalize()
    raw = b""
    xor_raw = b""
    xor_data = bytes(b ^ (xor_key & 0xFF) for b in xor_raw)
    header = V2_MAGIC + struct.pack("<LL", len(padded), len(xor_data)) + b"\x00"
    return header + aes_data + raw + xor_data


def test_decrypt_v2_image():
    aes = "2a6b8ea041c870ad"
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 20
    data = _make_v2_image(jpeg, aes, 140)
    out = decrypt_image_bytes(data, aes, 140)
    assert out == jpeg
    assert image_ext(out) == "jpg"


def test_decrypt_v2_requires_key():
    aes = "2a6b8ea041c870ad"
    data = _make_v2_image(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 20, aes, 140)
    with pytest.raises(Exception):
        decrypt_image_bytes(data, None, 140)


def test_image_ext():
    assert image_ext(b"\xff\xd8\xff\xe0rest") == "jpg"
    assert image_ext(b"\x89PNG\r\n\x1a\nrest") == "png"
    assert image_ext(b"GIF89a") == "gif"
    assert image_ext(b"wxgf...") == "wxgf"
    assert image_ext(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert image_ext(b"unknown") == "img"


def test_safe_name():
    assert safe_name("wxid_abc") == "wxid_abc"
    assert safe_name("a/b:c") == "a_b_c"
    assert safe_name("") != ""


def test_pcm_to_mp3_roundtrip():
    # 24kHz 单声道 16bit，0.1 秒静音
    pcm = b"\x00\x00" * 2400
    mp3 = pcm_to_mp3(pcm)
    assert mp3 is not None and len(mp3) > 0
