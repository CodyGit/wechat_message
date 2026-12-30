# date: 2026-12-30 17:50
# author: cody
# description: parser 模块测试：类型拆分、解压、XML 解析、消息解析

from __future__ import annotations

import zstandard

from wechat_message.parser import (
    decode_content,
    first_md5,
    parse_message,
    split_type,
)


def test_split_type():
    assert split_type(1) == (1, 0)
    assert split_type((6 << 32) | 49) == (49, 6)
    assert split_type((57 << 32) | 49) == (49, 57)


def test_decode_content_plain_and_zstd():
    assert decode_content("你好".encode("utf-8"), 0) == "你好"
    raw = zstandard.ZstdCompressor().compress("压缩文本 hello".encode("utf-8"))
    assert decode_content(raw, 4) == "压缩文本 hello"
    assert decode_content(str("已经是字符串"), None) == "已经是字符串"


def test_parse_text_message_and_group_prefix():
    row = {
        "local_id": 10, "server_id": 0, "shard": "message_0.db",
        "local_type": 1, "create_time": 1794018189,
        "message_content": b"wxid_abc:\n\xe4\xbd\xa0\xe5\xa5\xbd",  # "wxid_abc:\n你好"
        "sender_username": "",
    }
    msg = parse_message(row, "12345@chatroom", "DXdanxing")
    assert msg.type == "text"
    assert msg.content == "你好"
    assert msg.sender == "wxid_abc"
    assert msg.id == "12345@chatroom:message_0.db:10"
    assert msg.is_self is False


def test_parse_image_message():
    xml = '<msg><img md5="2AA4C78127B7E39FF9D7E11E24151B13" length="100" hdlength="200"/></msg>'
    packed = b'\x08\x04\x10\x01\x1a"" 8ef878f95980b11134058771c36d4736X\x00'
    row = {
        "local_id": 51, "server_id": 0, "shard": "message_0.db",
        "local_type": 3, "create_time": 1791865817,
        "message_content": xml.encode(), "packed_info_data": packed,
        "sender_username": "wxid_x",
    }
    msg = parse_message(row, "chat", "self")
    assert msg.type == "image"
    assert msg.content == "[图片]"
    # packed_info 中的 md5 与本地 .dat 文件名一致，优先使用
    assert msg.media["md5"] == "8ef878f95980b11134058771c36d4736"
    assert msg.media["kind"] == "image"


def test_parse_video_message():
    xml = '<msg><videomsg md5="54ca7114d472937cd55aab9f28fc74bf" playlength="12" length="100"/></msg>'
    packed = b'\x08\x04\x10\x01""B c678ed0ae70cb5d6e4383015bb259332X\x00'
    row = {
        "local_id": 12, "server_id": 0, "shard": "message_0.db",
        "local_type": 43, "create_time": 1791865817,
        "message_content": xml.encode(), "packed_info_data": packed,
        "sender_username": "wxid_x",
    }
    msg = parse_message(row, "chat", "self")
    assert msg.type == "video"
    assert msg.media["id"] == "c678ed0ae70cb5d6e4383015bb259332"
    assert msg.data["playlength"] == "12"


def test_parse_file_message():
    xml = (
        '<msg><appmsg><title>SteamSetup.exe</title><type>6</type>'
        '<appattach><totallen>2380800</totallen><fileext>exe</fileext></appattach>'
        '<md5>1b54b70beef8eb240db31718e8f7eb5d</md5></appmsg></msg>'
    )
    row = {
        "local_id": 135, "server_id": 0, "shard": "message_0.db",
        "local_type": (6 << 32) | 49, "create_time": 1794018189,
        "message_content": xml.encode(), "sender_username": "wxid_x",
    }
    msg = parse_message(row, "chat", "self")
    assert msg.type == "file"
    assert msg.media == {"kind": "file", "name": "SteamSetup.exe",
                         "size": 2380800, "md5": "1b54b70beef8eb240db31718e8f7eb5d"}
    assert msg.content == "[文件] SteamSetup.exe"


def test_parse_quote_message():
    xml = (
        '<msg><appmsg><title>好的</title><type>57</type>'
        '<refermsg><fromusr>wxid_a</fromusr><displayname>张三</displayname>'
        '<content>原文内容</content><type>1</type></refermsg></appmsg></msg>'
    )
    row = {
        "local_id": 1, "server_id": 0, "shard": "m.db",
        "local_type": (57 << 32) | 49, "create_time": 1,
        "message_content": xml.encode(), "sender_username": "wxid_b",
    }
    msg = parse_message(row, "chat", "self")
    assert msg.type == "quote"
    assert msg.content == "好的"
    assert msg.data["quote"]["displayname"] == "张三"
    assert msg.data["quote"]["content"] == "原文内容"


def test_parse_link_message():
    xml = ('<msg><appmsg><title>标题</title><des>描述</des><type>5</type>'
           '<url>https://example.com/a</url></appmsg></msg>')
    row = {
        "local_id": 2, "server_id": 0, "shard": "m.db",
        "local_type": (5 << 32) | 49, "create_time": 1,
        "message_content": xml.encode(), "sender_username": "wxid_b",
    }
    msg = parse_message(row, "chat", "self")
    assert msg.type == "link"
    assert msg.data["url"] == "https://example.com/a"


def test_parse_system_revoke_message():
    xml = ('<?xml version="1.0"?><sysmsg type="revokemsg"><revokemsg>'
           '<content>你撤回了一条消息</content><revoketime>0</revoketime>'
           '</revokemsg></sysmsg>')
    row = {
        "local_id": 3, "server_id": 0, "shard": "m.db",
        "local_type": 10000, "create_time": 1,
        "message_content": xml.encode(), "sender_username": "",
    }
    msg = parse_message(row, "chat", "self")
    assert msg.type == "system"
    assert msg.content == "你撤回了一条消息"


def test_first_md5():
    assert first_md5(None, b"xx 0123456789abcdef0123456789abcdef yy") == \
        "0123456789abcdef0123456789abcdef"
    assert first_md5(b"no hash") is None
